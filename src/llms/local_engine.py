"""Built-in local models: GGUF files run inside the backend process with llama.cpp.

The desktop app uses this instead of an Ollama server. LOCAL_MODELS_DIR points
to a folder with a models.json manifest, for example:

    {
      "qwen2.5:1.5b": {"file": "qwen2.5-1.5b-instruct-q4_k_m.gguf", "label": "Qwen2.5 1.5B",
                       "n_ctx": 8192, "preload": true},
      "qwen3:0.6b": {"file": "Qwen3-0.6B-Q4_K_M.gguf", "label": "Qwen3 0.6B (fast)",
                     "n_ctx": 4096, "kv_cache": "q8_0",
                     "template_kwargs": {"enable_thinking": false}},
      "nomic-embed-text": {"file": "nomic-embed-text-v1.5.Q8_0.gguf", "embedding": true}
    }

Entry fields: file (in LOCAL_MODELS_DIR), label (name shown in the app), n_ctx
(context size in tokens), embedding (an embedding model), preload (load at
startup so the first message doesn't wait for the disk), kv_cache ("q8_0"
halves the memory of the context), template_kwargs (passed to the model's chat
template, e.g. to turn off thinking) and n_threads.

Models in the manifest are served by OllamaLLM through this engine, so model
configs with provider "ollama" keep working with or without an Ollama server.
Needs the llama_cpp package (llama-cpp-python bindings with llama.cpp built
with GGML_BACKEND_DL, which the desktop build bundles).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import functools
import json
import os
import re
import sys
import threading
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from loguru import logger

PROVIDER = "ollama"  # model configs for these models use the Ollama provider name

_lock = threading.Lock()
_backends_loaded = False
_models: dict[str, Any] = {}
_load_locks: dict[str, threading.Lock] = {}
_run_locks: dict[str, threading.Lock] = {}
# One model runs at a time. Each uses every core, so two at once take far
# longer than one after the other (a 1.6 s answer took 28 s next to another
# model's generation), and nothing else may touch a model's context meanwhile.
_RUN = threading.Lock()
# Models run on threads of their own, never on a shared worker thread.
# llama.cpp sets up the processor's AMX matrix registers once per thread and
# relies on them staying set; other native code (ONNX Runtime, which the
# speech models use) resets them when it runs. A model run on a thread that
# speech recognition used in between then computes noise: on an AMX machine
# (recent Xeons) Live answered "%" and strings of fragments until this was
# found. The same goes for any library that uses AMX; a thread of its own is
# what keeps the model's results right.
_worker = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-llm")
_GGML_TYPE_Q8_0 = 8
_THINK = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)


def _models_dir() -> Path | None:
    from src.core.settings import system_setting

    value = system_setting.LOCAL_MODELS_DIR or os.environ.get("LOCAL_MODELS_DIR")
    return Path(value) if value else None


_manifest_cache: tuple[Any, dict[str, dict[str, Any]]] | None = None


def _manifest() -> dict[str, dict[str, Any]]:
    """models.json, read again only when the file changes (it is asked for on
    every chat message and model lookup)."""
    global _manifest_cache
    folder = _models_dir()
    if not folder:
        return {}
    path = folder / "models.json"
    try:
        stat = path.stat()
    except OSError:
        return {}
    stamp = (str(path), stat.st_mtime_ns, stat.st_size)
    if _manifest_cache is not None and _manifest_cache[0] == stamp:
        return _manifest_cache[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.error(f"Local models: cannot read {path}: {e}")
        return {}
    _manifest_cache = (stamp, data)
    return data


def _key(model: str) -> str:
    return model.removesuffix(":latest")


def serves(model: str | None) -> bool:
    """True if `model` is one of the built-in local models."""
    return bool(model) and _key(model) in _manifest()


def chat_models() -> list[dict[str, str]]:
    """The built-in chat models, in manifest order: [{"model_id", "label"}]."""
    return [
        {"model_id": key, "label": entry.get("label") or key}
        for key, entry in _manifest().items()
        if not entry.get("embedding")
    ]


def _threads() -> int:
    """Threads for llama.cpp: one per physical core, like llama.cpp's own default.

    os.cpu_count() counts hyper-threads; using all of them, or only half of
    the cores, makes generation noticeably slower.
    """
    value = os.environ.get("UPGRADE_LLM_THREADS", "")
    if value.isdigit() and int(value) > 0:
        return int(value)
    try:
        import psutil

        cores = psutil.cpu_count(logical=False)
    except Exception:  # noqa: BLE001 - psutil missing or unsupported platform
        cores = None
    return max(1, cores or (os.cpu_count() or 2) // 2)


def _load_backends() -> None:
    """Load the ggml CPU backend (the best variant for this CPU) from llama_cpp/lib.

    llama.cpp looks for backends next to the executable (python) and in the
    current folder, so point it at the package's lib folder explicitly.
    """
    global _backends_loaded
    if _backends_loaded:
        return
    import llama_cpp

    lib_dir = Path(llama_cpp.__file__).parent / "lib"
    candidates = ["ggml.dll", "libggml.dll"] if sys.platform == "win32" else ["libggml.so", "libggml.dylib"]
    for name in candidates:
        if (lib_dir / name).exists():
            ggml = ctypes.CDLL(str(lib_dir / name))
            ggml.ggml_backend_load_all_from_path.argtypes = [ctypes.c_char_p]
            ggml.ggml_backend_load_all_from_path(str(lib_dir).encode())
            ggml.ggml_backend_reg_count.restype = ctypes.c_size_t
            logger.info(f"Local models: {ggml.ggml_backend_reg_count()} llama.cpp backend(s) loaded from {lib_dir}")
            break
    _backends_loaded = True


def _chat_handler(llm: Any, template_kwargs: dict[str, Any]):
    """The model's own chat template, rendered with extra variables (e.g. enable_thinking)."""
    from llama_cpp.llama_chat_format import Jinja2ChatFormatter

    class _Formatter(Jinja2ChatFormatter):
        def __call__(self, **kwargs: Any):
            return super().__call__(**{**kwargs, **template_kwargs})

    eos, bos = llm.token_eos(), llm.token_bos()
    return _Formatter(
        template=llm.metadata["tokenizer.chat_template"],
        eos_token=llm._model.token_get_text(eos) if eos != -1 else "",
        bos_token=llm._model.token_get_text(bos) if bos != -1 else "",
        stop_token_ids=[eos],
    ).to_chat_handler()


