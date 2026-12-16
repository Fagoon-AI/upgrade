"""Sessions: who is connected, what is running, and the glue between the
WebSocket clients and the agent loop.

A hub is one user's Live session: their viewers (the Live page, in any number
of tabs) and their computer (the Windows companion). In the desktop app there
is one hub for the machine: the companion the app starts signs in with a
secret instead of a user's login, and everyone signed in to this local app
shares it.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from loguru import logger

from . import speech, tools
from .agent import Agent, Settings
from .brain import Brain, brain_for, default_model, warm
from .protocol import COMMAND_TIMEOUT, CONFIRM_TIMEOUT, SAMPLE_RATE
from .screen import Screen

MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * speech.MAX_SECONDS
AUDIO_CHUNK = 16000  # bytes of speech per frame to a client (half a second at 16 kHz)
LOCAL = "local"


class Client:
    """One WebSocket connection."""

    def __init__(self, send_json: Callable[[dict], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 role: str, user_id: str | None, name: str = "", capabilities: list[str] | None = None) -> None:
        self.send_json, self.send_bytes = send_json, send_bytes
        self.role, self.user_id, self.name = role, user_id, name
        self.capabilities = set(capabilities or [])
        self.recording: bytearray | None = None
        self.rate = SAMPLE_RATE

    async def send(self, event: dict[str, Any]) -> None:
        try:
            await self.send_json(event)
        except Exception as e:  # noqa: BLE001 - a client that went away; its read loop cleans up
            logger.debug(f"Live: could not send to a {self.role}: {e}")


class RemoteComputer:
    """The agent's view of the companion: commands go out, results come back."""

    def __init__(self, hub: Hub, client: Client) -> None:
        self.hub, self.client, self.name = hub, client, client.name

    @property
    def lost(self) -> bool:
        return self.hub.computer is not self.client

    async def _ask(self, message: dict[str, Any]) -> dict[str, Any]:
        if self.lost:
            return {"ok": False, "error": "the computer disconnected"}
        ident = self.hub.next_id("r")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.hub.pending[ident] = future
        try:
            await self.client.send({**message, "id": ident})
            return await asyncio.wait_for(future, COMMAND_TIMEOUT)
        except TimeoutError:
            return {"ok": False, "error": "the computer did not answer in time"}
        finally:
            self.hub.pending.pop(ident, None)

    async def observe(self) -> Screen:
        return Screen.from_wire((await self._ask({"type": "observe"})).get("screen"))

    async def execute(self, command: dict[str, Any]) -> tuple[bool, str, Screen | None]:
        reply = await self._ask({"type": "command", **command})
        screen = Screen.from_wire(reply["screen"]) if isinstance(reply.get("screen"), dict) else None
        return bool(reply.get("ok")), str(reply.get("error") or ""), screen


class HubEvents:
    """The agent's way to tell the user things, for one request."""

    def __init__(self, hub: Hub, requester: Client | None) -> None:
        self.hub, self.requester = hub, requester

    async def emit(self, event: dict[str, Any]) -> None:
        await self.hub.broadcast(event)

    async def confirm(self, command: str, reason: str) -> bool:
        hub = self.hub
        ident = hub.next_id("c")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        hub.pending[ident] = future
        try:
            await hub.broadcast({"type": "confirm", "id": ident, "command": command, "reason": reason})
            return bool((await asyncio.wait_for(future, CONFIRM_TIMEOUT)).get("ok"))
        except TimeoutError:
            return False
        finally:
            hub.pending.pop(ident, None)

    async def say(self, text: str) -> None:
        hub = self.hub
        speaker = self._speaker() if hub.settings["speak"] and speech.tts_available() else None
        audio, rate = b"", SAMPLE_RATE
        if speaker is not None:
            try:
                audio, rate = await speech.speak(text)
            except Exception as e:  # noqa: BLE001 - the text still reaches the user
                logger.warning(f"Live: could not speak: {e}")
                speaker = None
        await hub.broadcast({"type": "status", "state": "speaking"})
        for client in list(hub.clients):
            await client.send({"type": "say", "text": text, "rate": rate, "audio": client is speaker})
        if speaker is not None:
            try:
                for start in range(0, len(audio), AUDIO_CHUNK):
                    await speaker.send_bytes(audio[start:start + AUDIO_CHUNK])
            except Exception as e:  # noqa: BLE001
                logger.debug(f"Live: speech not delivered: {e}")
            await speaker.send({"type": "say.end"})

    def _speaker(self) -> Client | None:
        """Who plays the speech: whoever asked, else the computer, else any viewer."""
        hub = self.hub
        for client in (self.requester, hub.computer, *hub.clients):
            if client is not None and client in hub.clients and (client.role == "viewer" or "speaker" in client.capabilities):
                return client
        return None


