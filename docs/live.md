# Live: voice and computer control

Talk to Upgrade (or type), and it operates the apps on your Windows computer: it reads
the active window's controls, presses, types, opens apps, and answers questions. It
works with any model Upgrade knows (OpenAI, Anthropic, Gemini, Groq, an Ollama server)
and with no internet at all on the models bundled with the desktop app.

The design borrows from [Freefall](https://github.com/walidboulanouar/freefall) (MIT):
a line-based command language, a safety gate, and instant commands that need no model.
The earlier plan is in [live-agent-plan.md](live-agent-plan.md).

## The parts

| Part | Where | What it does |
|---|---|---|
| Brain | `src/services/live/` | Understands the request, plans, checks safety, speaks |
| Endpoint | `src/api/v1/routers/live.py` | One WebSocket, `/api/v1/live/session` (`protocol.py` documents every message) |
| Companion | `desktop/companion/` | Runs on Windows: UI Automation to read the window, SendInput to act, talk keys, microphone, speaker |
| Live page | `frontend/src/app/live/` | Type or hold-to-talk, watch each step, answer confirmations, stop, pick the model |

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
- **Speaking**: a Piper voice, from `models/speech/<folder>/`.

Drop a bigger Whisper or another voice into `models/speech/` and it is used. The
desktop build fetches Whisper base and one English voice (`WHISPER_SIZE`, `VOICE` in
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

## Not yet tested

- **The companion on real Windows.** Its logic passes 87 tests on Linux, but UI
  Automation, SendInput, the talk-key hook, the microphone and the confirmation box
  have never run on Windows. Run `python -m upgrade_companion doctor` there first.
- **The Windows installer** with the companion and speech models in it: the build
  script changes were not run.
- **Real apps.** The simulated desktop is much simpler than real Windows apps.
- **Languages other than English** for instant commands.

## Run it

```bash
# backend (speech needs the "live" extra and models/speech)
uv sync --extra live
LIVE_COMPANION_SECRET=some-secret LOCAL_MODELS_DIR=/path/to/models uvicorn src.launch_server:app

# a pretend computer, to try the connection without Windows
cd desktop/companion && UPGRADE_LIVE_SECRET=some-secret python -m upgrade_companion --fake

# tests
pytest tests/live desktop/companion/tests
```

The desktop app does all of this itself: the launcher creates the secret and starts
the companion. Hold Ctrl+Win to talk.
