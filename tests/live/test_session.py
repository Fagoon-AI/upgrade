"""The Live WebSocket: signing in, and a computer and a viewer sharing a session."""

import json
import time

import jwt
import numpy as np
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api.v1.routers import live
from src.core.settings import system_setting
from src.services.live import hub as hub_module
from src.services.live import profile as profiles
from src.services.live import speech

from .sim import SimDesktop
from .test_agent import Script
from .test_handsfree import FakeWake, sound

SECRET = "companion-secret"
USER = {"x-test-user": "11111111-1111-1111-1111-111111111111"}


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("LIVE_COMPANION_SECRET", SECRET)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(system_setting, "jwt_secret", "a-test-signing-key-that-is-long-enough")
    monkeypatch.setattr(hub_module, "_hubs", {})
    monkeypatch.setattr(hub_module, "default_model", lambda: {"provider": "test", "name": "script"})
    monkeypatch.setattr(hub_module, "GREETING_DELAY", 0.0)
    monkeypatch.setattr(hub_module, "ECHO_MARGIN", 0.0)
    monkeypatch.setattr(speech, "stt_available", lambda: True)
    monkeypatch.setattr(speech, "tts_available", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda voice=None: None)
    monkeypatch.setattr(speech, "voices", lambda: [{"id": "john", "name": "John"}, {"id": "cori", "name": "Cori"}])
    # Hands-free listening, without the models: a window is speech when it is
    # loud, and the wake word is a marker sample (see `sound`).
    monkeypatch.setattr(speech, "wake_ready_for", lambda phrases: bool(phrases))
    monkeypatch.setattr(speech, "new_wake_stream", lambda phrases: FakeWake() if phrases else None)
    monkeypatch.setattr(speech, "new_vad", lambda: lambda window: float(np.mean(np.abs(window))) > 0.1)
    app = FastAPI()

    async def transcribe(pcm, rate=16000):
        if not pcm:
            return ""
        return app.state.heard.pop(0) if app.state.heard else "open notepad"

    async def speak(text, voice=None):
        app.state.spoken.append((text, voice))
        return b"\x01\x00" * 100, 16000

    monkeypatch.setattr(speech, "transcribe", transcribe)
    monkeypatch.setattr(speech, "speak", speak)

    @app.middleware("http")
    async def sign_in(request, call_next):  # the app's middleware does this from the login
        request.state.user_id = request.headers.get("x-test-user")
        return await call_next(request)

    app.include_router(live.router, prefix="/api/v1/live")
    app.state.brain = Script()
    app.state.heard, app.state.spoken, app.state.warmed = [], [], []

    async def brain_for(model, user_id):
        return app.state.brain

    async def warm(brain, intro=""):
        app.state.warmed.append(intro)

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
        assert ready["computer"] == {"connected": False, "name": ""}
        assert ready["speech"] == {"stt": True, "tts": True, "wake": True} and ready["version"] == 2
        assert ready["profile"]["assistant"] == "Upgrade" and ready["profile"]["voice"] == "john"
        assert ready["listening"] == {"mode": "off", "source": ""}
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
    assert TestClient(app).get("/api/v1/live/status").status_code == 401
    assert TestClient(app).get("/api/v1/live/status", headers=USER).json()["computer"] == {"connected": False, "name": ""}