def _get(model: str):
    """Load a model once and keep it in memory. Returns (llm, lock for running it)."""
    key = _key(model)
    with _lock:
        if key in _models:
            return _models[key], _run_locks[key]
        load_lock = _load_locks.setdefault(key, threading.Lock())
    with load_lock:  # one load per model; other models stay usable meanwhile
        with _lock:
            if key in _models:
                return _models[key], _run_locks[key]
        entry = _manifest().get(key)
        if not entry:
            raise ValueError(f"Local model {model} is not installed")
        _load_backends()
        from llama_cpp import Llama

        path = _models_dir() / entry["file"]
        threads = int(entry.get("n_threads") or _threads())
        started = time.perf_counter()
        logger.info(f"Local models: loading {key} from {path} ({threads} threads)")
        options: dict[str, Any] = {}
        if entry.get("kv_cache") == "q8_0":
            options.update(type_k=_GGML_TYPE_Q8_0, type_v=_GGML_TYPE_Q8_0)
        llm = Llama(
            model_path=str(path),
            n_ctx=int(entry.get("n_ctx", 8192 if not entry.get("embedding") else 2048)),
            n_threads=threads,
            n_threads_batch=threads,
            embedding=bool(entry.get("embedding")),
            flash_attn=not entry.get("embedding"),
            verbose=False,
            **options,
        )
        if entry.get("template_kwargs") and llm.metadata.get("tokenizer.chat_template"):
            llm.chat_handler = _chat_handler(llm, entry["template_kwargs"])
        logger.info(f"Local models: {key} loaded in {time.perf_counter() - started:.1f}s")
        with _lock:
            _models[key], _run_locks[key] = llm, _RUN
        return llm, _run_locks[key]


def reset(model: str) -> None:
    """Forget what a model has read, so that its next answer starts from a
    clean context. For a caller that got an answer it cannot explain."""
    llm, lock = _get(model)
    with lock:
        llm.reset()
        clear = getattr(llm._ctx, "kv_cache_clear", None) or getattr(llm._ctx, "memory_clear", None)
        if clear is not None:
            try:
                clear()
            except Exception as e:  # noqa: BLE001 - reset() alone already drops the prompt
                logger.debug(f"Local models: context not cleared ({e})")
    logger.warning(f"Local models: {_key(model)} was reset")


