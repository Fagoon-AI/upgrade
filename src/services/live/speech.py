"""Speech that works with no internet: Whisper to listen, Piper voices to
talk, a keyword spotter for the wake word and a voice-activity detector to
know when someone has finished speaking.

All of it runs through sherpa-onnx on the CPU. The models are plain files under
<LOCAL_MODELS_DIR>/speech (override with SPEECH_MODELS_DIR):

    speech/<any folder>/*-encoder.int8.onnx, *-decoder.int8.onnx, *-tokens.txt   a Whisper model
    speech/<any folder>/*.onnx, tokens.txt [, voice.json, espeak-ng-data/]       a Piper voice
    speech/espeak-ng-data/                                                       shared by the voices that have none
    speech/<any folder>/encoder-*.onnx, decoder-*.onnx, joiner-*.onnx,
                        tokens.txt, bpe.model                                    the wake word model
    speech/<any folder>/silero_vad.onnx                                          the voice-activity model

Drop in a bigger Whisper (small, medium) or another voice and it is used. A
voice's voice.json names it: {"id": "john", "name": "John", "accent":
"American", "gender": "male", "speed": 1.0, "default": true}. Without the
files or the sherpa-onnx package, Live still works by typing; without the wake
word model, hands-free listening starts with a tap instead of "Hey <name>".

LIVE_SPEECH_LANGUAGE picks the language Whisper listens for (default "en";
"auto" lets it detect the language of each recording).
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from loguru import logger

MAX_SECONDS = 30  # Whisper reads at most 30 seconds at a time
RATE = 16000      # what Whisper, the wake word and the voice-activity model take
VAD_WINDOW = 512  # samples per voice-activity decision (32 ms)
MAX_VOICES_LOADED = 2
_lock = threading.Lock()
_recognizer: Any = None
_voices: dict[str, Any] = {}  # id -> loaded voice, most recently used last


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


_ACCENTS = {"en_US": "American", "en_GB": "British", "en_AU": "Australian", "en_IN": "Indian"}


def _voice_folders() -> dict[str, dict[str, Any]]:
    """The installed voices by id, the default one first."""
    root = models_dir()
    if not root.is_dir():
        return {}
    shared = root / "espeak-ng-data"
    found: list[dict[str, Any]] = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        models = sorted(folder.glob("*.onnx"))
        data = folder / "espeak-ng-data" if (folder / "espeak-ng-data").is_dir() else shared
        if not models or not (folder / "tokens.txt").exists() or (folder / "bpe.model").exists() or not data.is_dir():
            continue
        stem = models[0].stem  # en_US-john-medium
        parts = stem.split("-")
        about: dict[str, Any] = {
            "id": folder.name.removeprefix("voice-").lower(),
            "name": (parts[1] if len(parts) > 1 else folder.name.removeprefix("voice-")).replace("_", " ").title(),
            "accent": _ACCENTS.get(parts[0], ""), "gender": "", "speed": 1.0, "default": False,
        }
        try:
            described = json.loads((folder / "voice.json").read_text(encoding="utf-8"))
            about.update({k: v for k, v in described.items() if k in about and isinstance(v, type(about[k]) if k != "speed" else (int, float))})
        except (OSError, ValueError):
            pass
        about["files"] = {"model": str(models[0]), "tokens": str(folder / "tokens.txt"), "data_dir": str(data)}
        found.append(about)
    found.sort(key=lambda v: (not v["default"], v["id"]))
    return {v["id"]: v for v in found}


def voices() -> list[dict[str, str]]:
    """The voices the assistant can speak with: [{"id", "name", "accent", "gender"}], the default first."""
    return [{k: v[k] for k in ("id", "name", "accent", "gender")} for v in _voice_folders().values()]


def _wake_files() -> dict[str, str] | None:
    root = models_dir()
    if not root.is_dir():
        return None
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if not (folder / "bpe.model").exists() or not (folder / "tokens.txt").exists():
            continue
        files = {"tokens": str(folder / "tokens.txt"), "bpe": str(folder / "bpe.model")}
        for part in ("encoder", "decoder", "joiner"):
            hits = sorted(folder.glob(f"{part}-*.int8.onnx")) or sorted(folder.glob(f"{part}-*.onnx"))
            if not hits:
                break
            files[part] = str(hits[0])
        else:
            return files
    return None


def _vad_file() -> str | None:
    root = models_dir()
    hits = sorted(root.glob("*/silero_vad*.onnx")) if root.is_dir() else []
    return str(hits[0]) if hits else None


def _has_engine() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001 - not installed, or its native library does not load here
        return False
    return True


def stt_available() -> bool:
    return _whisper_files() is not None and _has_engine()


def tts_available() -> bool:
    return bool(_voice_folders()) and _has_engine()


def wake_available() -> bool:
    """Whether "Hey <name>" can be listened for on this machine."""
    if _wake_files() is None or not _has_engine():
        return False
    try:
        import sentencepiece  # noqa: F401 - spells the wake phrase in the model's own units
    except Exception:  # noqa: BLE001
        return False
    return True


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


def _get_voice(voice_id: str | None) -> tuple[Any, float]:
    """A loaded voice and the speed it is spoken at. An unknown id gives the default voice."""
    with _lock:
        folders = _voice_folders()
        if not folders:
            raise RuntimeError("no voice is installed")
        about = folders.get(voice_id or "") or next(iter(folders.values()))
        loaded = _voices.pop(about["id"], None)
        if loaded is None:
            import sherpa_onnx

            started = time.perf_counter()
            loaded = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(**about["files"]), num_threads=2,
            )))
            logger.info(f"Live speech: voice {about['id']} loaded in {time.perf_counter() - started:.1f}s")
            while len(_voices) >= MAX_VOICES_LOADED:  # each one holds its model in memory
                _voices.pop(next(iter(_voices)))
        _voices[about["id"]] = loaded
        return loaded, float(about["speed"])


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


def _speak(text: str, voice_id: str | None = None) -> tuple[bytes, int]:
    import numpy as np

    voice, speed = _get_voice(voice_id)
    started = time.perf_counter()
    audio = voice.generate(text, sid=0, speed=speed)
    samples = np.asarray(audio.samples, dtype=np.float32)
    # Voices differ a lot in loudness: bring each to the same level.
    peak = float(np.abs(samples).max()) if len(samples) else 0.0
    if peak > 0:
        samples = samples * min(4.0, 0.89 / peak)
    samples = np.clip(samples, -1.0, 1.0)
    logger.info(f"Live speech: spoke {len(samples) / audio.sample_rate:.1f}s in {time.perf_counter() - started:.2f}s")
    return (samples * 32767.0).astype("<i2").tobytes(), int(audio.sample_rate)


async def transcribe(pcm: bytes, rate: int = 16000) -> str:
    """The words in a recording (16-bit mono PCM). "" for silence."""
    return await asyncio.to_thread(_transcribe, pcm, rate)


async def speak(text: str, voice: str | None = None) -> tuple[bytes, int]:
    """Speech for a text in one of voices(): (16-bit mono PCM, sample rate)."""
    return await asyncio.to_thread(_speak, text[:600], voice)


def wav(pcm: bytes, rate: int) -> bytes:
    """16-bit mono PCM as a WAV file."""
    import struct

    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(pcm)) + pcm)


def preload(voice: str | None = None) -> None:
    """Load the speech models in the background so the first sentence is not slow."""
    def run() -> None:
        for name, available, load in (("Whisper", stt_available, _get_recognizer),
                                      ("voice", tts_available, lambda: _get_voice(voice)),
                                      ("wake word", wake_available, _get_spotter)):
            try:
                if available():
                    load()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Live speech: could not load {name}: {e}")

    threading.Thread(target=run, daemon=True, name="live-speech-preload").start()


# --- the wake word -----------------------------------------------------------
#
# An open-vocabulary keyword spotter: it listens for any phrase spelled in the
# units of its model, so "Hey <whatever the assistant is called>" needs no
# training. It costs a few percent of one core while listening.

# Measured on 48 spoken wake phrases for each of six names and 36 minutes of
# other talk (synthetic voices): these settings heard 86% and never fired by
# mistake. A higher boost or threshold hears fewer; the session also checks
# what was said against the name before it acts (handsfree.strip_wake).
WAKE_BOOST = float(os.environ.get("LIVE_WAKE_BOOST", "1.5"))          # how readily the phrase is taken
WAKE_THRESHOLD = float(os.environ.get("LIVE_WAKE_THRESHOLD", "0.15"))  # how sure it must be
_WAKE_TAG = "wake"
_spotter: Any = None
_speller: Any = None
_units: frozenset[str] = frozenset()
_spot_lock = threading.Lock()
_spell_lock = threading.Lock()


def _get_speller() -> Any:
    """Spells a phrase in the units the wake word model listens for."""
    global _speller, _units
    with _spell_lock:
        if _speller is None:
            import sentencepiece

            files = _wake_files()
            if not files:
                raise RuntimeError("no wake word model is installed")
            _units = frozenset(line.split()[0] for line in Path(files["tokens"]).read_text(encoding="utf-8").splitlines() if line.strip())
            _speller = sentencepiece.SentencePieceProcessor(model_file=files["bpe"])
        return _speller


def _spell(phrase: str) -> list[str] | None:
    """The phrase in the model's units; None when it cannot be spelled (the model knows English letters only)."""
    units = _get_speller().encode(phrase.upper(), out_type=str)
    return units if units and all(unit in _units for unit in units) else None


