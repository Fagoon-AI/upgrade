"""What the brain sees: the active window as a list of named controls.

The computer reads the controls through the system's accessibility layer (UI
Automation on Windows). No screenshot is taken, so text-only models, including
the small ones that run on this machine, can operate apps.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from .commands import quote

EDITABLE = frozenset({"edit", "document", "combobox", "search", "text field", "spinner"})
_PRIORITY = {"edit": 0, "document": 0, "combobox": 0, "button": 1, "menu": 1, "menu item": 1, "tab item": 1,
             "list item": 2, "link": 2, "checkbox": 1, "radio button": 1, "tree item": 2}


def _clean(text: object, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.casefold().replace("&", " and ")).strip()


@dataclass
class Element:
    id: int
    role: str
    name: str
    value: str = ""
    enabled: bool = True
    focused: bool = False
    password: bool = False
    label: str = ""  # the name the brain uses: unique within the screen

    @property
    def editable(self) -> bool:
        return self.role in EDITABLE


@dataclass
class Screen:
    window: str = ""
    app: str = ""
    elements: list[Element] = field(default_factory=list)

    @classmethod
    def from_wire(cls, data: dict | None) -> Screen:
        data = data if isinstance(data, dict) else {}
        elements, seen = [], {}
        for raw in data.get("elements") or []:
            if not isinstance(raw, dict):
                continue
            role = _clean(raw.get("role"), 24).lower() or "control"
            name = _clean(raw.get("name"), 60)
            if not name and role not in EDITABLE:
                continue  # a control nobody can name cannot be asked for
            try:
                ident = int(raw.get("id"))
            except (TypeError, ValueError):
                continue
            base = name or role
            seen[base.casefold()] = count = seen.get(base.casefold(), 0) + 1
            elements.append(Element(
                id=ident, role=role, name=name, value=_clean(raw.get("value"), 80),
                enabled=raw.get("enabled", True) is not False, focused=bool(raw.get("focused")),
                password=bool(raw.get("password")), label=base if count == 1 else f"{base} ({count})",
            ))
        return cls(window=_clean(data.get("window"), 80), app=_clean(data.get("app"), 40), elements=elements)

    @property
    def focused(self) -> Element | None:
        return next((e for e in self.elements if e.focused), None)

    def find(self, label: str, editable: bool | None = None) -> Element | None:
        """The control meant by a label: exact, then ignoring case and
        punctuation, then the one close match. None when it is ambiguous."""
        pool = [e for e in self.elements if editable is None or e.editable == editable]
        want = label.strip()
        for e in pool:
            if e.label == want:
                return e
        key = _norm(want)
        if not key:
            return None
        exact = [e for e in pool if _norm(e.label) == key or _norm(e.name) == key]
        if exact:
            return exact[0]
        words = set(key.split())
        partial = [e for e in pool if e.name and (key in _norm(e.name) or (words and words <= set(_norm(e.name).split())))]
        if len(partial) == 1:
            return partial[0]
        if partial:  # several contain it: the shortest name is the closest
            best = sorted(partial, key=lambda e: len(e.name))
            if len(best[0].name) < len(best[1].name):
                return best[0]
            return None
        names = {_norm(e.label): e for e in pool}
        close = difflib.get_close_matches(key, list(names), n=2, cutoff=0.8)
        return names[close[0]] if len(close) == 1 else None

    def shown(self, limit: int) -> list[Element]:
        """At most `limit` controls, in screen order; edits and buttons are kept first."""
        usable = [e for e in self.elements if e.enabled]
        if len(usable) <= limit:
            return usable
        ranked = sorted(usable, key=lambda e: (not e.focused, _PRIORITY.get(e.role, 3)))[:limit]
        keep = {id(e) for e in ranked}
        return [e for e in usable if id(e) in keep]

    def render(self, limit: int = 60) -> str:
        lines = [f"Window: {self.window or 'none'}", "Controls:"]
        shown = self.shown(limit)
        for e in shown:
            line = f"{e.role} {quote(e.label)}"
            if e.value and not e.password:
                line += f" = {quote(e.value)}"
            if e.focused:
                line += " (focused)"
            lines.append(line)
        if not shown:
            lines.append("(none)")
        return "\n".join(lines)

    def signature(self) -> tuple:
        """Changes when the window does: used to notice a step that did nothing."""
        return (self.window, tuple((e.role, e.label, e.value, e.focused) for e in self.elements))
