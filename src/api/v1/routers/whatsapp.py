import uuid
from typing import Any, Optional

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, BackgroundTasks, status
from sqlalchemy import select, update
from loguru import logger

from src.schemas.whatsapp import StartWhatsAppSessionRequest, WhatsAppSessionStatusResponse
from src.services.deployment.evolution_api import (
    WEBHOOK_TOKEN_HEADER,
    EvolutionAPIService,
    GatewayError,
    instance_name,
    valid_watch_ticket,
    valid_webhook_token,
    watch_ticket,
    ws_manager,
)
from src.models.sql.models import WhatsAppSession
from src.services.nosql.postgres_services import PostgresServices
from src.utils.upgrade_auth.app_error import AppError

whatsapp_router = APIRouter(tags=["WhatsApp Deployment"])
evolution_service = EvolutionAPIService()

GATEWAY_STATES = {"open": "connected", "connecting": "connecting", "close": "disconnected"}
ADMIN_ROLES = ("admin", "superadmin")
NOT_ALLOWED = 4403  # WebSocket close code: this page may not watch this agent


def _ensure_base64_prefix(qr_str: str) -> str:
    if not qr_str:
        return qr_str
    if not qr_str.startswith("data:image"):
        return f"data:image/png;base64,{qr_str}"
    return qr_str


def _qr_from(data_dict: dict, payload_dict: Optional[dict] = None) -> Optional[str]:
    """The QR picture from the shapes the gateway reports one in."""
    payload_dict = payload_dict or {}
    qr_val = data_dict.get("qrcode") or payload_dict.get("qrcode")
    if isinstance(qr_val, dict):
        qr_val = qr_val.get("base64")
    if not isinstance(qr_val, str) or not qr_val:
        qr_val = data_dict.get("base64") or payload_dict.get("base64")
    return _ensure_base64_prefix(qr_val) if isinstance(qr_val, str) and qr_val else None


def _local_base(request: Request) -> str:
    """This backend's own address on this machine, for the built-in gateway
    (which runs here too) to send its events to."""
    server = request.scope.get("server") or ("127.0.0.1", 8000)
    return f"http://127.0.0.1:{server[1] or 8000}"


async def _owned_agent(request: Request, agent_id: str):
    """The agent, if the signed-in user may deploy it."""
    user = getattr(request.state, "user", None)
    if not user:
        raise AppError("Sign in to deploy an agent.", status_code=status.HTTP_401_UNAUTHORIZED)
    try:
        agent_uuid = uuid.UUID(agent_id)
    except ValueError:
        raise AppError("Agent not found.", status_code=status.HTTP_404_NOT_FOUND)
    async with request.app.state.postgres_manager.get_session() as db_session:
        agent = await PostgresServices(db_session).get_agent_by_id(agent_uuid)
    if not agent:
        raise AppError("Agent not found.", status_code=status.HTTP_404_NOT_FOUND)
    if str(agent.user_id) != str(user.id) and getattr(user, "role", "") not in ADMIN_ROLES:
        raise AppError("This agent belongs to someone else.", status_code=status.HTTP_403_FORBIDDEN)
    return agent


async def _save_state(app, agent_id: str, **values) -> None:
    async with app.state.postgres_manager.get_session() as db_session:
        try:
            await db_session.execute(
                update(WhatsAppSession).where(WhatsAppSession.agent_id == uuid.UUID(agent_id)).values(**values)
            )
            await db_session.commit()
        except Exception as e:
            logger.error(f"Failed to update WhatsAppSession state: {e}")
            await db_session.rollback()


# ==========================================
# REST ENDPOINTS FOR THE FRONTEND
# ==========================================

