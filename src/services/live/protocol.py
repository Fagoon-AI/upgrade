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
               or, for the companion the desktop app starts, {"secret": <LIVE_COMPANION_SECRET>},
               or, for a paired phone, {"device": <device token>} (see Pairing).
               A viewer in the browser may leave all three out: the login cookie ("jwt")
               of the WebSocket handshake is used. Optional: "name" (machine
               name), "platform", "capabilities" (list of "screen", "input",
               "mic", "speaker").
text           {"text": "open notepad"}: a typed request.
audio.start    {"rate": 16000}: a spoken request follows as binary frames.
audio.end      the recording is complete: transcribe it and run it.
audio.cancel   drop the recording.
listen.start   {"rate": 16000}: hands-free listening. Binary frames follow without
               a break until listen.stop (any chunk size; 20 to 100 ms is good).
               The brain waits for the wake word ("Hey <assistant name>"), takes
               what is said until the speaker pauses, and runs it. For a few
               seconds after it answers, a follow-up needs no wake word. One
               client listens at a time: a new listen.start takes over.
listen.stop    stop hands-free listening.
wake           the user summoned the assistant another way (tapped the orb or
               the talk keys): take a request now, as if the wake word had
               been said. Needs listen.start. While the assistant is speaking
               it also cuts the speech short.
stop           stop the running request (also: Esc twice on the computer).
confirm.reply  {"id": "c1", "ok": true}: the answer to a "confirm".
settings       {"model": {"provider": "ollama", "name": "qwen2.5:1.5b"},
               "speak": true, "confirmations": true}: any subset.
profile        {"assistant": "Nova", ...}: change the assistant's profile, any
               subset of the fields under Profile below.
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
ready          the reply to hello: {"session": id, "version": 2, "speech": {"stt": bool,
               "tts": bool, "wake": bool}, "computer": {"connected": bool, "name": str},
               "model": {"provider": str, "name": str}, "settings": {...},
               "profile": {...}, "listening": {"mode": ..., "source": ...}}.
               "wake" says whether the wake word works here; without it
               hands-free listening still takes a request after "wake".
computer       {"connected": bool, "name": str}: the computer came or went.
status         {"state": "idle"|"listening"|"thinking"|"acting"|"speaking"|"waiting"}.
listening      {"mode": "off"|"standby"|"awake", "source": "computer"|"viewer"|""}:
               where hands-free listening stands, sent to every client.
               "standby": waiting for the wake word. "awake": taking a request,
               from the wake word, a "wake", or a follow-up. The client that is
               listening plays a short chime on "awake"; a phone can stop its
               microphone on "standby". "source" is who is listening.
               "follow_up": true comes with "awake" when it is listening for a
               reply to what it just said (no chime is needed then).
transcript     {"text": "...", "source": "voice"|"text"}: the request as understood.
step           {"n": 1, "command": 'press "Save"', "state": "running"|"done"|
               "failed"|"denied"|"declined", "detail": ""}. A tool step may
               also carry "label": what it is doing in plain words ("Building
               the workflow"), to show in place of the command.
confirm        {"id": "c1", "command": 'press "Send"', "reason": "sends a
               message"}: ask the user; the first confirm.reply counts, and
               no reply within 60 seconds counts as "no".
say            {"text": "...", "rate": 16000, "audio": bool}: the brain speaks.
               When "audio" is true the speech follows as binary frames, then
               say.end.
say.end        the speech audio is complete.
navigate       viewers only. {"path": "/workflow/abc"}: show this page of the
               web app (the assistant made or opened something there).
profile        {...}: the assistant's profile, sent when it changes.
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

Speech goes to the client that asked: its "say" carries audio. A computer that
is listening hands-free is the one that plays the answer. While it plays, the
brain ignores that client's microphone, so the assistant does not hear itself.

Profile
-------
Who the assistant is, per user (GET and PUT /api/v1/live/profile, any subset):

    {"assistant": "Upgrade",   its name, and the wake word: "Hey Upgrade"
     "user": "",               what it calls the user
     "persona": "",            how it should talk, in the user's words
     "voice": "john",          one of GET /api/v1/live/voices
     "wake": true,             listen for the wake word when hands-free
     "greeting": true,         say hello when the day's first client connects
     "onboarded": false}       the first-run setup is done

GET /api/v1/live/voices lists the installed voices: [{"id": "john", "name":
"John", "accent": "American", "gender": "male"}]. POST /api/v1/live/voices/
<id>/sample {"text": "..."} answers audio/wav, to hear one.

Pairing
-------
A phone joins as a viewer with a device token instead of a login:

    POST /api/v1/live/pair            signed in. -> {"code": "481205",
                                      "expires_in": 300, "addresses": ["https://192.168.1.20:8443"],
                                      "fingerprint": <SHA-256 of the certificate, hex>,
                                      "link": "upgrade://pair?..."} (the link is what the QR code holds:
                                      a=<address>, repeated; c=<code>; f=<fingerprint>)
    POST /api/v1/live/pair/claim      {"code": "481205", "name": "Sam's iPhone"}
                                      -> {"device": <token>, "id": <device id>, "profile": {...}}
    GET  /api/v1/live/devices         signed in. -> [{"id", "name", "created", "seen"}]
    DELETE /api/v1/live/devices/<id>  signed in. Forget a phone.

On a computer the desktop app serves these, and the session WebSocket, over
TLS on a second port for the local network (the certificate is its own; the
phone trusts exactly the fingerprint it was shown). A hosted Upgrade is
reached at its normal address with a login token, as the web app does.
"""

from __future__ import annotations

VERSION = 2
SAMPLE_RATE = 16000  # of the microphone audio the brain expects
CONFIRM_TIMEOUT = 60.0
COMMAND_TIMEOUT = 20.0

ROLES = ("computer", "viewer")
STATES = ("idle", "listening", "thinking", "acting", "speaking", "waiting")
LISTENING = ("off", "standby", "awake")
FOLLOW_UP = 8.0  # seconds after an answer in which a follow-up needs no wake word
COMMAND_KINDS = ("press", "type", "key", "open", "scroll")
