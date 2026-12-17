"""Hands-free listening: wait for the wake word, take what is said until the
speaker pauses, hand it over.

A Listener is fed one microphone's audio as it arrives and reports what it
notices: the wake word, a finished utterance, or that nobody spoke after all.
It knows nothing of WebSockets or models: the voice-activity detector and the
wake word stream are handed in (speech.new_vad(), speech.new_wake_stream()),
which is what the tests replace.

    standby   listening only for the wake word
    awake     the next thing said is a request: after the wake word, a tap,
              or for a few seconds after an answer

The audio of an utterance that began with the wake word still contains it
("Hey Nova, open Notepad" is one breath), so the words come off afterwards, in
strip_wake(), once the recording is text.
"""

from __future__ import annotations

import difflib
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .profile import GREETINGS
from .speech import RATE, VAD_WINDOW

WINDOW_SECONDS = VAD_WINDOW / RATE      # 32 ms
START_WINDOWS = 3                       # this much speech in a row is someone talking (0.1 s)
END_SILENCE = 0.7                       # a pause this long ends an utterance
PRE_ROLL = 0.4                          # kept from before speech was noticed, so its first sound is not cut
MIN_SPEECH = 0.25                       # shorter than this is a click or a cough
MAX_UTTERANCE = 28.0                    # Whisper reads 30 seconds
STANDBY_KEEP = 4.0                      # how much of someone talking is kept while waiting for the wake word
AWAKE_TIMEOUT = 6.0                     # awake, but nobody says anything: back to standby

STANDBY, AWAKE = "standby", "awake"


@dataclass
class Heard:
    kind: str                # "wake" | "utterance" | "sleep"
    pcm: bytes = b""         # utterance: 16-bit mono PCM at 16 kHz
    by_word: bool = False    # utterance: the wake word is in the recording


