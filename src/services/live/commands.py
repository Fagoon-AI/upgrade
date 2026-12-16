"""The commands the Live brain works in: one per line, readable by people and
small models alike.

    press "Save"                 click a control of the active window
    type "File name" "notes"     put text into an edit control
    type "hello"                 type at the cursor
    key ctrl+s                   press a key or shortcut
    open "notepad"               start an app, or open a file, folder or web address
    scroll down                  or: scroll up
    wait 2                       wait a few seconds
    say "It is done."            speak to the user
    tool web_search {"query": "weather in Pune"}
    done                         the request is complete

Controls are named by their label on screen (see screen.py), not by number:
small models pick the right control far more often by name.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

KINDS = ("press", "type", "key", "open", "scroll", "wait", "say", "tool", "done")
ACTIONS = ("press", "type", "key", "open", "scroll")  # what runs on the computer

_KEY_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "command": "win", "cmd": "win", "windows": "win", "super": "win",
    "meta": "win", "option": "alt", "return": "enter", "esc": "escape", "del": "delete", "ins": "insert",
    "spacebar": "space", "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown", "prtsc": "printscreen",
    "prtscn": "printscreen", "print": "printscreen", "plus": "+", "minus": "-", "arrowup": "up",
    "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "volumeup": "volume_up",
    "volumedown": "volume_down", "mute": "volume_mute", "playpause": "media_play_pause",
    "nexttrack": "media_next", "prevtrack": "media_previous", "bksp": "backspace",
}
MODIFIERS = ("ctrl", "alt", "shift", "win")
KEYS = frozenset(
    list(MODIFIERS)
    + ["enter", "tab", "escape", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown",
       "up", "down", "left", "right", "printscreen", "capslock", "menu", "volume_up", "volume_down",
       "volume_mute", "media_play_pause", "media_next", "media_previous"]
    + [f"f{n}" for n in range(1, 13)]
    + list("abcdefghijklmnopqrstuvwxyz0123456789")
    + list(r"`-=[]\;',./+")
)


@dataclass(frozen=True)
class Command:
    kind: str
    target: str = ""  # press/type: control label; open: what to open; tool: its name
    text: str = ""    # type/say: the text; key: the keys; scroll: direction; wait: seconds; tool: JSON arguments

    def __str__(self) -> str:
        return format_command(self)


def quote(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def format_command(c: Command) -> str:
    if c.kind == "press":
        return f"press {quote(c.target)}"
    if c.kind == "type":
        return f"type {quote(c.target)} {quote(c.text)}" if c.target else f"type {quote(c.text)}"
    if c.kind == "open":
        return f"open {quote(c.target)}"
    if c.kind == "say":
        return f"say {quote(c.text)}"
    if c.kind == "tool":
        return f"tool {c.target} {c.text or '{}'}"
    if c.kind in ("key", "scroll", "wait"):
        return f"{c.kind} {c.text}"
    return c.kind


def normalize_keys(text: str) -> str | None:
    """'Control + S' -> 'ctrl+s'. None when a key is not one we know."""
    raw = text.strip().lower().replace(" ", "")
    if not raw:
        return None
    parts = ["+"] if raw == "+" else [p for p in re.split(r"\+(?!$)|(?<=\w)-(?=\w)", raw) if p]
    keys = [_KEY_ALIASES.get(p, p) for p in parts]
    if any(k not in KEYS for k in keys):
        return None
    mods = [m for m in MODIFIERS if m in keys]
    rest = [k for k in keys if k not in MODIFIERS]
    if len(rest) > 1:
        return None
    return "+".join(mods + rest)


_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'')


def _strings(rest: str) -> list[str] | None:
    """The quoted strings of a line's arguments; None when there is other text."""
    out, pos = [], 0
    rest = rest.strip()
    while pos < len(rest):
        m = _STRING.match(rest, pos)
        if not m:
            return None
        body = m.group(1) if m.group(1) is not None else m.group(2)
        try:
            out.append(json.loads(f'"{body}"') if m.group(1) is not None else body)
        except ValueError:
            out.append(body)
        pos = m.end()
        while pos < len(rest) and rest[pos] in " ,":
            pos += 1
    return out


def parse_line(line: str) -> Command | None:
    """One command from one line of model output; None when it is not a command."""
    line = line.translate(_SMART).strip()
    line = re.sub(r"^(?:[-*•]\s+|\d+[.)]\s+|`+)", "", line).rstrip("`").strip()
    if not line:
        return None
    word, _, rest = line.partition(" ")
    word, rest = word.lower().rstrip(":"), rest.strip()
    if word == "done" and not rest:
        return Command("done")
    if word in ("press", "open", "say"):
        args = _strings(rest)
        text = args[0] if args and len(args) == 1 else (rest.strip('"') if args is None else None)
        if text is None or not text.strip():
            return None
        text = text.strip()
        return Command(word, text=text) if word == "say" else Command(word, target=text)
    if word == "type":
        args = _strings(rest)
        if args is None:
            return Command("type", text=rest) if rest else None
        if len(args) == 1 and args[0]:
            return Command("type", text=args[0])
        if len(args) == 2 and args[1]:
            return Command("type", target=args[0].strip(), text=args[1])
        return None
    if word == "key":
        keys = normalize_keys(rest.strip('"\''))
        return Command("key", text=keys) if keys else None
    if word == "scroll":
        direction = rest.lower().strip('"\'')
        return Command("scroll", text=direction) if direction in ("up", "down") else None
    if word == "wait":
        try:
            seconds = float(rest or 1)
        except ValueError:
            return None
        return Command("wait", text=f"{min(max(seconds, 0.1), 10):g}")
    if word == "tool":
        name, _, args = rest.partition(" ")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            return None
        args = args.strip() or "{}"
        try:
            if not isinstance(json.loads(args), dict):
                return None
        except ValueError:
            return None
        return Command("tool", target=name, text=args)
    return None


def parse_reply(text: str, limit: int = 4) -> list[Command]:
    """The commands of a model reply, in order. Lines that are not commands are
    skipped; nothing after `done` is read. A reply with no command at all is
    taken as something to say."""
    text = re.sub(r"^\s*<think>.*?</think>", "", text, flags=re.DOTALL)
    out: list[Command] = []
    for line in text.splitlines():
        c = parse_line(line)
        if c:
            out.append(c)
            if c.kind == "done" or len(out) >= limit:
                break
    if not out and text.strip():
        plain = " ".join(text.split())
        if not plain.startswith(("```", "{")):
            out.append(Command("say", text=plain[:600]))
    return out
