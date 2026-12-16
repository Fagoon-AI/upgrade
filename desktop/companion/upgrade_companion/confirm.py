"""Asking the user before a risky action: a native Yes/No box on top of everything.

The same question is shown in the web app; whichever is answered first counts,
and the box is closed when it is no longer needed.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from collections.abc import Callable

from . import CONFIRM_TIMEOUT

log = logging.getLogger("companion.confirm")

TITLE = "Upgrade needs your OK"
MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2 = 0x04, 0x30, 0x100
MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
IDYES, IDNO = 6, 7
WM_COMMAND = 0x0111


def question(command: str, reason: str) -> str:
    lines = ["Upgrade wants to:", "", f"    {command}"]
    if reason:
        lines += ["", f"This {reason}." if not reason.endswith(".") else f"This {reason}"]
    lines += ["", "Allow it?"]
    return "\n".join(lines)


class ConfirmBox:
    """One question at a time. `ask` returns at once; `on_answer(id, ok)` is
    called from the box's thread unless the box was dismissed first. Windows only."""

    def __init__(self, timeout: float = CONFIRM_TIMEOUT) -> None:
        self.timeout = timeout
        self._lock = threading.Lock()
        self._open: dict[str, dict] = {}

    def ask(self, ident: str, command: str, reason: str, on_answer: Callable[[str, bool], None]) -> None:
        state = {"dismissed": False, "title": f"{TITLE} ({ident})"}
        with self._lock:
            self._open[ident] = state
        threading.Thread(target=self._show, args=(ident, state, question(command, reason), on_answer),
                         daemon=True, name="confirm-box").start()

    def _show(self, ident: str, state: dict, text: str, on_answer: Callable[[str, bool], None]) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        previous = user32.GetForegroundWindow()
        timer = threading.Timer(self.timeout, self._close, args=(state,))
        timer.daemon = True
        timer.start()
        try:
            answer = user32.MessageBoxW(
                None, text, state["title"],
                MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST)
        except Exception:
            log.exception("could not show the confirmation box")
            answer = IDNO
        finally:
            timer.cancel()
            with self._lock:
                self._open.pop(ident, None)
        if previous:  # give the keyboard back to the window the action is for
            try:
                user32.SetForegroundWindow(previous)
            except Exception:  # noqa: BLE001
                pass
        if not state["dismissed"]:
            on_answer(ident, answer == IDYES)

    @staticmethod
    def _close(state: dict) -> None:
        """Close the box as if "No" was pressed, without reporting an answer."""
        from ctypes import wintypes

        state["dismissed"] = True
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        hwnd = user32.FindWindowW(None, state["title"])
        if hwnd:
            user32.PostMessageW(hwnd, WM_COMMAND, IDNO, 0)

    def dismiss(self, ident: str | None = None) -> None:
        """Close the open box(es): the question was answered elsewhere or no longer matters."""
        with self._lock:
            states = [s for key, s in self._open.items() if ident is None or key == ident]
        for state in states:
            try:
                self._close(state)
            except Exception as e:  # noqa: BLE001
                log.debug("could not close the confirmation box: %s", e)

    @property
    def pending(self) -> bool:
        return bool(self._open)
