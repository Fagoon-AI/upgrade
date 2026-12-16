"""Keyboard and mouse input on Windows through SendInput (ctypes only).

The structures and the unicode-typing approach are adapted from Freefall's
act/windows.py (MIT License, Copyright (c) 2026 Freefall contributors; see
../NOTICE). Field types are fixed-width so the layout is the same wherever
this file is imported (and can be checked in tests on any OS).

Every event carries OUR_TAG in dwExtraInfo, so the talk-key hook can tell the
companion's own input from the user's.
"""

from __future__ import annotations

import ctypes
import time

from .keys import EXTENDED, VK_RETURN, VK_TAB, Chord

OUR_TAG = 0x55504752  # "UPGR"

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
WHEEL_DELTA = 120
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


def mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, OUR_TAG)
    return inp


def key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, OUR_TAG)
    return inp


def normalize_absolute(x: float, y: float, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    """A pixel of the virtual screen -> SendInput's 0..65535 absolute coordinates."""

    def axis(value: float, origin: int, span: int) -> int:
        if span <= 1:
            return 0
        return max(0, min(65535, int(round((value - origin) * 65535 / (span - 1)))))

    return axis(x, left, width), axis(y, top, height)


def text_inputs(text: str, scan_of=lambda vk: 0) -> list[INPUT]:
    """The key events that type `text`. Line breaks and tabs go as Enter and Tab
    (most controls ignore a unicode LF or TAB); everything else as UTF-16 units."""
    inputs: list[INPUT] = []
    for ch in text.replace("\r\n", "\n"):
        vk = VK_RETURN if ch in "\n\r" else VK_TAB if ch == "\t" else None
        if vk is not None:
            inputs.append(key_input(vk=vk, scan=scan_of(vk)))
            inputs.append(key_input(vk=vk, scan=scan_of(vk), flags=KEYEVENTF_KEYUP))
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            unit = units[i] | (units[i + 1] << 8)
            inputs.append(key_input(scan=unit, flags=KEYEVENTF_UNICODE))
            inputs.append(key_input(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    return inputs


class Input:
    """Sends keys, text, clicks and wheel turns. Windows only."""

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self._user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
        self._user32.SendInput.restype = ctypes.c_uint
        self._user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self._user32.MapVirtualKeyW.restype = ctypes.c_uint
        self._user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self._user32.GetSystemMetrics.restype = ctypes.c_int

    def send(self, inputs: list[INPUT]) -> None:
        if not inputs:
            return
        array = (INPUT * len(inputs))(*inputs)
        sent = self._user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            err = ctypes.get_last_error()  # type: ignore[attr-defined]
            raise OSError(
                err or 1,
                f"Windows refused the input ({sent} of {len(inputs)} events). "
                "The window may belong to a program running as administrator.",
            )

    def _scan(self, vk: int) -> int:
        return int(self._user32.MapVirtualKeyW(vk, 0)) & 0xFF  # MAPVK_VK_TO_VSC

    def _vk(self, vk: int, up: bool) -> INPUT:
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
        return key_input(vk=vk, scan=self._scan(vk), flags=flags)

    def chord(self, chord: Chord) -> None:
        """Press a shortcut. If anything fails midway, the keys are released."""
        presses = chord.presses()
        try:
            for vk, up in presses:
                self.send([self._vk(vk, up)])
                time.sleep(0.012)
        except Exception:
            for vk in {vk for vk, _ in presses}:
                try:
                    self.send([self._vk(vk, True)])
                except OSError:
                    pass
            raise

    def tap(self, vk: int) -> None:
        self.send([self._vk(vk, False), self._vk(vk, True)])

    def text(self, text: str) -> None:
        inputs = text_inputs(text, self._scan)
        for start in range(0, len(inputs), 80):  # in pieces, so slow apps don't drop characters
            self.send(inputs[start:start + 80])
            time.sleep(0.01)

    def click(self, x: float, y: float) -> None:
        metric = self._user32.GetSystemMetrics
        nx, ny = normalize_absolute(
            x, y, metric(SM_XVIRTUALSCREEN), metric(SM_YVIRTUALSCREEN),
            metric(SM_CXVIRTUALSCREEN), metric(SM_CYVIRTUALSCREEN),
        )
        move = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self.send([mouse_input(move, nx, ny)])
        time.sleep(0.03)
        self.send([mouse_input(MOUSEEVENTF_LEFTDOWN), mouse_input(MOUSEEVENTF_LEFTUP)])

    def move(self, x: float, y: float) -> None:
        metric = self._user32.GetSystemMetrics
        nx, ny = normalize_absolute(
            x, y, metric(SM_XVIRTUALSCREEN), metric(SM_YVIRTUALSCREEN),
            metric(SM_CXVIRTUALSCREEN), metric(SM_CYVIRTUALSCREEN),
        )
        self.send([mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny)])

    def wheel(self, notches: int) -> None:
        """Positive scrolls up, negative down."""
        self.send([mouse_input(MOUSEEVENTF_WHEEL, data=notches * WHEEL_DELTA)])
