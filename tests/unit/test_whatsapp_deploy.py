"""Deploying an agent to WhatsApp by QR code: the API the page uses, the webhook
the gateway calls, and the built-in gateway process."""
import asyncio
import contextlib
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api.v1.routers import whatsapp
from src.services.deployment import evolution_api, whatsapp_bridge
from src.services.deployment.evolution_api import (
    ConnectionManager,
    EvolutionAPIService,
    GatewayError,
    instance_name,
    valid_watch_ticket,
    watch_ticket,
    webhook_token,
)
from src.upgrade_authentication.exceptions import app_error_handler
from src.utils.upgrade_auth.app_error import AppError

OWNER, STRANGER = str(uuid.uuid4()), str(uuid.uuid4())
AGENT = str(uuid.uuid4())
QR = "data:image/png;base64,QUJD"


class FakeGateway:
    """Stands in for the gateway: answers "connect" as told, records the rest."""

    builtin = True

    def __init__(self):
        self.answer: dict | Exception = {"code": "2@abc", "base64": QR}
        self.created, self.deleted, self.sent, self.state = [], [], [], "open"

    async def create_instance(self, agent_id, local_base=None):
        self.created.append((agent_id, local_base))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def delete_instance(self, agent_id):
        self.deleted.append(agent_id)
        return True

    async def connection_state(self, agent_id):
        return self.state

    async def send_message(self, agent_id, number, text):
        self.sent.append((agent_id, number, text))
        return True


@pytest.fixture
def app(monkeypatch):
    """The WhatsApp router on its own, with the database and gateway replaced."""
    row = SimpleNamespace(state=None, phone_number=None, user_id=None, session_id=None, exists=False)

    class Session:
        async def execute(self, statement):
            text = str(statement)
            if text.startswith("UPDATE"):
                for key, value in statement.compile().params.items():
                    if key in ("state", "phone_number"):
                        setattr(row, key, value)
                return None
            found = row if row.exists else None
            return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: found, all=lambda: []))

        def add(self, new):
            row.exists, row.state, row.user_id, row.session_id = True, new.state, new.user_id, new.session_id

        async def commit(self):
            pass

        async def rollback(self):
            pass

    class Manager:
        @contextlib.asynccontextmanager
        async def get_session(self):
            yield Session()

    class Services:
        def __init__(self, session):
            pass

        async def get_agent_by_id(self, agent_id):
            return SimpleNamespace(id=agent_id, user_id=uuid.UUID(OWNER)) if str(agent_id) == AGENT else None

    gateway = FakeGateway()
    manager = ConnectionManager()
    monkeypatch.setattr(whatsapp, "PostgresServices", Services)
    monkeypatch.setattr(whatsapp, "evolution_service", gateway)
    monkeypatch.setattr(whatsapp, "ws_manager", manager)

    api = FastAPI(exception_handlers={AppError: app_error_handler})
    api.include_router(whatsapp.whatsapp_router, prefix="/api/v1/whatsapp-session")
    api.state.postgres_manager = Manager()

    @api.middleware("http")
    async def signed_in(request: Request, call_next):
        user = request.headers.get("x-test-user")
        request.state.user = SimpleNamespace(id=user, role=request.headers.get("x-test-role", "user")) if user else None
        return await call_next(request)

    client = TestClient(api)
    return SimpleNamespace(client=client, gateway=gateway, row=row, manager=manager, api=api)


def start(app, user=OWNER, agent=AGENT):
    headers = {"x-test-user": user} if user else {}
    return app.client.post("/api/v1/whatsapp-session/start", json={"agent_id": agent}, headers=headers)


def hook(app, body, token=None, instance=None):
    instance = instance or instance_name(AGENT)
    token = webhook_token(instance) if token is None else token
    return app.client.post(f"/api/v1/whatsapp-session/webhook/{instance}?token={token}", json=body)


# -- the page ----------------------------------------------------------------