# --- hands-free: the wake word, follow-ups, a tap ---
def pcm(*parts):
    return (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2").tobytes()


QUIET = 0.0
CALLED = pcm(sound(0.5, QUIET), sound(2.0, wake_at=0.6), sound(1.2, QUIET))   # "Hey Upgrade, ..." and a pause
SAID = pcm(sound(1.5), sound(1.2, QUIET))                                     # something said, and a pause


def listen(ws):
    ws.send_json({"type": "listen.start", "rate": 16000})
    assert until(ws, "listening")[-1] == {"type": "listening", "mode": "standby", "source": "viewer"}


def the_listener(app):
    return hub_module._hubs[hub_module.LOCAL].listening.listener


def wait_until(check, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "it did not happen"
        time.sleep(0.01)


def test_wake_word_then_a_conversation(app, client):
    app.state.brain = Script('say "Paris."', 'say "Rome."')
    app.state.heard = ["Hey Upgrade, what is the capital of France?", "And of Italy?"]
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        listen(viewer)
        viewer.send_bytes(CALLED)
        events = until(viewer, "done")
        assert {"type": "listening", "mode": "awake", "source": "viewer"} in events
        # The name is not part of the request.
        assert {"type": "transcript", "text": "what is the capital of France?", "source": "voice"} in events
        assert [e["text"] for e in events if e["type"] == "say"] == ["Paris."]
        # It answered aloud: a reply needs no wake word for a while.
        assert until(viewer, "listening")[-1] == {"type": "listening", "mode": "awake", "source": "viewer", "follow_up": True}
        assert until(viewer, "status")[-1]["state"] == "listening"
        time.sleep(0.05)  # the answer (a few milliseconds of it, here) has been played
        viewer.send_bytes(SAID)
        events = until(viewer, "done")
        assert {"type": "transcript", "text": "And of Italy?", "source": "voice"} in events
        assert [e["text"] for e in events if e["type"] == "say"] == ["Rome."]

        assert until(viewer, "listening")[-1]["follow_up"] is True
        viewer.send_json({"type": "listen.stop"})
        assert until(viewer, "listening")[-1] == {"type": "listening", "mode": "off", "source": ""}


def test_talk_that_only_sounded_like_the_wake_word_is_not_a_request(app, client):
    app.state.heard = ["They upgraded the notepad."]
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        listen(viewer)
        viewer.send_bytes(CALLED)
        events = until(viewer, "listening")           # awake: the wake word model fired
        events += until(viewer, "listening")          # ...but the words were not for the assistant
        assert [e["mode"] for e in events if e["type"] == "listening"] == ["awake", "standby"]
        assert not [e for e in events if e["type"] == "transcript"]


def test_the_name_alone_then_the_request(app, client):
    app.state.brain = Script('say "Ten past nine."')
    app.state.heard = ["Hey, Upgrade.", "What time is it?"]
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        listen(viewer)
        listener = the_listener(app)
        viewer.send_bytes(pcm(sound(0.5, QUIET), sound(0.8, wake_at=0.5), sound(1.2, QUIET)))
        wait_until(lambda: not app.state.heard[1:] and listener.mode == "awake")  # heard, and waiting for the rest
        viewer.send_bytes(SAID)
        events = until(viewer, "done")
        assert {"type": "transcript", "text": "What time is it?", "source": "voice"} in events


def test_a_tap_takes_a_request_without_the_wake_word(app, client):
    app.state.brain = Script('say "Paris."')
    app.state.heard = ["What is the capital of France?"]
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        listen(viewer)
        viewer.send_bytes(SAID)                       # not called: ignored
        viewer.send_json({"type": "wake"})
        assert until(viewer, "listening")[-1]["mode"] == "awake"
        assert app.state.heard == ["What is the capital of France?"]
        viewer.send_bytes(SAID)
        assert {"type": "transcript", "text": "What is the capital of France?", "source": "voice"} in until(viewer, "done")


def test_saying_stop_by_name_ends_a_running_request(app, client):
    import asyncio

    class Slow(Script):
        async def complete(self, messages, **kw):
            await asyncio.sleep(30)

    app.state.brain = Slow()
    app.state.heard = ["Hey Upgrade, write me a poem.", "Hey Upgrade, stop."]
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        listen(viewer)
        viewer.send_bytes(CALLED)
        until(viewer, "transcript")
        viewer.send_bytes(CALLED)
        assert until(viewer, "done")[-1] == {"type": "done", "ok": False, "summary": "Stopped."}
        # Nothing was said, so it goes back to waiting for its name.
        assert until(viewer, "listening")[-1]["mode"] == "standby"


def test_without_the_wake_word_setting_only_a_tap_wakes_it(app, client):
    profiles.save(hub_module.LOCAL, {"wake": False})
    with client.websocket_connect(URL) as viewer:
        ready = hello(viewer, role="viewer", token=token())
        assert ready["speech"]["wake"] is True and ready["profile"]["wake"] is False
        listen(viewer)
        assert the_listener(app).has_wake_word is False


# --- the assistant's profile ---
def test_profile_is_shared_and_kept(app, client, tmp_path):
    with client.websocket_connect(URL) as viewer, client.websocket_connect(URL) as other:
        hello(viewer, role="viewer", token=token())
        hello(other, role="viewer", token=token())
        listen(viewer)
        until(other, "listening")
        viewer.send_json({"type": "profile", "assistant": "Nova", "user": "Sam", "voice": "cori"})
        changed = until(other, "profile")[-1]
        assert (changed["assistant"], changed["user"], changed["voice"]) == ("Nova", "Sam", "cori")
        # A new name is a new wake word: listening starts over with it.
        assert until(viewer, "listening")[-1]["mode"] == "standby"

        viewer.send_json({"type": "profile", "assistant": "!!!"})
        assert "name" in until(viewer, "error")[-1]["message"]
        viewer.send_json({"type": "profile", "voice": "nobody"})
        assert "voice" in until(viewer, "error")[-1]["message"]
    assert json.loads((tmp_path / "live_profiles.json").read_text())[hub_module.LOCAL]["assistant"] == "Nova"

    http = TestClient(app, headers=USER)
    assert http.get("/api/v1/live/profile").json()["assistant"] == "Nova"
    assert http.put("/api/v1/live/profile", json={"persona": "Dry, brief."}).json()["persona"] == "Dry, brief."
    assert http.put("/api/v1/live/profile", json={"wake": "yes"}).status_code == 422
    assert TestClient(app).get("/api/v1/live/profile").status_code == 401


def test_the_assistant_introduces_itself_to_the_model(app, client):
    profiles.save(hub_module.LOCAL, {"assistant": "Nova", "user": "Sam", "persona": "Dry, brief."})
    app.state.brain = Script('say "Paris."')
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        viewer.send_json({"type": "text", "text": "what is the capital of France?"})
        until(viewer, "done")
    system = app.state.brain.system
    assert "Your name is Nova" in system and "Sam" in system and "Dry, brief." in system


def test_the_model_is_warmed_with_the_prompt_requests_will_use(app, client):
    """The introduction opens the prompt: warmed with another, the first answer waits for all of it again."""
    profiles.save(hub_module.LOCAL, {"assistant": "Nova"})
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        wait_until(lambda: app.state.warmed)
        assert app.state.warmed == [profiles.introduction(profiles.load(hub_module.LOCAL))] and "Nova" in app.state.warmed[0]
        viewer.send_json({"type": "profile", "assistant": "Atlas"})
        until(viewer, "profile")
        wait_until(lambda: len(app.state.warmed) == 2)
        assert "Atlas" in app.state.warmed[1]
        viewer.send_json({"type": "profile", "greeting": False})  # nothing the model reads
        until(viewer, "profile")
        viewer.send_json({"type": "settings", "speak": True})
        until(viewer, "settings")
        assert len(app.state.warmed) == 2


def test_voices_and_a_sample(app):
    http = TestClient(app, headers=USER)
    assert [v["id"] for v in http.get("/api/v1/live/voices").json()] == ["john", "cori"]
    sample = http.post("/api/v1/live/voices/cori/sample", json={"text": "Good evening."})
    assert sample.headers["content-type"] == "audio/wav" and sample.content[:4] == b"RIFF"
    assert app.state.spoken == [("Good evening.", "cori")]
    assert http.post("/api/v1/live/voices/nobody/sample", json={}).status_code == 404
    assert TestClient(app).get("/api/v1/live/voices").status_code == 401


def test_greets_once_a_day_when_set_up(app, client):
    profiles.save(hub_module.LOCAL, {"onboarded": True, "user": "Sam"})
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        said = until(viewer, "say")[-1]
        assert "Sam" in said["text"] and said["audio"] is True
        with client.websocket_connect(URL) as later:
            hello(later, role="viewer", token=token())
            later.send_json({"type": "settings", "speak": True})
            assert not [e for e in until(later, "settings") if e["type"] == "say"]


def test_no_greeting_before_the_first_run_setup(app, client):
    with client.websocket_connect(URL) as viewer:
        hello(viewer, role="viewer", token=token())
        viewer.send_json({"type": "settings", "speak": True})
        assert not [e for e in until(viewer, "settings") if e["type"] == "say"]
