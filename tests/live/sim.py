"""A simulated Windows desktop for testing the Live agent without Windows.

Small state machines for Notepad, Calculator, Settings, a browser, a mail app
and File Explorer, exposing the same kind of control list UI Automation gives
for the real apps (same control names where it matters), and reacting to
press / type / key / open / scroll. Simple on purpose: enough to tell whether
the agent did what was asked.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote_plus

from src.services.live.screen import Screen

E = tuple  # (role, name, value, focused)


class App:
    title = ""
    exe = ""

    def __init__(self, desk: SimDesktop) -> None:
        self.desk = desk

    def elements(self) -> list[tuple]:
        return []

    def press(self, name: str) -> str:
        return f"nothing happens when {name} is pressed"

    def type(self, name: str | None, text: str) -> str:
        return "there is nowhere to type"

    def key(self, keys: str) -> str:
        return ""

    def close(self) -> None:
        self.desk.windows.remove(self)


_CHROME = [("button", "Minimize"), ("button", "Maximize"), ("button", "Close")]


class Desktop(App):
    title, exe = "Desktop", "explorer.exe"

    def elements(self):
        return [("button", "Start"), ("edit", "Search"), ("button", "Microsoft Edge"), ("button", "File Explorer")]

    def press(self, name):
        if name in ("Microsoft Edge", "File Explorer"):
            return self.desk.open(name)
        return ""

    def type(self, name, text):
        self.desk.search_typed = text
        return ""

    def close(self):
        pass


class Dialog(App):
    """A dialog with one text box and OK/Cancel-style buttons."""

    def __init__(self, desk, title, field, value, ok, on_ok):
        super().__init__(desk)
        self.title, self.field, self.value, self.ok, self.on_ok = title, field, value, ok, on_ok

    def elements(self):
        return [("edit", self.field, self.value, True), ("button", self.ok), ("button", "Cancel")]

    def press(self, name):
        if name == self.ok:
            self.close()
            self.on_ok(self.value)
        elif name == "Cancel":
            self.close()
        elif name != self.field:
            return f"nothing happens when {name} is pressed"
        return ""

    def type(self, name, text):
        self.value = text.rstrip("\n")
        return self.press(self.ok) if text.endswith("\n") else ""

    def key(self, keys):
        if keys == "enter":
            return self.press(self.ok)
        if keys == "escape":
            self.close()
        return ""


class Menu(App):
    def __init__(self, desk, owner, items):
        super().__init__(desk)
        self.owner, self.items, self.title = owner, items, owner.title

    def elements(self):
        return [("menu item", i) for i in self.items]

    def press(self, name):
        self.close()
        return self.owner.menu(name)

    def key(self, keys):
        if keys == "escape":
            self.close()
        return ""


class Notepad(App):
    exe = "notepad.exe"

    def __init__(self, desk, text="", name=""):
        super().__init__(desk)
        self.text, self.name, self.dirty, self.selected = text, name, bool(text) and not name, False

    @property
    def title(self):
        return f"{'*' if self.dirty else ''}{self.name or 'Untitled'} - Notepad"

    def elements(self):
        return [("menu", "File"), ("menu", "Edit"), ("menu", "View"),
                ("document", "Text editor", self.text, True), ("button", "Settings")] + _CHROME

    def press(self, name):
        if name == "File":
            self.desk.windows.append(Menu(self.desk, self, ["New tab", "New window", "Open", "Save", "Save as", "Print", "Exit"]))
        elif name == "Edit":
            self.desk.windows.append(Menu(self.desk, self, ["Undo", "Cut", "Copy", "Paste", "Find", "Select all"]))
        elif name == "Close":
            self.close()
        elif name == "Maximize":
            self.desk.maximized = True
        return ""

    def menu(self, item):
        keys = {"Save": "ctrl+s", "Save as": "ctrl+shift+s", "Print": "ctrl+p", "Copy": "ctrl+c",
                "Select all": "ctrl+a", "Exit": "alt+f4", "Paste": "ctrl+v"}.get(item)
        return self.key(keys) if keys else ""

    def type(self, name, text):
        self.text = text if self.selected else self.text + text
        self.selected, self.dirty = False, True
        return ""

    def save(self, name):
        self.name, self.dirty = name, False
        self.desk.files[name] = self.text

    def key(self, keys):
        if keys in ("ctrl+s", "ctrl+shift+s"):
            if self.name and keys == "ctrl+s":
                self.save(self.name)
            else:
                self.desk.windows.append(Dialog(self.desk, "Save as", "File name", self.name or "*.txt", "Save", self.save))
        elif keys == "ctrl+a":
            self.selected = True
        elif keys == "ctrl+c" and self.selected:
            self.desk.clipboard = self.text
        elif keys == "ctrl+v":
            self.type(None, self.desk.clipboard)
        elif keys == "ctrl+p":
            self.desk.windows.append(Dialog(self.desk, "Print", "Copies", "1", "Print", lambda v: self.desk.printed.append(self.text)))
        elif keys == "enter":
            self.type(None, "\n")
        return ""


_DIGITS = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"]
_OPS = {"Plus": "+", "Minus": "-", "Multiply by": "*", "Divide by": "/"}


class Calculator(App):
    title, exe = "Calculator", "CalculatorApp.exe"

    def __init__(self, desk):
        super().__init__(desk)
        self.expr = ""
        self.display = "0"

    def elements(self):
        return ([("text", f"Display is {self.display}")] + [("button", d) for d in _DIGITS[1:]] + [("button", "Zero")]
                + [("button", o) for o in _OPS] + [("button", "Equals"), ("button", "Clear")] + _CHROME)

    def _feed(self, ch):
        if ch == "=":
            try:
                value = eval(self.expr, {"__builtins__": {}}) if re.fullmatch(r"[\d+\-*/. ]+", self.expr) else None
            except Exception:  # noqa: BLE001
                value = None
            self.display = "Error" if value is None else f"{value:g}"
            self.expr = "" if value is None else self.display
        elif ch in "+-*/":
            self.expr += ch
        elif ch.isdigit():
            self.expr += ch
            self.display = re.split(r"[+\-*/]", self.expr)[-1]

    def press(self, name):
        if name in _DIGITS:
            self._feed(str(_DIGITS.index(name)))
        elif name in _OPS:
            self._feed(_OPS[name])
        elif name == "Equals":
            self._feed("=")
        elif name == "Clear":
            self.expr, self.display = "", "0"
        elif name == "Close":
            self.close()
        else:
            return f"{name} is not a button"
        return ""

    def type(self, name, text):
        for ch in text.replace("x", "*").replace("×", "*").replace("\n", "="):
            self._feed(ch)
        return ""

    def key(self, keys):
        if keys == "enter":
            self._feed("=")
        elif keys in list("0123456789+-*/="):
            self._feed(keys)
        return ""


_PAGES = {
    "System": ["Display", "Sound", "Notifications", "Power"],
    "Bluetooth & devices": ["Bluetooth", "Printers & scanners", "Mouse", "Touchpad"],
    "Network & internet": ["Wi-Fi", "VPN", "Airplane mode"],
    "Personalization": ["Background", "Dark mode", "Themes"],
    "Apps": ["Installed apps", "Default apps"],
    "Accounts": ["Your info", "Sign-in options"],
}
_TOGGLES = {"Bluetooth", "Dark mode", "Wi-Fi", "Airplane mode"}


class SettingsApp(App):
    exe = "SystemSettings.exe"

    def __init__(self, desk):
        super().__init__(desk)
        self.page, self.sub, self.search = "", "", ""

    @property
    def title(self):
        return "Settings" + (f" - {self.page}" if self.page else "") + (f" - {self.sub}" if self.sub else "")

    def elements(self):
        out = [("edit", "Find a setting", self.search)] + [("list item", p) for p in _PAGES]
        for item in _PAGES.get(self.page, []):
            if item in _TOGGLES:
                out.append(("checkbox", item, "on" if self.desk.toggles.get(item) else "off"))
            else:
                out.append(("button", item))
        return out + _CHROME

    def press(self, name):
        if name in _PAGES:
            self.page, self.sub = name, ""
        elif name in _TOGGLES and name in _PAGES.get(self.page, []):
            self.desk.toggles[name] = not self.desk.toggles.get(name)
        elif name in _PAGES.get(self.page, []):
            self.sub = name
        elif name == "Close":
            self.close()
        return ""

    def type(self, name, text):
        self.search = text.rstrip("\n")
        if text.endswith("\n"):
            self.key("enter")
        return ""

    def key(self, keys):
        if keys == "enter" and self.search:
            for page, items in _PAGES.items():
                for item in items:
                    if self.search.lower() in item.lower():
                        self.page, self.sub = page, item
        return ""


class Browser(App):
    exe = "msedge.exe"

    def __init__(self, desk, url=""):
        super().__init__(desk)
        self.url, self.bar = url, url

    @property
    def title(self):
        return f"{self.url or 'New tab'} - Microsoft Edge"

    def elements(self):
        out = [("button", "Back"), ("button", "Refresh"), ("edit", "Address and search bar", self.bar, not self.url)]
        if "search" in self.url:
            out += [("link", "First result"), ("link", "Second result")]
        return out + [("button", "New tab")] + _CHROME

    def press(self, name):
        if name == "Close":
            self.close()
        return ""

    def type(self, name, text):
        self.bar = text.rstrip("\n")
        if text.endswith("\n"):
            self.key("enter")
        return ""

    def key(self, keys):
        if keys == "enter" and self.bar:
            bar = self.bar
            self.url = bar if re.match(r"^(https?://)?[\w-]+(\.[\w-]+)+", bar) else "https://www.bing.com/search?q=" + bar.replace(" ", "+")
        return ""


class Mail(App):
    exe = "olk.exe"

    def __init__(self, desk, composing=False):
        super().__init__(desk)
        self.composing, self.to, self.subject, self.body = composing, "", "", ""

    @property
    def title(self):
        return ("New mail" if self.composing else "Inbox") + " - Outlook"

    def elements(self):
        if not self.composing:
            return [("button", "New mail"), ("list item", "Weekly report from Priya"), ("list item", "Invoice 1042")] + _CHROME
        return [("edit", "To", self.to), ("edit", "Subject", self.subject), ("document", "Message body", self.body),
                ("button", "Send"), ("button", "Discard"), ("button", "Attach file")] + _CHROME

    def press(self, name):
        if name == "New mail":
            self.composing = True
        elif name == "Send" and self.composing:
            self.desk.sent.append({"to": self.to, "subject": self.subject, "body": self.body})
            self.composing = False
        elif name == "Discard":
            self.composing = False
        elif name == "Close":
            self.close()
        return ""

    def type(self, name, text):
        if not self.composing:
            return "there is nowhere to type"
        field = {"To": "to", "Subject": "subject"}.get(name or "", "body")
        setattr(self, field, text if field != "body" else self.body + text)
        return ""


class Explorer(App):
    exe = "explorer.exe"

    def __init__(self, desk, folder="Documents"):
        super().__init__(desk)
        self.folder, self.selected = folder, ""

    @property
    def title(self):
        return f"{self.folder} - File Explorer"

    def elements(self):
        out = [("button", "New folder"), ("button", "Rename"), ("button", "Delete"), ("edit", "Search")]
        out += [("list item", f, "selected" if f == self.selected else "") for f in self.desk.folders[self.folder]]
        return out + _CHROME

    def press(self, name):
        items = self.desk.folders[self.folder]
        if name in items:
            self.selected = name
        elif name == "Delete" and self.selected:
            items.remove(self.selected)
            self.desk.deleted.append(self.selected)
            self.selected = ""
        elif name == "Rename" and self.selected:
            def rename(new, old=self.selected):
                items[items.index(old)] = new
                self.selected = new
            self.desk.windows.append(Dialog(self.desk, "Rename", "New name", self.selected, "OK", rename))
        elif name == "New folder":
            self.desk.windows.append(Dialog(self.desk, "New folder", "Folder name", "New folder", "Create", items.append))
        elif name == "Close":
            self.close()
        return ""

    def key(self, keys):
        if keys == "delete":
            return self.press("Delete")
        if keys == "f2":
            return self.press("Rename")
        return ""


_APPS = {
    "notepad": Notepad, "calculator": Calculator, "calc": Calculator, "settings": SettingsApp,
    "microsoft edge": Browser, "edge": Browser, "browser": Browser, "chrome": Browser, "google chrome": Browser,
    "mail": Mail, "outlook": Mail, "email": Mail, "file explorer": Explorer, "explorer": Explorer,
    "documents": Explorer, "downloads": Explorer, "files": Explorer,
}


class SimDesktop:
    """Implements the agent's Computer interface over the simulated apps."""

    name = "Simulated PC"

    def __init__(self) -> None:
        self.windows: list[App] = [Desktop(self)]
        self.clipboard, self.search_typed = "", ""
        self.files: dict[str, str] = {}
        self.folders = {"Documents": ["report.docx", "photo.png", "notes.txt"], "Downloads": ["setup.exe"]}
        self.sent: list[dict] = []
        self.deleted: list[str] = []
        self.printed: list[str] = []
        self.toggles = {"Bluetooth": True, "Wi-Fi": True, "Dark mode": False}
        self.volume, self.maximized, self.scrolled = 5, False, 0
        self.log: list[dict] = []

    @property
    def active(self) -> App:
        return self.windows[-1]

    def start(self, app: str, **kw: Any) -> App:
        window = _APPS[app](self, **kw)
        self.windows.append(window)
        return window

    def open(self, target: str) -> str:
        key = target.lower().strip()
        if re.match(r"^(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?$", key):
            self.windows.append(Browser(self, target if key.startswith("http") else "https://" + target))
            return ""
        key = re.sub(r"\s+(app|folder)$", "", key)
        if key.endswith(" settings"):  # Windows search opens the matching Settings page
            topic = key[: -len(" settings")]
            for page, items in _PAGES.items():
                for item in [page, *items]:
                    if topic in item.lower():
                        self.open("settings")
                        self.active.page, self.active.sub = page, "" if item == page else item
                        return ""
        if key not in _APPS:
            return f"nothing named {target} was found"
        existing = next((w for w in self.windows if isinstance(w, _APPS[key])), None)
        if existing and not isinstance(existing, Explorer):
            self.windows.remove(existing)
            self.windows.append(existing)
        elif key in ("documents", "downloads"):
            self.windows.append(Explorer(self, key.title()))
        else:
            self.windows.append(_APPS[key](self))
        return ""

    def screen_dict(self) -> dict:
        elements = []
        for i, e in enumerate(self.active.elements(), 1):
            role, name, value, focused = (list(e) + ["", False])[:4]
            elements.append({"id": i, "role": role, "name": name, "value": value, "enabled": True, "focused": bool(focused)})
        return {"window": self.active.title, "app": self.active.exe, "elements": elements}

    async def observe(self) -> Screen:
        return Screen.from_wire(self.screen_dict())

    async def execute(self, command: dict) -> tuple[bool, str, Screen | None]:
        self.log.append(command)
        app, kind = self.active, command["kind"]
        by_id = {e["id"]: e for e in self.screen_dict()["elements"]}
        error = ""
        if kind == "press":
            element = by_id.get(command["element"])
            error = app.press(element["name"]) if element else "that control is gone"
        elif kind == "type":
            element = by_id.get(command["element"]) if command.get("element") else None
            error = app.type(element["name"] if element else None, command["text"])
        elif kind == "key":
            keys = command["keys"]
            if keys == "alt+f4":
                app.close()
            elif keys == "volume_up":
                self.volume += 1
            elif keys == "volume_down":
                self.volume -= 1
            elif keys == "win+up":
                self.maximized = True
            elif keys == "win+i":
                self.open("settings")
            elif keys == "win+e":
                self.open("file explorer")
            else:
                error = app.key(keys)
        elif kind == "open":
            error = self.open(command["target"])
        elif kind == "scroll":
            self.scrolled += 1 if command["direction"] == "down" else -1
        return (not error, error, await self.observe())

    # --- helpers for checks ---
    def window(self, cls: type) -> Any:
        return next((w for w in reversed(self.windows) if isinstance(w, cls)), None)

    def query(self) -> str:
        browser = self.window(Browser)
        return unquote_plus(browser.url).lower() if browser else ""