def test_starting_returns_the_qr_code_and_a_ticket_to_watch(app):
    response = start(app)
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "qr_ready" and body["qr_base64"] == QR
    agent_id, _, ticket = body["session_id"].partition(".")
    assert agent_id == AGENT and valid_watch_ticket(AGENT, ticket)
    assert app.row.state == "qr_ready"
    # The built-in gateway is told to call this backend on this machine.
    assert app.gateway.created[0][1].startswith("http://127.0.0.1:")


def test_a_page_that_connects_after_starting_still_gets_the_code(app):
    """The page asks to start and only then opens its socket: the code must
    not be lost in between (it was, and the page waited for ever)."""
    session_id = start(app).json()["session_id"]
    with app.client.websocket_connect(f"/api/v1/whatsapp-session/ws/{session_id}") as ws:
        assert ws.receive_json() == {"event": "qr", "data": {"qr_base64": QR}}
        # A fresh code from the gateway reaches the page that is watching.
        hook(app, {"event": "qrcode.updated", "data": {"qrcode": {"code": "2@new", "base64": "TkVX"}}})
        assert ws.receive_json() == {"event": "qr", "data": {"qr_base64": "data:image/png;base64,TkVX"}}
        # Scanned: the phone's number, without the device suffix.
        hook(app, {"event": "connection.update", "data": {"state": "open"}, "sender": "919876543210:7@s.whatsapp.net"})
        assert ws.receive_json() == {"event": "status", "data": {"state": "connected", "phone_number": "919876543210"}}
    assert app.row.state == "connected" and app.row.phone_number == "919876543210"
    # Someone arriving now is told it is connected, and gets no stale code.
    with app.client.websocket_connect(f"/api/v1/whatsapp-session/ws/{session_id}") as ws:
        assert ws.receive_json()["data"]["state"] == "connected"


def test_watching_needs_the_ticket_from_start(app):
    start(app)
    for session_id in (AGENT, f"{AGENT}.{int(time.time()) + 60}.forged", f"{AGENT}.{watch_ticket(AGENT, now=time.time() - 3600)}"):
        with pytest.raises(WebSocketDisconnect) as closed:
            with app.client.websocket_connect(f"/api/v1/whatsapp-session/ws/{session_id}") as ws:
                ws.receive_json()
        assert closed.value.code == whatsapp.NOT_ALLOWED


def test_a_gateway_that_is_down_is_reported_not_hidden(app):
    app.gateway.answer = GatewayError("The built-in WhatsApp gateway is not answering.")
    response = start(app)
    assert response.status_code == 503
    assert "is not answering" in response.json()["message"]
    assert app.row.state == "disconnected"


def test_an_account_that_is_already_linked_reports_connected(app):
    app.gateway.answer = {"instance": {"instanceName": instance_name(AGENT), "state": "open"}}
    body = start(app).json()
    assert body["state"] == "connected" and body["qr_base64"] is None


def test_only_the_owner_may_deploy_an_agent(app):
    assert start(app, user=None).status_code == 401
    assert start(app, user=STRANGER).status_code == 403
    assert start(app, agent=str(uuid.uuid4())).status_code == 404
    assert start(app, agent="not-an-id").status_code == 404
    assert app.gateway.created == []
    stranger = {"x-test-user": STRANGER}
    assert app.client.delete(f"/api/v1/whatsapp-session/{AGENT}", headers=stranger).status_code == 403
    assert app.client.get(f"/api/v1/whatsapp-session/{AGENT}/status", headers=stranger).status_code == 403
    assert app.client.delete(f"/api/v1/whatsapp-session/{AGENT}", headers={**stranger, "x-test-role": "admin"}).status_code == 200


def test_status_checks_the_gateway_when_the_saved_state_says_connected(app):
    owner = {"x-test-user": OWNER}
    assert app.client.get(f"/api/v1/whatsapp-session/{AGENT}/status", headers=owner).json()["state"] == "idle"
    start(app)
    hook(app, {"event": "connection.update", "data": {"state": "open"}, "sender": "4477@s.whatsapp.net"})
    status = app.client.get(f"/api/v1/whatsapp-session/{AGENT}/status", headers=owner).json()
    assert status["state"] == "connected" and status["phone_number"] == "4477"
    app.gateway.state = "close"  # unlinked from the phone while nobody was looking
    assert app.client.get(f"/api/v1/whatsapp-session/{AGENT}/status", headers=owner).json()["state"] == "disconnected"
    assert app.row.state == "disconnected"