@whatsapp_router.post("/start", response_model=WhatsAppSessionStatusResponse)
async def start_session(
    request_data: StartWhatsAppSessionRequest,
    request: Request,
):
    """Starts linking a WhatsApp account to the agent and returns the QR code to scan."""
    agent_id = request_data.agent_id
    agent = await _owned_agent(request, agent_id)

    async with request.app.state.postgres_manager.get_session() as db_session:
        try:
            result = await db_session.execute(
                select(WhatsAppSession).where(WhatsAppSession.agent_id == uuid.UUID(agent_id))
            )
            existing_session = result.scalars().first()
            # The agent's owner is the session's user, to satisfy the foreign key
            if existing_session:
                existing_session.state = "initializing"
                existing_session.user_id = agent.user_id
                existing_session.session_id = f"{agent_id}"
            else:
                db_session.add(WhatsAppSession(
                    agent_id=uuid.UUID(agent_id),
                    user_id=agent.user_id,
                    session_id=f"{agent_id}",
                    state="initializing"
                ))
            await db_session.commit()
        except Exception as e:
            logger.error(f"Failed to save WhatsAppSession: {e}")
            await db_session.rollback()
            raise AppError("Database error when creating session.", status_code=500)

    ws_manager.forget(agent_id)  # a new attempt: the last one's QR code is void
    try:
        connect_response = await evolution_service.create_instance(agent_id, local_base=_local_base(request))
    except GatewayError as e:
        # Say what is wrong. This used to answer "QR ready" whatever happened,
        # and the page then waited for a code that was never coming.
        await _save_state(request.app, agent_id, state="disconnected")
        raise AppError(f"WhatsApp could not be started: {e}", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    # The page connects its WebSocket only after this answer, so the code goes
    # in the answer as well as to the socket (which keeps it for late joiners).
    qr_base64 = _qr_from(connect_response)
    gateway_state = (connect_response.get("instance") or {}).get("state")
    if qr_base64:
        state = "qr_ready"
        await ws_manager.send_event(agent_id, "qr", {"qr_base64": qr_base64})
    else:
        state = GATEWAY_STATES.get(gateway_state, "connecting")
        await ws_manager.send_event(agent_id, "status", {"state": state})
    await _save_state(request.app, agent_id, state=state)

    return WhatsAppSessionStatusResponse(
        state=state,
        # What the page opens its WebSocket with: the agent, and proof that it asked.
        session_id=f"{agent_id}.{watch_ticket(agent_id)}",
        qr_base64=qr_base64,
    )


@whatsapp_router.get("/{agent_id}/status", response_model=WhatsAppSessionStatusResponse)
async def session_status(agent_id: str, request: Request):
    """Whether the agent has a WhatsApp account linked right now."""
    await _owned_agent(request, agent_id)
    async with request.app.state.postgres_manager.get_session() as db_session:
        result = await db_session.execute(
            select(WhatsAppSession).where(WhatsAppSession.agent_id == uuid.UUID(agent_id))
        )
        session = result.scalars().first()
    if not session:
        return WhatsAppSessionStatusResponse(state="idle")
    state = session.state
    if state == "connected":
        # The saved state can be stale (unlinked from the phone while the app was off).
        gateway_state = await evolution_service.connection_state(agent_id)
        state = GATEWAY_STATES.get(gateway_state, "disconnected")
        if state != session.state:
            await _save_state(request.app, agent_id, state=state)
    return WhatsAppSessionStatusResponse(
        state=state,
        phone_number=session.phone_number if state == "connected" else None,
        session_id=f"{agent_id}.{watch_ticket(agent_id)}",
        qr_base64=ws_manager.latest_qr(agent_id) if state in ("qr_ready", "connecting") else None,
    )


@whatsapp_router.delete("/{agent_id}")
async def stop_session(agent_id: str, request: Request):
    """Destroys the session and logs the agent out of WhatsApp."""
    await _owned_agent(request, agent_id)
    try:
        success = await evolution_service.delete_instance(agent_id)
    except GatewayError as e:
        raise AppError(f"WhatsApp could not be disconnected: {e}", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    if not success:
        raise AppError("Failed to destroy session", status_code=500)

    await _save_state(request.app, agent_id, state="disconnected", phone_number=None)
    await ws_manager.send_event(agent_id, "status", {"state": "disconnected"})
    ws_manager.forget(agent_id)
    return {"status": "success", "message": "WhatsApp connection terminated."}

# ==========================================
# WEBSOCKET FOR LIVE QR STREAMING
# ==========================================

WORKFLOW_KEY = "whatsapp_workflow_id"  # in an agent's config: the workflow its WhatsApp messages start


@whatsapp_router.get("/linked")
async def linked_numbers(request: Request):
    """The signed-in user's WhatsApp links: one per agent that was deployed there."""
    user = getattr(request.state, "user", None)
    if not user:
        raise AppError("Sign in first.", status_code=status.HTTP_401_UNAUTHORIZED)
    async with request.app.state.postgres_manager.get_session() as db_session:
        rows = await db_session.execute(select(WhatsAppSession).where(WhatsAppSession.user_id == user.id))
        services = PostgresServices(db_session)
        links = []
        for session in rows.scalars().all():
            agent = await services.get_agent_by_id(session.agent_id)
            links.append({
                "agent_id": str(session.agent_id),
                "state": session.state,
                "phone_number": session.phone_number,
                "workflow_id": ((agent.config or {}).get(WORKFLOW_KEY) if agent else None),
            })
    return {"success": True, "data": links}


@whatsapp_router.put("/{agent_id}/workflow")
async def set_workflow(agent_id: str, request: Request, body: dict):
    """Make messages to this agent's WhatsApp number start a workflow instead of
    being answered by the agent. {"workflow_id": null} gives them back to the agent."""
    agent = await _owned_agent(request, agent_id)
    workflow_id = body.get("workflow_id")
    if workflow_id:
        try:
            workflow_id = str(uuid.UUID(str(workflow_id)))
        except ValueError:
            raise AppError("Workflow not found.", status_code=status.HTTP_404_NOT_FOUND)
        from src.services.live.studio import StudioError, Upgrade

        try:  # asked as the user: only a workflow of theirs can be linked
            await Upgrade(request.app, str(request.state.user.id)).get(f"/workflows/{workflow_id}")
        except StudioError:
            raise AppError("Workflow not found.", status_code=status.HTTP_404_NOT_FOUND)
    config = {k: v for k, v in (agent.config or {}).items() if k != WORKFLOW_KEY}
    if workflow_id:
        config[WORKFLOW_KEY] = workflow_id
    async with request.app.state.postgres_manager.get_session() as db_session:
        await PostgresServices(db_session).update_agent(agent.id, {"config": config})
    return {"success": True, "data": {"agent_id": str(agent.id), "workflow_id": workflow_id or None}}


@whatsapp_router.websocket("/ws/{session_id}")
async def websocket_session_relay(websocket: WebSocket, session_id: str):
    """The page connects here, with the session_id it got from /start, to see
    the QR code and the connection status as they change."""
    agent_id, _, ticket = session_id.partition(".")
    if not valid_watch_ticket(agent_id, ticket):
        await websocket.accept()
        await websocket.close(code=NOT_ALLOWED)
        return
    await ws_manager.connect(websocket, agent_id)
    try:
        while True:
            # Keep connection alive
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(agent_id, websocket)

# ==========================================
# WEBHOOK RECEIVER (THE "GOD" ENDPOINT)
# ==========================================

_conversations = None  # which conversation each WhatsApp contact is in


def _conversation_cache(app_state: Any):
    """One cache for the life of the app. A new one used to be made for every
    message, so every message started a new conversation and the agent
    remembered nothing of the chat."""
    global _conversations
    shared = getattr(app_state, "cache", None)
    if shared is not None:
        return shared
    if _conversations is None:
        from src.services.cache.memory_cache import MemoryCache
        _conversations = MemoryCache()
    return _conversations


async def _start_linked_workflow(app, agent_id: str, remote_jid: str, text: str, sender: Optional[str]) -> bool:
    """Hand the message to the workflow this number is linked to, if any."""
    if app is None:
        return False
    try:
        async with app.state.postgres_manager.get_session() as db_session:
            agent = await PostgresServices(db_session).get_agent_by_id(uuid.UUID(agent_id.removeprefix("agent-")))
        workflow_id = (agent.config or {}).get(WORKFLOW_KEY) if agent else None
        if not workflow_id:
            return False
        from src.services.live.studio import Upgrade

        await Upgrade(app, str(agent.user_id)).post(f"/executions/{workflow_id}/run", {"initial_input": {
            "message": text, "from": remote_jid, "sender": sender or remote_jid, "agent_id": str(agent.id),
            "channel": "whatsapp",
        }})
        return True
    except Exception as e:  # noqa: BLE001 - the agent answers instead
        logger.warning(f"WhatsApp message did not start the linked workflow: {e}")
        return False


async def process_whatsapp_message(agent_id: str, remote_jid: str, text: str, app_state: Any, sender: str = None,
                                   app: Any = None):
    if await _start_linked_workflow(app, agent_id, remote_jid, text, sender):
        return
    try:
        from src.services.channel_adapter.webhook_gateway import WebhookGatewayService
        from src.services.agents.chat_orchestrator import ChatOrchestrator
        
        chat_service = app_state.agent_chat_service
        agent_manager = app_state.agent_manager
        vector_store = app_state.vector_store
        
        # We need to map remote_jid to a history_id.
        webhook_gateway = WebhookGatewayService(
            agent_manager, chat_service, cache_client=_conversation_cache(app_state), queue=app_state.queue
        )
        history_id = await webhook_gateway._get_or_create_history_id("whatsapp", agent_id, remote_jid)
        
        agent = await agent_manager.get_agent(agent_id)
        if not agent:
            logger.error(f"Agent {agent_id} not found.")
            return
            
        owner_user_id = str(agent.user_id) if hasattr(agent, "user_id") else str(agent.get("user_id"))

        # Now run ChatOrchestrator
        orchestrator = ChatOrchestrator(agent_manager, vector_store, chat_service)
        
        response_text = ""
        # stream_chat yields string chunks.
        async for chunk in orchestrator.stream_chat(
            user_id=owner_user_id,
            agent_id=agent_id,
            history_id=history_id,
            message=text
        ):
            response_text += chunk
            
        if response_text:
            # We MUST reply to the remote_jid (the person who sent the message).
            target_number = remote_jid
            await evolution_service.send_message(agent_id, target_number, response_text)
            
    except Exception as e:
        logger.error(f"Error processing WhatsApp message: {e}")

@whatsapp_router.post("/webhook/{instance_name}")
@whatsapp_router.post("/webhook/{instance_name}/{event_path}")
async def evolution_webhook(
    request: Request,
    instance_name: str, 
    payload: dict,  
    background_tasks: BackgroundTasks,
    event_path: str = None  # Add this so FastAPI doesn't crash if it's missing
):
    """The WhatsApp gateway sends every update for an instance to this URL."""
    # This address takes no sign-in, so the caller proves it is the gateway
    # with the token the address was registered with. Without that, anyone who
    # can reach the backend could post "messages" for the agent to answer.
    token = request.headers.get(WEBHOOK_TOKEN_HEADER) or request.query_params.get("token")
    if _webhook_token_required() and not valid_webhook_token(instance_name, token):
        raise AppError("Not the WhatsApp gateway.", status_code=status.HTTP_403_FORBIDDEN)

    # 1. Clean the ID safely
    agent_id = instance_name[6:] if instance_name.startswith("agent-") else instance_name
    try:
        uuid.UUID(agent_id)
    except ValueError:
        return {"status": "ignored"}

    event_type = payload.get("event")
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        data = {}

    # Not the payload itself: it holds people's messages and phone numbers.
    logger.info(f"WhatsApp webhook: {event_type} for agent {agent_id}")

    extract_qr = _qr_from

    # 1. Handle explicit live QR Code Updates
    if event_type in ["qrcode.updated", "QRCODE_UPDATED", "qrcode", "qr"]:
        qr_base64 = extract_qr(data, payload)
        if qr_base64:
            await ws_manager.send_event(agent_id, "qr", {"qr_base64": qr_base64})
            await _save_state(request.app, agent_id, state="qr_ready")
            logger.info(f"Successfully pushed rotated QR code to WebSocket for {agent_id}!")

    # 2. Handle Connection Status (And catch embedded QR codes!)
    elif event_type in ["connection.update", "CONNECTION_UPDATE"]:
        state = data.get("state")
        
        # Catch the QR code if it is riding inside the connection update payload
        embedded_qr = extract_qr(data, payload)
        
        if embedded_qr and state in ["connecting", "qr", "qrcode", None]:
            await ws_manager.send_event(agent_id, "qr", {"qr_base64": embedded_qr})
            logger.info(f"Extracted embedded QR code from connection update for {agent_id}!")
        
        state_map = {"connecting": "connecting", "open": "connected", "close": "disconnected"}
        mapped_state = state_map.get(state, "disconnected")

        update_values = {"state": mapped_state}
        status_event = {"state": mapped_state}
        if mapped_state == "connected":
            sender = payload.get("sender")
            if sender and "@" in sender:
                # "919876543210:7@s.whatsapp.net" names one device of the account
                update_values["phone_number"] = status_event["phone_number"] = sender.split("@")[0].split(":")[0]
        elif mapped_state == "connecting" and ws_manager.latest_qr(agent_id):
            update_values = {}  # the page is showing a code; "connecting" is not news
        if update_values:
            await _save_state(request.app, agent_id, **update_values)

        await ws_manager.send_event(agent_id, "status", status_event)

    # 3. Handle Messages
    elif event_type in ["messages.upsert", "MESSAGES_UPSERT"]:
        messages = data.get("messages") or []
        if not messages and "message" in data and "key" in data:
            messages = [data]

        for msg in messages:
            if not isinstance(msg, dict):
                continue
            key = msg.get("key") or {}
            if key.get("fromMe"):
                continue # Ignore our own messages
                
            remote_jid = key.get("remoteJid")
            if not remote_jid or "@g.us" in remote_jid:
                continue # Ignore groups for now, or handle as needed
                
            msg_content = msg.get("message") or {}
            
            # Extract text
            text = msg_content.get("conversation") or (msg_content.get("extendedTextMessage") or {}).get("text")
            if not text:
                continue
                
            sender = payload.get("sender")
                
            # Process the message using the agent!
            background_tasks.add_task(
                process_whatsapp_message, 
                agent_id=agent_id, 
                remote_jid=remote_jid, 
                text=text, 
                app_state=request.app.state,
                sender=sender,
                app=request.app,
            )

    return {"status": "received"}


def _webhook_token_required() -> bool:
    from src.core.settings import system_setting

    return bool(getattr(system_setting, "WHATSAPP_WEBHOOK_TOKEN_REQUIRED", True))


# ==========================================
# STARTUP AND SHUTDOWN
# ==========================================

async def restore_sessions(app) -> None:
    """After a restart, agents that were linked keep answering: the gateway is
    brought up (the built-in one reconnects its saved accounts by itself) and
    told where to send events."""
    try:
        async with app.state.postgres_manager.get_session() as db_session:
            result = await db_session.execute(
                select(WhatsAppSession.agent_id).where(WhatsAppSession.state == "connected")
            )
            agent_ids = [str(agent_id) for agent_id in result.scalars().all()]
    except Exception as e:
        logger.info(f"WhatsApp sessions were not restored: {e}")
        return
    for agent_id in agent_ids:
        try:
            if evolution_service.builtin:
                # Its saved address for this backend is kept: it is this machine.
                await evolution_service.connection_state(agent_id)
            else:
                await evolution_service.set_webhook(agent_id)
        except GatewayError as e:
            logger.warning(f"WhatsApp for agent {agent_id} was not restored: {e}")
    if agent_ids:
        logger.info(f"WhatsApp: {len(agent_ids)} linked agent(s) restored")


async def shutdown() -> None:
    from src.services.deployment.whatsapp_bridge import bridge

    await bridge.stop()
