"""The WhatsApp gateway (the program holding the WhatsApp Web connection), and
the pages that are watching an agent's QR code.

The gateway is Evolution API when one is configured (EVOLUTION_API_URL), and
the app's own otherwise (whatsapp_bridge.py). Both take the same requests.
"""

import asyncio
import hashlib
import hmac
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import WebSocket
from loguru import logger

from src.core.settings import Settings
from src.services.deployment import whatsapp_bridge
from src.services.deployment.whatsapp_bridge import GatewayUnavailable

system_settings = Settings()

EVOLUTION_API_URL = system_settings.EVOLUTION_API_URL
EVOLUTION_API_KEY = system_settings.EVOLUTION_API_KEY
WEBHOOK_URL = system_settings.WEBHOOK_URL

# The header the built-in gateway proves itself with on webhook calls.
WEBHOOK_TOKEN_HEADER = "x-upgrade-token"

QR_LIFETIME = 60.0  # seconds a QR code can still be scanned after WhatsApp issued it
TICKET_LIFETIME = 15 * 60  # seconds a page may (re)connect to watch after asking to start


class GatewayError(RuntimeError):
    """The gateway could not do what was asked; the message is for the user."""


def _secret() -> bytes:
    return (system_settings.jwt_secret or system_settings.SECRET_KEY or "upgrade").encode()


def _sign(*parts: str) -> str:
    return hmac.new(_secret(), ":".join(parts).encode(), hashlib.sha256).hexdigest()[:40]


def instance_name(agent_id: str) -> str:
    return agent_id if agent_id.startswith("agent-") else f"agent-{agent_id}"


def webhook_token(instance: str) -> str:
    """What the gateway must present when it calls this instance's webhook, so
    that nobody else can post messages as WhatsApp."""
    return _sign("whatsapp-webhook", instance)


def valid_webhook_token(instance: str, token: Optional[str]) -> bool:
    return bool(token) and hmac.compare_digest(token, webhook_token(instance))


def watch_ticket(agent_id: str, now: Optional[float] = None) -> str:
    """Lets the page that started a session watch it: "<expiry>.<signature>"."""
    expires = int((now or time.time()) + TICKET_LIFETIME)
    return f"{expires}.{_sign('whatsapp-watch', agent_id, str(expires))}"


def valid_watch_ticket(agent_id: str, ticket: str, now: Optional[float] = None) -> bool:
    expires, _, signature = ticket.partition(".")
    if not expires.isdigit() or int(expires) < (now or time.time()):
        return False
    return hmac.compare_digest(signature, _sign("whatsapp-watch", agent_id, expires))


class ConnectionManager:
    """The pages watching each agent's WhatsApp link, and what they were last told.

    The QR code usually arrives before the page is listening: the page asks to
    start, and only connects once that request has returned. So the latest QR
    code and status are kept, and a page gets them the moment it connects."""

    def __init__(self):
        self.active_connections: Dict[str, set] = {}
        self._last: Dict[str, Dict[str, Any]] = {}

    async def connect(self, websocket: WebSocket, agent_id: str):
        await websocket.accept()
        self.active_connections.setdefault(agent_id, set()).add(websocket)
        logger.info(f"WebSocket connected for agent: {agent_id}")
        last = self._last.get(agent_id, {})
        try:
            if "status" in last:
                await websocket.send_json({"event": "status", "data": last["status"]})
            qr = last.get("qr")
            if qr and time.monotonic() - qr["at"] < QR_LIFETIME:
                await websocket.send_json({"event": "qr", "data": qr["data"]})
        except Exception as e:  # the page went away while being caught up
            logger.info(f"WebSocket for agent {agent_id} closed during catch-up: {e}")
            self.disconnect(agent_id, websocket)

    def disconnect(self, agent_id: str, websocket: Optional[WebSocket] = None):
        sockets = self.active_connections.get(agent_id)
        if not sockets:
            return
        if websocket is None:
            sockets.clear()
        else:
            sockets.discard(websocket)
        if not sockets:
            del self.active_connections[agent_id]
        logger.info(f"WebSocket disconnected for agent: {agent_id}")

    def latest_qr(self, agent_id: str) -> Optional[str]:
        qr = self._last.get(agent_id, {}).get("qr")
        return qr["data"]["qr_base64"] if qr and time.monotonic() - qr["at"] < QR_LIFETIME else None

    def forget(self, agent_id: str):
        self._last.pop(agent_id, None)

    async def send_event(self, agent_id: str, event_type: str, data: dict):
        last = self._last.setdefault(agent_id, {})
        if event_type == "qr":
            last["qr"] = {"data": data, "at": time.monotonic()}
        elif event_type == "status":
            last["status"] = data
            if data.get("state") in ("connected", "disconnected"):
                last.pop("qr", None)  # that code can no longer be scanned
        for websocket in list(self.active_connections.get(agent_id, ())):
            try:
                await websocket.send_json({"event": event_type, "data": data})
            except Exception as e:
                logger.error(f"Failed to send WS event to {agent_id}: {e}")
                self.disconnect(agent_id, websocket)


ws_manager = ConnectionManager()