def test_disconnecting_unlinks_and_tells_the_page(app):
    session_id = start(app).json()["session_id"]
    with app.client.websocket_connect(f"/api/v1/whatsapp-session/ws/{session_id}") as ws:
        ws.receive_json()
        assert app.client.delete(f"/api/v1/whatsapp-session/{AGENT}", headers={"x-test-user": OWNER}).status_code == 200
        assert ws.receive_json() == {"event": "status", "data": {"state": "disconnected"}}
    assert app.gateway.deleted == [AGENT] and app.row.state == "disconnected"


# -- the gateway's webhook ------------------------------------------------------


def test_the_webhook_takes_only_the_gateway(app):
    message = {"event": "messages.upsert", "data": {
        "key": {"remoteJid": "4477@s.whatsapp.net", "fromMe": False, "id": "A"}, "message": {"conversation": "hi"}}}
    assert hook(app, message, token="").status_code == 403
    assert hook(app, message, token="guess").status_code == 403
    assert hook(app, message, token=webhook_token("agent-other")).status_code == 403
    assert hook(app, {"event": "connection.update", "data": {"state": "open"}}).status_code == 200


def test_a_message_reaches_the_agent_and_the_answer_goes_back(app, monkeypatch):
    seen = []

    async def answer(agent_id, remote_jid, text, app_state, sender=None, app=None):
        seen.append((agent_id, remote_jid, text))

    monkeypatch.setattr(whatsapp, "process_whatsapp_message", answer)
    for data in (
        {"key": {"remoteJid": "4477@s.whatsapp.net", "fromMe": False, "id": "A"}, "message": {"conversation": "Hello?"}},
        {"key": {"remoteJid": "4477@s.whatsapp.net", "fromMe": True, "id": "B"}, "message": {"conversation": "mine"}},
        {"key": {"remoteJid": "1203@g.us", "fromMe": False, "id": "C"}, "message": {"conversation": "group"}},
        {"key": {"remoteJid": "4477@s.whatsapp.net", "fromMe": False, "id": "D"}, "message": None},
        {"messages": [{"key": {"remoteJid": "55@lid", "fromMe": False, "id": "E"},
                       "message": {"extendedTextMessage": {"text": "Second"}}}]},
    ):
        assert hook(app, {"event": "messages.upsert", "data": data}).status_code == 200
    assert seen == [(AGENT, "4477@s.whatsapp.net", "Hello?"), (AGENT, "55@lid", "Second")]


async def test_a_contact_stays_in_one_conversation(monkeypatch):
    """Each message used to open a new conversation, so the agent forgot the chat."""
    created = []

    class Chats:
        async def create_conversation(self, user_id, agent_id, title=None):
            created.append(agent_id)
            return f"history-{len(created)}"

    class Agents:
        async def get_agent(self, agent_id):
            return {"user_id": OWNER}

    class Orchestrator:
        def __init__(self, *args):
            pass

        async def stream_chat(self, user_id, agent_id, history_id, message):
            yield f"{history_id}: {message}"

    gateway = FakeGateway()
    monkeypatch.setattr(whatsapp, "evolution_service", gateway)
    monkeypatch.setattr(whatsapp, "_conversations", None)
    monkeypatch.setattr("src.services.agents.chat_orchestrator.ChatOrchestrator", Orchestrator)
    state = SimpleNamespace(agent_chat_service=Chats(), agent_manager=Agents(), vector_store=None, queue=None)
    for text in ("one", "two"):
        await whatsapp.process_whatsapp_message(AGENT, "4477@s.whatsapp.net", text, state)
    await whatsapp.process_whatsapp_message(AGENT, "9999@s.whatsapp.net", "other person", state)
    assert [reply for _, _, reply in gateway.sent] == ["history-1: one", "history-1: two", "history-2: other person"]


