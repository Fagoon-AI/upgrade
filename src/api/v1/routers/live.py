"""Live: voice and computer control. One WebSocket (see services/live/protocol.py)."""

from __future__ import annotations

import asyncio
import hmac
import json
from typing import Annotated, Any
from urllib.parse import urlparse

import jwt
from fastapi import (
    APIRouter,
    Body,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from loguru import logger

from src.core.settings import system_setting
from src.services.live import pairing, speech
from src.services.live import profile as profiles
from src.services.live.hub import Client, Hub, companion_secret, hub_for
from src.services.live.protocol import ROLES, VERSION

router = APIRouter()

HELLO_TIMEOUT = 10.0
UNAUTHENTICATED, FORBIDDEN = 4401, 4403
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
_phones: dict[str, set[WebSocket]] = {}  # device id -> its open sessions, to end them when it is unpaired


def _user_from_token(token: str | None) -> str | None:
    if not token:
        return None
    token = token.removeprefix("Bearer ")
    try:
        payload = jwt.decode(token, system_setting.jwt_secret, algorithms=[system_setting.JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
    user_id = payload.get("_id")
    return str(user_id) if user_id else None


def _origin_allowed(origin: str | None) -> bool:
    """A browser sends the login cookie with any WebSocket it opens, also from
    another site. Only pages of this app may use the cookie to sign in."""
    if not origin:
        return True  # not a browser
    if urlparse(origin).hostname in _LOCAL_HOSTS:
        return True
    allowed = {o.rstrip("/") for o in [*system_setting.ALLOWED_CORS_ORIGIN, *system_setting.all_cors_origins]}
    return origin.rstrip("/") in allowed


SAMPLE_MAX = 200  # characters of a voice sample


def _hub(request: Request) -> Hub:
    """The session of whoever is asking. The sign-in itself is the middleware's work."""
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return hub_for(str(user_id), request.app.state, request.app)


@router.get("/status", operation_id="live_status")
async def live_status(request: Request) -> dict:
    """Whether offline speech is installed and a computer is connected."""
    info = _hub(request).describe()
    return {"speech": info["speech"], "computer": info["computer"], "model": info["model"], "version": VERSION,
            "profile": info["profile"], "listening": info["listening"]}


@router.get("/profile", operation_id="live_profile")
async def live_profile(request: Request) -> dict:
    """Who the assistant is: its name, voice and manner (see services/live/protocol.py)."""
    return _hub(request).profile


@router.put("/profile", operation_id="live_profile_update")
async def live_profile_update(request: Request, changes: Annotated[dict[str, Any], Body()]) -> dict:
    """Change any part of the profile; every connected client is told."""
    try:
        return await _hub(request).set_profile(changes)
    except profiles.ProfileError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.get("/voices", operation_id="live_voices")
async def live_voices(request: Request) -> list[dict]:
    """The voices installed on this Upgrade."""
    _hub(request)
    return speech.voices()


@router.post("/voices/{voice_id}/sample", operation_id="live_voice_sample")
async def live_voice_sample(request: Request, voice_id: str,
                            body: Annotated[dict[str, Any] | None, Body()] = None) -> Response:
    """A short recording of a voice (audio/wav), to choose one by ear."""
    hub = _hub(request)
    if voice_id not in [v["id"] for v in speech.voices()]:
        raise HTTPException(status_code=404, detail="That voice is not installed.")
    text = " ".join(str((body or {}).get("text") or "").split())[:SAMPLE_MAX]
    try:
        pcm, rate = await speech.speak(text or f"Hello, I'm {hub.profile['assistant']}.", voice_id)
    except Exception as e:
        logger.warning(f"Live: no voice sample: {e}")
        raise HTTPException(status_code=503, detail="That voice could not be played.") from e
    return Response(content=speech.wav(pcm, rate), media_type="audio/wav")


@router.post("/pair", operation_id="live_pair")
async def live_pair(request: Request) -> dict:
    """A code for pairing a phone, and where the phone finds this computer."""
    _hub(request)
    try:
        port = await pairing.open_door(request.app, system_setting.API_V1_STR)
        _, _, fingerprint = await asyncio.to_thread(pairing.certificate)
    except pairing.PairingError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    addresses = [f"https://{address}:{port}" for address in pairing.lan_addresses()]
    if not addresses:
        raise HTTPException(status_code=503, detail="This computer is not on a network a phone could reach. "
                                                    "Connect it to your Wi-Fi and try again.")
    code = pairing.new_code(str(request.state.user_id))
    return {"code": code, "expires_in": int(pairing.CODE_TTL), "addresses": addresses, "fingerprint": fingerprint,
            "link": pairing.link(addresses, code, fingerprint)}


@router.post("/pair/claim", operation_id="live_pair_claim")
async def live_pair_claim(request: Request, body: Annotated[dict[str, Any], Body()]) -> dict:
    """A phone trades the code it was shown for its device token. Answers only
    on the phone's port (see services/live/pairing.py); there is no sign-in."""
    if not request.scope.get(pairing.SCOPE_KEY):
        raise HTTPException(status_code=404, detail="Not found.")
    try:
        token, device = pairing.claim(body.get("code"), body.get("name"))
    except pairing.PairingError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return {"device": token, "id": device["id"],
            "profile": hub_for(device["user"], request.app.state, request.app).profile}


@router.get("/devices", operation_id="live_devices")
async def live_devices(request: Request) -> list[dict]:
    """The phones paired with this Upgrade."""
    _hub(request)
    if pairing.configured_port() is None:
        raise HTTPException(status_code=404, detail="Pairing a phone is part of the Upgrade desktop app.")
    return pairing.devices(str(request.state.user_id))


@router.delete("/devices/{device_id}", operation_id="live_device_forget")
async def live_device_forget(request: Request, device_id: str) -> dict:
    """Unpairs a phone: its token stops working and its sessions end."""
    _hub(request)
    if not pairing.forget(str(request.state.user_id), device_id):
        raise HTTPException(status_code=404, detail="That phone is not paired.")
    for ws in list(_phones.get(device_id, ())):
        await _close(ws, UNAUTHENTICATED)
    return {"ok": True}


@router.websocket("/session")
async def live_session(ws: WebSocket) -> None:
    await ws.accept()
    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), HELLO_TIMEOUT))
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            raise ValueError("the first message must be hello")
    except (TimeoutError, ValueError, WebSocketDisconnect, KeyError, RuntimeError):
        await _close(ws, UNAUTHENTICATED)
        return

    role = hello.get("role") if hello.get("role") in ROLES else "viewer"
    secret, user_id, device = companion_secret(), None, None
    if hello.get("device") or ws.scope.get(pairing.SCOPE_KEY):
        # A paired phone. On the phone's port nothing else signs in.
        device = pairing.find(hello.get("device"))
        if device is None:
            await _close(ws, UNAUTHENTICATED)
            return
        role, user_id = "viewer", device["user"]
    elif hello.get("secret"):
        if not (secret and role == "computer" and hmac.compare_digest(str(hello["secret"]), secret)):
            await _close(ws, UNAUTHENTICATED)
            return
    else:
        user_id = _user_from_token(hello.get("token"))
        if user_id is None:
            if not _origin_allowed(ws.headers.get("origin")):
                await _close(ws, FORBIDDEN)
                return
            user_id = _user_from_token(ws.cookies.get("jwt"))
        if user_id is None:
            await _close(ws, UNAUTHENTICATED)
            return

    hub = hub_for(user_id, ws.app.state, ws.app)
    client = Client(ws.send_json, ws.send_bytes, role, user_id,
                    name=str(hello.get("name") or (device or {}).get("name") or "")[:60],
                    capabilities=[str(c) for c in hello.get("capabilities") or []][:8])
    if device:
        _phones.setdefault(device["id"], set()).add(ws)
    await hub.join(client)
    logger.info(f"Live: a {role} joined ({client.name or 'web'})")
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                hub.handle_audio(client, message["bytes"])
                continue
            try:
                data = json.loads(message.get("text") or "")
            except ValueError:
                continue
            if isinstance(data, dict):
                try:
                    await hub.handle(client, data)
                except Exception as e:  # noqa: BLE001 - one bad message must not end the session
                    logger.exception(f"Live: could not handle a {data.get('type')} message: {e}")
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if device:
            _phones.get(device["id"], set()).discard(ws)
            if not _phones.get(device["id"]):
                _phones.pop(device["id"], None)
        await hub.leave(client)
        logger.info(f"Live: a {role} left")


async def _close(ws: WebSocket, code: int) -> None:
    try:
        await ws.close(code=code)
    except RuntimeError:
        pass
