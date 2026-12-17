"""The model behind Live: any provider Upgrade knows, or a model that runs on
this machine.

A local model is "small": it is held to a grammar and gives one command per
turn. Any other model gets the same prompt, may give a few commands at once
and may call tools.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from loguru import logger

from src.llms import local_engine


class Brain(Protocol):
    provider: str
    name: str
    small: bool

    async def complete(self, messages: list[dict[str, str]], *, grammar: str | None = None, max_tokens: int = 160) -> str: ...


class LocalBrain:
    """A model run by the built-in engine (src/llms/local_engine.py)."""

    provider, small = "ollama", True

    def __init__(self, name: str) -> None:
        self.name = name

    async def complete(self, messages: list[dict[str, str]], *, grammar: str | None = None, max_tokens: int = 160) -> str:
        from .prompt import looks_broken

        reply = await local_engine.chat(self.name, messages, temperature=0.0, max_tokens=max_tokens, grammar=grammar)
        if looks_broken(reply):
            # Seen once on a slow start: noise where a sentence should be. A
            # clean context gives the answer; the agent refuses a second noise.
            logger.warning(f"Live: {self.name} answered with noise; asking again on a clean context")
            await local_engine.forget(self.name)
            reply = await local_engine.chat(self.name, messages, temperature=0.0, max_tokens=max_tokens, grammar=grammar)
        return reply


class ProviderBrain:
    """A model reached through Upgrade's LLM service (OpenAI, Anthropic, Gemini, Groq, an Ollama server...)."""

    small = False

    def __init__(self, provider: str, name: str, api_key: str | None) -> None:
        self.provider, self.name, self._api_key = provider, name, api_key
        self._service: Any = None

    async def complete(self, messages: list[dict[str, str]], *, grammar: str | None = None, max_tokens: int = 160) -> str:
        if self._service is None:
            from src.schemas.llm import BaseLLMConfig
            from src.services.llm import LLMService

            self._service = LLMService(BaseLLMConfig(
                model=self.name, provider=self.provider, api_key=self._api_key,  # type: ignore[arg-type]
                temperature=0.0, top_p=1.0, max_tokens=max(max_tokens, 400),
                effort="low",  # a spoken assistant answers quickly; providers without the setting ignore it
            ))
        reply = await self._service.chat_completion(conversations=messages)
        if isinstance(reply, dict):
            reply = reply.get("content") or ""
        return str(reply or "")


def default_model() -> dict[str, str]:
    """The model Live uses until the user picks one: the local model marked
    "live" in models.json, else the app's fallback model."""
    for key, entry in local_engine._manifest().items():
        if entry.get("live") and not entry.get("embedding"):
            return {"provider": "ollama", "name": key}
    from src.core.settings import system_setting

    return {"provider": system_setting.FALLBACK_MODEL_PROVIDER, "name": system_setting.FALLBACK_MODEL_NAME}


async def brain_for(model: dict[str, str] | None, user_id: str | None) -> Brain:
    model = model if model and model.get("provider") and model.get("name") else default_model()
    provider, name = model["provider"].lower(), model["name"]
    if provider == "ollama" and local_engine.serves(name):
        return LocalBrain(name)
    api_key = None
    if provider != "ollama" and user_id:
        from src.services.api_key_resolver import resolve_api_key

        try:
            api_key = await resolve_api_key(uuid.UUID(str(user_id)), provider, "chat")
        except Exception as e:  # noqa: BLE001 - no key of the user's own: the service falls back
            logger.info(f"Live: no {provider} key for this user ({e})")
    return ProviderBrain(provider, name, api_key)


async def warm(brain: Brain, intro: str = "") -> None:
    """Run the fixed part of the prompt through a local model once, so the
    first request does not wait for it. `intro` must be the one requests use
    (it opens the prompt): with another, nothing of this is reused."""
    if not brain.small:
        return
    from . import prompt

    try:
        await brain.complete(prompt.messages("hello", None, [], intro=intro), grammar=prompt.grammar(None), max_tokens=1)
    except Exception as e:  # noqa: BLE001 - warming is only a head start
        logger.info(f"Live: could not warm {brain.name}: {e}")
