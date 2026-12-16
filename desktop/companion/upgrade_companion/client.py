"""The companion's connection to the Live brain: one WebSocket, kept open.

It answers `observe` and `command` with what the Desktop reports, shows
confirmations, streams the microphone while the talk keys are held, and plays
the brain's speech. A bad message is logged and skipped; a lost connection is
retried.
"""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from . import PROTOCOL_VERSION, SAMPLE_RATE
from .desktop import Desktop, DesktopError

log = logging.getLogger("companion.client")

RETRY_FIRST, RETRY_MAX = 1.0, 15.0
MIN_TALK_SECONDS = 0.3  # a shorter hold is a slip of the fingers, not a request
MAX_MESSAGE = 8 * 1024 * 1024


class Companion:
    def __init__(
        self,
        server: str,
        desktop: Desktop,
        *,
        secret: str | None = None,
        token: str | None = None,
        name: str | None = None,
        microphone: Any = None,
        speaker: Any = None,
        confirm: Any = None,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.server = server
        self.desktop = desktop
        self.secret, self.token = secret, token
        self.name = name or platform.node() or "This computer"
        self.microphone, self.speaker, self.confirm = microphone, speaker, confirm
        self._connect = connect
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._outbox: asyncio.Queue | None = None
        self._tasks: set[asyncio.Task] = set()
        self._closed = False
        self._talk_started = 0.0
        self.connected = False
        self.ready: dict[str, Any] = {}
        self.state = "idle"

    # -- connection ---------------------------------------------------------
    def hello(self) -> dict[str, Any]:
        capabilities = ["screen", "input"]
        if self.microphone is not None:
            capabilities.append("mic")
        if self.speaker is not None:
            capabilities.append("speaker")
        message: dict[str, Any] = {
            "type": "hello", "role": "computer", "version": PROTOCOL_VERSION, "name": self.name,
            "platform": "windows" if sys.platform == "win32" else sys.platform, "capabilities": capabilities,
        }
        if self.secret:
            message["secret"] = self.secret
        elif self.token:
            message["token"] = self.token
        return message

    def _open(self) -> Any:
        if self._connect:
            return self._connect(self.server)
        import websockets

        options: dict[str, Any] = {"max_size": MAX_MESSAGE, "open_timeout": 10, "ping_interval": 20}
        if (urlsplit(self.server).hostname or "") in ("127.0.0.1", "localhost", "::1"):
            options["proxy"] = None  # the local backend is never behind a system proxy
        try:
            return websockets.connect(self.server, **options)
        except TypeError:  # an older websockets without the proxy option
            options.pop("proxy", None)
            return websockets.connect(self.server, **options)

    async def run(self) -> None:
        """Stay connected until close(). Reconnects with a growing pause."""
        self._loop = asyncio.get_running_loop()
        delay = RETRY_FIRST
        while not self._closed:
            try:
                async with self._open() as ws:
                    log.info("connected to %s", self.server)
                    delay = RETRY_FIRST
                    await self.session(ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - whatever went wrong, try again
                log.info("not connected (%s); trying again in %.0f s", e or type(e).__name__, delay)
            if self._closed:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)

    def close(self) -> None:
        self._closed = True

    async def session(self, ws: Any) -> None:
        """Serve one open connection until it closes."""
        self._loop = asyncio.get_running_loop()
        self._outbox = asyncio.Queue()
        pump = asyncio.create_task(self._pump(ws, self._outbox))
        self.connected = True
        try:
            self._send(self.hello())
            async for message in ws:
                if isinstance(message, (bytes, bytearray)):
                    if self.speaker is not None:
                        self.speaker.feed(bytes(message))
                    continue
                try:
                    data = json.loads(message)
                    if not isinstance(data, dict) or not isinstance(data.get("type"), str):
                        raise ValueError("not a message object")
                except ValueError as e:
                    log.warning("skipping a message that is not valid: %s", e)
                    continue
                try:
                    self._dispatch(data)
                except Exception:
                    log.exception("could not handle %r", data.get("type"))
        finally:
            self.connected = False
            pump.cancel()
            for task in list(self._tasks):
                task.cancel()
            self._hush()
            if self.confirm is not None:
                self.confirm.dismiss()

    async def _pump(self, ws: Any, outbox: asyncio.Queue) -> None:
        """Everything sent goes through one queue, so order is kept
        (audio.start, the audio, audio.end)."""
        while True:
            item = await outbox.get()
            try:
                await ws.send(item if isinstance(item, bytes) else json.dumps(item))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the receive loop notices the closed connection
                log.debug("send failed: %s", e)
                return

    def _send(self, message: dict[str, Any] | bytes) -> None:
        if self._outbox is not None and self.connected:
            self._outbox.put_nowait(message)

    def _send_threadsafe(self, message: dict[str, Any] | bytes) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._send, message)

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- messages from the brain --------------------------------------------
    def _dispatch(self, data: dict[str, Any]) -> None:
        kind = data["type"]
        if kind == "observe":
            self._spawn(self._reply(data, None))
        elif kind == "command":
            self._spawn(self._reply(data, data))
        elif kind == "confirm":
            if self.confirm is not None and data.get("id") is not None:
                self.confirm.ask(
                    str(data["id"]), str(data.get("command", "")), str(data.get("reason", "")),
                    lambda ident, ok: self._send_threadsafe({"type": "confirm.reply", "id": ident, "ok": ok}))
        elif kind == "say":
            if self.speaker is not None and data.get("audio"):
                self.speaker.begin(int(data.get("rate") or SAMPLE_RATE))
        elif kind == "say.end":
            if self.speaker is not None:
                self.speaker.end()
        elif kind == "ready":
            self.ready = data
            log.info("ready: speech %s, model %s", data.get("speech"), data.get("model"))
        elif kind == "status":
            self.state = str(data.get("state", ""))
        elif kind in ("step", "done"):
            if self.confirm is not None:  # the question was answered (here or in the web app)
                self.confirm.dismiss()
            if kind == "step":
                log.info("step %s: %s (%s)", data.get("n"), data.get("command"), data.get("state"))
        elif kind == "error":
            log.warning("the brain reports: %s", data.get("message"))

    async def _reply(self, request: dict[str, Any], command: dict[str, Any] | None) -> None:
        ident = request.get("id")
        if ident is None:
            log.warning("ignoring %s without an id", request.get("type"))
            return
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(self._worker, self._work, command)
        self._send({"type": "result", "id": ident, **result})

    def _work(self, command: dict[str, Any] | None) -> dict[str, Any]:
        """Runs on the desktop thread: do the command (if any), then read the screen."""
        result: dict[str, Any] = {"ok": True, "error": ""}
        if command is not None:
            try:
                self._act(command)
                self.desktop.settle()
            except DesktopError as e:
                result = {"ok": False, "error": str(e)}
            except Exception as e:
                log.exception("command failed: %r", command.get("kind"))
                result = {"ok": False, "error": f"Something went wrong on the computer: {e}"}
        try:
            result["screen"] = self.desktop.observe()
        except Exception as e:
            log.exception("could not read the screen")
            if result["ok"] and command is None:
                result = {"ok": False, "error": f"Could not read the screen: {e}"}
        return result

    def _target(self, command: dict[str, Any], required: bool) -> int | None:
        element = command.get("element")
        if isinstance(element, bool) or not isinstance(element, int):
            element = None
        if element is None and command.get("name"):
            element = self.desktop.find(str(command["name"]))
        if element is None and required:
            raise DesktopError("No control was named.")
        return element

    def _retry_by_name(self, command: dict[str, Any], action: Callable[[int], None], element: int) -> None:
        """Do `action` on the element; if it has gone, look again for a control of that name."""
        try:
            action(element)
        except DesktopError:
            name = str(command.get("name") or "")
            if not name:
                raise
            self.desktop.observe()
            found = self.desktop.find(name)
            if found is None:
                raise
            action(found)

    def _act(self, command: dict[str, Any]) -> None:
        kind = command.get("kind")
        if kind == "press":
            element = self._target(command, required=True)
            self._retry_by_name(command, self.desktop.press, element)  # type: ignore[arg-type]
        elif kind == "type":
            text = command.get("text")
            if not isinstance(text, str):
                raise DesktopError("No text was given to type.")
            element = self._target(command, required=False)
            if element is None:
                self.desktop.type_text(None, text)
            else:
                self._retry_by_name(command, lambda e: self.desktop.type_text(e, text), element)
        elif kind == "key":
            keys = command.get("keys")
            if not isinstance(keys, str) or not keys.strip():
                raise DesktopError("No key was given.")
            self.desktop.key(keys)
        elif kind == "open":
            target = command.get("target")
            if not isinstance(target, str) or not target.strip():
                raise DesktopError("Nothing to open.")
            self.desktop.open(target)
        elif kind == "scroll":
            direction = command.get("direction")
            if direction not in ("up", "down"):
                raise DesktopError("Scroll up or down?")
            amount = command.get("amount")
            self.desktop.scroll(direction, amount if isinstance(amount, int) and not isinstance(amount, bool) else 3)
        else:
            raise DesktopError(f"This computer does not know the command {kind!r}.")

    # -- talk keys ----------------------------------------------------------
    def hotkey_event(self, name: str) -> None:
        """Called from the keyboard hook's thread: talk.start, talk.end or stop."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._spawn_hotkey, name)

    def _spawn_hotkey(self, name: str) -> None:
        self._spawn(self.on_hotkey(name))

    async def on_hotkey(self, name: str) -> None:
        if not self.connected:
            return
        loop = asyncio.get_running_loop()
        if name == "talk.start" and self.microphone is not None and not self.microphone.recording:
            if self.speaker is not None:
                self.speaker.stop()  # talking over the agent cuts it off
            self._talk_started = time.monotonic()
            self._send({"type": "audio.start", "rate": self.microphone.rate})
            try:
                await loop.run_in_executor(None, self.microphone.start, self._send_threadsafe)
            except Exception as e:  # noqa: BLE001 - no microphone, or it is in use
                log.warning("could not record: %s", e)
                self._send({"type": "audio.cancel"})
        elif name == "talk.end" and self.microphone is not None and self.microphone.recording:
            await loop.run_in_executor(None, self.microphone.stop)
            await asyncio.sleep(0)  # let the last chunks reach the queue first
            held = time.monotonic() - self._talk_started
            self._send({"type": "audio.end" if held >= MIN_TALK_SECONDS else "audio.cancel"})
        elif name == "stop":
            self._send({"type": "stop"})
            if self.microphone is not None and self.microphone.recording:
                await loop.run_in_executor(None, self.microphone.stop)
                self._send({"type": "audio.cancel"})
            if self.speaker is not None:
                self.speaker.stop()

    def _hush(self) -> None:
        for device in (self.microphone, self.speaker):
            if device is not None:
                try:
                    device.stop()
                except Exception:  # noqa: BLE001
                    pass