# -- talking to the gateway -----------------------------------------------------------


async def test_a_page_is_caught_up_when_it_connects():
    class Page:
        def __init__(self):
            self.got = []

        async def accept(self):
            pass

        async def send_json(self, message):
            self.got.append(message)

    manager = ConnectionManager()
    await manager.send_event("a", "qr", {"qr_base64": QR})  # nobody is listening yet
    first, second = Page(), Page()
    await manager.connect(first, "a")
    await manager.connect(second, "a")  # the same agent open in two tabs
    assert first.got == second.got == [{"event": "qr", "data": {"qr_base64": QR}}]
    manager._last["a"]["qr"]["at"] -= evolution_api.QR_LIFETIME + 1  # the code has expired
    late = Page()
    await manager.connect(late, "a")
    assert late.got == [] and manager.latest_qr("a") is None
    await manager.send_event("a", "status", {"state": "connected"})
    assert first.got[-1] == second.got[-1] == late.got[-1] == {"event": "status", "data": {"state": "connected"}}


async def test_gateway_errors_carry_what_the_gateway_said(monkeypatch):
    answers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        return answers[request.url.path]

    real = httpx.AsyncClient
    monkeypatch.setattr(evolution_api.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(evolution_api.whatsapp_bridge, "available", lambda: False)
    service = EvolutionAPIService()
    service.configured_url = "http://evolution:8080"
    name = instance_name(AGENT)

    answers["/instance/create"] = httpx.Response(403, json={
        "status": 403, "error": "Forbidden", "response": {"message": [f'This name "{name}" is already in use.']}})
    answers[f"/webhook/set/{name}"] = httpx.Response(200, json={})
    answers[f"/instance/connect/{name}"] = httpx.Response(200, json={"base64": QR})
    monkeypatch.setattr(evolution_api.asyncio, "sleep", lambda seconds: _nothing())  # no waiting in tests
    # Linking again: the instance is still there, which is not an error.
    assert (await service.create_instance(AGENT))["base64"] == QR

    answers["/instance/create"] = httpx.Response(401, json={"status": 401, "error": "Unauthorized"})
    with pytest.raises(GatewayError, match="did not accept the API key"):
        await service.create_instance(AGENT)

    answers[f"/message/sendText/{name}"] = httpx.Response(409, json={"status": 409, "error": "This WhatsApp account is not connected."})
    assert await service.send_message(AGENT, "4477@s.whatsapp.net", "hi") is False
    # A remote gateway needs an address for this backend that it can reach.
    assert service.webhook_url(name).startswith("http://host.docker.internal:8000/api/v1/whatsapp-session/webhook/")
    assert service.webhook_url(name).endswith(f"?token={webhook_token(name)}")


async def test_the_built_in_gateway_gets_its_token_in_a_header(monkeypatch):
    """So the token stays out of the access log, where a query string would land."""
    sent = {}

    async def request(self, method, endpoint, payload=None, timeout=20.0):
        sent[endpoint] = payload
        return {}

    monkeypatch.setattr(evolution_api.whatsapp_bridge, "available", lambda: True)
    monkeypatch.setattr(EvolutionAPIService, "_make_request", request)
    service = EvolutionAPIService()
    service.configured_url = ""
    assert service.builtin
    name = instance_name(AGENT)
    await service.set_webhook(AGENT, "http://127.0.0.1:8123")
    webhook = sent[f"/webhook/set/{name}"]["webhook"]
    assert webhook["url"] == f"http://127.0.0.1:8123/api/v1/whatsapp-session/webhook/{name}"
    assert webhook["headers"] == {"x-upgrade-token": webhook_token(name)}


def test_the_webhook_takes_the_token_from_the_header_too(app):
    body = {"event": "connection.update", "data": {"state": "connecting"}}
    instance = instance_name(AGENT)
    url = f"/api/v1/whatsapp-session/webhook/{instance}"
    assert app.client.post(url, json=body).status_code == 403
    assert app.client.post(url, json=body, headers={"x-upgrade-token": "guess"}).status_code == 403
    assert app.client.post(url, json=body, headers={"x-upgrade-token": webhook_token(instance)}).status_code == 200


async def _nothing():
    return None


# -- the built-in gateway process -------------------------------------------------------


@pytest.mark.skipif(not whatsapp_bridge.available(), reason="needs Node.js and `npm install` in whatsapp-bridge/")
async def test_the_built_in_gateway_starts_answers_and_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    bridge = whatsapp_bridge.Bridge()
    url, key = await bridge.ensure_running()
    try:
        assert await bridge.ensure_running() == (url, key), "one gateway, however often it is asked for"
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(f"{url}/health")).json()["ok"] is True
            assert (await client.post(f"{url}/instance/create", json={"instanceName": "agent-x"})).status_code == 401
            made = await client.post(f"{url}/instance/create", json={"instanceName": "agent-x"}, headers={"apikey": key})
            assert made.status_code == 200
            state = await client.get(f"{url}/instance/connectionState/agent-x", headers={"apikey": key})
            assert state.json() == {"instance": {"instanceName": "agent-x", "state": "close"}}
        assert (tmp_path / "whatsapp" / "agent-x" / "instance.json").is_file()
    finally:
        await bridge.stop()
    assert not bridge.running
    with pytest.raises(httpx.HTTPError):
        async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
            await client.get(f"{url}/health")


