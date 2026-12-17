"""Hands-free listening: the wake word, where an utterance ends, follow-ups."""

import numpy as np
import pytest

from src.services.live import handsfree
from src.services.live.handsfree import AWAKE, STANDBY, Listener, strip_wake
from src.services.live.speech import RATE

LOUD, QUIET = 0.3, 0.0


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class FakeWake:
    """Fires when a window carries the marker value (see `sound`)."""

    def __init__(self) -> None:
        self.resets = 0

    def heard(self, window) -> bool:
        return bool(np.any(np.isclose(window, 0.77, atol=1e-3)))

    def reset(self) -> None:
        self.resets += 1


def vad(window) -> bool:
    return float(np.mean(np.abs(window))) > 0.1  # the wake marker alone is not speech


def sound(seconds: float, level: float = LOUD, wake_at: float | None = None) -> np.ndarray:
    samples = np.full(int(RATE * seconds), level, dtype=np.float32)
    if wake_at is not None:
        samples[int(RATE * wake_at)] = 0.77
    return samples


class Mic:
    """Feeds a listener in real time: the clock moves with the audio."""

    def __init__(self, wake: bool = True) -> None:
        self.clock = Clock()
        self.wake = FakeWake() if wake else None
        self.listener = Listener(vad, self.wake, clock=self.clock)
        self.heard: list[handsfree.Heard] = []

    def play(self, *parts: np.ndarray, chunk: int = 1600) -> list[str]:
        samples = np.concatenate(parts)
        before = len(self.heard)
        for start in range(0, len(samples), chunk):
            piece = samples[start:start + chunk]
            self.heard += self.listener.feed((np.clip(piece, -1, 1) * 32767).astype("<i2").tobytes())
            self.clock.now += len(piece) / RATE
        return [h.kind for h in self.heard[before:]]

    def seconds(self, index: int = -1) -> float:
        return len(self.heard[index].pcm) / 2 / RATE


def test_talk_without_the_wake_word_is_ignored():
    mic = Mic()
    assert mic.play(sound(1, QUIET), sound(3), sound(2, QUIET), sound(8), sound(2, QUIET)) == []
    assert mic.listener.mode == STANDBY


def test_the_wake_word_and_the_request_in_one_breath():
    mic = Mic()
    kinds = mic.play(sound(1, QUIET), sound(2.5, wake_at=0.9), sound(1.5, QUIET))
    assert kinds == ["wake", "utterance"]
    utterance = mic.heard[-1]
    assert utterance.by_word, "the recording starts with the wake word"
    # All of what was said, with a little before it and a short tail of the pause.
    assert 2.5 < mic.seconds() < 2.5 + handsfree.PRE_ROLL + 0.4
    assert mic.listener.mode == STANDBY, "what comes next is the session's call"


def test_the_name_alone_then_the_request():
    mic = Mic()
    # "Hey Nova." The spotter fires a moment after the name, in the pause.
    assert mic.play(sound(1, QUIET), sound(0.8), sound(0.5, QUIET, wake_at=0.3)) == ["wake"]
    assert mic.listener.mode == AWAKE
    assert mic.play(sound(1.0, QUIET), sound(1.6), sound(1.2, QUIET)) == ["utterance"]
    assert not mic.heard[-1].by_word, "the wake word is not in this recording"
    assert 1.6 < mic.seconds() < 2.4


def test_awake_but_nobody_speaks_goes_back_to_standby():
    mic = Mic()
    mic.play(sound(1, QUIET), sound(0.8), sound(0.5, QUIET, wake_at=0.3))
    assert mic.play(sound(handsfree.AWAKE_TIMEOUT + 0.5, QUIET)) == ["sleep"]
    assert mic.listener.mode == STANDBY
    assert mic.play(sound(2), sound(2, QUIET)) == [], "and the next talk is ignored again"


def test_a_tap_wakes_it_without_the_wake_word():
    mic = Mic(wake=False)
    assert not mic.listener.has_wake_word
    assert mic.play(sound(2), sound(1, QUIET)) == []
    mic.listener.wake()
    assert mic.play(sound(0.5, QUIET), sound(1.5), sound(1, QUIET)) == ["utterance"]
    assert not mic.heard[-1].by_word


def test_a_pause_inside_a_sentence_does_not_end_it():
    mic = Mic()
    mic.listener.wake()
    kinds = mic.play(sound(0.3, QUIET), sound(1.0), sound(0.4, QUIET), sound(1.0), sound(1.2, QUIET))
    assert kinds == ["utterance"]
    assert mic.seconds() > 2.4, "both halves are in one recording"


def test_a_click_is_not_an_utterance():
    mic = Mic()
    mic.listener.wake()
    assert mic.play(sound(0.5, QUIET), sound(0.12), sound(1.5, QUIET)) == []
    assert mic.listener.mode == AWAKE, "still waiting for the request"
    assert mic.play(sound(1.0), sound(1.0, QUIET)) == ["utterance"]