def wake_ready_for(phrases: list[str]) -> bool:
    """Whether the wake word works on this machine for these phrases."""
    if not phrases or not wake_available():
        return False
    try:
        return any(_spell(phrase) for phrase in phrases)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"Live speech: cannot spell the wake phrase: {e}")
        return False


def _get_spotter() -> Any:
    global _spotter
    with _lock:
        if _spotter is None:
            import tempfile

            import sherpa_onnx

            files = _wake_files()
            if not files:
                raise RuntimeError("no wake word model is installed")
            started = time.perf_counter()
            # The spotter wants a keywords file. Every stream brings its own
            # phrases, so this one holds a phrase nobody says, tagged to be ignored.
            handle, placeholder = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(" ".join(_spell("UPGRADE STANDBY PLACEHOLDER PHRASE") or ["▁UP"]) + " :0.1 #0.99 @none\n")
            try:
                _spotter = sherpa_onnx.KeywordSpotter(
                    tokens=files["tokens"], encoder=files["encoder"], decoder=files["decoder"], joiner=files["joiner"],
                    keywords_file=placeholder, num_threads=1, num_trailing_blanks=1,
                )
            finally:
                os.unlink(placeholder)  # read when the spotter was made
            logger.info(f"Live speech: wake word model loaded in {time.perf_counter() - started:.1f}s")
        return _spotter


