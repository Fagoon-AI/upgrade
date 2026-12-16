"""The Live protocol: one WebSocket between the Live brain and its clients.

Endpoint: /api/v1/live/session. Text frames are JSON objects with a "type";
binary frames are audio (PCM, 16-bit signed little-endian, mono).

Two kinds of client connect:

- a *computer* (the Windows companion): reads the active window's controls,
  clicks, types, presses keys, opens apps, records the microphone and plays
  speech;
- a *viewer* (the Live page in the web app): shows what is happening, takes
  typed or spoken requests, answers confirmations.

A user's viewers and computer share one session: a request made in either
place runs on the computer, and every client sees the same events.

Client -> brain
---------------
hello          first message. {"role": "computer"|"viewer", "token": <login JWT>}
               or, for the companion the desktop app starts, {"secret": <LIVE_COMPANION_SECRET>}.
               A viewer in the browser may leave both out: the login cookie ("jwt")
               of the WebSocket handshake is used. Optional: "name" (machine
               name), "platform", "capabilities" (list of "screen", "input",
               "mic", "speaker").
text           {"text": "open notepad"}: a typed request.
audio.start    {"rate": 16000}: a spoken request follows as binary frames.
audio.end      the recording is complete: transcribe it and run it.
audio.cancel   drop the recording.
stop           stop the running request (also: Esc twice on the computer).
confirm.reply  {"id": "c1", "ok": true}: the answer to a "confirm".
settings       {"model": {"provider": "ollama", "name": "qwen2.5:1.5b"},
               "speak": true, "confirmations": true}: any subset.
result         computer only, the reply to "observe" and "command":
               {"id": "r1", "ok": true, "error": "", "screen": {...}}.
               After a command the computer waits for the window to settle
               and includes the new screen.

A screen is {"window": "Untitled - Notepad", "app": "notepad.exe",
"elements": [{"id": 1, "role": "button", "name": "Save", "value": "",
"enabled": true, "focused": false, "password": false}]}. Element ids are
valid until the computer sends its next screen.

Brain -> client
---------------
ready          the reply to hello: {"session": id, "speech": {"stt": bool,
               "tts": bool}, "computer": {"connected": bool, "name": str},
               "model": {"provider": str, "name": str}, "settings": {...}}.
computer       {"connected": bool, "name": str}: the computer came or went.
status         {"state": "idle"|"listening"|"thinking"|"acting"|"speaking"|"waiting"}.
transcript     {"text": "...", "source": "voice"|"text"}: the request as understood.
step           {"n": 1, "command": 'press "Save"', "state": "running"|"done"|
               "failed"|"denied"|"declined", "detail": ""}.
confirm        {"id": "c1", "command": 'press "Send"', "reason": "sends a
               message"}: ask the user; the first confirm.reply counts, and
               no reply within 60 seconds counts as "no".
say            {"text": "...", "rate": 16000, "audio": bool}: the brain speaks.
               When "audio" is true the speech follows as binary frames, then
               say.end.
say.end        the speech audio is complete.
done           {"ok": bool, "summary": "..."}: the request is finished.
error          {"message": "..."}.

To the computer only:
observe        {"id": "r1"}: send the active window's screen in a "result".
command        {"id": "r2", "kind": ...} with one of
               press   {"element": 12, "name": "Save"}
               type    {"element": 4 or null, "name": "File name", "text": "notes"}
                       (null: type at the cursor)
               key     {"keys": "ctrl+s"}
               open    {"target": "notepad"} (an app, file, folder or web address)
               scroll  {"direction": "up"|"down", "amount": 3}
               Reply with a "result".
"""

from __future__ import annotations

VERSION = 1
SAMPLE_RATE = 16000  # of the microphone audio the brain expects
CONFIRM_TIMEOUT = 60.0
COMMAND_TIMEOUT = 20.0

ROLES = ("computer", "viewer")
STATES = ("idle", "listening", "thinking", "acting", "speaking", "waiting")
COMMAND_KINDS = ("press", "type", "key", "open", "scroll")
