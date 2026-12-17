"""Who the assistant is, for one user: its name, its voice, how it talks.

The profile is what makes Live feel like one assistant rather than a feature:
the name is also the wake word ("Hey Nova"), and the model is told who it is
and who it is talking to. See protocol.py for the fields.

Kept in DATA_DIR/live_profiles.json, by hub (in the desktop app: one, for the
machine). Without DATA_DIR it lasts as long as the process.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from loguru import logger

from . import speech

DEFAULT: dict[str, Any] = {
    "assistant": "Upgrade", "user": "", "persona": "", "voice": "",
    "wake": True, "greeting": True, "onboarded": False,
}
NAME_MAX, USER_MAX, PERSONA_MAX = 24, 40, 500
GREETINGS = ("hey", "hi", "ok", "okay", "hello")

_memory: dict[str, dict[str, Any]] = {}


class ProfileError(ValueError):
    """A change that cannot be saved; the message is for the user."""


def _file() -> Path | None:
    data = os.environ.get("DATA_DIR")
    return Path(data) / "live_profiles.json" if data else None


def _read_all() -> dict[str, dict[str, Any]]:
    path = _file()
    if path is None:
        return _memory
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _text(value: Any, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{what} must be text.")
    # No control characters (a name is spoken and shown, and goes into a prompt).
    value = "".join(c for c in value if unicodedata.category(c)[0] != "C" or c in "\n")
    value = " ".join(value.split()) if what != "The persona" else value.strip()
    if len(value) > limit:
        raise ProfileError(f"{what} can be at most {limit} characters.")
    return value


def clean(changes: dict[str, Any]) -> dict[str, Any]:
    """The valid part of a change, ready to merge. Raises ProfileError for a
    value that cannot be used; unknown fields are dropped."""
    out: dict[str, Any] = {}
    if "assistant" in changes:
        name = _text(changes["assistant"], NAME_MAX, "The assistant's name")
        if not name or not any(c.isalpha() for c in name):
            raise ProfileError("The assistant needs a name with at least one letter.")
        if not re.fullmatch(r"[\w '\-.]+", name):
            raise ProfileError("The assistant's name can have letters, numbers, spaces, hyphens and apostrophes.")
        out["assistant"] = name
    if "user" in changes:
        out["user"] = _text(changes["user"], USER_MAX, "Your name")
    if "persona" in changes:
        out["persona"] = _text(changes["persona"], PERSONA_MAX, "The persona")
    if "voice" in changes:
        voice = changes["voice"]
        installed = [v["id"] for v in speech.voices()]
        if not isinstance(voice, str) or (installed and voice not in installed):
            raise ProfileError("That voice is not installed.")
        out["voice"] = voice
    for key in ("wake", "greeting", "onboarded"):
        if key in changes:
            if not isinstance(changes[key], bool):
                raise ProfileError(f"{key} must be true or false.")
            out[key] = changes[key]
    return out


def load(key: str) -> dict[str, Any]:
    """The profile of a hub, with every field present and a voice that is installed."""
    saved = _read_all().get(key)
    profile = dict(DEFAULT)
    if isinstance(saved, dict):
        for name, default in DEFAULT.items():
            if isinstance(saved.get(name), type(default)):
                profile[name] = saved[name]
    installed = [v["id"] for v in speech.voices()]
    if profile["voice"] not in installed:
        profile["voice"] = installed[0] if installed else ""
    return profile


def save(key: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Merge a change into a hub's profile and return the whole profile."""
    valid = clean(changes)
    everything = _read_all()
    current = everything.get(key) if isinstance(everything.get(key), dict) else {}
    everything[key] = {**current, **valid}
    path = _file()
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(everything, indent=2, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
        except OSError as e:
            logger.warning(f"Live: the profile was not saved: {e}")
    return load(key)


def wake_phrases(name: str) -> list[str]:
    """What wakes an assistant of this name: "hey nova", "okay nova", ..."""
    name = " ".join(name.lower().split())
    return [f"{greeting} {name}" for greeting in GREETINGS] if name else []


def introduction(profile: dict[str, Any]) -> str:
    """The lines of the system prompt that say who the assistant is."""
    lines = [f"Your name is {profile['assistant']}. You are the user's personal assistant inside Upgrade."]
    if profile.get("user"):
        lines.append(f"The user's name is {profile['user']}.")
    lines.append("What you say is spoken aloud: keep it to one or two short sentences, in plain words.")
    if profile.get("persona"):
        lines.append(f"How the user wants you to talk: {profile['persona']}")
    return " ".join(lines)


def greeting(profile: dict[str, Any], hour: int | None = None) -> str:
    """What the assistant says to the day's first visitor."""
    if hour is None:
        hello = "Hello"
    else:
        hello = "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 18 else "Good evening"
    who = f", {profile['user']}" if profile.get("user") else ""
    return f"{hello}{who}. I'm here when you need me."


_GREETED = "_greeted"  # in the profiles file: hub -> the day it was last greeted


def greeted_today(key: str) -> bool:
    days = _read_all().get(_GREETED)
    return isinstance(days, dict) and days.get(key) == datetime.date.today().isoformat()


def mark_greeted(key: str) -> None:
    everything = _read_all()
    days = everything.get(_GREETED) if isinstance(everything.get(_GREETED), dict) else {}
    everything[_GREETED] = {**days, key: datetime.date.today().isoformat()}
    path = _file()
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(everything, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            logger.debug(f"Live: could not note the greeting: {e}")
