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
import datetime
import itertools
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from loguru import logger

from . import handsfree, speech, tools
from . import profile as profiles
from .agent import Agent, Settings
from .brain import Brain, brain_for, default_model, warm
from .protocol import COMMAND_TIMEOUT, CONFIRM_TIMEOUT, FOLLOW_UP, SAMPLE_RATE, VERSION
from .screen import Screen

MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * speech.MAX_SECONDS
AUDIO_CHUNK = 16000  # bytes of speech per frame to a client (half a second at 16 kHz)
AUDIO_BACKLOG = 400  # microphone frames a listening client may have waiting; older ones are dropped
MEMORY = 6           # how many earlier requests the assistant keeps in mind
GREETING_DELAY = 1.5  # seconds a new client gets to set up its audio before it is greeted
ECHO_MARGIN = 0.5    # seconds the microphone stays ignored after speech should have finished playing
LOCAL = "local"
STOP_WORDS = ("stop", "cancel", "stop it", "never mind", "nevermind", "be quiet", "quiet")


class Client:
    """One WebSocket connection."""

    def __init__(self, send_json: Callable[[dict], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 role: str, user_id: str | None, name: str = "", capabilities: list[str] | None = None) -> None:
        self.send_json, self.send_bytes = send_json, send_bytes
        self.role, self.user_id, self.name = role, user_id, name
        self.capabilities = set(capabilities or [])
        self.recording: bytearray | None = None
        self.rate = SAMPLE_RATE
        # Hands-free listening (see handsfree.py): set while this client listens.
        self.listener: handsfree.Listener | None = None
        self.audio: asyncio.Queue[bytes] = asyncio.Queue()
        self.listen_rate = SAMPLE_RATE

    @property
    def plays(self) -> bool:
        """Whether speech can be played on this client."""
        return self.role == "viewer" or "speaker" in self.capabilities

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
        self.spoke = False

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
                audio, rate = await speech.speak(text, hub.profile["voice"])
            except Exception as e:  # noqa: BLE001 - the text still reaches the user
                logger.warning(f"Live: could not speak: {e}")
                speaker = None
        await hub.broadcast({"type": "status", "state": "speaking"})
        for client in list(hub.clients):
            await client.send({"type": "say", "text": text, "rate": rate, "audio": client is speaker})
        self.spoke = True
        if speaker is not None:
            hub.playing(len(audio) / 2 / rate)
            try:
                for start in range(0, len(audio), AUDIO_CHUNK):
                    await speaker.send_bytes(audio[start:start + AUDIO_CHUNK])
            except Exception as e:  # noqa: BLE001
                logger.debug(f"Live: speech not delivered: {e}")
            await speaker.send({"type": "say.end"})

    async def navigate(self, path: str) -> None:
        """Show a page of the web app: the assistant made or opened something there."""
        for client in list(self.hub.clients):
            if client.role == "viewer":
                await client.send({"type": "navigate", "path": path})

    def _speaker(self) -> Client | None:
        """Who plays the speech: whoever asked, else whoever is listening
        hands-free, else the computer, else any viewer."""
        hub = self.hub
        for client in (self.requester, hub.listening, hub.computer, *hub.clients):
            if client is not None and client in hub.clients and client.plays:
                return client
        return None


class Hub:
    def __init__(self, key: str, app_state: Any = None, app: Any = None) -> None:
        self.key, self.app_state, self.app = key, app_state, app
        self.clients: set[Client] = set()
        self.computer: Client | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.task: asyncio.Task | None = None
        self.user_id: str | None = None if key == LOCAL else key
        self.earlier: list[str] = []                 # "request -> what came of it", newest last
        self.answers: list[tuple[str, str]] = []     # (question, spoken answer), newest last
        self.settings: dict[str, Any] = {"model": default_model(), "speak": True, "confirmations": True}
        self.settings.update(_load_settings(key))
        self.profile: dict[str, Any] = profiles.load(key)
        self.listening: Client | None = None         # who is listening hands-free
        self.listening_mode = "off"
        self._listen_task: asyncio.Task | None = None
        self._greeting: asyncio.Task | None = None
        self._ids = itertools.count(1)
        self._brain: Brain | None = None
        self._warmed = False
        self._playing_until = 0.0
        self._follow_up = False
        self._tasks: set[asyncio.Task] = set()

    def next_id(self, prefix: str) -> str:
        return f"{prefix}{next(self._ids)}"

    # --- who is here ---
    def describe(self, session: str = "") -> dict[str, Any]:
        return {
            "type": "ready", "session": session or self.key, "version": VERSION,
            "speech": {"stt": speech.stt_available(), "tts": speech.tts_available(), "wake": self.wake_word_works()},
            "computer": self._computer_info(),
            "model": self.settings["model"], "settings": self.settings,
            "profile": self.profile, "listening": self._listening_info(),
        }

    def wake_word_works(self) -> bool:
        """Whether "Hey <the assistant's name>" can be listened for here."""
        return speech.wake_ready_for(profiles.wake_phrases(self.profile["assistant"]))

    def _listening_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {"mode": self.listening_mode, "source": self.listening.role if self.listening else ""}
        if self._follow_up and self.listening_mode == "awake":
            info["follow_up"] = True  # awake for a reply to what was just said, not because it was called
        return info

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
            speech.preload(self.profile["voice"])
            self._spawn(self._warm())
        if client.plays and self._greeting is None and self._should_greet():
            self._greeting = self._spawn(self._greet(client))

    def _spawn(self, work: Any) -> asyncio.Task:
        """Start background work and keep hold of it: the event loop alone
        does not, and work nobody holds can be dropped half done."""
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _warm(self) -> None:
        try:
            await warm(await self.brain(), profiles.introduction(self.profile))
        except Exception as e:  # noqa: BLE001
            logger.info(f"Live: warm-up skipped: {e}")

    async def leave(self, client: Client) -> None:
        self.clients.discard(client)
        if self.listening is client:
            await self._stop_listening()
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
        elif kind == "listen.start":
            await self._start_listening(client, int(message.get("rate") or SAMPLE_RATE))
        elif kind == "listen.stop":
            if self.listening is client:
                await self._stop_listening()
        elif kind == "wake":
            await self._wake(client)
        elif kind == "profile":
            try:
                await self.set_profile({k: v for k, v in message.items() if k != "type"})
            except profiles.ProfileError as e:
                await client.send({"type": "error", "message": str(e)})

    def handle_audio(self, client: Client, data: bytes) -> None:
        if client.recording is not None:
            if len(client.recording) < MAX_AUDIO_BYTES:
                client.recording += data
        elif client.listener is not None:
            if client.audio.qsize() >= AUDIO_BACKLOG:  # falling behind: what is oldest matters least
                client.audio.get_nowait()
            client.audio.put_nowait(data)

    # --- hands-free listening ---
    async def _start_listening(self, client: Client, rate: int) -> None:
        if self.listening is not None and self.listening is not client:
            self.listening.listener = None  # one microphone at a time: the new one takes over
        phrases = profiles.wake_phrases(self.profile["assistant"]) if self.profile["wake"] else []
        wake = await asyncio.to_thread(speech.new_wake_stream, phrases)
        client.listener = handsfree.Listener(speech.new_vad(), wake)
        client.listen_rate = rate if 8000 <= rate <= 48000 else SAMPLE_RATE
        client.audio = asyncio.Queue()
        self.listening = client
        if self._listen_task is not None:
            self._listen_task.cancel()
        self._listen_task = asyncio.create_task(self._listen(client, client.listener))
        await self._set_listening("standby", again=True)  # said again when another client was listening

    async def _stop_listening(self) -> None:
        client, self.listening = self.listening, None
        if client is not None:
            client.listener = None
        if self._listen_task is not None:
            self._listen_task.cancel()
            self._listen_task = None
        await self._set_listening("off")

    async def _set_listening(self, mode: str, *, follow_up: bool = False, again: bool = False) -> None:
        if mode == self.listening_mode and follow_up == self._follow_up and not again:
            return
        self.listening_mode, self._follow_up = mode, follow_up
        await self.broadcast({"type": "listening", **self._listening_info()})
        if not self.busy:
            await self.broadcast({"type": "status", "state": "listening" if mode == "awake" else "idle"})

    async def _wake(self, client: Client) -> None:
        """The user summoned the assistant with a tap or the talk keys."""
        if self.listening is not client or client.listener is None or self.busy:
            return
        self._playing_until = 0.0  # it was speaking: the client cuts that short
        client.listener.wake()
        await self._set_listening("awake")

    def playing(self, seconds: float) -> None:
        """Speech of this length is about to be played: the microphone must not take it for the user."""
        self._playing_until = time.monotonic() + seconds
        if self.listening is not None and self.listening.listener is not None:
            self.listening.listener.deafen(seconds + ECHO_MARGIN)

    async def _listen(self, client: Client, listener: handsfree.Listener) -> None:
        """Feed a listening client's microphone to its listener, and act on what it notices."""
        while client.listener is listener:
            chunks = [await client.audio.get()]
            while not client.audio.empty():
                chunks.append(client.audio.get_nowait())
            try:
                noticed = await asyncio.to_thread(listener.feed, b"".join(chunks), client.listen_rate)
            except Exception as e:  # noqa: BLE001 - one bad frame must not end the listening
                logger.exception(f"Live: could not listen: {e}")
                continue
            for heard in noticed:
                if client.listener is not listener:
                    return
                if heard.kind == "wake":
                    await self._set_listening("awake")
                elif heard.kind == "sleep":
                    await self._set_listening("standby")
                elif heard.kind == "utterance":
                    # Transcribing takes a moment; the microphone keeps being read meanwhile.
                    self._spawn(self._heard_handsfree(client, listener, heard))

    async def _heard_handsfree(self, client: Client, listener: handsfree.Listener, heard: handsfree.Heard) -> None:
        try:
            text = await speech.transcribe(heard.pcm, SAMPLE_RATE) if speech.stt_available() else ""
        except Exception as e:  # noqa: BLE001
            logger.exception(f"Live: could not transcribe: {e}")
            text = ""
        if client.listener is not listener:
            return
        named, request = handsfree.strip_wake(text, self.profile["assistant"], anywhere=heard.by_word)
        if heard.by_word and not named:
            # The wake word model fired, but the words say otherwise: not for us.
            logger.info("Live: woke up for something that was not the wake word")
            request = ""
        if not request:
            if named and not self.busy:  # only the name was said: the request is still to come
                listener.listen_more()
                await self._set_listening("awake")
            elif not self.busy:
                await self._set_listening("standby")
            return
        if self.busy:
            if request.lower().strip(" .!") in STOP_WORDS:
                await self.stop()
            return  # anything else waits for the running request, as when typed
        await self.request(request, "voice", client, handsfree=True)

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

    # --- who the assistant is ---
    async def set_profile(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Change the assistant's profile; raises profiles.ProfileError for a value that cannot be used."""
        before = self.profile
        self.profile = profiles.save(self.key, changes)
        if self.profile != before:
            await self.broadcast({"type": "profile", **self.profile})
            if profiles.introduction(self.profile) != profiles.introduction(before) and not self.busy:
                self._spawn(self._warm())  # the prompt opens differently now
            if self.profile["voice"] != before["voice"]:
                speech.preload(self.profile["voice"])
            listening = self.listening
            if listening is not None and (before["assistant"], before["wake"]) != (self.profile["assistant"], self.profile["wake"]):
                await self._start_listening(listening, listening.listen_rate)  # a new wake word
        return self.profile

    def _should_greet(self) -> bool:
        return bool(self.profile["greeting"] and self.profile["onboarded"] and self.settings["speak"]
                    and not self.busy and not profiles.greeted_today(self.key))

    async def _greet(self, client: Client) -> None:
        """Say hello to the day's first client, once it has had a moment to set up."""
        try:
            await asyncio.sleep(GREETING_DELAY)
            if client not in self.clients or not self._should_greet():
                return
            profiles.mark_greeted(self.key)
            # The time of day is the machine's: right in the desktop app, a guess on a server.
            hour = datetime.datetime.now().hour if self.key == LOCAL else None
            await HubEvents(self, client).say(profiles.greeting(self.profile, hour))
            if not self.busy:
                await self.broadcast({"type": "status", "state": "listening" if self.listening_mode == "awake" else "idle"})
        except Exception as e:  # noqa: BLE001 - a greeting is a nicety
            logger.debug(f"Live: no greeting: {e}")
        finally:
            self._greeting = None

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

    async def request(self, text: str, source: str, client: Client | None, *, handsfree: bool = False) -> None:
        text = " ".join(text.split())
        if not text:
            return
        if text.lower().strip(" .!") in STOP_WORDS and self.busy:
            await self.stop()
            return
        if self.busy:
            if client is not None:
                await client.send({"type": "error", "message": "I'm still working on the last request. Say stop to cancel it."})
            return
        self.task = asyncio.create_task(self._run(text, source, client, handsfree))

    async def _run(self, text: str, source: str, client: Client | None, hands_free: bool = False) -> None:
        await self.broadcast({"type": "transcript", "text": text, "source": source})
        events = HubEvents(self, client)
        try:
            brain = await self.brain()
            computer = RemoteComputer(self, self.computer) if self.computer is not None else None
            agent = Agent(brain, computer, events,
                          settings=Settings(confirmations=self.settings["confirmations"]),
                          context=tools.ToolContext(user_id=self.user_id, app_state=self.app_state,
                                                    navigate=events.navigate, app=self.app),
                          earlier=self.earlier, answers=self.answers, intro=profiles.introduction(self.profile))
            outcome = await agent.run(text)
            self.earlier = (self.earlier + [f"{text} -> {outcome.summary}"])[-MEMORY:]
            if outcome.ok and outcome.said and not outcome.steps:
                self.answers = (self.answers + [(text, outcome.said[-1])])[-3:]
            logger.info(f"Live: {text!r} -> ok={outcome.ok} steps={len(outcome.steps)} "
                        f"model_calls={outcome.model_calls} {outcome.seconds:.1f}s ({brain.name})")
        except asyncio.CancelledError:
            pass  # the agent has told the clients it stopped
        except Exception as e:  # noqa: BLE001
            logger.exception(f"Live: request failed: {e}")
            await self.broadcast({"type": "error", "message": "Something went wrong on my side."})
            await self.broadcast({"type": "status", "state": "idle"})
            await self.broadcast({"type": "done", "ok": False, "summary": "Something went wrong on my side."})
        finally:
            self.task = None
            await self._after_request(hands_free and events.spoke)

    async def _after_request(self, conversation: bool) -> None:
        """Where hands-free listening goes once a request is over: after a
        spoken answer the user may reply without the wake word; otherwise it
        waits for the wake word again."""
        listener = self.listening.listener if self.listening is not None else None
        if listener is None:
            return
        if conversation:
            listener.follow_up(FOLLOW_UP)
            await self._set_listening("awake", follow_up=True, again=True)
        else:
            listener.standby()
            await self._set_listening("standby", again=True)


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


def hub_for(user_id: str | None, app_state: Any = None, app: Any = None) -> Hub:
    """In the desktop app (a companion secret is set) everyone shares the
    machine's hub; on a server each user has their own."""
    key = LOCAL if companion_secret() else str(user_id or uuid.uuid4())
    hub = _hubs.get(key)
    if hub is None:
        hub = _hubs[key] = Hub(key, app_state, app)
    elif hub.app is None and app is not None:
        hub.app = app
    return hub