def test_a_very_long_utterance_is_cut_at_what_whisper_can_read():
    mic = Mic()
    mic.listener.wake()
    assert mic.play(sound(40)) == ["utterance"]
    assert mic.seconds() <= handsfree.MAX_UTTERANCE + 0.1


def test_while_the_assistant_speaks_the_microphone_is_ignored():
    mic = Mic()
    mic.listener.deafen(3.0)
    assert mic.play(sound(2.8, wake_at=1.0)) == [], "its own voice, wake word and all"
    assert mic.play(sound(0.5, QUIET), sound(1, QUIET), sound(2.0, wake_at=0.8), sound(1.2, QUIET)) == ["wake", "utterance"]
    assert mic.wake.resets == 1, "what it half heard of itself is forgotten"


def test_after_an_answer_a_reply_needs_no_wake_word():
    mic = Mic()
    mic.listener.deafen(2.0)        # the answer is being played
    mic.listener.follow_up(8.0)     # and may be replied to for 8 seconds after it
    assert mic.listener.mode == AWAKE
    assert mic.play(sound(2.0), sound(5.0, QUIET)) == [], "the answer itself, then a silence shorter than the window"
    assert mic.play(sound(1.5), sound(1.0, QUIET)) == ["utterance"]
    assert not mic.heard[-1].by_word


def test_the_follow_up_window_closes():
    mic = Mic()
    mic.listener.follow_up(8.0)
    assert mic.play(sound(8.5, QUIET)) == ["sleep"]
    assert mic.play(sound(2), sound(2, QUIET)) == []


def test_the_wake_word_still_works_while_a_request_runs():
    mic = Mic()
    mic.play(sound(1, QUIET), sound(2.0, wake_at=0.9), sound(1.2, QUIET))
    assert mic.listener.mode == STANDBY  # the request is running; the session has not said what is next
    assert mic.play(sound(1.5, wake_at=0.8), sound(1.2, QUIET)) == ["wake", "utterance"]  # "Hey Nova, stop"


def test_any_chunk_size_and_sample_rate():
    for chunk in (160, 333, 4096):
        mic = Mic()
        assert mic.play(sound(1, QUIET), sound(2.5, wake_at=0.9), sound(1.5, QUIET), chunk=chunk) == ["wake", "utterance"]
    mic = Mic()
    mic.listener.wake()
    eight = (np.concatenate([sound(0.5, QUIET), sound(1.5), sound(1.5, QUIET)])[::2] * 32767).astype("<i2").tobytes()
    kinds = []
    for start in range(0, len(eight), 1600):
        kinds += [h.kind for h in mic.listener.feed(eight[start:start + 1600], 8000)]
        mic.clock.now += 0.1
    assert kinds == ["utterance"]


@pytest.mark.parametrize("text, name, rest", [
    ("Hey Nova, open Notepad.", "Nova", "open Notepad."),
    ("Hey, Nova. Open Notepad.", "Nova", "Open Notepad."),
    ("hey nova", "Nova", ""),
    ("Okay Nova what time is it?", "Nova", "what time is it?"),
    ("OK, Nova, what time is it?", "Nova", "what time is it?"),
    ("Hey Noah, open Notepad.", "Nova", "open Notepad."),              # written a little differently
    ("Hey Zira, play some music", "Zyra", "play some music"),
    ("Hey up grade, save this", "Upgrade", "save this"),                # in two words
    ("Hey Big Blue, stop", "Big Blue", "stop"),
    ("Nova, open Notepad", "Nova", "open Notepad"),                     # the "hey" was swallowed
    ("and then I said hey Nova open the door", "Nova", "open the door"),  # someone was already talking
    ("Hey Jarvis! What's the weather?", "Jarvis", "What's the weather?"),
])
def test_the_wake_phrase_comes_off_the_transcript(text, name, rest):
    assert strip_wake(text, name) == (True, rest)


@pytest.mark.parametrize("text, name", [
    ("They went to the shop yesterday.", "Nova"),
    ("Hey, could you pass the salt?", "Nova"),
    ("Open Notepad and write a note.", "Upgrade"),
    ("", "Nova"),
    ("Hey Nova", ""),
])
def test_a_transcript_without_the_wake_phrase(text, name):
    assert strip_wake(text, name) == (False, text.strip())


def test_after_a_tap_only_a_real_greeting_comes_off():
    # Tapped, then spoke: nothing was verified by the wake word, so "upgrade"
    # here is the request's own first word.
    assert strip_wake("Upgrade the graphics driver", "Upgrade", anywhere=False) == (False, "Upgrade the graphics driver")
    assert strip_wake("Hey Upgrade, open Notepad", "Upgrade", anywhere=False) == (True, "open Notepad")
    assert strip_wake("I said hey Upgrade open Notepad", "Upgrade", anywhere=False) == (False, "I said hey Upgrade open Notepad")
