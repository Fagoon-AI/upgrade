"""The client loop against an in-process WebSocket server playing the brain."""

import asyncio
import json

import websockets
from upgrade_companion.client import Companion
from upgrade_companion.desktop import FakeDesktop


class FakeMic:
    rate = 16000

    def __init__(self):
        self.recording = False
        self.on_chunk = None

    def start(self, on_chunk):
        self.recording, self.on_chunk = True, on_chunk
        on_chunk(b"\x01\x00" * 1600)
        on_chunk(b"\x02\x00" * 1600)

    def stop(self):
        self.recording = False


class FakeSpeaker:
    def __init__(self):
        self.events = []

    def begin(self, rate): self.events.append(("begin", rate))
    def feed(self, data): self.events.append(("feed", data))
    def end(self): self.events.append(("end",))
    def stop(self): self.events.append(("stop",))


class FakeConfirm:
    def __init__(self, answer=True):
        self.answer, self.asked, self.dismissed = answer, [], 0

    def ask(self, ident, command, reason, on_answer):
        self.asked.append((ident, command, reason))
        if self.answer is not None:
            on_answer(ident, self.answer)

    def dismiss(self, ident=None):
        self.dismissed += 1


def play(brain, **parts):
    """Run a companion against `brain(ws, companion)` until the brain is done."""

    async def main():
        failure = []

        async def handler(ws):
            try:
                await brain(ws, companion)
            except BaseException as e:  # noqa: BLE001 - surfaced below
                failure.append(e)
            finally:
                companion.close()

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            companion = Companion(f"ws://127.0.0.1:{port}/api/v1/live/session", parts.pop("desktop", FakeDesktop()),
                                  secret=parts.pop("secret", "s3cret"), **parts)
            await asyncio.wait_for(companion.run(), 10)
        if failure:
            raise failure[0]
        return companion

    return asyncio.run(main())


async def recv(ws, kind=None):
    while True:
        message = await asyncio.wait_for(ws.recv(), 5)
        if isinstance(message, bytes):
            if kind is bytes:
                return message
            continue
        data = json.loads(message)
        if kind in (None, data["type"]):
            return data


async def hello(ws):
    message = await recv(ws, "hello")
    await ws.send(json.dumps({"type": "ready", "session": "s1", "speech": {"stt": True, "tts": True},
                              "computer": {"connected": True, "name": message["name"]},
                              "model": {"provider": "ollama", "name": "qwen"}}))
    return message


def test_hello_with_secret_and_capabilities():
    seen = {}

    async def brain(ws, companion):
        seen.update(await hello(ws))

    play(brain, microphone=FakeMic(), speaker=FakeSpeaker(), name="Desk")
    assert seen["role"] == "computer" and seen["secret"] == "s3cret" and "token" not in seen
    assert seen["name"] == "Desk" and seen["version"] == 1
    assert seen["capabilities"] == ["screen", "input", "mic", "speaker"]


def test_hello_with_token_and_no_voice():
    seen = {}

    async def brain(ws, companion):
        seen.update(await hello(ws))

    play(brain, secret=None, token="jwt")
    assert seen["token"] == "jwt" and "secret" not in seen
    assert seen["capabilities"] == ["screen", "input"]


def test_observe_returns_the_screen_without_password_values():
    out = {}

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "observe", "id": "r1"}))
        out.update(await recv(ws, "result"))

    play(brain)
    assert out["id"] == "r1" and out["ok"] is True and out["error"] == ""
    screen = out["screen"]
    assert screen["window"] == "Untitled - Notepad" and screen["app"] == "notepad.exe"
    assert {"id": 1, "role": "menu item", "name": "File", "value": "", "enabled": True, "focused": False,
            "password": False} in screen["elements"]
    secret = next(e for e in screen["elements"] if e["name"] == "Secret")
    assert secret["password"] is True and secret["value"] == ""


