"""`python -m upgrade_companion doctor`: check each thing the companion needs
on this machine and say what works. Run it on the Windows computer itself.
"""

from __future__ import annotations

import ctypes
import struct
import sys
import time
from collections.abc import Callable


def _check(name: str, fn: Callable[[], str]) -> bool:
    try:
        detail = fn()
        print(f"PASS  {name}" + (f": {detail}" if detail else ""))
        return True
    except Exception as e:  # noqa: BLE001 - each check reports its own failure
        print(f"FAIL  {name}: {type(e).__name__}: {e}")
        return False


def run(server: str | None = None, secret: str | None = None, token: str | None = None) -> int:
    print(f"Upgrade companion doctor (Python {sys.version.split()[0]}, {sys.platform}, "
          f"{struct.calcsize('P') * 8}-bit)")
    if sys.platform != "win32":
        print("FAIL  Windows: this computer is not running Windows; the companion controls Windows only.")
        return 1
    results: list[bool] = []
    state: dict = {}

    def input_layout() -> str:
        from .sendinput import INPUT

        size, expected = ctypes.sizeof(INPUT), 40 if struct.calcsize("P") == 8 else 28
        if size != expected:
            raise RuntimeError(f"INPUT is {size} bytes, Windows expects {expected}")
        return f"{size} bytes"

    def desktop() -> str:
        from .windows import WindowsDesktop

        state["desktop"] = WindowsDesktop()
        return ""

    def read_window() -> str:
        started = time.perf_counter()
        screen = state["desktop"].observe()
        took = time.perf_counter() - started
        names = ", ".join(f'{e["role"]} "{e["name"]}"' for e in screen["elements"][:5])
        if not screen["window"] and not screen["elements"]:
            raise RuntimeError("no active window could be read")
        return (f'window "{screen["window"]}" ({screen["app"]}), {len(screen["elements"])} controls '
                f"in {took:.2f} s: {names}")

    def key_press() -> str:
        from .keys import VK_UNASSIGNED

        state["desktop"].input.tap(VK_UNASSIGNED)  # a key that does nothing
        return "sent a key that does nothing"

    def key_names() -> str:
        from .keys import parse_keys

        for combo in ("ctrl+s", "alt+f4", "win+d", "ctrl+shift+escape", "volumeup"):
            parse_keys(combo)
        return ""

    def app_index() -> str:
        apps = state["desktop"].apps(wait=40)
        if not apps:
            raise RuntimeError("no installed apps were found in the Start menu")
        from .opening import match_app

        return f"{len(apps)} apps; \"notepad\" -> {match_app('notepad', list(apps))!r}"

    def microphone() -> str:
        from .audio import Microphone, peak

        heard: list[bytes] = []
        mic = Microphone()
        mic.start(heard.append)
        time.sleep(0.6)
        mic.stop()
        data = b"".join(heard)
        if not data:
            raise RuntimeError("the microphone opened but gave no sound data")
        return f"{len(data) // 2} samples, loudest {peak(data)} of 32768"

    def speaker() -> str:
        from .audio import Speaker

        out = Speaker()
        out.begin(16000)
        out.feed(b"\x00\x00" * 3200)  # 0.2 s of silence
        out.end()
        time.sleep(0.5)
        out.stop()
        return "opened and played 0.2 s of silence"

    def hook() -> str:
        from .hotkey import DEFAULT_TALK_KEYS, KeyboardHook

        keyboard = KeyboardHook(lambda event: None)
        try:
            if not keyboard.start():
                raise RuntimeError(keyboard.error or "the hook did not start")
        finally:
            keyboard.stop()
        return f"hold {DEFAULT_TALK_KEYS} to talk, Esc twice to stop"

    def connection() -> str:
        import asyncio
        import json

        from .client import Companion
        from .desktop import FakeDesktop

        async def attempt() -> str:
            companion = Companion(server or "", FakeDesktop(), secret=secret, token=token)
            async with companion._open() as ws:
                await ws.send(json.dumps(companion.hello()))
                reply = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if reply.get("type") != "ready":
                    raise RuntimeError(f"the server answered {reply}")
                return f"speech {reply.get('speech')}, model {reply.get('model')}"

        return asyncio.run(attempt())

    results.append(_check("Input layout", input_layout))
    results.append(_check("Key names", key_names))
    if _check("Windows desktop access", desktop):
        results.append(_check("Read the active window (UI Automation)", read_window))
        results.append(_check("Send a key (SendInput)", key_press))
        results.append(_check("Installed apps", app_index))
    else:
        results.append(False)
    results.append(_check("Microphone", microphone))
    results.append(_check("Speaker", speaker))
    results.append(_check("Talk keys (keyboard hook)", hook))
    if server:
        results.append(_check(f"Connection to {server}", connection))
    failed = results.count(False)
    print("All checks passed." if not failed else f"{failed} check(s) failed.")
    return 0 if not failed else 1
