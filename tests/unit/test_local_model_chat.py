"""Chat with a local model (Ollama): plain-text stream chunks and nested tool lists."""
import json
from types import SimpleNamespace

import pytest

import src.services.agents.llm_tasks as llm_tasks
import src.services.query_analyzer as qa


def test_chunk_text_accepts_plain_strings_and_openai_chunks():
    openai_chunk = SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])
    assert llm_tasks._chunk_text("hello") == "hello"
    assert llm_tasks._chunk_text(openai_chunk) == "hi"
    assert llm_tasks._chunk_text(SimpleNamespace(choices=[])) is None


@pytest.mark.asyncio
async def test_general_response_streams_text_chunks(monkeypatch):
    class FakeService:
        def __init__(self, config):
            pass

        async def chat_completion(self, **kwargs):
            async def gen():
                for part in ("The capital ", "is Paris."):
                    yield part
            return gen()

    monkeypatch.setattr(llm_tasks, "LLMService", FakeService)
    from src.schemas.llm import BaseLLMConfig

    out = [c async for c in llm_tasks.generate_general_response(
        messages=[{"role": "user", "content": "hi"}],
        llm_config=BaseLLMConfig(provider="ollama", model="qwen2.5:1.5b"),
    )]
    assert "".join(out) == "The capital is Paris."


@pytest.mark.asyncio
async def test_tool_selection_accepts_nested_list(monkeypatch):
    class FakeService:
        def __init__(self, config):
            pass

        async def chat_completion(self, **kwargs):
            return json.dumps([["general"]])

    async def no_key(**kwargs):
        return None

    monkeypatch.setattr(qa, "LLMService", FakeService)
    import src.services.api_key_resolver as resolver
    monkeypatch.setattr(resolver, "resolve_api_key", no_key)
    tools = await qa.analyze_and_select_tools([{"role": "user", "content": "hi"}], False)
    assert tools == ["general"]