class EvolutionAPIService:
    def __init__(self):
        self.configured_url = (EVOLUTION_API_URL or "").rstrip("/")
        self.configured_key = EVOLUTION_API_KEY or 'fagoon-super-secret-password-12345!'

    @property
    def builtin(self) -> bool:
        """Whether the app's own gateway is the one in use."""
        return not self.configured_url and whatsapp_bridge.available()

    async def _target(self) -> tuple[str, Dict[str, str]]:
        if self.builtin:
            try:
                url, key = await whatsapp_bridge.bridge.ensure_running()
            except GatewayUnavailable as e:
                raise GatewayError(str(e)) from e
        else:
            url, key = self.configured_url or "http://localhost:8080", self.configured_key
        return url, {"apikey": key, "Content-Type": "application/json"}

    async def _make_request(
            self, method: str, endpoint: str, payload: dict = None, timeout: float = 15.0
    ) -> Dict[str, Any]:
        """The gateway's answer. Raises GatewayError when it cannot be reached
        or refuses, with what it said."""
        base_url, headers = await self._target()
        url = f"{base_url}{endpoint}"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.request(method, url, json=payload, headers=headers)
        except httpx.HTTPError as e:
            logger.error(f"WhatsApp gateway request failed [{method} {endpoint}]: {e!r}")
            where = "The built-in WhatsApp gateway" if self.builtin else f"The WhatsApp gateway at {base_url}"
            raise GatewayError(f"{where} is not answering.") from e
        if response.status_code >= 400:
            logger.error(f"WhatsApp gateway said {response.status_code} to [{method} {endpoint}]: {response.text[:500]}")
            if response.status_code == 401:
                raise GatewayError("The WhatsApp gateway did not accept the API key (EVOLUTION_API_KEY).")
            raise GatewayError(_reason(response))
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {"response": body}

    def webhook_url(self, instance: str, local_base: Optional[str] = None) -> str:
        """Where the gateway sends this instance's events. The built-in gateway
        runs on this machine, so it calls the backend's own address; a remote
        one needs the address this backend has from where it runs (WEBHOOK_URL)."""
        if self.builtin:
            # Its token travels in a header (see set_webhook), out of access logs.
            base = local_base or "http://127.0.0.1:8000"
            return f"{base.rstrip('/')}/api/v1/whatsapp-session/webhook/{instance}"
        base = WEBHOOK_URL or "http://host.docker.internal:8000"
        return f"{base.rstrip('/')}/api/v1/whatsapp-session/webhook/{instance}?token={webhook_token(instance)}"

    async def set_webhook(self, agent_id: str, local_base: Optional[str] = None) -> None:
        instance = instance_name(agent_id)
        webhook = {
            "enabled": True,
            "url": self.webhook_url(instance, local_base),
            "byEvents": False,
            "base64": False,
            "events": ['QRCODE_UPDATED', 'CONNECTION_UPDATE', 'MESSAGES_UPSERT']
        }
        if self.builtin:
            webhook["headers"] = {WEBHOOK_TOKEN_HEADER: webhook_token(instance)}
        await self._make_request('POST', f"/webhook/set/{instance}", payload={"webhook": webhook})

    async def create_instance(self, agent_id: str, local_base: Optional[str] = None) -> dict:
        """Create the agent's instance, point its events here and start linking.
        Returns the gateway's answer to "connect": the first QR code, or the
        state when the account is already linked."""
        instance = instance_name(agent_id)
        try:
            await self._make_request('POST', '/instance/create', payload={
                'instanceName': instance,
                'qrcode': True,
                'integration': 'WHATSAPP-BAILEYS'
            })
        except GatewayError as e:
            # Linking again after a disconnect: the instance is still there.
            if "already in use" not in str(e).lower() and "already exists" not in str(e).lower():
                raise

        await self.set_webhook(agent_id, local_base)
        if not self.builtin:
            await asyncio.sleep(2.0)  # Evolution needs a moment before it can connect a new instance

        # The built-in gateway holds this request until WhatsApp has sent a code.
        return await self._make_request('GET', f"/instance/connect/{instance}?qr=true", timeout=40.0)

    async def connection_state(self, agent_id: str) -> Optional[str]:
        """"open", "connecting" or "close"; None when the gateway has no such instance."""
        try:
            answer = await self._make_request('GET', f"/instance/connectionState/{instance_name(agent_id)}")
        except GatewayError:
            return None
        return (answer.get("instance") or {}).get("state")

    async def delete_instance(self, agent_id: str) -> bool:
        instance = instance_name(agent_id)
        try:
            await self._make_request('DELETE', f"/instance/logout/{instance}")
        except GatewayError as e:
            logger.info(f"WhatsApp logout for {instance}: {e}")  # not linked, or already gone
        try:
            await self._make_request('DELETE', f"/instance/delete/{instance}")
        except GatewayError as e:
            # Nothing to delete is as good as deleted.
            return "does not exist" in str(e).lower() or "not found" in str(e).lower()
        return True

    async def send_message(self, agent_id: str, phone_number: str, text: str) -> bool:
        payload = {
            'number': phone_number,
            'text': text,
            'options': {
                'delay': 0,
                'presence': 'composing',
                'linkPreview': False
            }
        }
        try:
            await self._make_request('POST', f'/message/sendText/{instance_name(agent_id)}', payload=payload)
        except GatewayError as e:
            logger.error(f"WhatsApp message to {phone_number} was not sent: {e}")
            return False
        return True


def _reason(response: httpx.Response) -> str:
    """What the gateway said was wrong, from the shapes it answers errors in."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        inner = body.get("response")
        message = (inner.get("message") if isinstance(inner, dict) else None) or body.get("error") or body.get("message")
        if isinstance(message, list):
            message = "; ".join(str(m) for m in message)
        if message:
            return str(message)[:300]
    return f"The WhatsApp gateway answered with an error ({response.status_code})."
