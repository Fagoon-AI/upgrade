"""The Live WebSocket: signing in, and a computer and a viewer sharing a session."""

import json
import time

import jwt
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api.v1.routers import live
from src.core.settings import system_setting
from src.services.live import hub as hub_module
from src.services.live import speech

from .sim import SimDesktop
from .test_agent import Script

SECRET = "companion-secret"


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("LIVE_COMPANION_SECRET", SECRET)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(system_setting, "jwt_secret", "a-test-signing-key-that-is-long-enough")
    monkeypatch.setattr(hub_module, "_hubs", {})
    monkeypatch.setattr(hub_module, "default_model", lambda: {"provider": "test", "name": "script"})
    monkeypatch.setattr(speech, "stt_available", lambda: True)
    monkeypatch.setattr(speech, "tts_available", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: None)

    async def transcribe(pcm, rate=16000):
        return "open notepad" if pcm else ""

    async def speak(text):
        return b"\x01\x00" * 100, 16000

    monkeypatch.setattr(speech, "transcribe", transcribe)
    monkeypatch.setattr(speech, "speak", speak)
    app = FastAPI()
    app.include_router(live.router, prefix="/api/v1/live")
    app.state.brain = Script()

    async def brain_for(model, user_id):
        return app.state.brain

    async def warm(brain):
        return None

    monkeypatch.setattr(hub_module, "brain_for", brain_for)
    monkeypatch.setattr(hub_module, "warm", warm)
    return app


def token(user="11111111-1111-1111-1111-111111111111", secret=None, **claims):
    return jwt.encode({"_id": user, "exp": int(time.time()) + 600, **claims}, secret or system_setting.jwt_secret,
                      algorithm=system_setting.JWT_ALGORITHM)


URL = "/api/v1/live/session"


@pytest.fixture
def client(app):
    """Entered, so every WebSocket of a test runs on one event loop, as on a real server."""
    with TestClient(app) as client:
        yield client


def hello(ws, **fields):
    ws.send_json({"type": "hello", **fields})
    return ws.receive_json()


def until(ws, kind):
    """Events up to and including the first of this type (speech audio is skipped)."""
    seen = []
    while True:
        message = ws.receive()
        if message["type"] == "websocket.close":
            raise WebSocketDisconnect(code=message.get("code", 1000))
        if message.get("text") is None:
            continue
        seen.append(json.loads(message["text"]))
        if seen[-1]["type"] == kind:
            return seen


def next_request(computer):
    """The next observe or command sent to the computer (it also gets everyone's events)."""
    while True:
        message = computer.receive_json()
        if message["type"] in ("observe", "command"):
            return message


def serve(computer, desk, count=1):
    """Answer `count` observe/command messages the way the companion does."""
    import asyncio

    for _ in range(count):
        message = next_request(computer)
        if message["type"] == "observe":
            computer.send_json({"type": "result", "id": message["id"], "ok": True, "screen": desk.screen_dict()})
        else:
            ok, error, _ = asyncio.run(desk.execute({k: v for k, v in message.items() if k not in ("type", "id")}))
            computer.send_json({"type": "result", "id": message["id"], "ok": ok, "error": error, "screen": desk.screen_dict()})


@pytest.mark.parametrize("first", [
    {"type": "text", "text": "open notepad"},            # not a hello
    {"type": "hello", "role": "viewer"},                  # no credentials
    {"type": "hello", "role": "viewer", "token": "junk"},
    {"type": "hello", "role": "computer", "secret": "wrong"},
    {"type": "hello", "role": "viewer", "secret": SECRET},  # the secret is for the computer only
])
def test_sign_in_is_required(app, first):
    with TestClient(app).websocket_connect(URL) as ws:
        ws.send_json(first)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4401