async def test_without_a_gateway_the_reason_is_given(monkeypatch):
    monkeypatch.setattr(whatsapp_bridge, "bridge_dir", lambda: None)
    with pytest.raises(whatsapp_bridge.GatewayUnavailable, match="no WhatsApp gateway"):
        await whatsapp_bridge.Bridge().ensure_running()


async def test_a_number_linked_to_a_workflow_hands_its_messages_to_it(monkeypatch):
    """With a workflow linked, the message starts a run as the agent's owner
    (with who wrote and to which number); without one, or when the run cannot
    start, the agent answers as before."""
    import uuid as _uuid

    from src.services.live import studio

    agent_id, owner = str(_uuid.uuid4()), str(_uuid.uuid4())

    class Agent:
        id, user_id, config = _uuid.UUID(agent_id), _uuid.UUID(owner), {whatsapp.WORKFLOW_KEY: "wf-9"}

    class Services:
        def __init__(self, session):
            pass

        async def get_agent_by_id(self, wanted):
            return Agent if str(wanted) == agent_id else None

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class App:
        class state:  # noqa: N801 - stands in for app.state
            class postgres_manager:  # noqa: N801
                @staticmethod
                def get_session():
                    return Session()

    started = []

    class FakeUpgrade:
        def __init__(self, app, user_id):
            self.user_id = user_id

        async def post(self, path, body=None):
            if Agent.config[whatsapp.WORKFLOW_KEY] == "gone":
                raise studio.StudioError("Workflow not found")
            started.append((self.user_id, path, body))

    monkeypatch.setattr(whatsapp, "PostgresServices", Services)
    monkeypatch.setattr(studio, "Upgrade", FakeUpgrade)

    assert await whatsapp._start_linked_workflow(App, f"agent-{agent_id}", "4477@s.whatsapp.net", "Hello?", "me@s.whatsapp.net")
    assert started == [(owner, "/executions/wf-9/run", {"initial_input": {
        "message": "Hello?", "from": "4477@s.whatsapp.net", "sender": "me@s.whatsapp.net", "agent_id": agent_id,
        "channel": "whatsapp"}})]

    Agent.config = {whatsapp.WORKFLOW_KEY: "gone"}   # the workflow was deleted: the agent answers
    assert not await whatsapp._start_linked_workflow(App, agent_id, "4477@s.whatsapp.net", "Hello?", None)
    Agent.config = {}                                # nothing linked
    assert not await whatsapp._start_linked_workflow(App, agent_id, "4477@s.whatsapp.net", "Hello?", None)
    assert not await whatsapp._start_linked_workflow(None, agent_id, "4477@s.whatsapp.net", "Hello?", None)
    assert len(started) == 1
