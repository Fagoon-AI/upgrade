"""Microphone and speaker. Audio is PCM: 16-bit signed little-endian, mono.

The framing helpers are pure. The devices use `sounddevice`, imported only
when a stream is opened.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Iterator
from typing import Any

from . import SAMPLE_RATE

log = logging.getLogger("companion.audio")

CHUNK_MS = 100
MAX_RECORDING_SECONDS = 120


def chunk_bytes(rate: int = SAMPLE_RATE, ms: int = CHUNK_MS) -> int:
    return rate * ms // 1000 * 2


def frames(pcm: bytes, size: int) -> Iterator[bytes]:
    """Split PCM into pieces of `size` bytes (an even number); the last may be shorter."""
    if size <= 0 or size % 2:
        raise ValueError("frame size must be a positive even number of bytes")
    for start in range(0, len(pcm), size):
        yield pcm[start:start + size]


class SampleAligner:
    """WebSocket frames can split a 16-bit sample in two; this hands back whole samples."""

    def __init__(self) -> None:
        self._odd = b""

    def feed(self, data: bytes) -> bytes:
        data = self._odd + data
        cut = len(data) - (len(data) % 2)
        self._odd = data[cut:]
        return data[:cut]

    def reset(self) -> None:
        self._odd = b""


def peak(pcm: bytes) -> int:
    """The loudest sample (0..32768): a quick "is the microphone hearing anything"."""
    if len(pcm) < 2:
        return 0
    samples = memoryview(pcm[: len(pcm) - (len(pcm) % 2)]).cast("h")
    return max(max(samples), -min(samples))


class Microphone:
    """Records while started and hands each chunk to `on_chunk` (called on the audio thread)."""

    def __init__(self, rate: int = SAMPLE_RATE, stream_factory: Callable[..., Any] | None = None) -> None:
        self.rate = rate
        self._factory = stream_factory
        self._stream: Any = None
        self._lock = threading.Lock()
        self._sent = 0
        self._limit = rate * 2 * MAX_RECORDING_SECONDS

    def _open(self, callback: Callable[..., None]) -> Any:
        if self._factory:
            return self._factory(samplerate=self.rate, channels=1, dtype="int16",
                                 blocksize=self.rate * CHUNK_MS // 1000, callback=callback)
        import sounddevice

        return sounddevice.RawInputStream(samplerate=self.rate, channels=1, dtype="int16",
                                          blocksize=self.rate * CHUNK_MS // 1000, callback=callback)

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        with self._lock:
            if self._stream is not None:
                return
            self._sent = 0

            def callback(indata: Any, frame_count: int, time_info: Any, status: Any) -> None:
                if self._sent >= self._limit:
                    return
                data = bytes(indata)
                self._sent += len(data)
                on_chunk(data)

            self._stream = self._open(callback)
            self._stream.start()

    def stop(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                log.debug("closing the microphone failed: %s", e)

    @property
    def recording(self) -> bool:
        return self._stream is not None


class Speaker:
    """Plays speech as it arrives: begin(rate), feed(bytes)..., end(). stop() cuts it off."""

    def __init__(self, stream_factory: Callable[..., Any] | None = None) -> None:
        self._factory = stream_factory
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._generation = 0
        self._aligner = SampleAligner()

    def _open(self, rate: int) -> Any:
        if self._factory:
            return self._factory(samplerate=rate, channels=1, dtype="int16")
        import sounddevice

        return sounddevice.RawOutputStream(samplerate=rate, channels=1, dtype="int16")

    def begin(self, rate: int) -> None:
        self.stop()
        self._aligner.reset()
        self._queue = queue.Queue()
        generation = self._generation
        self._thread = threading.Thread(target=self._play, args=(rate, self._queue, generation),
                                        daemon=True, name="speaker")
        self._thread.start()

    def _play(self, rate: int, source: queue.Queue[bytes | None], generation: int) -> None:
        try:
            stream = self._open(rate)
            stream.start()
        except Exception as e:  # noqa: BLE001 - no speaker: speech is shown as text anyway
            log.warning("could not open the speaker: %s", e)
            return
        try:
            while self._generation == generation:
                try:
                    data = source.get(timeout=0.2)
                except queue.Empty:
                    continue
                if data is None:
                    break
                for piece in frames(data, chunk_bytes(rate)):  # small writes, so stop() is quick
                    if self._generation != generation:
                        break
                    stream.write(piece)
        except Exception as e:  # noqa: BLE001
            log.warning("playback failed: %s", e)
        finally:
            try:
                if self._generation != generation:
                    stream.abort()
                else:
                    stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    def feed(self, data: bytes) -> None:
        if self._thread is None:
            return
        whole = self._aligner.feed(data)
        if whole:
            self._queue.put(whole)

    def end(self) -> None:
        """No more audio is coming; what is queued still plays."""
        if self._thread is not None:
            self._queue.put(None)

    def stop(self) -> None:
        """Stop playing now."""
        self._generation += 1
        thread, self._thread = self._thread, None
        if thread is not None:
            self._queue.put(None)
            thread.join(1.0)

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()
