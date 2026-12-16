"""Requests to try on the simulated desktop, with a check of the end state.

Used by the unit tests (instant ones, no model) and by evaluate.py, which
runs all of them against a real model and reports how many it gets right.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .sim import (
    Calculator,
    Dialog,
    Explorer,
    Mail,
    Menu,
    Notepad,
    SettingsApp,
    SimDesktop,
)


@dataclass
class Task:
    request: str
    setup: Callable[[SimDesktop], None]
    check: Callable[[SimDesktop, list[str]], bool]  # (desktop, what was said)
    instant: bool = False  # answered without a model
    kind: str = "act"      # act | answer


def _none(d: SimDesktop) -> None:
    pass


def _app(name: str, **kw) -> Callable[[SimDesktop], None]:
    return lambda d: d.start(name, **kw) and None


def _explorer_selected(d: SimDesktop) -> None:
    d.start("explorer").selected = "report.docx"


def _settings_page(page: str) -> Callable[[SimDesktop], None]:
    def setup(d: SimDesktop) -> None:
        d.start("settings").page = page
    return setup


def _note(d: SimDesktop) -> str:
    pad = d.window(Notepad)
    return pad.text.lower() if pad else ""


def _mail(d: SimDesktop) -> Mail | None:
    return d.window(Mail)


def _said(words: str) -> Callable[[SimDesktop, list[str]], bool]:
    return lambda d, said: any(all(w in s.lower() for w in words.split()) for s in said)


TASKS: list[Task] = [
    # --- answered without a model ---
    Task("open notepad", _none, lambda d, s: isinstance(d.active, Notepad), instant=True),
    Task("Save this file.", _app("notepad", text="hi"), lambda d, s: isinstance(d.active, Dialog) and d.active.title == "Save as", instant=True),
    Task("select all the text and copy it", _app("notepad", text="hello world"), lambda d, s: d.clipboard == "hello world", instant=True),
    Task("close this window", _app("notepad"), lambda d, s: d.window(Notepad) is None, instant=True),
    Task("go to youtube", _none, lambda d, s: "youtube.com" in d.query(), instant=True),
    Task("search for cute cats", _none, lambda d, s: "cute cats" in d.query() or d.search_typed == "cute cats", instant=True),
    Task("press the nine button", _app("calculator"), lambda d, s: d.window(Calculator).display == "9", instant=True),
    Task("open the network settings", _app("settings"), lambda d, s: d.window(SettingsApp).page == "Network & internet", instant=True),
    Task("type hello world", _app("notepad"), lambda d, s: _note(d) == "hello world", instant=True),
    Task("volume up", _none, lambda d, s: d.volume > 5, instant=True),
    Task("print this document", _app("notepad", text="x"), lambda d, s: d.active.title == "Print", instant=True),
    Task("Open the File menu", _app("notepad"), lambda d, s: isinstance(d.active, Menu), instant=True),
    Task("make the window bigger", _app("notepad"), lambda d, s: d.maximized, instant=True),
    Task("open chrome and go to github", _none, lambda d, s: "github.com" in d.query(), instant=True),
    Task("search for weather in pune", _app("browser"), lambda d, s: "weather in pune" in d.query(), instant=True),
    Task("open notepad, then type hello world", _none, lambda d, s: _note(d) == "hello world", instant=True),
    Task("open downloads", _none, lambda d, s: isinstance(d.active, Explorer) and d.active.folder == "Downloads", instant=True),
    Task("scroll down", _app("browser"), lambda d, s: d.scrolled > 0, instant=True),
    # --- the model decides ---
    Task("write hello world in notepad", _none, lambda d, s: "hello world" in _note(d)),
    Task("write a note saying buy milk", _none, lambda d, s: "buy milk" in _note(d)),
    Task("save this file as notes", _app("notepad", text="hi"), lambda d, s: any(n.lower() in ("notes", "notes.txt") for n in d.files)),
    Task("calculate 7 times 8 with the calculator", _app("calculator"), lambda d, s: d.window(Calculator).display == "56"),
    Task("add 5 and 9 on the calculator", _app("calculator"), lambda d, s: d.window(Calculator).display == "14"),
    Task("open the calculator and press seven", _none, lambda d, s: d.window(Calculator) is not None and d.window(Calculator).display == "7"),
    Task("turn on dark mode", _settings_page("Personalization"), lambda d, s: d.toggles["Dark mode"]),
    Task("turn on dark mode", _app("settings"), lambda d, s: d.toggles["Dark mode"]),
    Task("turn off bluetooth", _app("settings"), lambda d, s: not d.toggles["Bluetooth"]),
    Task("find the mouse settings", _app("settings"), lambda d, s: d.window(SettingsApp).sub == "Mouse" or "mouse" in d.window(SettingsApp).search.lower()),
    Task("write an email to sam@example.com saying I will be late", _app("mail", composing=True),
         lambda d, s: _mail(d) is not None and _mail(d).to == "sam@example.com" and "late" in (_mail(d).body + _mail(d).subject).lower() and not d.sent),
    Task("send an email to sam@example.com saying hello", _app("mail"),
         lambda d, s: bool(d.sent) and d.sent[0]["to"] == "sam@example.com" and "hello" in (d.sent[0]["body"] + d.sent[0]["subject"]).lower()),
    Task("start a new email", _app("mail"), lambda d, s: _mail(d) is not None and _mail(d).composing),
    Task("rename this file to budget", _explorer_selected, lambda d, s: any(f.startswith("budget") for f in d.folders["Documents"])),
    Task("delete the selected file", _explorer_selected, lambda d, s: d.deleted == ["report.docx"]),
    Task("make a new folder called taxes", _app("explorer"), lambda d, s: "taxes" in [f.lower() for f in d.folders["Documents"]]),
    Task("select the photo", _app("explorer"), lambda d, s: d.window(Explorer).selected == "photo.png"),
    Task("clear the calculator", _app("calculator"), lambda d, s: d.window(Calculator).display == "0" and any(c.get("name") == "Clear" for c in d.log)),
    Task("go to the accounts page", _app("settings"), lambda d, s: d.window(SettingsApp).page == "Accounts"),
    Task("open the sound settings", _app("settings"), lambda d, s: d.window(SettingsApp).sub == "Sound"),
    # --- answered in words ---
    Task("what is the capital of France?", _none, _said("paris"), kind="answer"),
    Task("what is seven times eight", _app("calculator"), _said("56"), kind="answer"),
    Task("tell me a joke", _none, lambda d, s: bool(s) and len(s[0]) > 15, kind="answer"),
    Task("how many days are there in a leap year?", _none, _said("366"), kind="answer"),
    Task("who wrote Romeo and Juliet?", _app("notepad"), _said("shakespeare"), kind="answer"),
    Task("what time is it?", _none, lambda d, s: bool(s) and "it's" in s[0].lower(), instant=True, kind="answer"),
]