def test_token_signed_with_another_key_or_expired_is_refused(app):
    for bad in (token(secret="someone-elses-key-someone-elses-key"), token(exp=int(time.time()) - 10)):
        with TestClient(app).websocket_connect(URL) as ws:
            ws.send_json({"type": "hello", "role": "viewer", "token": bad})
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_login_cookie_signs_in_only_from_the_apps_own_pages(app):
    client = TestClient(app, cookies={"jwt": token()})
    with client.websocket_connect(URL, headers={"origin": "http://localhost:3000"}) as ws:
        assert hello(ws, role="viewer")["type"] == "ready"
    with client.websocket_connect(URL, headers={"origin": "https://evil.example"}) as ws:
        ws.send_json({"type": "hello", "role": "viewer"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4403


def test_viewer_and_computer_share_a_session(app, client):
    desk = SimDesktop()
    with client.websocket_connect(URL) as viewer, client.websocket_connect(URL) as computer:
        ready = hello(viewer, role="viewer", token=token())
        assert ready["computer"] == {"connected": False, "name": ""} and ready["speech"] == {"stt": True, "tts": True}
        assert hello(computer, role="computer", secret=SECRET, name="DESK-1", capabilities=["screen", "input"])["type"] == "ready"
        assert viewer.receive_json() == {"type": "computer", "connected": True, "name": "DESK-1"}

        viewer.send_json({"type": "text", "text": "open notepad"})
        serve(computer, desk, 2)  # observe, then the open command
        events = until(viewer, "done")
        assert events[0] == {"type": "transcript", "text": "open notepad", "source": "text"}
        assert [e["state"] for e in events if e["type"] == "step"] == ["running", "done"]
        assert events[-1] == {"type": "done", "ok": True, "summary": "Done."}
        assert desk.active.title == "Untitled - Notepad"
        assert until(computer, "done")[-1]["ok"] is True  # the computer sees the same events


def test_spoken_request_and_spoken_answer(app, client):
    app.state.brain = Script('say "Paris."')
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        viewer.send_json({"type": "audio.start", "rate": 16000})
        viewer.send_bytes(b"\x00\x01" * 8000)
        viewer.send_json({"type": "audio.end"})
        events = until(viewer, "say")
        assert {"type": "transcript", "text": "open notepad", "source": "voice"} in events
        # no computer: "open notepad" cannot run, and the user is told so, aloud
        assert events[-1]["audio"] is True and "desktop app" in events[-1]["text"]
        assert viewer.receive_bytes() == b"\x01\x00" * 100
        assert viewer.receive_json() == {"type": "say.end"}
        assert until(viewer, "done")[-1]["ok"] is False

        viewer.send_json({"type": "settings", "speak": False})
        assert until(viewer, "settings")[-1]["speak"] is False
        viewer.send_json({"type": "text", "text": "what is the capital of France?"})
        said = until(viewer, "say")[-1]
        assert said["text"] == "Paris." and said["audio"] is False


def test_confirmation_goes_to_every_client_and_first_answer_counts(app, client):
    desk = SimDesktop()
    desk.start("mail", composing=True)
    app.state.brain = Script('press "Send"', "done")
    with client.websocket_connect(URL) as viewer, client.websocket_connect(URL) as computer:
        hello(viewer, role="viewer", token=token())
        hello(computer, role="computer", secret=SECRET)
        viewer.receive_json()
        viewer.send_json({"type": "text", "text": "send it"})
        serve(computer, desk, 1)
        ask = until(viewer, "confirm")[-1]
        assert ask["command"] == 'press "Send"' and until(computer, "confirm")[-1]["id"] == ask["id"]
        viewer.send_json({"type": "confirm.reply", "id": ask["id"], "ok": True})
        serve(computer, desk, 1)
        assert until(viewer, "done")[-1]["ok"] is True and len(desk.sent) == 1


def test_results_are_only_taken_from_the_computer(app, client):
    desk = SimDesktop()
    with client.websocket_connect(URL) as viewer, client.websocket_connect(URL) as computer:
        hello(viewer, role="viewer", token=token())
        hello(computer, role="computer", secret=SECRET)
        viewer.receive_json()
        viewer.send_json({"type": "text", "text": "open notepad"})
        observe = next_request(computer)
        viewer.send_json({"type": "result", "id": observe["id"], "ok": True, "screen": {"window": "Fake"}})  # ignored
        computer.send_json({"type": "result", "id": observe["id"], "ok": True, "screen": desk.screen_dict()})
        serve(computer, desk, 1)
        assert until(viewer, "done")[-1]["ok"] is True


def test_stop_and_busy(app, client):
    import asyncio

    class Slow(Script):
        async def complete(self, messages, **kw):
            await asyncio.sleep(30)

    app.state.brain = Slow()
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        viewer.send_json({"type": "text", "text": "write me a poem"})
        until(viewer, "status")
        viewer.send_json({"type": "text", "text": "and another"})
        assert "still working" in until(viewer, "error")[-1]["message"]
        viewer.send_json({"type": "stop"})
        assert until(viewer, "done")[-1] == {"type": "done", "ok": False, "summary": "Stopped."}


def test_computer_going_away_fails_the_step_instead_of_hanging(app, client):
    app.state.brain = Script()
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        with client.websocket_connect(URL) as computer:
            hello(computer, role="computer", secret=SECRET)
            viewer.receive_json()
            viewer.send_json({"type": "text", "text": "open notepad"})
            next_request(computer)  # the observe; never answered
        events = until(viewer, "done")
        assert {"type": "computer", "connected": False, "name": ""} in events and events[-1]["ok"] is False


def test_settings_are_kept(app, tmp_path):
    with TestClient(app).websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        viewer.send_json({"type": "settings", "model": {"provider": "openai", "name": "gpt-4o"}, "confirmations": False})
        assert until(viewer, "settings")[-1]["model"] == {"provider": "openai", "name": "gpt-4o"}
    saved = json.loads((tmp_path / "live_settings.json").read_text())
    assert saved["local"]["confirmations"] is False and saved["local"]["model"]["name"] == "gpt-4o"


def test_status_route(app):
    assert TestClient(app).get("/api/v1/live/status").json()["computer"] == {"connected": False, "name": ""}