class Hub:
    def __init__(self, key: str, app_state: Any = None) -> None:
        self.key, self.app_state = key, app_state
        self.clients: set[Client] = set()
        self.computer: Client | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.task: asyncio.Task | None = None
        self.user_id: str | None = None if key == LOCAL else key
        self.earlier: list[str] = []
        self.settings: dict[str, Any] = {"model": default_model(), "speak": True, "confirmations": True}
        self.settings.update(_load_settings(key))
        self._ids = itertools.count(1)
        self._brain: Brain | None = None
        self._warmed = False

    def next_id(self, prefix: str) -> str:
        return f"{prefix}{next(self._ids)}"

    # --- who is here ---
    def describe(self, session: str = "") -> dict[str, Any]:
        return {
            "type": "ready", "session": session or self.key,
            "speech": {"stt": speech.stt_available(), "tts": speech.tts_available()},
            "computer": self._computer_info(),
            "model": self.settings["model"], "settings": self.settings,
        }

    def _computer_info(self) -> dict[str, Any]:
        return {"connected": self.computer is not None, "name": self.computer.name if self.computer else ""}

    async def join(self, client: Client) -> None:
        self.clients.add(client)
        if client.user_id:
            self.user_id = client.user_id
        if client.role == "computer":
            previous, self.computer = self.computer, client
            if previous is not None and previous is not client:
                self.clients.discard(previous)
                self._fail_pending("the computer reconnected")
            await self.broadcast({"type": "computer", **self._computer_info()}, skip=client)
        await client.send(self.describe())
        if not self._warmed:
            self._warmed = True
            speech.preload()
            asyncio.create_task(self._warm())

    async def _warm(self) -> None:
        try:
            await warm(await self.brain())
        except Exception as e:  # noqa: BLE001
            logger.info(f"Live: warm-up skipped: {e}")

    async def leave(self, client: Client) -> None:
        self.clients.discard(client)
        if self.computer is client:
            self.computer = None
            self._fail_pending("the computer disconnected")
            await self.broadcast({"type": "computer", **self._computer_info()})

    def _fail_pending(self, why: str) -> None:
        for ident, future in list(self.pending.items()):
            if ident.startswith("r") and not future.done():
                future.set_result({"ok": False, "error": why})

    async def broadcast(self, event: dict[str, Any], skip: Client | None = None) -> None:
        for client in list(self.clients):
            if client is not skip:
                await client.send(event)

    # --- what clients send ---
    async def handle(self, client: Client, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "text":
            await self.request(str(message.get("text") or ""), "text", client)
        elif kind == "audio.start":
            client.recording, client.rate = bytearray(), int(message.get("rate") or SAMPLE_RATE)
            await self.broadcast({"type": "status", "state": "listening"})
        elif kind == "audio.cancel":
            client.recording = None
            if not self.busy:
                await self.broadcast({"type": "status", "state": "idle"})
        elif kind == "audio.end":
            await self._heard(client)
        elif kind == "stop":
            await self.stop()
        elif kind in ("result", "confirm.reply"):
            if kind == "result" and client is not self.computer:
                return
            future = self.pending.get(str(message.get("id")))
            if future is not None and not future.done():
                future.set_result(message)
        elif kind == "settings":
            await self._settings(message)

    def handle_audio(self, client: Client, data: bytes) -> None:
        if client.recording is not None and len(client.recording) < MAX_AUDIO_BYTES:
            client.recording += data

    async def _heard(self, client: Client) -> None:
        recording, client.recording = client.recording, None
        if not recording:
            return
        if not speech.stt_available():
            await client.send({"type": "error", "message": "Offline speech is not installed on this server."})
            return
        await self.broadcast({"type": "status", "state": "thinking"})
        try:
            text = await speech.transcribe(bytes(recording), client.rate)
        except Exception as e:  # noqa: BLE001
            logger.exception(f"Live: could not transcribe: {e}")
            text = ""
        if not text:
            if not self.busy:
                await self.broadcast({"type": "status", "state": "idle"})
            await client.send({"type": "error", "message": "I didn't catch that."})
            return
        await self.request(text, "voice", client)

    async def _settings(self, message: dict[str, Any]) -> None:
        model = message.get("model")
        if isinstance(model, dict) and model.get("provider") and model.get("name"):
            self.settings["model"] = {"provider": str(model["provider"]), "name": str(model["name"])}
            self._brain = None
        for key in ("speak", "confirmations"):
            if isinstance(message.get(key), bool):
                self.settings[key] = message[key]
        _save_settings(self.key, self.settings)
        await self.broadcast({"type": "settings", **self.settings})

    # --- requests ---
    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def brain(self) -> Brain:
        if self._brain is None:
            self._brain = await brain_for(self.settings["model"], self.user_id)
        return self._brain

    async def stop(self) -> None:
        task = self.task
        if task is not None and not task.done():
            task.cancel()
            for ident, future in list(self.pending.items()):
                if not future.done():
                    future.cancel()

    async def request(self, text: str, source: str, client: Client | None) -> None:
        text = " ".join(text.split())
        if not text:
            return
        if text.lower().strip(" .!") in ("stop", "cancel", "stop it", "never mind", "nevermind") and self.busy:
            await self.stop()
            return
        if self.busy:
            if client is not None:
                await client.send({"type": "error", "message": "I'm still working on the last request. Say stop to cancel it."})
            return
        self.task = asyncio.create_task(self._run(text, source, client))

    async def _run(self, text: str, source: str, client: Client | None) -> None:
        await self.broadcast({"type": "transcript", "text": text, "source": source})
        events = HubEvents(self, client)
        try:
            brain = await self.brain()
            computer = RemoteComputer(self, self.computer) if self.computer is not None else None
            agent = Agent(brain, computer, events,
                          settings=Settings(confirmations=self.settings["confirmations"]),
                          context=tools.ToolContext(user_id=self.user_id, app_state=self.app_state),
                          earlier=self.earlier)
            outcome = await agent.run(text)
            self.earlier = (self.earlier + [f"{text} -> {outcome.summary}"])[-3:]
            logger.info(f"Live: {text!r} -> ok={outcome.ok} steps={len(outcome.steps)} "
                        f"model_calls={outcome.model_calls} {outcome.seconds:.1f}s ({brain.name})")
        except asyncio.CancelledError:
            pass  # the agent has told the clients it stopped
        except Exception as e:  # noqa: BLE001
            logger.exception(f"Live: request failed: {e}")
            await self.broadcast({"type": "error", "message": "Something went wrong on my side."})
            await self.broadcast({"type": "status", "state": "idle"})
            await self.broadcast({"type": "done", "ok": False, "summary": "Something went wrong on my side."})


# --- settings that survive a restart ---
def _settings_file() -> Path | None:
    data = os.environ.get("DATA_DIR")
    return Path(data) / "live_settings.json" if data else None


def _load_settings(key: str) -> dict[str, Any]:
    path = _settings_file()
    try:
        saved = json.loads(path.read_text()).get(key, {}) if path and path.exists() else {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in saved.items() if k in ("model", "speak", "confirmations")}


def _save_settings(key: str, settings: dict[str, Any]) -> None:
    path = _settings_file()
    if not path:
        return
    try:
        everything = json.loads(path.read_text()) if path.exists() else {}
        everything[key] = settings
        path.write_text(json.dumps(everything, indent=2))
    except (OSError, ValueError) as e:
        logger.debug(f"Live: settings not saved: {e}")


# --- the hubs of this process ---
_hubs: dict[str, Hub] = {}


def companion_secret() -> str:
    return os.environ.get("LIVE_COMPANION_SECRET", "")


def hub_for(user_id: str | None, app_state: Any = None) -> Hub:
    """In the desktop app (a companion secret is set) everyone shares the
    machine's hub; on a server each user has their own."""
    key = LOCAL if companion_secret() else str(user_id or uuid.uuid4())
    hub = _hubs.get(key)
    if hub is None:
        hub = _hubs[key] = Hub(key, app_state)
    return hub
