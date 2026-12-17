"""Requests that need no model: "save", "open notepad", "press OK",
"select all and copy", "scroll down", "volume up".

These are the things people ask a computer for most often by voice. Answering
them from a table is instant, works offline on any machine and never picks the
wrong button. Anything not understood here goes to the model.
"""

from __future__ import annotations

import datetime as _dt
import re
from urllib.parse import quote_plus

from . import studio
from .commands import Command, normalize_keys
from .screen import Screen

_POLITE = re.compile(r"^(?:(?:hey|ok|okay|please|now|just|can you|could you|would you|will you|i want you to|"
                     r"i want to|i'd like to|i would like to|go ahead and|upgrade)[ ,]+)+|[ ,]*(?:please|for me|now|thanks|thank you)[.!?]*$", re.IGNORECASE)
_THE = r"(?:the |this |that |my |current |active |a |an )*"
_DOC = r"(?: (?:it|this|that|file|document|page|doc|changes|text|everything|window|app|application|tab))*"

# (pattern, keys): the whole request must match.
_SHORTCUTS: list[tuple[str, str]] = [
    (rf"save{_DOC}", "ctrl+s"),
    (rf"save{_DOC} as|save as", "ctrl+shift+s"),
    (rf"copy{_DOC}|copy {_THE}selection", "ctrl+c"),
    (rf"paste{_DOC}(?: here)?", "ctrl+v"),
    (rf"cut{_DOC}|cut {_THE}selection", "ctrl+x"),
    (rf"undo{_DOC}", "ctrl+z"),
    (rf"redo{_DOC}", "ctrl+y"),
    (rf"select (?:all|everything){_DOC}|select all (?:of )?{_THE}text", "ctrl+a"),
    (rf"print{_DOC}", "ctrl+p"),
    (rf"find(?: on {_THE}page| in {_THE}(?:page|document|file))?|search (?:on|in) {_THE}(?:page|document|file)", "ctrl+f"),
    (rf"(?:open |make |create )?{_THE}new tab", "ctrl+t"),
    (rf"close {_THE}tab", "ctrl+w"),
    (rf"reopen {_THE}(?:closed )?tab", "ctrl+shift+t"),
    (rf"(?:go to |switch to )?{_THE}next tab", "ctrl+tab"),
    (rf"(?:go to |switch to )?{_THE}previous tab", "ctrl+shift+tab"),
    (rf"(?:open |make |create )?{_THE}new window", "ctrl+n"),
    (rf"(?:close|quit|exit){_DOC}", "alt+f4"),
    (rf"minimi[sz]e{_DOC}", "win+down"),
    (rf"maximi[sz]e{_DOC}|make {_THE}window (?:bigger|full ?screen|larger)", "win+up"),
    (r"full ?screen|(?:enter|exit|toggle) full ?screen", "f11"),
    (rf"switch (?:window|app|application)s?|(?:go to |switch to )?{_THE}(?:next|other|previous|last) (?:window|app)", "alt+tab"),
    (rf"show {_THE}desktop|minimi[sz]e (?:all|everything)", "win+d"),
    (rf"lock {_THE}(?:computer|screen|pc)", "win+l"),
    (rf"(?:take|grab|capture) {_THE}screenshot|screenshot", "win+printscreen"),
    (r"(?:go )?back", "alt+left"),
    (r"(?:go )?forward", "alt+right"),
    (rf"refresh{_DOC}|reload{_DOC}", "f5"),
    (r"zoom in", "ctrl++"),
    (r"zoom out", "ctrl+-"),
    (rf"(?:turn )?{_THE}volume up|louder|(?:turn|increase|raise) (?:up )?{_THE}volume(?: up)?", "volume_up"),
    (rf"(?:turn )?{_THE}volume down|quieter|(?:turn|decrease|lower) (?:down )?{_THE}volume(?: down)?", "volume_down"),
    (rf"mute|unmute|mute {_THE}(?:sound|volume|audio)", "volume_mute"),
    (rf"play|pause|resume|play pause|(?:play|pause|resume) {_THE}(?:music|video|song|track)", "media_play_pause"),
    (rf"next (?:song|track)|skip(?: {_THE}(?:song|track))?", "media_next"),
    (r"previous (?:song|track)", "media_previous"),
    (rf"(?:open |show )?{_THE}start(?: menu)?", "win"),
    (rf"(?:open |show )?{_THE}task manager", "ctrl+shift+escape"),
    (rf"(?:open |show )?{_THE}(?:file )?explorer|open {_THE}files", "win+e"),
    (rf"(?:open |show )?{_THE}(?:windows )?settings", "win+i"),
    (rf"delete{_DOC}", "delete"),
    (rf"(?:press |hit )?enter|confirm|submit{_DOC}", "enter"),
    (r"cancel|escape|never ?mind", "escape"),
    (r"new line", "enter"),
    (rf"(?:go to |move to )?{_THE}next field", "tab"),
]
_SHORTCUT_RE = [(re.compile(rf"(?:{p})[.!?]*", re.IGNORECASE), k) for p, k in _SHORTCUTS]
_REPEATABLE = {"volume_up": 4, "volume_down": 4}

