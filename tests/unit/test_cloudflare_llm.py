"""Cloudflare Workers AI provider: credentials parsing and the HTTP request it sends."""
import json

import httpx
import openai
import pytest

import src.llms.cloudflare_llm as cf
from src.schemas.llm import BaseLLMConfig
from src.services.llm import LLMService


@pytest.fixture
def no_cf_settings(monkeypatch):
    monkeypatch.setattr(cf.system_setting, "CLOUDFLARE_ACCOUNT_ID", None, raising=False)
    monkeypatch.setattr(cf.system_setting, "CLOUDFLARE_API_TOKEN", None, raising=False)


@pytest.fixture
def captured(monkeypatch):
    """Route the provider's OpenAI client through a mock transport and record requests."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "hello from workers ai"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    def client_factory(**kwargs):
        return openai.AsyncClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kwargs)

    monkeypatch.setattr(cf, "AsyncClient", client_factory)
    return requests


def test_parse_account_and_token_from_api_key(no_cf_settings):
    assert cf.parse_cloudflare_credentials(" acc123 : tok456 ") == ("acc123", "tok456")


def test_parse_token_with_account_from_settings(monkeypatch):
    monkeypatch.setattr(cf.system_setting, "CLOUDFLARE_ACCOUNT_ID", "acc-env", raising=False)
    assert cf.parse_cloudflare_credentials("tok") == ("acc-env", "tok")


def test_parse_everything_from_settings(monkeypatch):
    monkeypatch.setattr(cf.system_setting, "CLOUDFLARE_ACCOUNT_ID", "acc-env", raising=False)
    monkeypatch.setattr(cf.system_setting, "CLOUDFLARE_API_TOKEN", "tok-env", raising=False)
    assert cf.parse_cloudflare_credentials(None) == ("acc-env", "tok-env")


def test_missing_account_id_is_a_clear_error(no_cf_settings):
    with pytest.raises(ValueError, match="account ID"):
        cf.parse_cloudflare_credentials("token-only")


@pytest.mark.asyncio
async def test_chat_request_goes_to_workers_ai(no_cf_settings, captured):
    service = LLMService(BaseLLMConfig(
        provider="cloudflare", model="@cf/meta/llama-3.1-8b-instruct", api_key="acc123:tok456",
    ))
    assert service.config.provider == "cloudflare"  # no fallback to another provider

    reply = await service.chat_completion(user_query="hi")

    assert reply == "hello from workers ai"
    (req,) = captured
    assert str(req.url) == "https://api.cloudflare.com/client/v4/accounts/acc123/ai/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer tok456"
    body = json.loads(req.content)
    assert body["model"] == "@cf/meta/llama-3.1-8b-instruct"
    assert body["messages"][-1] == {"role": "user", "content": "hi"}


@pytest.mark.asyncio
async def test_generic_model_name_uses_default_model(no_cf_settings, captured):
    service = LLMService(BaseLLMConfig(provider="cloudflare", model="cloudflare", api_key="a:t"))
    await service.chat_completion(user_query="hi")
    assert json.loads(captured[0].content)["model"] == cf.DEFAULT_CLOUDFLARE_MODEL