def test_commands_run_in_order_and_each_result_has_the_new_screen():
    desktop, results = FakeDesktop(), []

    async def brain(ws, companion):
        await hello(ws)
        commands = [
            {"kind": "type", "element": 2, "name": "Text editor", "text": "hello"},
            {"kind": "type", "element": None, "text": " world"},
            {"kind": "press", "element": 1, "name": "File"},
            {"kind": "key", "keys": "ctrl+s"},
            {"kind": "scroll", "direction": "down", "amount": 3},
            {"kind": "open", "target": "Calculator"},
        ]
        for n, command in enumerate(commands):
            await ws.send(json.dumps({"type": "command", "id": f"r{n}", **command}))
        for _ in commands:
            results.append(await recv(ws, "result"))

    play(brain, desktop=desktop)
    assert [r["id"] for r in results] == [f"r{n}" for n in range(6)]
    assert all(r["ok"] for r in results)
    assert desktop.calls == [
        ("type", 2, "hello"), ("type", None, " world"), ("press", 1), ("key", "ctrl+s"),
        ("scroll", "down", 3), ("open", "Calculator"),
    ]
    editor = next(e for e in results[1]["screen"]["elements"] if e["id"] == 2)
    assert editor["value"] == "hello world"
    assert results[-1]["screen"]["window"] == "Calculator"


def test_failed_and_malformed_commands_report_an_error_and_keep_going():
    desktop, results = FakeDesktop(), []

    async def brain(ws, companion):
        await hello(ws)
        bad = [
            {"kind": "press", "element": 99},                       # no such control
            {"kind": "press"},                                      # nothing named
            {"kind": "type", "element": 2},                         # no text
            {"kind": "key", "keys": "ctrl+banana"},                 # unknown key
            {"kind": "scroll", "direction": "sideways"},
            {"kind": "open", "target": "  "},
            {"kind": "format-disk"},                                # unknown command
            {"kind": "press", "element": True},                     # not a number
        ]
        for n, command in enumerate(bad):
            await ws.send(json.dumps({"type": "command", "id": f"b{n}", **command}))
            results.append(await recv(ws, "result"))
        await ws.send(json.dumps({"type": "command", "id": "ok", "kind": "press", "element": 3}))
        results.append(await recv(ws, "result"))

    play(brain, desktop=desktop)
    for r in results[:-1]:
        assert r["ok"] is False and r["error"], r
        assert "elements" in r["screen"]                            # a failure still shows the screen
    assert "no longer on the screen" in results[0]["error"]
    assert results[-1]["ok"] is True
    assert desktop.calls == [("press", 99), ("press", 3)]           # nothing else reached the computer


def test_a_stale_element_is_found_again_by_name():
    desktop, results = FakeDesktop(), []

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "command", "id": "a", "kind": "press", "element": 42, "name": "close"}))
        results.append(await recv(ws, "result"))
        await ws.send(json.dumps({"type": "command", "id": "b", "kind": "type", "name": "Text editor", "text": "x"}))
        results.append(await recv(ws, "result"))

    play(brain, desktop=desktop)
    assert [r["ok"] for r in results] == [True, True]
    assert desktop.calls == [("press", 42), ("press", 3), ("type", 2, "x")]


def test_desktop_errors_are_reported_not_raised():
    desktop, results = FakeDesktop(), []
    desktop.fail_next = "The window belongs to an administrator program."

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "command", "id": "a", "kind": "key", "keys": "enter"}))
        results.append(await recv(ws, "result"))

    play(brain, desktop=desktop)
    assert results[0]["ok"] is False and "administrator" in results[0]["error"]


def test_bad_messages_are_skipped():
    out = {}

    async def brain(ws, companion):
        await hello(ws)
        await ws.send("this is not json")
        await ws.send(json.dumps(["a", "list"]))
        await ws.send(json.dumps({"no": "type"}))
        await ws.send(json.dumps({"type": 7}))
        await ws.send(json.dumps({"type": "something.new", "x": 1}))
        await ws.send(json.dumps({"type": "command", "kind": "press", "element": 1}))  # no id: cannot be answered
        await ws.send(json.dumps({"type": "confirm"}))                                 # no id
        await ws.send(json.dumps({"type": "say", "audio": True, "rate": "fast"}))      # bad rate
        await ws.send(b"\x00\x01")                                                     # audio with no speaker
        await ws.send(json.dumps({"type": "observe", "id": "still-alive"}))
        out.update(await recv(ws, "result"))

    play(brain)
    assert out["id"] == "still-alive" and out["ok"] is True


