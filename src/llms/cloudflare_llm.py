"""Cloudflare Workers AI, through its OpenAI-compatible endpoint.

Workers AI has a free daily allowance on the Workers Free plan. Requests go to
https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1, authenticated
with a Cloudflare API token that has the Workers AI permissions.

The credential can be given either way:
- in the model's API key field as "<ACCOUNT_ID>:<API_TOKEN>", or
- as just the API token, with CLOUDFLARE_ACCOUNT_ID set in the environment.
With no API key at all, CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are used.
"""
from typing import List, Tuple

from openai import AsyncClient

from src.core.settings import system_setting
from src.llms.openai_llm import OpenAILLM

DEFAULT_CLOUDFLARE_MODEL = "@cf/meta/llama-3.1-8b-instruct"
CLOUDFLARE_API_BASE = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"


def parse_cloudflare_credentials(api_key: str | None) -> Tuple[str, str]:
    """Return (account_id, api_token) from the model's API key and the settings."""
    account_id = system_setting.CLOUDFLARE_ACCOUNT_ID or ""
    token = (api_key or "").strip() or (system_setting.CLOUDFLARE_API_TOKEN or "")
    if ":" in token:
        account_id, token = (part.strip() for part in token.split(":", 1))
    if not account_id or not token:
        raise ValueError(
            "Cloudflare Workers AI needs an account ID and an API token: enter "
            "'<ACCOUNT_ID>:<API_TOKEN>' as the API key, or set CLOUDFLARE_ACCOUNT_ID "
            "and CLOUDFLARE_API_TOKEN."
        )
    return account_id, token


class CloudflareLLM(OpenAILLM):
    @property
    def client(self) -> AsyncClient:
        if self._client is None:
            account_id, token = parse_cloudflare_credentials(self.config.api_key)
            self._client = AsyncClient(
                api_key=token,
                base_url=CLOUDFLARE_API_BASE.format(account_id=account_id),
            )
        return self._client

    async def generate(self, messages, is_stream: bool = False, tools=None, **kwargs):
        if not self.config.model or self.config.model.lower() in ("cloudflare", "workers-ai"):
            self.config.model = DEFAULT_CLOUDFLARE_MODEL
        return await super().generate(messages, is_stream=is_stream, tools=tools, **kwargs)

    async def get_embeddings(self, text: str) -> List[float]:
        raise NotImplementedError(
            "Embeddings are not supported for Cloudflare Workers AI in Upgrade yet: "
            "the knowledge base expects 1536-dimension vectors."
        )
