"""Anthropic SDK clients.

The SDK takes about a second to import, so it is loaded the first time a client
is needed, not when the server starts."""
from __future__ import annotations

from typing import TYPE_CHECKING

from src.core.settings import system_setting
from src.providers import shared_async_client

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic, Anthropic
    from anthropic.types.message import Message as AnthropicChatCompletion


def get_client(api_key: str | None = None) -> Anthropic:
    from anthropic import Anthropic

    return Anthropic(
        api_key=api_key or system_setting.ANTHROPIC_API_KEY,
    )


def aget_client(api_key: str | None = None) -> AsyncAnthropic:
    from anthropic import AsyncAnthropic

    key = api_key or system_setting.ANTHROPIC_API_KEY
    return shared_async_client("anthropic", key, lambda: AsyncAnthropic(api_key=key))