def test_confirm_is_asked_and_answered():
    confirm, replies = FakeConfirm(answer=True), []

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "confirm", "id": "c1", "command": 'press "Send"',
                                  "reason": "sends a message"}))
        replies.append(await recv(ws, "confirm.reply"))
        await ws.send(json.dumps({"type": "step", "n": 1, "command": 'press "Send"', "state": "running"}))
        await ws.send(json.dumps({"type": "observe", "id": "sync"}))
        await recv(ws, "result")

    play(brain, confirm=confirm)
    assert confirm.asked == [("c1", 'press "Send"', "sends a message")]
    assert replies == [{"type": "confirm.reply", "id": "c1", "ok": True}]
    assert confirm.dismissed >= 1          # the box is closed once the step moves on


def test_confirm_declined():
    replies = []

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "confirm", "id": "c2", "command": "key alt+f4", "reason": "closes"}))
        replies.append(await recv(ws, "confirm.reply"))

    play(brain, confirm=FakeConfirm(answer=False))
    assert replies[0]["ok"] is False


def test_speech_is_played_at_the_given_rate():
    speaker = FakeSpeaker()

    async def brain(ws, companion):
        await hello(ws)
        await ws.send(json.dumps({"type": "say", "text": "Done.", "rate": 22050, "audio": True}))
        await ws.send(b"\x01\x00\x02\x00")
        await ws.send(b"\x03\x00")
        await ws.send(json.dumps({"type": "say.end"}))
        await ws.send(json.dumps({"type": "say", "text": "Text only.", "audio": False}))
        await ws.send(json.dumps({"type": "observe", "id": "sync"}))
        await recv(ws, "result")

    play(brain, speaker=speaker)
    assert speaker.events[:4] == [("begin", 22050), ("feed", b"\x01\x00\x02\x00"), ("feed", b"\x03\x00"), ("end",)]
    assert ("begin", 16000) not in speaker.events       # no audio follows a text-only say


def test_talk_keys_stream_the_microphone_between_start_and_end():
    mic, speaker, got = FakeMic(), FakeSpeaker(), []

    async def brain(ws, companion):
        await hello(ws)
        await companion.on_hotkey("talk.start")
        companion._talk_started -= 1                      # held for a second
        await companion.on_hotkey("talk.end")
        got.append(await recv(ws, "audio.start"))
        got.append(await recv(ws, bytes))
        got.append(await recv(ws, bytes))
        got.append(await recv(ws, "audio.end"))

    play(brain, microphone=mic, speaker=speaker)
    assert got == [{"type": "audio.start", "rate": 16000}, b"\x01\x00" * 1600, b"\x02\x00" * 1600,
                   {"type": "audio.end"}]
    assert ("stop",) in speaker.events                    # talking cuts the agent's speech off
    assert not mic.recording


def test_a_slip_of_the_fingers_is_cancelled_and_stop_is_sent():
    mic, got = FakeMic(), []

    async def brain(ws, companion):
        await hello(ws)
        await companion.on_hotkey("talk.start")
        await companion.on_hotkey("talk.end")             # released at once
        got.append(await recv(ws, "audio.cancel"))
        await companion.on_hotkey("stop")
        got.append(await recv(ws, "stop"))

    play(brain, microphone=mic, speaker=FakeSpeaker())
    assert got == [{"type": "audio.cancel"}, {"type": "stop"}]


def test_reconnects_after_the_connection_drops():
    async def main():
        connections = []

        async def handler(ws):
            connections.append(await recv(ws, "hello"))
            if len(connections) == 1:
                await ws.close()                           # the backend restarts
                return
            await ws.send(json.dumps({"type": "observe", "id": "again"}))
            connections.append(await recv(ws, "result"))
            companion.close()

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            companion = Companion(f"ws://127.0.0.1:{port}/x", FakeDesktop(), secret="s")
            await asyncio.wait_for(companion.run(), 15)
        return connections

    connections = asyncio.run(main())
    assert len(connections) == 3 and connections[2]["id"] == "again"


def test_main_needs_credentials_and_doctor_reports_non_windows(monkeypatch, capsys):
    from upgrade_companion.__main__ import main

    monkeypatch.delenv("UPGRADE_LIVE_SECRET", raising=False)
    monkeypatch.delenv("UPGRADE_LIVE_TOKEN", raising=False)
    assert main([]) == 2
    assert main(["doctor"]) == 1
    assert "not running Windows" in capsys.readouterr().out
