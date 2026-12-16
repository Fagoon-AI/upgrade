"""Speech that works with no internet: Whisper to listen, a Piper voice to talk.

Both run through sherpa-onnx on the CPU. The models are plain files under
<LOCAL_MODELS_DIR>/speech (override with SPEECH_MODELS_DIR):

    speech/<any folder>/*-encoder.int8.onnx, *-decoder.int8.onnx, *-tokens.txt   a Whisper model
    speech/<any folder>/*.onnx, tokens.txt, espeak-ng-data/                      a Piper voice

Drop in a bigger Whisper (small, medium) or another voice and it is used: the
first one found in name order wins. Without the files or the sherpa-onnx
package, Live still works by typing.

LIVE_SPEECH_LANGUAGE picks the language Whisper listens for (default "en";
"auto" lets it detect the language of each recording).
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from typing import Any

from loguru import logger

MAX_SECONDS = 30  # Whisper reads at most 30 seconds at a time
_lock = threading.Lock()
_recognizer: Any = None
_voice: Any = None


def models_dir() -> Path:
    explicit = os.environ.get("SPEECH_MODELS_DIR")
    if explicit:
        return Path(explicit)
    base = os.environ.get("LOCAL_MODELS_DIR")
    return Path(base) / "speech" if base else Path("models") / "speech"


def _whisper_files() -> dict[str, str] | None:
    root = models_dir()
    if not root.is_dir():
        return None
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        for encoder in sorted(folder.glob("*-encoder.int8.onnx")) + sorted(folder.glob("*-encoder.onnx")):
            prefix = encoder.name.split("-encoder")[0]
            suffix = encoder.name.split("-encoder")[1]
            decoder, tokens = folder / f"{prefix}-decoder{suffix}", folder / f"{prefix}-tokens.txt"
            if decoder.exists() and tokens.exists():
                return {"encoder": str(encoder), "decoder": str(decoder), "tokens": str(tokens)}
    return None


def _voice_files() -> dict[str, str] | None:
    root = models_dir()
    if not root.is_dir():
        return None
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        models = sorted(folder.glob("*.onnx"))
        if models and (folder / "tokens.txt").exists() and (folder / "espeak-ng-data").is_dir():
            return {"model": str(models[0]), "tokens": str(folder / "tokens.txt"), "data_dir": str(folder / "espeak-ng-data")}
    return None


def _has_engine() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001 - not installed, or its native library does not load here
        return False
    return True


def stt_available() -> bool:
    return _whisper_files() is not None and _has_engine()


def tts_available() -> bool:
    return _voice_files() is not None and _has_engine()


def _threads() -> int:
    return max(1, min(4, (os.cpu_count() or 2) // 2 or 1))


def _get_recognizer() -> Any:
    global _recognizer
    with _lock:
        if _recognizer is None:
            import sherpa_onnx

            files = _whisper_files()
            if not files:
                raise RuntimeError("no Whisper model is installed")
            language = os.environ.get("LIVE_SPEECH_LANGUAGE", "en").strip().lower()
            started = time.perf_counter()
            _recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
                **files, language="" if language == "auto" else language, task="transcribe", num_threads=_threads(),
            )
            logger.info(f"Live speech: Whisper loaded in {time.perf_counter() - started:.1f}s ({files['encoder']})")
        return _recognizer


def _get_voice() -> Any:
    global _voice
    with _lock:
        if _voice is None:
            import sherpa_onnx

            files = _voice_files()
            if not files:
                raise RuntimeError("no voice is installed")
            started = time.perf_counter()
            _voice = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(**files), num_threads=2,
            )))
            logger.info(f"Live speech: voice loaded in {time.perf_counter() - started:.1f}s ({files['model']})")
        return _voice


def _transcribe(pcm: bytes, rate: int) -> str:
    import numpy as np

    samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
    samples = samples[: rate * MAX_SECONDS]
    if len(samples) < rate * 0.2 or float(np.sqrt(np.mean(samples * samples))) < 0.003:
        return ""  # too short, or silence
    recognizer = _get_recognizer()
    started = time.perf_counter()
    stream = recognizer.create_stream()
    stream.accept_waveform(rate, samples)
    recognizer.decode_stream(stream)
    text = " ".join(stream.result.text.split())
    logger.info(f"Live speech: heard {len(samples) / rate:.1f}s in {time.perf_counter() - started:.2f}s")
    # Whisper writes these for silence and noise.
    bare = text.strip(" .").lower()
    if bare in ("", "you", "thank you", "thanks for watching") or (bare[:1] in "[(" and bare[-1:] in "])"):
        return ""
    return text


def _speak(text: str) -> tuple[bytes, int]:
    import numpy as np

    voice = _get_voice()
    started = time.perf_counter()
    audio = voice.generate(text, sid=0, speed=1.0)
    samples = np.clip(np.asarray(audio.samples, dtype=np.float32), -1.0, 1.0)
    logger.info(f"Live speech: spoke {len(samples) / audio.sample_rate:.1f}s in {time.perf_counter() - started:.2f}s")
    return (samples * 32767.0).astype("<i2").tobytes(), int(audio.sample_rate)


async def transcribe(pcm: bytes, rate: int = 16000) -> str:
    """The words in a recording (16-bit mono PCM). "" for silence."""
    return await asyncio.to_thread(_transcribe, pcm, rate)


async def speak(text: str) -> tuple[bytes, int]:
    """Speech for a text: (16-bit mono PCM, sample rate)."""
    return await asyncio.to_thread(_speak, text[:600])


def preload() -> None:
    """Load the speech models in the background so the first sentence is not slow."""
    def run() -> None:
        for name, available, load in (("Whisper", stt_available, _get_recognizer), ("voice", tts_available, _get_voice)):
            try:
                if available():
                    load()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Live speech: could not load {name}: {e}")

    threading.Thread(target=run, daemon=True, name="live-speech-preload").start()
