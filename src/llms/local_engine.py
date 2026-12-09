"""Built-in local models: GGUF files run inside the backend process with llama.cpp.

The desktop app uses this instead of an Ollama server. LOCAL_MODELS_DIR points
to a folder with a models.json manifest, for example:

    {
      "qwen2.5:1.5b": {"file": "qwen2.5-1.5b-instruct-q4_k_m.gguf", "n_ctx": 8192},
      "nomic-embed-text": {"file": "nomic-embed-text-v1.5.Q8_0.gguf", "embedding": true}
    }

Models in the manifest are served by OllamaLLM through this engine, so model
configs with provider "ollama" keep working with or without an Ollama server.
Needs the llama_cpp package (llama-cpp-python bindings with llama.cpp built
with GGML_BACKEND_DL, which the desktop build bundles).
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import threading
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from loguru import logger

_lock = threading.Lock()
_backends_loaded = False
_models: dict[str, Any] = {}
_model_locks: dict[str, threading.Lock] = {}


def _models_dir() -> Path | None:
    from src.core.settings import system_setting

    value = system_setting.LOCAL_MODELS_DIR or os.environ.get("LOCAL_MODELS_DIR")
    return Path(value) if value else None


def _manifest() -> dict[str, dict[str, Any]]:
    folder = _models_dir()
    if not folder or not (folder / "models.json").is_file():
        return {}
    try:
        return json.loads((folder / "models.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.error(f"Local models: cannot read {folder / 'models.json'}: {e}")
        return {}


def _key(model: str) -> str:
    return model.removesuffix(":latest")


def serves(model: str | None) -> bool:
    """True if `model` is one of the built-in local models."""
    return bool(model) and _key(model) in _manifest()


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


def _get(model: str):
    """Load a model once and keep it in memory."""
    key = _key(model)
    with _lock:
        if key in _models:
            return _models[key], _model_locks[key]
        entry = _manifest().get(key)
        if not entry:
            raise ValueError(f"Local model {model} is not installed")
        _load_backends()
        from llama_cpp import Llama

        path = _models_dir() / entry["file"]
        logger.info(f"Local models: loading {key} from {path}")
        llm = Llama(
            model_path=str(path),
            n_ctx=int(entry.get("n_ctx", 8192 if not entry.get("embedding") else 2048)),
            n_threads=entry.get("n_threads") or max(1, (os.cpu_count() or 2) // 2),
            embedding=bool(entry.get("embedding")),
            verbose=False,
        )
        _models[key], _model_locks[key] = llm, threading.Lock()
        return llm, _model_locks[key]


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


def _params(options: dict[str, Any]) -> dict[str, Any]:
    p: dict[str, Any] = {}
    if options.get("temperature") is not None:
        p["temperature"] = float(options["temperature"])
    if options.get("top_p") is not None:
        p["top_p"] = float(options["top_p"])
    if options.get("max_tokens"):
        p["max_tokens"] = int(options["max_tokens"])
    return p


async def chat(model: str, messages: list[dict[str, Any]], **options: Any) -> str:
    def run() -> str:
        llm, lock = _get(model)
        with lock:
            result = llm.create_chat_completion(messages=_text_messages(messages), **_params(options))
        return result["choices"][0]["message"].get("content") or ""

    return await asyncio.to_thread(run)


async def chat_stream(model: str, messages: list[dict[str, Any]], **options: Any) -> AsyncGenerator[str, None]:
    """Stream text pieces; generation runs in a worker thread."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    done = object()

    def run() -> None:
        try:
            llm, lock = _get(model)
            with lock:
                for chunk in llm.create_chat_completion(messages=_text_messages(messages), stream=True, **_params(options)):
                    text = chunk["choices"][0].get("delta", {}).get("content")
                    if text:
                        loop.call_soon_threadsafe(queue.put_nowait, text)
        except Exception as e:  # noqa: BLE001 - re-raised in the consumer below
            loop.call_soon_threadsafe(queue.put_nowait, e)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, done)

    threading.Thread(target=run, daemon=True, name=f"local-llm-{_key(model)}").start()
    while True:
        item = await queue.get()
        if item is done:
            return
        if isinstance(item, Exception):
            raise item
        yield item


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

    return await asyncio.to_thread(run)