class Listener:
    def __init__(self, vad: Callable[[Any], bool], wake: Any = None, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._vad, self._wake, self._clock = vad, wake, clock
        self._lock = threading.Lock()
        self.mode = STANDBY
        self._awake_until = 0.0
        self._deaf_until = 0.0
        self._was_deaf = False
        self._by_word = False
        self._rest: Any = None                       # samples that did not fill a window yet
        self._recent: deque[Any] = deque(maxlen=round(PRE_ROLL / WINDOW_SECONDS))
        self._segment: list[Any] | None = None       # the windows of what is being said now
        self._speech_windows = 0                     # of the segment
        self._speech_run = self._silence_run = 0

    @property
    def has_wake_word(self) -> bool:
        return self._wake is not None

    # --- what the session tells the listener (any thread) ---
    def wake(self) -> None:
        """Take a request now, as if the wake word had been said."""
        with self._lock:
            self._deaf_until = 0.0
            self._become_awake(AWAKE_TIMEOUT, by_word=False)

    def listen_more(self) -> None:
        """The wake word was all that was said: the request is still to come.
        It may have begun already, so what is being said now is kept."""
        with self._lock:
            self._deaf_until = 0.0
            self._become_awake(AWAKE_TIMEOUT, by_word=False, keep=True)

    def follow_up(self, seconds: float) -> None:
        """An answer was given: for this long after it has been played, a
        reply needs no wake word."""
        with self._lock:
            self._become_awake(max(0.0, self._deaf_until - self._clock()) + seconds, by_word=False)

    def standby(self) -> None:
        with self._lock:
            self.mode = STANDBY
            self._drop_segment()

    def deafen(self, seconds: float) -> None:
        """Ignore the microphone for this long: the assistant is speaking, and
        would otherwise hear itself."""
        with self._lock:
            self._deaf_until = max(self._deaf_until, self._clock() + seconds)

    def _become_awake(self, seconds: float, *, by_word: bool, keep: bool = False) -> None:
        self.mode, self._by_word = AWAKE, by_word
        self._awake_until = self._clock() + seconds
        if not (by_word or keep):
            self._drop_segment()

    def _drop_segment(self) -> None:
        self._segment, self._speech_windows, self._speech_run, self._silence_run = None, 0, 0, 0

    # --- audio in (one thread at a time) ---
    def feed(self, pcm: bytes, rate: int = RATE) -> list[Heard]:
        """Take the next audio from the microphone (16-bit mono PCM); return
        what was noticed in it, in order."""
        import numpy as np

        samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
        if rate != RATE and len(samples):
            samples = np.interp(np.linspace(0, len(samples) - 1, max(1, round(len(samples) * RATE / rate))),
                                np.arange(len(samples)), samples).astype(np.float32)
        with self._lock:
            if self._rest is not None and len(self._rest):
                samples = np.concatenate([self._rest, samples])
            heard: list[Heard] = []
            end = len(samples) - len(samples) % VAD_WINDOW
            for start in range(0, end, VAD_WINDOW):
                self._window(samples[start:start + VAD_WINDOW], heard)
            self._rest = samples[end:]
            return heard

    def _window(self, window: Any, heard: list[Heard]) -> None:
        now = self._clock()
        if now < self._deaf_until:
            self._was_deaf = True
            return
        if self._was_deaf:  # what was half heard before the assistant spoke is stale
            self._was_deaf = False
            self._drop_segment()
            self._recent.clear()
            for part in (self._vad, self._wake):
                if part is not None and hasattr(part, "reset"):
                    part.reset()

        speaking = bool(self._vad(window))
        if self.mode == STANDBY and self._wake is not None and self._wake.heard(window):
            heard.append(Heard("wake"))
            # Still talking: the request follows in the same breath, and the
            # recording so far (with the wake word in it) is its beginning.
            # Otherwise the name was all that was said.
            in_speech = self._segment is not None and speaking
            self._become_awake(AWAKE_TIMEOUT, by_word=in_speech)

        if speaking:
            self._speech_run, self._silence_run = self._speech_run + 1, 0
        else:
            self._speech_run, self._silence_run = 0, self._silence_run + 1

        if self._segment is None:
            self._recent.append(window)
            if self._speech_run >= START_WINDOWS:
                self._segment = list(self._recent)
                self._speech_windows = self._speech_run
                self._recent.clear()
            elif self.mode == AWAKE and now > self._awake_until:
                self.mode = STANDBY
                heard.append(Heard("sleep"))
            return

        self._segment.append(window)
        self._speech_windows += speaking
        seconds = len(self._segment) * WINDOW_SECONDS
        if self.mode == STANDBY:
            if self._silence_run * WINDOW_SECONDS >= END_SILENCE:
                self._drop_segment()  # talk that was not for the assistant
            elif seconds > STANDBY_KEEP:
                del self._segment[: len(self._segment) - round(STANDBY_KEEP / WINDOW_SECONDS)]
            return
        if self._silence_run * WINDOW_SECONDS >= END_SILENCE or seconds >= MAX_UTTERANCE:
            segment, spoken, by_word = self._segment, self._speech_windows * WINDOW_SECONDS, self._by_word
            # Most of the closing pause is not worth transcribing.
            keep = len(segment) - max(0, self._silence_run - round(0.2 / WINDOW_SECONDS))
            self._drop_segment()
            if spoken < MIN_SPEECH:
                return  # a noise: keep waiting
            import numpy as np

            audio = np.clip(np.concatenate(segment[:max(1, keep)]), -1.0, 1.0)
            # What happens next is the session's call (listen_more, follow_up):
            # until then only the wake word is listened for.
            self.mode = STANDBY
            heard.append(Heard("utterance", pcm=(audio * 32767.0).astype("<i2").tobytes(), by_word=by_word))


# --- the wake phrase, in text ---------------------------------------------------

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
# What speech recognition writes for a clipped or mumbled "hey".
_GREETING_LIKE = frozenset(GREETINGS) | {"hay", "he", "eh", "a", "hei", "heya", "yo", "oh", "okey"}
NAME_MATCH = 0.72


def _squash(words: list[str]) -> str:
    return "".join(words).lower().replace("'", "")


def strip_wake(text: str, name: str, *, anywhere: bool = True) -> tuple[bool, str]:
    """Take "Hey <name>" off a transcript. Returns (whether it was there, the rest).

    After the wake word was heard (anywhere=True) the phrase may come after
    other words, since someone may already have been talking, and the name
    alone counts when it is the first word (the greeting was clipped).
    Otherwise only a greeting and the name at the very start do: "upgrade the
    driver" is a request, not a greeting to an assistant called Upgrade. After
    a greeting the name may be written a little differently than it is
    spelled; alone it must be exact, so that "they upgraded it" is no call."""
    target = _squash(_WORD.findall(name))
    words = list(_WORD.finditer(text))
    if not target or not words:
        return False, text.strip()
    best: tuple[float, int, int] | None = None  # (how well, -start, end) of the best match
    for start in range(min(len(words), 13 if anywhere else 1)):
        greeted = words[start].group().lower() in _GREETING_LIKE
        if not greeted and not anywhere:
            break
        first = start + 1 if greeted else start
        for end in range(first + 1, min(first + 4, len(words)) + 1):
            said = _squash([w.group() for w in words[first:end]])
            ratio = difflib.SequenceMatcher(None, said, target).ratio()
            good = ratio >= NAME_MATCH if greeted else (start == 0 and said == target)
            if good and (best is None or (ratio, -start, end) > best):
                best = (ratio, -start, end)
    if best is None:
        return False, text.strip()
    rest = text[words[best[2] - 1].end():]
    return True, rest.lstrip(" ,.!?:;-–—").strip()
