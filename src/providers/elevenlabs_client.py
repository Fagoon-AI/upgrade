"""ElevenLabs SDK clients.

The SDK takes about a second to import, so it is loaded the first time a client
is needed, not when the server starts."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from src.core.settings import system_setting

if TYPE_CHECKING:
    from elevenlabs.client import ElevenLabs, AsyncElevenLabs


def aget_client(api_key: Optional[str] = None) -> AsyncElevenLabs:
    from elevenlabs.client import AsyncElevenLabs

    return AsyncElevenLabs(api_key=api_key or system_setting.ELEVENLABS_API_KEY)


def get_client(api_key: Optional[str] = None) -> ElevenLabs:
    from elevenlabs.client import ElevenLabs

    return ElevenLabs(api_key=api_key or system_setting.ELEVENLABS_API_KEY)
