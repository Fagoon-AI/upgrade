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
    options: list = []  # noqa: RUF012

    def __init__(self, model_path, n_ctx, n_threads, n_threads_batch, embedding, flash_attn, verbose, **options):
        FakeLlama.loaded.append((model_path, n_ctx, embedding))
        FakeLlama.options.append({"n_threads": n_threads, "flash_attn": flash_attn, **options})
        self._n_ctx = n_ctx
        self.metadata = {"tokenizer.chat_template": "{{ messages }}"}
        self.chat_handler = None
        self.seen: list = []

    def n_ctx(self):
        return self._n_ctx

    def tokenize(self, text, add_bos=False, special=True):
        return text.split()  # one token per word

    def create_completion(self, prompt, max_tokens):
        return {"choices": [{"text": "!"}]}

    def create_chat_completion(self, messages, stream=False, **params):
        assert all(set(m) == {"role", "content"} for m in messages)
        self.seen.append((messages, params))
        if stream:
            return iter([{"choices": [{"delta": {"role": "assistant"}}]},
                         {"choices": [{"delta": {"content": "Par"}}]},
                         {"choices": [{"delta": {"content": "is."}}]}])
        return {"choices": [{"message": {"content": f"echo {messages[-1]['content']}"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3}}

    def embed(self, text):
        return [[1.0, 2.0], [3.0, 4.0]]  # per-token vectors: averaged to [2.0, 3.0]


@pytest.fixture
def models(tmp_path, monkeypatch):
    (tmp_path / "models.json").write_text(json.dumps({
        "qwen2.5:1.5b": {"file": "qwen.gguf", "label": "Qwen2.5 1.5B (local)", "n_ctx": 4096},
        "qwen3:0.6b": {"file": "qwen3.gguf", "label": "Qwen3 0.6B (local, fastest)", "n_ctx": 64,
                       "kv_cache": "q8_0", "template_kwargs": {"enable_thinking": False}},
        "nomic-embed-text": {"file": "nomic.gguf", "embedding": True},
    }))
    # conftest makes a fresh settings object for each test.
    monkeypatch.setattr(settings_module.system_setting, "LOCAL_MODELS_DIR", str(tmp_path), raising=False)
    monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(Llama=FakeLlama))
    monkeypatch.setattr(local_engine, "_backends_loaded", True)
    monkeypatch.setattr(local_engine, "_models", {})
    monkeypatch.setattr(local_engine, "_load_locks", {})
    monkeypatch.setattr(local_engine, "_run_locks", {})
    monkeypatch.setattr(local_engine, "_chat_handler", lambda llm, kwargs: ("template", kwargs))
    monkeypatch.setenv("UPGRADE_LLM_THREADS", "3")
    FakeLlama.loaded, FakeLlama.options = [], []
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


def test_chat_models_are_listed_in_manifest_order(models):
    assert local_engine.chat_models() == [
        {"model_id": "qwen2.5:1.5b", "label": "Qwen2.5 1.5B (local)"},
        {"model_id": "qwen3:0.6b", "label": "Qwen3 0.6B (local, fastest)"},
    ]


@pytest.mark.asyncio
async def test_model_options_from_the_manifest(models):
    text, usage = await local_engine.chat_with_usage("qwen3:0.6b", [{"role": "user", "content": "hi"}])
    assert text == "echo hi" and usage == {"input_tokens": 12, "output_tokens": 3}
    llm = local_engine._models["qwen3:0.6b"]
    # 8-bit context cache, flash attention, the thread setting and the template variables.
    assert FakeLlama.options == [{"n_threads": 3, "flash_attn": True, "type_k": 8, "type_v": 8}]
    assert llm.chat_handler == ("template", {"enable_thinking": False})


@pytest.mark.asyncio
async def test_thinking_is_removed_from_answers(models, monkeypatch):
    def answer(self, messages, stream=False, **params):
        if stream:
            parts = ["<thi", "nk>\nLet me think.\n</th", "ink>\n\nHel", "lo!"]
            return iter([{"choices": [{"delta": {"content": p}}]} for p in parts])
        return {"choices": [{"message": {"content": "<think>\nhmm\n</think>\n\nHello!"}}]}

    monkeypatch.setattr(FakeLlama, "create_chat_completion", answer)
    msgs = [{"role": "user", "content": "hi"}]
    assert await local_engine.chat("qwen3:0.6b", msgs) == "Hello!"
    assert "".join([p async for p in local_engine.chat_stream("qwen3:0.6b", msgs)]) == "Hello!"


def test_think_filter_passes_ordinary_text():
    f = local_engine._ThinkFilter()
    assert f.feed("<") == ""  # might be the start of <think>
    assert f.feed("b>bold</b>") == "<b>bold</b>"
    assert f.feed(" more") == " more"
    g = local_engine._ThinkFilter()
    assert g.feed("<th") == "" and g.flush() == "<th"


@pytest.mark.asyncio
async def test_long_conversations_are_cut_to_fit(models):
    # qwen3 has a 64-token context: with max_tokens=8 the prompt may use 40.
    history = [{"role": "system", "content": "be brief"}]
    for i in range(6):
        history += [{"role": "user", "content": f"question {i} " + "word " * 5},
                    {"role": "assistant", "content": f"answer {i} " + "word " * 5}]
    history.append({"role": "user", "content": "last " + "word " * 100})
    await local_engine.chat("qwen3:0.6b", history, max_tokens=8)
    sent, params = local_engine._models["qwen3:0.6b"].seen[-1]
    assert params == {"max_tokens": 8}
    assert sent[0] == {"role": "system", "content": "be brief"}  # system prompt kept
    assert len(sent) == 2 and sent[-1]["content"].startswith("last")  # old turns dropped
    assert "[...]" in sent[-1]["content"]  # the long message keeps its start and end
    assert sum(len(m["content"].split()) + 8 for m in sent) <= 64 - 8 - 16


def test_threads_default_to_physical_cores(monkeypatch):
    monkeypatch.setenv("UPGRADE_LLM_THREADS", "")
    import psutil

    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 4 if not logical else 8)
    assert local_engine._threads() == 4
    monkeypatch.setenv("UPGRADE_LLM_THREADS", "6")
    assert local_engine._threads() == 6


def test_preload_loads_the_marked_models(models, monkeypatch):
    data = json.loads((models / "models.json").read_text())
    data["qwen3:0.6b"]["preload"] = True
    (models / "models.json").write_text(json.dumps(data))
    started = []

    class InlineThread:
        def __init__(self, target, **kwargs):
            started.append(kwargs.get("name"))
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(local_engine.threading, "Thread", InlineThread)
    local_engine.preload()
    assert started == ["local-llm-preload"]
    assert [m[0] for m in FakeLlama.loaded] == [str(models / "qwen3.gguf")]