def preload() -> None:
    """Load the models marked "preload" in a background thread and run one token
    through each, so the first message doesn't wait for the model to be read
    from disk."""
    names = [key for key, entry in _manifest().items() if entry.get("preload")]
    if not names:
        return

    def run() -> None:
        for name in names:
            try:
                llm, lock = _get(name)
                with lock:
                    started = time.perf_counter()
                    llm.create_completion("Hello", max_tokens=1)
                    _reset_timing(llm)
                logger.info(f"Local models: {name} is ready ({time.perf_counter() - started:.1f}s warm-up)")
            except Exception as e:  # noqa: BLE001 - preloading is only an optimization
                logger.warning(f"Local models: could not preload {name}: {e}")

    threading.Thread(target=run, daemon=True, name="local-llm-preload").start()


def _text_messages(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep role and text; image parts can't be used by these models."""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        role = m.get("role", "user")
        out.append({"role": role if role in ("system", "user", "assistant") else "user", "content": content or ""})
    return out


def _fit(llm: Any, messages: list[dict[str, str]], max_new: int | None) -> list[dict[str, str]]:
    """Drop the oldest turns (keeping system messages and the latest message) and,
    if needed, shorten the longest message, so the prompt fits the model's context."""
    n_ctx = llm.n_ctx()
    budget = n_ctx - min(max_new or n_ctx // 4, n_ctx // 2) - 16

    def size(m: dict[str, str]) -> int:
        return len(llm.tokenize(m["content"].encode("utf-8", "ignore"), add_bos=False, special=True)) + 8

    sizes = [size(m) for m in messages]
    if sum(sizes) <= budget:
        return messages
    keep = list(range(len(messages)))
    for i in range(len(messages) - 1):  # oldest first, never the latest message
        if sum(sizes[j] for j in keep) <= budget:
            break
        if messages[i]["role"] != "system":
            keep.remove(i)
    messages = [dict(messages[i]) for i in keep]
    sizes = [sizes[i] for i in keep]
    while sum(sizes) > budget:
        i = max(range(len(messages)), key=sizes.__getitem__)
        over = sum(sizes) - budget
        text = messages[i]["content"]
        if not text:
            break  # nothing left to shorten
        cut = max(0, len(text) - int((over + 16) * len(text) / max(sizes[i], 1)) - 32)
        if cut <= 0:
            messages[i]["content"] = ""
        else:  # keep the start and the end of the message
            messages[i]["content"] = text[: cut // 2] + "\n[...]\n" + text[len(text) - cut // 2:]
        sizes[i] = size(messages[i])
    logger.info(f"Local models: shortened the conversation to fit {n_ctx} tokens")
    return messages


def _params(options: dict[str, Any]) -> dict[str, Any]:
    p: dict[str, Any] = {}
    if options.get("temperature") is not None:
        p["temperature"] = float(options["temperature"])
    if options.get("top_p") is not None:
        p["top_p"] = float(options["top_p"])
    if options.get("max_tokens"):
        p["max_tokens"] = int(options["max_tokens"])
    if options.get("response_format"):
        p["response_format"] = options["response_format"]
    if options.get("grammar"):
        p["grammar"] = _grammar(options["grammar"])
    return p


@functools.lru_cache(maxsize=64)
def _grammar(text: str):
    """A compiled GBNF grammar the answer must follow (see services/live/prompt.py)."""
    from llama_cpp import LlamaGrammar

    return LlamaGrammar.from_string(text, verbose=False)


def _reset_timing(llm: Any) -> None:
    try:
        import llama_cpp

        llama_cpp.llama_perf_context_reset(llm.ctx)
    except Exception as e:  # noqa: BLE001 - timing is only informational
        logger.debug(f"Local models: no timing ({e})")


def _log_timing(llm: Any, model: str, started: float, first_text: float | None) -> None:
    """Log how long the prompt and the answer took (llama.cpp's own counters)."""
    try:
        import llama_cpp

        perf = llama_cpp.llama_perf_context(llm.ctx)
        llama_cpp.llama_perf_context_reset(llm.ctx)
        total = time.perf_counter() - started
        prompt_s, gen_s = perf.t_p_eval_ms / 1000, perf.t_eval_ms / 1000
        logger.info(
            f"Local models: {_key(model)} read {perf.n_p_eval} new prompt tokens in {prompt_s:.1f}s"
            f" ({perf.n_p_eval / prompt_s if prompt_s else 0:.0f}/s), wrote {perf.n_eval} tokens in {gen_s:.1f}s"
            f" ({perf.n_eval / gen_s if gen_s else 0:.1f}/s); first text after "
            f"{(first_text - started) if first_text else total:.1f}s, total {total:.1f}s"
        )
    except Exception as e:  # noqa: BLE001 - timing is only informational
        logger.debug(f"Local models: no timing ({e})")


class _ThinkFilter:
    """Drops a leading <think>...</think> block from streamed text."""

    def __init__(self) -> None:
        self.state, self.buffer = "start", ""

    def feed(self, text: str) -> str:
        if self.state == "pass":
            return text
        self.buffer += text
        if self.state == "start":
            head = self.buffer.lstrip()
            if head.startswith("<think>"):
                self.state = "think"
            elif "<think>".startswith(head):
                return ""  # can't tell yet
            else:
                self.state, out, self.buffer = "pass", self.buffer, ""
                return out
        end = self.buffer.find("</think>")
        if end == -1:
            return ""
        self.state, out, self.buffer = "pass", self.buffer[end + len("</think>"):].lstrip(), ""
        return out

    def flush(self) -> str:
        out = self.buffer if self.state == "start" else ""
        self.buffer = ""
        return out


def _complete(model: str, messages: list[dict[str, Any]], options: dict[str, Any]) -> tuple[str, dict[str, int]]:
    llm, lock = _get(model)
    params = _params(options)
    with lock:
        started = time.perf_counter()
        result = llm.create_chat_completion(
            messages=_fit(llm, _text_messages(messages), params.get("max_tokens")), **params
        )
        _log_timing(llm, model, started, None)
    text = _THINK.sub("", result["choices"][0]["message"].get("content") or "", count=1)
    usage = result.get("usage") or {}
    return text, {"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)}


async def _on_worker(work: Any, *args: Any) -> Any:
    """Run model work on the engine's own thread (see _worker)."""
    return await asyncio.get_running_loop().run_in_executor(_worker, work, *args)


async def chat(model: str, messages: list[dict[str, Any]], **options: Any) -> str:
    """The model's answer. Options: temperature, top_p, max_tokens, response_format
    ({"type": "json_object"}, optionally with a JSON "schema" the answer must follow)
    and grammar (GBNF text the answer must follow)."""
    return (await _on_worker(_complete, model, messages, options))[0]


async def chat_with_usage(model: str, messages: list[dict[str, Any]], **options: Any) -> tuple[str, dict[str, int]]:
    """Like chat(), plus {"input_tokens", "output_tokens"}."""
    return await _on_worker(_complete, model, messages, options)


async def forget(model: str) -> None:
    """reset(), from async code."""
    await _on_worker(reset, model)


async def chat_stream(model: str, messages: list[dict[str, Any]], **options: Any) -> AsyncGenerator[str, None]:
    """Stream text pieces; generation runs in a worker thread."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    done = object()
    cancelled = threading.Event()

    def run() -> None:
        try:
            llm, lock = _get(model)
            params = _params(options)
            think = _ThinkFilter()
            with lock:
                started, first_text = time.perf_counter(), None
                stream = llm.create_chat_completion(
                    messages=_fit(llm, _text_messages(messages), params.get("max_tokens")), stream=True, **params
                )
                for chunk in stream:
                    if cancelled.is_set():  # the client went away: stop generating
                        stream.close()
                        break
                    text = think.feed(chunk["choices"][0].get("delta", {}).get("content") or "")
                    if text:
                        first_text = first_text or time.perf_counter()
                        loop.call_soon_threadsafe(queue.put_nowait, text)
                rest = think.flush()
                if rest:
                    loop.call_soon_threadsafe(queue.put_nowait, rest)
                _log_timing(llm, model, started, first_text)
        except Exception as e:  # noqa: BLE001 - re-raised in the consumer below
            loop.call_soon_threadsafe(queue.put_nowait, e)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, done)

    threading.Thread(target=run, daemon=True, name=f"local-llm-{_key(model)}").start()
    try:
        while True:
            item = await queue.get()
            if item is done:
                return
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        cancelled.set()


async def embed(model: str, text: str) -> list[float]:
    def run() -> list[float]:
        llm, lock = _get(model)
        with lock:
            vector = llm.embed(text)
        # A pooled model returns one vector; otherwise average the token vectors.
        if vector and isinstance(vector[0], list):
            n = len(vector)
            vector = [sum(col) / n for col in zip(*vector)]
        return [float(x) for x in vector]

    return await _on_worker(run)
