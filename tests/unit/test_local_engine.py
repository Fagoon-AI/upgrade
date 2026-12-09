"""Built-in local models (src/llms/local_engine.py), with a fake llama.cpp."""
import json
import sys
import types

import pytest

import src.core.settings as settings_module
from src.llms import local_engine
from src.llms.ollama_llm import OllamaLLM
from src.schemas.llm import BaseLLMConfig


class FakeLlama:
    loaded: list = []  # noqa: RUF012

    def __init__(self, model_path, n_ctx, n_threads, embedding, verbose):
        FakeLlama.loaded.append((model_path, n_ctx, embedding))

    def create_chat_completion(self, messages, stream=False, **params):
        assert all(set(m) == {"role", "content"} for m in messages)
        if stream:
            return iter([{"choices": [{"delta": {"role": "assistant"}}]},
                         {"choices": [{"delta": {"content": "Par"}}]},
                         {"choices": [{"delta": {"content": "is."}}]}])
        return {"choices": [{"message": {"content": f"echo {messages[-1]['content']}"}}]}

    def embed(self, text):
        return [[1.0, 2.0], [3.0, 4.0]]  # per-token vectors: averaged to [2.0, 3.0]


@pytest.fixture
def models(tmp_path, monkeypatch):
    (tmp_path / "models.json").write_text(json.dumps({
        "qwen2.5:1.5b": {"file": "qwen.gguf", "n_ctx": 4096},
        "nomic-embed-text": {"file": "nomic.gguf", "embedding": True},
    }))
    # conftest makes a fresh settings object for each test.
    monkeypatch.setattr(settings_module.system_setting, "LOCAL_MODELS_DIR", str(tmp_path), raising=False)
    monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(Llama=FakeLlama))
    monkeypatch.setattr(local_engine, "_backends_loaded", True)
    monkeypatch.setattr(local_engine, "_models", {})
    monkeypatch.setattr(local_engine, "_model_locks", {})
    FakeLlama.loaded = []
    return tmp_path


def test_serves_only_models_in_the_manifest(models, monkeypatch):
    assert local_engine.serves("qwen2.5:1.5b")
    assert local_engine.serves("nomic-embed-text:latest")
    assert not local_engine.serves("llama3.2:latest")
    monkeypatch.setattr(settings_module.system_setting, "LOCAL_MODELS_DIR", None, raising=False)
    monkeypatch.delenv("LOCAL_MODELS_DIR", raising=False)
    assert not local_engine.serves("qwen2.5:1.5b")


@pytest.mark.asyncio
async def test_ollama_provider_uses_the_built_in_model(models):
    llm = OllamaLLM(BaseLLMConfig(provider="ollama", model="qwen2.5:1.5b"))
    msgs = [{"role": "system", "content": "Be brief."},
            {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {}}]}]
    assert await llm.generate(msgs) == "echo hi"
    parts = [p async for p in await llm.generate(msgs, is_stream=True)]
    assert parts == ["Par", "is."]
    # Loaded once, from the models folder, with the manifest's context size.
    assert FakeLlama.loaded == [(str(models / "qwen.gguf"), 4096, False)]


@pytest.mark.asyncio
async def test_built_in_embeddings_are_pooled_and_padded(models):
    llm = OllamaLLM(BaseLLMConfig(provider="ollama", model="nomic-embed-text"))
    vec = await llm.get_embeddings("hello")
    assert vec[:2] == [2.0, 3.0] and len(vec) == 1536 and set(vec[2:]) == {0.0}


@pytest.mark.asyncio
async def test_stream_errors_reach_the_caller(models, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("model file is damaged")

    monkeypatch.setattr(FakeLlama, "create_chat_completion", broken)
    llm = OllamaLLM(BaseLLMConfig(provider="ollama", model="qwen2.5:1.5b"))
    with pytest.raises(RuntimeError, match="damaged"):
        [p async for p in await llm.generate([{"role": "user", "content": "hi"}], is_stream=True)]
