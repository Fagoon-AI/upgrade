"""What the model is told, and (for the models that run on this machine) the
grammar its reply must follow.

One prompt serves every model. A small local model is additionally held to a
grammar built from the window it is looking at: it can only name controls that
exist, only type into controls that take text, and gives exactly one command.
That is what lets a 1-2 GB model operate apps at all.

The system prompt and examples never change between requests, so a local
model evaluates them once and reuses them (llama.cpp keeps the prefix).
"""

from __future__ import annotations

import json
import re

from .commands import KEYS, MODIFIERS, quote
from .screen import Screen

SYSTEM = """You operate a Windows computer for the user, one step at a time. Each turn you get the user's request, the controls of the active window, and the steps already done. Reply with exactly ONE command:

press "Name"            click a control from the Controls list
type "Name" "text"      put text into an edit control from the Controls list
type "text"             type text at the cursor
key ctrl+s              press a key or keyboard shortcut
open "name"             start an app, or open a folder, file or website
scroll down             or: scroll up
say "text"              answer the user's question in words
done                    the request is complete

Shortcuts: save ctrl+s, save as ctrl+shift+s, print ctrl+p, copy ctrl+c, paste ctrl+v, cut ctrl+x, select all ctrl+a, undo ctrl+z, redo ctrl+y, find ctrl+f, new ctrl+n, open file ctrl+o, new tab ctrl+t, close tab ctrl+w, close window alt+f4, confirm enter, cancel escape, next field tab.

Rules:
- press is for buttons, menus, links and list items. type is only for writing text. Never type the name of a button; press it.
- Work in the active window when it is the right app. Only open an app that is not open yet.
- When a dialog asks for a name or a value, type it into its edit control, then press its button.
- If a shortcut does the job, use key.
- If the request is a question (what, who, how many, tell me), answer it with say.
- If the steps already done complete the request, reply done. Never repeat a step."""

TOOLS_INTRO = """
You can also look things up before you act or answer:
tool NAME {"argument": "value"}    the result appears in the steps already done
Tools:
"""

MULTI = """
You may reply with up to three commands, one per line, when the later ones do not depend on how the window changes."""


def _turn(request: str, window: str, controls: list[str], steps: list[str]) -> str:
    done = "Steps done: none" if not steps else "Steps done:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    return f"Request: {request}\nWindow: {window}\nControls:\n" + "\n".join(controls) + f"\n{done}"


# Worked examples. They teach the turn format and the moves small models get
# wrong without them: Enter after typing, done when finished, say for
# questions, press (not type) for buttons, shortcuts.
SHOTS: list[tuple[str, str]] = [
    (_turn("search for cats", "New tab - Microsoft Edge",
           ['edit "Address and search bar"', 'button "Back"', 'button "Refresh"'], []),
     'type "Address and search bar" "cats"'),
    (_turn("search for cats", "New tab - Microsoft Edge",
           ['edit "Address and search bar" = "cats"', 'button "Back"', 'button "Refresh"'],
           ['type "Address and search bar" "cats"']),
     "key enter"),
    (_turn("search for cats", "cats - Search - Microsoft Edge",
           ['edit "Address and search bar" = "cats"', 'link "Cat - Wikipedia"'],
           ['type "Address and search bar" "cats"', "key enter"]),
     "done"),
    (_turn("how many days are in a week?", "Paint", ['button "Brushes"', 'button "Seven"'], []),
     'say "There are 7 days in a week."'),
    (_turn("turn on the grid", "Paint", ['button "Brushes"', 'menu "View"', 'checkbox "Gridlines" = "off"'], []),
     'press "Gridlines"'),
    (_turn("turn on the grid", "Paint", ['button "Brushes"', 'menu "View"', 'checkbox "Gridlines" = "on"'],
           ['press "Gridlines"']),
     "done"),
    (_turn("write a note saying buy milk", "Desktop", ['button "Start"'], []),
     'open "Notepad"'),
    (_turn("add two and three", "Calculator",
           ['text "Display is 2"', 'button "Two"', 'button "Three"', 'button "Plus"', 'button "Equals"'], ['press "Two"']),
     'press "Plus"'),
    (_turn("rename it to budget", "Rename", ['edit "New name" = "report"', 'button "OK"', 'button "Cancel"'],
           ['press "Rename"']),
     'type "New name" "budget"'),
    (_turn("rename it to budget", "Rename", ['edit "New name" = "budget"', 'button "OK"', 'button "Cancel"'],
           ['press "Rename"', 'type "New name" "budget"']),
     'press "OK"'),
]

QUESTION = re.compile(
    r"^(?:what|what's|whats|who|who's|whom|whose|when|where|why|how|which|is|are|was|were|does|did|"
    r"tell me|explain|define|describe|translate|give me|name|spell|summari[sz]e|read)\b", re.IGNORECASE)
_NOT_QUESTION = re.compile(r"\b(?:with|using|in|on) (?:the |my )?(?:calculator|notepad|browser|app|word|excel)\b", re.IGNORECASE)


def is_question(request: str) -> bool:
    """A request to answer in words rather than to do on the computer."""
    text = request.strip()
    return bool(QUESTION.match(text)) and not _NOT_QUESTION.search(text)


def messages(request: str, screen: Screen | None, steps: list[str], *, limit: int = 60,
             tools: str = "", multi: bool = False) -> list[dict[str, str]]:
    system = SYSTEM + (TOOLS_INTRO + tools if tools else "") + (MULTI if multi else "")
    out = [{"role": "system", "content": system}]
    for user, assistant in SHOTS:
        out += [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]
    if screen is None:
        view = "Window: none (no computer is connected: you can only answer with say)\nControls:\n(none)"
    else:
        view = screen.render(limit)
    done = "Steps done: none" if not steps else "Steps done:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    out.append({"role": "user", "content": f"Request: {request}\n{view}\n{done}"})
    return out


def _literal(text: str) -> str:
    """A GBNF literal that matches the JSON-quoted form of `text`."""
    return json.dumps(quote(text), ensure_ascii=False)


def grammar(screen: Screen | None, *, limit: int = 60, only_say: bool = False) -> str:
    """The GBNF grammar for one reply: one command, over this screen's controls."""
    rules = ['str ::= "\\"" [^"\\n\\\\]+ "\\""', 'say ::= "say " str']
    if only_say or screen is None:
        return "\n".join(['root ::= say "\\n"'] + rules) + "\n"
    shown = screen.shown(limit)
    names = [_literal(e.label) for e in shown]
    edits = [_literal(e.label) for e in shown if e.editable]
    options = ["key", "open", "scroll", "say", "typ", "done"]
    if names:
        options.insert(0, "press")
        rules.append(f'press ::= "press " ({" | ".join(names)})')
    if edits:
        options.append("typein")
        rules.append(f'typein ::= "type " ({" | ".join(edits)}) " " str')
    mods = " | ".join(f'"{m}+"' for m in MODIFIERS)
    plain = " | ".join(json.dumps(k) for k in sorted(KEYS - set(MODIFIERS)))
    rules += [
        f"key ::= \"key \" ({mods})? ({mods})? ({plain} | \"win\")",
        'open ::= "open " str',
        'scroll ::= "scroll " ("up" | "down")',
        'typ ::= "type " str',
        'done ::= "done"',
    ]
    return "\n".join([f'root ::= ({" | ".join(options)}) "\\n"'] + rules) + "\n"
