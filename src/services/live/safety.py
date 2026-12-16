"""The safety gate: every command is allowed, asked about, or refused before
it reaches the computer.

Live acts for real by default, so the gate is what stands between a misheard
sentence (or a model's mistake) and a sent email or a deleted folder:

- refused, always: typing or running text that wipes disks, deletes trees of
  files, or runs a script straight from the network;
- asked first: pressing a control whose name sends, deletes, pays, signs in or
  uninstalls; send and permanent-delete shortcuts; typing into a password
  field; closing a window or tab unless that is exactly what the user asked
  for; opening something that is a command line rather than an app or address;
- everything else runs without a prompt.

Turning confirmations off (settings) removes the questions except for closing
and permanent delete; refusals stay.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ._rules import (
    BACKS_OUT,
    DENY_TEXT,
    RISKY,
    RISKY_I18N,
    RISKY_I18N_PLAIN,
    WINDOWS_DENY_TEXT,
    normalize_for_deny,
)
from .commands import Command
from .screen import Screen

ALLOW, CONFIRM, DENY = "allow", "confirm", "deny"

_CLOSE = [{"alt", "f4"}, {"ctrl", "f4"}, {"ctrl", "w"}, {"ctrl", "q"}]
_SEND = [{"ctrl", "enter"}, {"alt", "s"}]
_PERMANENT_DELETE = [{"shift", "delete"}]
_ACTIVATE = ({"enter"}, {"space"})
_SHELLS = re.compile(r"^(?:cmd|powershell|pwsh|wscript|cscript|mshta|rundll32|regsvr32|reg|schtasks|msiexec|bash|wsl)(?:\.exe)?(?:\s|$)", re.IGNORECASE)
_NETWORK_SCRIPT = re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^\r\n]*\|\s*(?:iex|invoke-expression|sh|bash|cmd|powershell|pwsh)\b", re.IGNORECASE)
_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


@dataclass(frozen=True)
class Verdict:
    action: str
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.action == ALLOW


def _plain(text: str) -> str:
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def dangerous_text(text: str) -> bool:
    plain = normalize_for_deny(_plain(text))
    return bool(DENY_TEXT.search(plain) or WINDOWS_DENY_TEXT.search(plain) or _NETWORK_SCRIPT.search(plain))


def risky_name(name: str) -> bool:
    """A control name that sends, deletes, pays or signs in ("Send", "Delete
    selected", "Pay now"); not one that backs out ("Cancel", "Don't send")."""
    name = _plain(name).strip()
    if not name or BACKS_OUT.match(name):
        return False
    return bool(RISKY.search(name) or RISKY_I18N.search(name) or RISKY_I18N_PLAIN.search(name))


def _has(combos: list[set[str]], keys: set[str]) -> bool:
    return any(combo <= keys for combo in combos)


def check(command: Command, screen: Screen | None = None, *, confirmations: bool = True,
          asked_to_close: bool = False) -> Verdict:
    """The verdict for one command. `asked_to_close`: the user's request was
    itself "close this window" (so closing needs no second question)."""
    kind = command.kind
    if kind not in ("press", "type", "key", "open"):
        return Verdict(ALLOW)

    if kind == "type":
        if dangerous_text(command.text):
            return Verdict(DENY, "that text is a command that can destroy data")
        box = screen.find(command.target, editable=True) if screen and command.target else (screen.focused if screen else None)
        if box is not None and box.password:
            return Verdict(CONFIRM, "types into a password field") if confirmations else Verdict(ALLOW)
        if "\n" in command.text.strip("\n") or command.text.endswith("\n"):
            return Verdict(CONFIRM, "presses Enter while typing, which can send a message") if confirmations else Verdict(ALLOW)
        return Verdict(ALLOW)

    if kind == "open":
        target = _plain(command.target).strip()
        if dangerous_text(target):
            return Verdict(DENY, "that is a command that can destroy data")
        if _SHELLS.match(target) and " " in target:
            return Verdict(CONFIRM, "runs a command line")
        return Verdict(ALLOW)

    if kind == "key":
        keys = set(command.text.split("+")) if command.text != "+" else {"+"}
        if _has(_CLOSE, keys) and not asked_to_close:
            return Verdict(CONFIRM, "closes the window or tab; unsaved work could be lost")
        if _has(_PERMANENT_DELETE, keys):
            return Verdict(CONFIRM, "deletes permanently, without the Recycle Bin")
        if not confirmations:
            return Verdict(ALLOW)
        if _has(_SEND, keys):
            return Verdict(CONFIRM, "is a send shortcut")
        focused = screen.focused if screen else None
        if keys in _ACTIVATE and focused is not None and not focused.editable and risky_name(focused.name):
            return Verdict(CONFIRM, f'activates "{focused.name}"')
        return Verdict(ALLOW)

    # press
    element = screen.find(command.target) if screen else None
    name = element.name if element else command.target
    if confirmations and risky_name(name) and not (element is not None and element.editable):
        return Verdict(CONFIRM, f'presses "{name}"')
    return Verdict(ALLOW)
