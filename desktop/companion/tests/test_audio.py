import threading
import time

import pytest
from upgrade_companion.audio import (
    Microphone,
    SampleAligner,
    Speaker,
    chunk_bytes,
    frames,
    peak,
)


def test_chunk_size_is_100_ms_of_16_bit_mono():
    assert chunk_bytes(16000) == 3200
    assert chunk_bytes(22050) % 2 == 0


def test_frames_split_evenly_with_a_short_tail():
    pcm = bytes(range(10))
    assert list(frames(pcm, 4)) == [pcm[0:4], pcm[4:8], pcm[8:10]]
    assert list(frames(b"", 4)) == []
    with pytest.raises(ValueError):
        list(frames(pcm, 3))


def test_sample_aligner_rejoins_split_samples():
    aligner = SampleAligner()
    assert aligner.feed(b"\x01\x02\x03") == b"\x01\x02"
    assert aligner.feed(b"\x04") == b"\x03\x04"
    assert aligner.feed(b"") == b""
    aligner.feed(b"\x05")
    aligner.reset()
    assert aligner.feed(b"\x06\x07") == b"\x06\x07"


def test_peak():
    assert peak(b"") == 0
    assert peak((100).to_bytes(2, "little", signed=True) + (-2000).to_bytes(2, "little", signed=True)) == 2000


class FakeInput:
    def __init__(self, **options):
        self.options, self.started, self.closed = options, False, False

    def start(self):
        self.started = True
        for _ in range(3):
            self.options["callback"](b"\x01\x00" * 1600, 1600, None, None)

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True


def test_microphone_streams_chunks_at_16_khz_mono():
    streams, chunks = [], []
    mic = Microphone(stream_factory=lambda **o: streams.append(FakeInput(**o)) or streams[-1])
    mic.start(chunks.append)
    assert mic.recording
    assert streams[0].options["samplerate"] == 16000 and streams[0].options["channels"] == 1
    assert streams[0].options["dtype"] == "int16" and streams[0].options["blocksize"] == 1600
    assert chunks == [b"\x01\x00" * 1600] * 3
    mic.start(chunks.append)                # already recording: nothing new opens
    assert len(streams) == 1
    mic.stop()
    assert not mic.recording and streams[0].closed
    mic.stop()                              # stopping twice is fine


class FakeOutput:
    def __init__(self, **options):
        self.options, self.written, self.aborted = options, [], False
        self.block = threading.Event()
        self.block.set()

    def start(self): pass
    def stop(self): pass
    def close(self): pass

    def abort(self):
        self.aborted = True

    def write(self, data):
        self.block.wait(2)
        self.written.append(bytes(data))


def wait_until(check, seconds=2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_speaker_plays_what_it_is_fed_at_the_given_rate():
    outputs = []
    speaker = Speaker(stream_factory=lambda **o: outputs.append(FakeOutput(**o)) or outputs[-1])
    speaker.begin(22050)
    speaker.feed(b"\x01\x02\x03")           # a sample split across two frames
    speaker.feed(b"\x04")
    speaker.end()
    assert wait_until(lambda: not speaker.active)
    assert outputs[0].options["samplerate"] == 22050
    assert b"".join(outputs[0].written) == b"\x01\x02\x03\x04"


def test_speaker_stop_cuts_playback_short():
    outputs = []
    speaker = Speaker(stream_factory=lambda **o: outputs.append(FakeOutput(**o)) or outputs[-1])
    speaker.begin(16000)
    assert wait_until(lambda: outputs)
    outputs[0].block.clear()                # the device is busy playing
    speaker.feed(b"\x00\x00" * 16000 * 5)   # five seconds of audio
    time.sleep(0.05)
    speaker.stop()
    outputs[0].block.set()
    assert wait_until(lambda: outputs[0].aborted)
    assert len(b"".join(outputs[0].written)) < 16000 * 2 * 5
    speaker.feed(b"\x00\x00")               # after stop: ignored, no error


def test_speaker_without_a_device_does_not_raise():
    def broken(**options):
        raise OSError("no output device")

    speaker = Speaker(stream_factory=broken)
    speaker.begin(16000)
    speaker.feed(b"\x00\x00")
    speaker.end()
    assert wait_until(lambda: not speaker.active)
