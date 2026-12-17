# Live: the assistant

Talk to Upgrade (or type), and it does things: it operates the apps on your Windows
computer (reads the active window's controls, presses, types, opens apps), works inside
Upgrade itself (builds workflows and agents, runs them, puts an agent on WhatsApp), and
answers questions. It works with any model Upgrade knows (OpenAI, Anthropic, Gemini,
Groq, an Ollama server) and with no internet at all on the models bundled with the
desktop app.

It is one assistant with a name you choose. It waits on standby for "Hey *name*", is on
every page of the web app as an orb in the corner, and can be reached from a phone.

The design borrows from [Freefall](https://github.com/walidboulanouar/freefall) (MIT):
a line-based command language, a safety gate, and instant commands that need no model.
The earlier plan is in [live-agent-plan.md](live-agent-plan.md).

## The parts

| Part | Where | What it does |
|---|---|---|
| Brain | `src/services/live/` | Understands the request, plans, checks safety, speaks |
| Endpoint | `src/api/v1/routers/live.py` | One WebSocket, `/api/v1/live/session` (`protocol.py` documents every message) |
| Companion | `desktop/native/` | Runs on Windows as `upgrade.exe` (Rust): UI Automation to read the window, SendInput to act, talk keys, microphone, speaker, an on-screen indicator |
| Older companion | `desktop/companion/` | The same in Python. Still installed, as a fallback (`UPGRADE_COMPANION=python`) |
| In the web app | `frontend/src/components/assistant/` | The orb on every page, the connection, sounds, the pairing dialog |
| Live page | `frontend/src/app/live/` | Type or talk, watch each step, answer confirmations, stop, pick the model, settings |
| First run | `frontend/src/components/onboarding/` | Name the assistant, pick its voice, say what to call you |
| Phone | `ios/` | Upgrade for iPhone: a remote for the same assistant ([ios/README.md](../ios/README.md)) |

A request goes through three stages, and stops at the first one that can answer it:

1. **Instant** (`instant.py`): "save", "open notepad", "press OK", "select all and copy",
   "go to youtube", "volume up". No model, no delay, always the same result.
2. **Answer**: a question ("what is the capital of France?") is answered in words.
3. **Act**: the model sees the window as a list of named controls and gives one
   command at a time (`press "Save"`, `type "File name" "notes"`, `key ctrl+s`,
   `open "notepad"`, `done`). It sees the window again after every step.

No screenshot is involved: the window is described as text, so models without vision
work. A model that runs on this machine is also held to a grammar built from the
window in front of it, so it can only name controls that exist.

## The assistant

- **A name.** Chosen at first run and changeable in Live's settings. The name is also
  the wake phrase: an assistant called Nova answers to "Hey Nova". The model is told
  who it is and whom it is talking to (`profile.py`).
- **Standby.** With the wake word on, the microphone of the computer (through the
  companion), of the browser tab, or of a paired phone is listened to for the phrase
  only, by a small keyword spotter. At most the last four seconds of speech are held
  in memory, and dropped when the speaker pauses. Nothing is transcribed or stored
  until the phrase is heard (`handsfree.py`).
- **Hands-free.** After the phrase, or a tap on the orb, it takes what you say until
  you pause, and acts on it. "Hey Nova, open Notepad" in one breath works. For about
  six seconds after an answer it keeps listening, so a follow-up needs no wake phrase.
- **Push-to-talk** is still there: hold Ctrl+Win on the desktop, or hold the orb.
- **Voices.** Two come with the desktop app, John (American) and Cori (British). Both
  are Piper voices trained on public-domain LibriVox recordings.

`LIVE_WAKE_THRESHOLD` (default 0.15) and `LIVE_WAKE_BOOST` (default 1.5) tune how
readily the phrase is taken.

## Inside Upgrade

"Build me a workflow that connects WhatsApp and YouTube", "create an agent called Max
that answers shipping questions", "run the daily digest workflow", "open my agents",
"put Max on WhatsApp": these do not go through the screen. `studio.py` does them
through Upgrade's own API as the signed-in user, so every permission check applies and
the result is what you would have made by hand.

| Tool | What it does |
|---|---|
| `create_workflow` | Builds a workflow from a description, and opens it in the editor |
| `create_agent` | Creates an agent with a name and instructions |
| `run_workflow` | Runs a workflow and reports what it produced |
| `list_items` | Names your workflows or agents |
| `show_page` | Opens a page of Upgrade |
| `deploy_whatsapp` | Shows the QR code that links an agent to a WhatsApp account |

The common ways of asking are recognised without a model, and a description is turned
into workflow steps from its words alone, so all of this works offline on the small
bundled model. A capable model can choose the steps itself. A step that needs an
account or an address (YouTube, Gmail, a Slack webhook) is created all the same, and
the assistant says what the workflow still needs before it can run. Schedules are
created in UTC, and it says so.

## Phones

A phone joins the same assistant: what you say to it is done on the computer.

1. On the Live page choose **Pair a phone**. A QR code and a six-digit code appear,
   good for five minutes and for one phone.
2. Scan it with Upgrade for iPhone. The phone gets its own key; the computer keeps
   only a hash of it. The same dialog lists paired phones and removes them.

In the desktop app the phone talks to a second port on the local network
(`LIVE_PHONE_PORT`, 8443 unless `UPGRADE_PHONE_PORT` says otherwise; `0` turns pairing
off). It opens when the first code is asked for, and at startup once a phone is paired.
It is served over TLS with a certificate the install makes for itself; the QR code
carries the certificate's fingerprint and the phone accepts no other. Only two things
answer on that port: redeeming a code, and the assistant's session for a paired phone
(`pairing.py`). Windows asks once whether Upgrade may accept connections.

A hosted Upgrade has no pairing: the phone signs in with the server's address, email
and password instead.

## Safety

Live acts for real. Every command passes `safety.py` first:

- **Refused**: typing or running text that wipes disks, deletes folders or runs a
  script straight from the network (`del /s`, `format c:`, `rm -rf`, `irm ... | iex`).
- **Asked first**: pressing a control that sends, deletes, pays, signs in or
  uninstalls; send and permanent-delete shortcuts; typing into a password field;
  closing a window unless "close this window" was the request itself; `open` with a
  command line.
- **Stop**: say or type "stop", press Stop on the page, or press Esc twice.

Turning confirmations off in settings removes the questions except for closing and
permanent delete. Refusals stay. The value of a password field is never sent to the
brain or the model.

## Offline

- **Model**: the bundled local model (`models/models.json`). Mark another one with
  `"live": true` to make it Live's default, or pick any model on the Live page.
- **Listening**: Whisper through sherpa-onnx, from `models/speech/<folder>/`.
  `LIVE_SPEECH_LANGUAGE` sets the language (default `en`; `auto` detects it).
- **Speaking**: Piper voices, one folder each in `models/speech/`.
- **The wake phrase**: a small keyword-spotting model and a voice-activity model, also
  in `models/speech/`. English only.

Drop a bigger Whisper or another voice into `models/speech/` and it is used. The
desktop build fetches Whisper base, the two voices, the wake-word model and the
voice-activity model (`WHISPER_SIZE`, `VOICES`, `WAKE_MODEL` in
`desktop/build/build.sh`).

## Tools

Models other than the small local ones can look things up with `tool NAME {json}`.
`tools.py` has `web_search` and `knowledge` (the user's Knowledge Base); add one with
`tools.register(Tool(...))`.

## Measured

`python -m tests.live.evaluate <model>` runs 44 requests on a simulated Windows desktop
(`tests/live/sim.py`: Notepad, Calculator, Settings, a browser, mail, File Explorer)
and checks the end state. On 4 CPU cores, 16 December 2026:

| Model (offline, CPU) | Size | No model needed | Model acts | Model answers | All | Seconds per model step |
|---|---|---|---|---|---|---|
| Qwen2.5 1.5B (bundled) | 1.1 GB | 19/19 | 13/20 | 4/5 | 36/44 | 1.3 |
| Qwen3 1.7B | 1.1 GB | 19/19 | 13/20 | 5/5 | 37/44 | 1.5 |
| Qwen2.5 3B (non-commercial licence) | 2.1 GB | 19/19 | 14/20 | 5/5 | 38/44 | 1.9 |
| Qwen3 4B | 2.5 GB | 19/19 | 16/20 | 4/5 | 39/44 | 2.9 |

What the numbers mean: everyday commands are instant and reliable on any machine. A
1-2 GB model handles questions and short tasks (write a note, a calculation, rename a
file), and fails about a third of the multi-step ones: it picks a wrong control or
carries on after the job is done. Some of its passes include a needless extra step.
Larger models do better; no cloud model has been scored yet (no API key was available).
Speech on the same machine: Whisper base hears a 2-second command in about 0.5 s, the
voice speaks a sentence in about 0.2 s.

The wake phrase was only measured with synthetic voices: it was heard 86% of the time,
with no false trigger on other speech. It has not been measured with real people, a
real room or background noise.

## Not yet tested

- **Anything on real Windows.** The native companion passes 100 tests on Linux and is
  compiled for Windows, and the Python one passes 87, but UI Automation, SendInput, the
  talk-key hook, the microphone, the indicator and the confirmation box have never run
  on a Windows machine. Run `companion\upgrade.exe doctor` in the install folder first.
- **The Windows installer.** It builds, with the companions, the speech models and the
  WhatsApp gateway in it, but it has not been installed on Windows.
- **Upgrade for iPhone.** Its shared logic is tested and the app is type-checked on
  Linux, but it has not been built with Apple's SDK or run on a phone.
- **A real phone on a real network**, including the Windows firewall prompt. The
  computer's side was tested with a simulated phone.
- **The wake phrase with real voices** (see Measured).
- **Real apps.** The simulated desktop is much simpler than real Windows apps.
- **Languages other than English** for instant commands and the wake phrase.

## Run it

```bash
# backend (speech needs the "live" extra and models/speech)
uv sync --extra live
LIVE_COMPANION_SECRET=some-secret LOCAL_MODELS_DIR=/path/to/models uvicorn src.launch_server:app

# a pretend computer, to try the connection without Windows
cd desktop/companion && UPGRADE_LIVE_SECRET=some-secret python -m upgrade_companion --fake

# phone pairing outside the desktop app: give the phone's port
LIVE_PHONE_PORT=8443 uvicorn src.launch_server:app

# tests
pytest tests/live desktop/companion/tests
(cd desktop/native && cargo test)
(cd ios && swift test)
```

The desktop app does all of this itself: the launcher creates the secret, starts the
companion and sets the phone's port. Say "Hey" and the assistant's name, or hold
Ctrl+Win to talk.
