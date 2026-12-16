"""Key names and shortcuts ("ctrl+shift+s", "alt+f4", "win+d", "enter") as Windows virtual keys.

Pure data and parsing: nothing here touches Windows, so it is tested on any OS.

The key-name table started from Freefall's act/windows.py and act/keys.py
(MIT License, Copyright (c) 2026 Freefall contributors; see ../NOTICE),
renamed to Windows conventions (delete is the Delete key, backspace is Backspace).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

VK_SHIFT, VK_CONTROL, VK_ALT, VK_WIN = 0xA0, 0xA2, 0xA4, 0x5B  # the left-hand keys
VK_RETURN, VK_TAB, VK_ESCAPE = 0x0D, 0x09, 0x1B
VK_UNASSIGNED = 0xE8  # does nothing; used to mask a lone Win press

MODIFIERS: dict[str, int] = {
    "ctrl": VK_CONTROL, "control": VK_CONTROL, "ctl": VK_CONTROL,
    "shift": VK_SHIFT,
    "alt": VK_ALT, "option": VK_ALT, "opt": VK_ALT,
    "win": VK_WIN, "windows": VK_WIN, "super": VK_WIN, "meta": VK_WIN, "cmd": VK_WIN, "command": VK_WIN,
}

# Every physical key that counts as each modifier (for the talk-key hook).
MODIFIER_GROUPS: dict[int, frozenset[int]] = {
    VK_CONTROL: frozenset({0x11, 0xA2, 0xA3}),
    VK_SHIFT: frozenset({0x10, 0xA0, 0xA1}),
    VK_ALT: frozenset({0x12, 0xA4, 0xA5}),
    VK_WIN: frozenset({0x5B, 0x5C}),
}

KEYS: dict[str, int] = {}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    KEYS[_ch] = ord(_ch.upper())
for _ch in "0123456789":
    KEYS[_ch] = ord(_ch)
for _n in range(1, 25):
    KEYS[f"f{_n}"] = 0x6F + _n
KEYS.update({
    "enter": VK_RETURN, "return": VK_RETURN,
    "tab": VK_TAB,
    "space": 0x20, "spacebar": 0x20,
    "backspace": 0x08, "back": 0x08,
    "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D,
    "escape": VK_ESCAPE, "esc": VK_ESCAPE,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "pgdown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "prtsc": 0x2C, "prtscn": 0x2C, "print": 0x2C,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13,
    "menu": 0x5D, "apps": 0x5D, "contextmenu": 0x5D,
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "volumemute": 0xAD,
    "playpause": 0xB3, "mediaplaypause": 0xB3, "play": 0xB3,
    "nexttrack": 0xB0, "medianext": 0xB0, "prevtrack": 0xB1, "previoustrack": 0xB1, "mediaprevious": 0xB1,
    "mediastop": 0xB2,
    "browserback": 0xA6, "browserforward": 0xA7, "browserrefresh": 0xA8,
    "plus": 0xBB, "=": 0xBB, "equals": 0xBB, "minus": 0xBD, "-": 0xBD,
    "[": 0xDB, "]": 0xDD, "'": 0xDE, ";": 0xBA, "\\": 0xDC, ",": 0xBC, "comma": 0xBC,
    "/": 0xBF, "slash": 0xBF, ".": 0xBE, "period": 0xBE, "dot": 0xBE, "`": 0xC0,
})

# Keys Windows wants flagged as "extended" in SendInput.
EXTENDED = frozenset({
    0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x90, 0x2C, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5,
    0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3, 0xA6, 0xA7, 0xA8,
})


class KeyError_(ValueError):
    """The shortcut names a key this computer does not have."""


@dataclass(frozen=True)
class Chord:
    """Keys pressed together: the modifiers go down first and come up last."""

    modifiers: tuple[int, ...]
    keys: tuple[int, ...]

    def presses(self) -> list[tuple[int, bool]]:
        """(virtual key, is key-up) in the order to send them."""
        down = [(vk, False) for vk in self.modifiers]
        taps = [(vk, up) for vk in self.keys for up in (False, True)]
        return down + taps + [(vk, True) for vk in reversed(self.modifiers)]


def _name(part: str) -> str:
    return re.sub(r"[\s_]+", "", part.strip().lower())


def parse_chord(text: str) -> Chord:
    """"ctrl+shift+s" -> Chord. A lone modifier ("win") is a tap of that key."""
    raw = text.strip().lower()
    if not raw:
        raise KeyError_("no key given")
    # "ctrl++" and "ctrl+plus" both mean Ctrl and the plus key.
    parts = [p if p else "plus" for p in raw.replace("++", "+plus").split("+")] if raw != "+" else ["plus"]
    modifiers: list[int] = []
    keys: list[int] = []
    for part in parts:
        name = _name(part)
        if name in MODIFIERS:
            if MODIFIERS[name] not in modifiers:
                modifiers.append(MODIFIERS[name])
        elif name in KEYS:
            keys.append(KEYS[name])
        else:
            raise KeyError_(f"unknown key {part.strip()!r} in {text.strip()!r}")
    if not keys:  # "win", "alt": tap the modifier itself
        return Chord(tuple(modifiers[:-1]), (modifiers[-1],))
    return Chord(tuple(modifiers), tuple(keys))


def parse_keys(text: str) -> list[Chord]:
    """One or more shortcuts pressed one after another: "ctrl+a", "alt+f, s", "ctrl+k ctrl+s".

    Spaces around a "+" belong to the shortcut ("ctrl + s"); other spaces and
    commas separate shortcuts.
    """
    joined = re.sub(r"\s*\+\s*", "+", text.strip())
    chords = [parse_chord(piece) for piece in re.split(r"[\s,]+", joined) if piece]
    if not chords:
        raise KeyError_("no key given")
    return chords


def parse_talk_keys(text: str) -> list[frozenset[int]]:
    """The keys to hold for talking, each as the set of physical keys that count.

    "ctrl+win" -> [{either Ctrl}, {either Win}]; "f9" -> [{F9}].
    """
    chord = parse_chord(text)
    return [MODIFIER_GROUPS.get(vk, frozenset({vk})) for vk in (*chord.modifiers, *chord.keys)]