_SPOKEN_KEYS = {"control": "ctrl", "windows key": "win", "windows": "win", "escape key": "escape", "the": "", "key": "",
                "plus": "+", "and": "+", "return": "enter", "page up": "pageup", "page down": "pagedown",
                "arrow up": "up", "arrow down": "down", "up arrow": "up", "down arrow": "down",
                "left arrow": "left", "right arrow": "right", "space bar": "space"}
_SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com", "github": "github.com",
          "wikipedia": "wikipedia.org", "facebook": "facebook.com", "twitter": "x.com", "x": "x.com",
          "instagram": "instagram.com", "linkedin": "linkedin.com", "whatsapp": "web.whatsapp.com",
          "reddit": "reddit.com", "amazon": "amazon.com", "netflix": "netflix.com", "chatgpt": "chatgpt.com",
          "maps": "google.com/maps", "google maps": "google.com/maps", "outlook": "outlook.com"}
_DOMAIN = re.compile(r"^(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?$", re.IGNORECASE)
_SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and also|and)\b\s*|\s*[;]\s*|\.\s+(?=\w)", re.IGNORECASE)


def _tidy(text: str) -> str:
    text = " ".join(text.strip().split())
    prev = None
    while prev != text:
        prev, text = text, _POLITE.sub("", text).strip()
    return text.rstrip(".!?").strip()


def _unquote(text: str) -> str:
    return text.strip().strip("\"'“”‘’").strip()


def _spoken_keys(text: str) -> str | None:
    t = f" {text.lower()} "
    for spoken, key in sorted(_SPOKEN_KEYS.items(), key=lambda kv: -len(kv[0])):
        t = t.replace(f" {spoken} ", f" {key} ")
    parts = [p for p in re.split(r"[\s+]+", t) if p]
    if not parts or len(parts) > 4:
        return None
    return normalize_keys("+".join(parts))


def _web(target: str) -> str | None:
    t = target.lower().strip()
    t = re.sub(r"\s*(?:dot)\s*", ".", t) if " dot " in f" {t} " else t
    if t in _SITES:
        return "https://" + _SITES[t]
    t = re.sub(r"\s+(?:website|site|page)$", "", t)
    if t in _SITES:
        return "https://" + _SITES[t]
    if _DOMAIN.match(t.replace(" ", "")):
        t = t.replace(" ", "")
        return t if t.startswith("http") else "https://" + t
    return None


