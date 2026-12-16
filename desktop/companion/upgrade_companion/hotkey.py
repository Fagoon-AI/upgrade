"""Hold-to-talk and stop keys.

Hold the talk keys (Ctrl+Win by default) to speak, let go to send. Press Esc
twice quickly to stop what the agent is doing.

`TalkKeys` is the logic (pure, tested anywhere). `KeyboardHook` feeds it from
a Windows low-level keyboard hook, which sees keys whatever window has focus
and never swallows them.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections.abc import Callable

from .keys import VK_ESCAPE, VK_UNASSIGNED, parse_talk_keys
from .sendinput import OUR_TAG

log = logging.getLogger("companion.hotkey")

DEFAULT_TALK_KEYS = "ctrl+win"
DOUBLE_ESC_SECONDS = 0.6
_WIN_KEYS = frozenset({0x5B, 0x5C})

TALK_START, TALK_END, STOP = "talk.start", "talk.end", "stop"


class TalkKeys:
    """Turns key-down/key-up events into talk.start, talk.end and stop."""

    def __init__(self, talk_keys: str = DEFAULT_TALK_KEYS, double_esc: float = DOUBLE_ESC_SECONDS) -> None:
        self.groups = parse_talk_keys(talk_keys)
        self.uses_win = any(group & _WIN_KEYS for group in self.groups)
        self.double_esc = double_esc
        self.down: set[int] = set()
        self.talking = False
        self._last_esc = float("-inf")

    def on_key(self, vk: int, is_down: bool, injected: bool = False, now: float | None = None) -> str | None:
        """Feed one key event; returns an event name or None. Injected keys
        (the companion's own typing, other automation) are ignored."""
        if injected:
            return None
        now = time.monotonic() if now is None else now
        if is_down:
            repeat = vk in self.down
            self.down.add(vk)
            if vk == VK_ESCAPE and not repeat:
                if now - self._last_esc <= self.double_esc:
                    self._last_esc = float("-inf")
                    return STOP
                self._last_esc = now
            if not self.talking and all(group & self.down for group in self.groups):
                self.talking = True
                return TALK_START
            return None
        self.down.discard(vk)
        if self.talking and not all(group & self.down for group in self.groups):
            self.talking = False
            return TALK_END
        return None

    def sync(self, is_held: Callable[[int], bool]) -> str | None:
        """Drop keys the system says are no longer held (a key-up we never saw,
        e.g. after Win+L locked the screen); ends a talk in progress if so."""
        self.down = {vk for vk in self.down if is_held(vk)}
        if self.talking and not all(group & self.down for group in self.groups):
            self.talking = False
            return TALK_END
        return None

    def reset(self) -> str | None:
        """Forget held keys (e.g. after the screen was locked); ends a talk in progress."""
        self.down.clear()
        if self.talking:
            self.talking = False
            return TALK_END
        return None


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint32),
        ("scanCode", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_QUIT = 0x0100, 0x0101, 0x0104, 0x0105, 0x0012
LLKHF_INJECTED = 0x10


class KeyboardHook:
    """A low-level keyboard hook in its own thread. Windows only.

    `on_event(name)` is called on the hook thread with talk.start, talk.end or
    stop; keep it quick (hand the work to another thread or event loop),
    because Windows drops hooks that take too long.
    """

    def __init__(self, on_event: Callable[[str], None], talk_keys: str = DEFAULT_TALK_KEYS) -> None:
        self.on_event = on_event
        self.logic = TalkKeys(talk_keys)
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self.error: str | None = None

    def start(self, timeout: float = 5.0) -> bool:
        """Install the hook. False (with .error set) when Windows refuses."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="keyboard-hook")
        self._thread.start()
        self._ready.wait(timeout)
        return self.error is None and self._ready.is_set()

    def stop(self) -> None:
        if self._thread_id:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)  # type: ignore[attr-defined]
        if self._thread:
            self._thread.join(2.0)

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)  # type: ignore[attr-defined]
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short

        mask_win = self._mask_win_key if self.logic.uses_win else None

        def callback(code: int, wparam: int, lparam: int) -> int:
            try:
                if code == 0:  # HC_ACTION
                    info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    injected = bool(info.flags & LLKHF_INJECTED) or info.dwExtraInfo == OUR_TAG
                    is_down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    if is_down or wparam in (WM_KEYUP, WM_SYSKEYUP):
                        vk = int(info.vkCode)
                        if is_down and not injected and self.logic.down - {vk}:
                            ended = self.logic.sync(lambda k: k == vk or bool(user32.GetAsyncKeyState(k) & 0x8000))
                            if ended:
                                self.on_event(ended)
                        event = self.logic.on_key(vk, is_down, injected)
                        if event == TALK_START and mask_win:
                            mask_win()
                        if event:
                            self.on_event(event)
            except Exception:
                log.exception("keyboard hook callback failed")
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._callback = HOOKPROC(callback)  # keep a reference: Windows calls it for as long as the hook lives
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._callback, kernel32.GetModuleHandleW(None), 0)
        if not hook:
            self.error = f"Windows refused the keyboard hook (error {ctypes.get_last_error()})"  # type: ignore[attr-defined]
            self._ready.set()
            return
        self._ready.set()
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass  # the hook is called from inside GetMessageW
        finally:
            user32.UnhookWindowsHookEx(hook)

    @staticmethod
    def _mask_win_key() -> None:
        """Holding Ctrl+Win and letting go would open the Start menu. A press of
        an unassigned key while Win is down makes Windows treat it as a shortcut
        instead (the usual trick)."""

        def send() -> None:
            try:
                from .sendinput import Input

                Input().tap(VK_UNASSIGNED)
            except Exception as e:  # noqa: BLE001
                log.debug("could not mask the Win key: %s", e)

        threading.Thread(target=send, daemon=True).start()