def wake_keywords(phrases: list[str]) -> str | None:
    """The phrases as the spotter takes them, or None when the model cannot
    spell them (it knows English letters only)."""
    lines = []
    for phrase in phrases:
        units = _spell(phrase)
        if units:
            lines.append(f"{' '.join(units)} :{WAKE_BOOST} #{WAKE_THRESHOLD} @{_WAKE_TAG}")
    return "/".join(lines) or None


class WakeStream:
    """Listens to one microphone for the wake phrases."""

    def __init__(self, keywords: str) -> None:
        self._spotter = _get_spotter()
        self._stream = self._spotter.create_stream(keywords)

    def heard(self, samples: Any) -> bool:
        """Feed audio (float32, 16 kHz); True when a wake phrase was just said."""
        spotter, stream, fired = self._spotter, self._stream, False
        with _spot_lock:
            stream.accept_waveform(RATE, samples)
            while spotter.is_ready(stream):
                spotter.decode_stream(stream)
                result = spotter.get_result(stream)
                if result:
                    spotter.reset_stream(stream)
                    fired = fired or result == _WAKE_TAG
        return fired

    def reset(self) -> None:
        with _spot_lock:
            self._spotter.reset_stream(self._stream)


def new_wake_stream(phrases: list[str]) -> WakeStream | None:
    """A listener for these phrases; None when the wake word is not available for them."""
    if not phrases or not wake_available():
        return None
    try:
        keywords = wake_keywords(phrases)
        return WakeStream(keywords) if keywords else None
    except Exception as e:  # noqa: BLE001 - hands-free still works by tapping
        logger.warning(f"Live speech: the wake word is not available: {e}")
        return None


# --- voice activity ------------------------------------------------------------

class EnergyVad:
    """Speech is what is clearly louder than the room. Used when the
    voice-activity model is not installed."""

    def __init__(self) -> None:
        self.floor = 0.004

    def __call__(self, window: Any) -> bool:
        import numpy as np

        level = float(np.sqrt(np.mean(window * window))) if len(window) else 0.0
        speech = level > max(0.012, self.floor * 3.5)
        if not speech:  # the room's own noise, followed slowly
            self.floor += (level - self.floor) * 0.05
        return speech

    def reset(self) -> None:
        pass


class SileroVad:
    def __init__(self, model: str) -> None:
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = model
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.05  # the listener does its own timing
        config.silero_vad.min_speech_duration = 0.05
        config.silero_vad.window_size = VAD_WINDOW
        config.sample_rate = RATE
        config.num_threads = 1
        self._model = sherpa_onnx.VadModel.create(config)

    def __call__(self, window: Any) -> bool:
        return bool(self._model.is_speech(window))

    def reset(self) -> None:
        self._model.reset()


def new_vad() -> Any:
    """Tells speech from silence, one VAD_WINDOW of 16 kHz audio at a time."""
    model = _vad_file()
    if model and _has_engine():
        try:
            return SileroVad(model)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Live speech: the voice-activity model did not load ({e}); using loudness instead")
    return EnergyVad()