def _one(part: str, screen: Screen | None) -> list[Command] | None:
    """The commands for one simple request, or None when a model has to decide."""
    low = part.lower()
    for pattern, keys in _SHORTCUT_RE:
        if pattern.fullmatch(low):
            return [Command("key", text=keys)] * _REPEATABLE.get(keys, 1)

    m = re.fullmatch(r"scroll(?: (?:the )?page)? (up|down)(?: (?:a )?(lot|bit|little))?|scroll(?: (?:the )?page)?|page (up|down)", low)
    if m:
        return [Command("scroll", text=m.group(1) or m.group(3) or "down")] * (3 if m.group(2) == "lot" else 1)
    m = re.fullmatch(r"scroll to (?:the )?(top|bottom|end|start|beginning)", low)
    if m:
        return [Command("key", text="ctrl+home" if m.group(1) in ("top", "start", "beginning") else "ctrl+end")]

    m = re.fullmatch(r"(?:go to|goto|navigate to|visit|browse to|take me to) (.+)", part, re.IGNORECASE)
    if m:
        url = _web(_unquote(m.group(1)))
        if url:
            return [Command("open", target=url)]
        target = _unquote(re.sub(rf"^{_THE}", "", m.group(1), flags=re.IGNORECASE))
        hit = screen.find(target) if screen else None
        return [Command("press", target=hit.label)] if hit else None

    m = re.fullmatch(r"(?:search|google|look up)(?: (?:the )?(?:web|internet|online|google))?(?: for)? (.+?)(?: on (google|youtube|the web|the internet|wikipedia))?", part, re.IGNORECASE)
    if m and not re.match(r"(?:in|on|this|the page)\b", m.group(1), re.IGNORECASE):
        query, where = _unquote(m.group(1)), (m.group(2) or "").lower()
        box = None
        if screen and not where:
            box = next((e for e in screen.elements if e.editable and re.search(r"search|address", e.name, re.IGNORECASE)), None)
        if box:
            return [Command("type", target=box.label, text=query), Command("key", text="enter")]
        if where == "youtube":
            return [Command("open", target="https://www.youtube.com/results?search_query=" + quote_plus(query))]
        if where == "wikipedia":
            return [Command("open", target="https://en.wikipedia.org/wiki/Special:Search?search=" + quote_plus(query))]
        return [Command("open", target="https://www.google.com/search?q=" + quote_plus(query))]

    m = re.fullmatch(r"(?:open|launch|start|run|show|bring up|switch to)(?: up)? (.+)", part, re.IGNORECASE)
    if m:
        target = _unquote(re.sub(rf"^{_THE}", "", m.group(1), flags=re.IGNORECASE))
        target = re.sub(r"\s+(?:app|application|program|folder)$", "", target, flags=re.IGNORECASE)
        if not target or len(target.split()) > 6:
            return None
        hit = screen.find(re.sub(r"\s+(?:menu|button|tab|link|folder|item|settings?|page|section|options?)$", "", target, flags=re.IGNORECASE)) if screen else None
        if hit and not hit.editable:
            return [Command("press", target=hit.label)]
        if re.search(r"\b(?:menu|button|tab|link|item|option|dialog)$", target, re.IGNORECASE):
            return None  # names something on screen that we did not find
        return [Command("open", target=_web(target) or target)]

    m = re.fullmatch(r"(?:press|hit|push|tap|click|click on|select|choose|pick|tick|check|toggle)(?: on)? (.+)", part, re.IGNORECASE)
    if m:
        target = _unquote(re.sub(rf"^{_THE}", "", m.group(1), flags=re.IGNORECASE))
        bare = re.sub(r"\s+(?:button|menu|tab|link|key|option|item|checkbox|icon)$", "", target, flags=re.IGNORECASE)
        hit = screen.find(bare) if screen else None
        if hit:
            return [Command("press", target=hit.label)]
        if m.group(0).lower().startswith(("press", "hit", "push", "tap")):
            keys = _spoken_keys(bare)
            if keys:
                return [Command("key", text=keys)]
        return None

    m = re.fullmatch(r"(type|write|enter|input|dictate)(?: in| out| down)? (.+?)(?: (?:in|into|in to) (?:the )?(.+?)(?: (?:box|field|bar))?)?", part, re.IGNORECASE)
    if m:
        verb, text, where = m.group(1).lower(), _unquote(m.group(2)), m.group(3)
        if verb in ("write", "enter") and re.match(r"(?:an?|the|me|my|some|this|that|up|it)\b", text, re.IGNORECASE):
            return None  # "write a note saying...", "write an email to...": a task, not dictation
        if where:
            box = screen.find(_unquote(where), editable=True) if screen else None
            if not box:
                return None  # "in notepad", "in the body": the model works out where
            return [Command("type", target=box.label, text=text)]
        return [Command("type", text=text)]
    return None


_NEEDS_SCREEN = re.compile(
    r"(?:press|hit|push|tap|click|select|choose|pick|tick|check|toggle|open|go to|search|find)\b.+"
    r"|(?:type|write|enter|input) .+ (?:in|into) .+", re.IGNORECASE)


def _clock(low: str) -> list[Command] | None:
    now = _dt.datetime.now()
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:the )?time(?: is it)?(?: now)?|what time is it(?: now)?", low):
        return [Command("say", text=f"It's {now.strftime('%I:%M %p').lstrip('0')}."), Command("done")]
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:the |today's )?(?:date|day)(?: is it)?(?: today)?|what day is it(?: today)?", low):
        return [Command("say", text=f"It's {now.strftime('%A, %B')} {now.day}, {now.year}."), Command("done")]
    return None


def instant(request: str, screen: Screen | None = None) -> list[Command | str] | None:
    """The plan for a request that needs no model, else None.

    A request joined with "and" or "then" is split when every part is an
    instruction of its own. A part that depends on the screen as it will be
    by then ("open the calculator and press seven") is left in the plan as
    text, to be turned into commands with resolve() when its turn comes.
    The plan ends in `done`."""
    text = _tidy(request)
    if not text:
        return None
    if len(text) <= 600:
        inside = studio.intent(text)  # "build me a workflow that...", "open my agents"
        if inside:
            return list(inside)
    if len(text) > 200:
        return None
    clock = _clock(text.lower().rstrip("?"))
    if clock:
        return list(clock)
    parts = [p for p in (_tidy(p) for p in _SPLIT.split(text)) if p]
    if 1 < len(parts) <= 4:
        out: list[Command | str] = []
        for i, part in enumerate(parts):
            # Text to type or search for may itself contain "and": only split
            # after it when what follows is clearly a new instruction.
            follows_text = i and re.match(r"(?:type|write|enter|input|dictate|search|google|look up)\b", parts[i - 1], re.IGNORECASE)
            if follows_text and len(part.split()) < 2:
                break
            commands = _one(part, screen if i == 0 else None)
            if commands:
                out += commands
            elif i and _NEEDS_SCREEN.fullmatch(part):
                out.append(part)  # "press seven": needs the window as it will be then
            else:
                break
        else:
            return out + [Command("done")]
    whole = _one(text, screen)
    return [*whole, Command("done")] if whole else None


def resolve(part: str, screen: Screen | None) -> list[Command] | None:
    """The commands for a part of a plan that was waiting for the screen."""
    return _one(_tidy(part), screen)
