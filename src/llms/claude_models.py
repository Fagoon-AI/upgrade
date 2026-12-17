"""What each Claude model accepts.

One place for the rules, so chat, agents, workflows and Live all send a request
the model will take. Claude's request surface changed across versions:

- sampling settings (temperature, top_p, top_k) are rejected by current models,
  and by every model on the API version the current SDK speaks: never sent;
- thinking is on by default on the 5.x models and cannot be switched off on
  some, and the old ``budget_tokens`` form is rejected by all but the oldest:
  the 4.6 to 4.8 models are asked to think when they judge it useful, older
  ones only when a caller asks, each in the form the model takes;
- every request needs ``max_tokens``, and it counts the model's thinking as
  well as its answer;
- forcing a tool call is rejected by the newest models: never sent.

Model ids follow ``claude-<tier>-<major>-<minor>`` (``claude-opus-5-5``); the
3.x generation put the version first (``claude-3-5-sonnet-20241022``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

TIERS = ("fable", "mythos", "opus", "sonnet", "haiku")
DEFAULT = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORTS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class ClaudeModel:
    id: str
    name: str
    note: str
    input_price: float  # USD for a million tokens
    output_price: float
    max_output: int = 128_000


# The models offered in pickers, best default first. Any other id a user types
# still works: the rules below go by the id's tier and version.
CATALOG: tuple[ClaudeModel, ...] = (
    ClaudeModel("claude-opus-5-5", "Claude Opus 5.5", "Recommended: the most capable Opus", 4.0, 20.0),
    ClaudeModel("claude-sonnet-5-5", "Claude Sonnet 5.5", "Fast and capable for everyday work", 2.0, 10.0),
    ClaudeModel("claude-haiku-5-5", "Claude Haiku 5.5", "Fastest and cheapest", 0.10, 0.50),
    ClaudeModel("claude-fable-5-2", "Claude Fable 5.2", "The most capable model, for the hardest work", 8.0, 40.0),
    ClaudeModel("claude-opus-5", "Claude Opus 5", "Previous Opus", 5.0, 25.0),
    ClaudeModel("claude-opus-4-8", "Claude Opus 4.8", "Older Opus", 5.0, 25.0),
    ClaudeModel("claude-sonnet-5", "Claude Sonnet 5", "Previous Sonnet", 2.0, 10.0),
    ClaudeModel("claude-sonnet-4-6", "Claude Sonnet 4.6", "Older Sonnet", 3.0, 15.0),
    ClaudeModel("claude-haiku-4-5", "Claude Haiku 4.5", "Older Haiku", 1.0, 5.0, max_output=64_000),
)
_BY_ID = {m.id: m for m in CATALOG}

# What people type for "the current one".
_ALIASES = {
    "claude": DEFAULT, "anthropic": DEFAULT, "opus": "claude-opus-5-5", "claude-opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5", "claude-sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5", "claude-haiku": "claude-haiku-5-5",
    "fable": "claude-fable-5-2", "claude-fable": "claude-fable-5-2",
}
# Retired models keep working by running on the current model of their tier.
_SUCCESSOR = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5"}

_NEW = re.compile(r"^claude-(?P<tier>[a-z]+)-(?P<major>\d)(?:-(?P<minor>\d))?(?:-(?P<date>\d{8}|latest))?$")
_OLD = re.compile(r"^claude-(?P<major>\d)(?:-(?P<minor>\d))?-(?P<tier>[a-z]+)(?:-(?P<date>\d{8}|latest))?$")


def parse(model: str) -> tuple[str, tuple[int, int]] | None:
    """("opus", (5, 5)) for "claude-opus-5-5"; None when the id is not a Claude one."""
    for pattern in (_NEW, _OLD):
        m = pattern.match(model or "")
        if m and m["tier"] in TIERS:
            return m["tier"], (int(m["major"]), int(m["minor"] or 0))
    return None


def is_claude(model: str) -> bool:
    return (model or "").strip().lower().startswith("claude")


# Models with an announced end date stop being sent on that day.
_RETIRES = {("opus", (4, 5)): date(2027, 1, 22)}


def _retired(tier: str, version: tuple[int, int]) -> bool:
    if tier in ("fable", "mythos"):
        return False
    ends = _RETIRES.get((tier, version))
    if ends and date.today() >= ends:
        return True
    if tier == "haiku":
        return version < (4, 5)
    if tier == "sonnet":
        return version < (4, 6)
    return version < (4, 5)  # opus


def resolve(model: str | None) -> tuple[str, str]:
    """The id to send for what the user typed, and a note when it was changed.

    "Claude Opus 5.5" becomes "claude-opus-5-5"; "opus" becomes the current
    Opus; a retired model becomes the current model of its tier, because the
    API no longer serves it; a made-up date suffix on a model that has none
    is dropped."""
    typed = (model or "").strip()
    name = re.sub(r"[\s_.]+", "-", typed.lower()).strip("-")
    if not name:
        return DEFAULT, f"no model was given; using {DEFAULT}"
    if name in _ALIASES:
        return _ALIASES[name], f"'{typed}' means {_ALIASES[name]}"
    if name.split("-")[0] in TIERS:
        name = "claude-" + name
    parsed = parse(name)
    if parsed is None:
        if name.startswith("claude-2") or name.startswith("claude-instant"):
            return DEFAULT, f"{typed} is retired; using {DEFAULT}"
        return name, ("" if name == typed else f"'{typed}' means {name}")
    tier, version = parsed
    if _retired(tier, version):
        return _SUCCESSOR[tier], f"{typed} is retired; using {_SUCCESSOR[tier]}"
    if name not in _BY_ID:
        bare = re.sub(r"-(\d{8}|latest)$", "", name)
        if bare in _BY_ID and bare not in ("claude-haiku-4-5",):
            name = bare  # these ids take no date suffix
    return name, ("" if name == typed else f"'{typed}' means {name}")


def info(model: str) -> ClaudeModel | None:
    return _BY_ID.get(re.sub(r"-(\d{8}|latest)$", "", model))


def max_output(model: str) -> int:
    known = info(model)
    if known:
        return known.max_output
    parsed = parse(model)
    if parsed and parsed[1] >= (4, 6) and parsed[0] != "haiku":
        return 128_000
    if parsed and parsed[0] == "haiku" and parsed[1] >= (5, 5):
        return 128_000
    return 64_000


def thinks_by_default(model: str) -> bool:
    """Whether the model thinks before answering without being asked to."""
    parsed = parse(model)
    return bool(parsed) and (parsed[0] in ("fable", "mythos") or parsed[1] >= (5, 0))


def default_effort(model: str) -> str:
    parsed = parse(model)
    if parsed and parsed[0] in ("opus", "haiku") and parsed[1] >= (5, 5):
        return "medium"
    return "high"


# Room left for thinking at each effort level, on top of the answer.
_THINKING_ROOM = {"low": 2_000, "medium": 6_000, "high": 16_000, "xhigh": 32_000, "max": 64_000}


def thinking_room(model: str, effort: str | None = None) -> int:
    return _THINKING_ROOM[effort if effort in EFFORTS else default_effort(model)]


def max_tokens(model: str, wanted: int | None, effort: str | None = None, thinking: bool | None = None) -> int:
    """max_tokens for a request: the answer the caller asked for (else room
    for a long one), plus room to think when the model thinks.

    The API counts thinking against the same limit as the answer, so a limit
    sized for a short answer would be used up before the first word of it."""
    answer = int(wanted) if wanted and wanted > 0 else 32_000
    if thinks_by_default(model) if thinking is None else thinking:
        answer += thinking_room(model, effort)
    return min(answer, max_output(model))


def effort(model: str, wanted: str | None) -> str | None:
    """The effort level to send, or None when the model takes none (or none
    was asked for). Levels a model lacks fall back to "high"."""
    if not wanted or wanted not in EFFORTS:
        return None
    parsed = parse(model)
    if parsed is None:
        return None
    tier, version = parsed
    if tier in ("fable", "mythos"):
        return wanted
    floor = {"opus": (4, 5), "sonnet": (4, 6), "haiku": (5, 5)}[tier]
    if version < floor:
        return None
    if wanted == "max" and tier == "opus" and version < (4, 6):
        return "high"
    if wanted == "xhigh" and version < ((4, 7) if tier == "opus" else (5, 0)):
        return "high"
    return wanted


def thinking(model: str, asked: bool = False, budget: int = 8_000, limit: int | None = None) -> dict | None:
    """The request's ``thinking`` setting, or None to leave it out.

    The 5.x models think on their own, so nothing is sent. The 4.6 to 4.8
    models are told to think when they judge it useful. Older models think to
    a fixed budget, and only when the caller asked for it."""
    parsed = parse(model)
    if parsed is None:
        return None
    tier, version = parsed
    if tier in ("fable", "mythos") or version >= (5, 0):
        return None  # on by default
    adaptive_from = {"opus": (4, 6), "sonnet": (4, 6), "haiku": (5, 5)}[tier]
    if version >= adaptive_from:
        return {"type": "adaptive"}
    if not asked:
        return None
    budget = max(1024, budget)
    if limit is not None:
        budget = min(budget, limit - 1)
    return {"type": "enabled", "budget_tokens": budget} if budget >= 1024 else None


def takes_fallbacks(model: str) -> bool:
    """Whether a request to this model can name a fallback: these models can
    decline a request on policy grounds, and the API can then answer with
    another model in the same call."""
    parsed = parse(model)
    if parsed is None:
        return False
    tier, version = parsed
    if tier in ("fable", "mythos"):
        return True
    if tier == "opus":
        return version >= (5, 0)
    return tier == "sonnet" and version >= (5, 5)


def price(model: str) -> tuple[float, float]:
    """(input, output) in USD for a million tokens; the tier's current price
    for a model that is not in the catalog."""
    known = info(model)
    if known:
        return known.input_price, known.output_price
    parsed = parse(model)
    tier = parsed[0] if parsed else "opus"
    current = _BY_ID.get(_SUCCESSOR.get(tier, DEFAULT), _BY_ID[DEFAULT])
    return current.input_price, current.output_price


def catalog() -> list[dict[str, str]]:
    return [{"id": m.id, "name": m.name, "note": m.note} for m in CATALOG]
