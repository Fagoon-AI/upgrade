# Plan: a voice and screen agent in Upgrade

> Built since this plan was written: see [live.md](live.md) for what exists, how it
> was measured and what is still untested. Decisions taken: Windows only, the window
> is read as a list of controls (no bundled vision model), it acts for real with
> confirmations for risky steps, and speech is local Whisper.

Goal: talk to Upgrade, and it sees the screen, calls tools while you speak, and works
inside any desktop app, with any model API or fully offline with the bundled models.
The reference is [Freefall](https://github.com/walidboulanouar/freefall) (MIT licence,
version 0.2.0, read on 16 December 2026). This plan says what to take from it, what
Upgrade has to build itself, and in which order.

## What Freefall is

A Python "brain" (about 53,000 lines, 158 test files) plus a native client per
operating system. The client captures the screen and microphone and injects mouse and
keyboard input. The brain plans, checks safety and talks to the models. They speak over
one local WebSocket with a published JSON schema.

| Part | State in Freefall | Use in Upgrade |
|---|---|---|
| Brain (planner loop, command grammar, safety gate, decision model, instant commands, voice, timing) | Mature, well tested, no macOS code in server mode | Port |
| macOS app (Swift) | The finished product | Not reusable on Windows |
| Windows client (Rust) | Preview. Its own README says the Windows code was only type-checked, never run on Windows. No voice, hotkey or overlay | Do not copy; build our own |
| Linux client (Rust) | Preview; Wayland path never run | Do not copy |
| Live mode (one realtime model that hears, sees and acts) | Preview; the OpenAI Realtime backend was never run against the real API | Later, after the rest works |
| Benchmarks | Simulated stand-ins, not real-model numbers | Do not quote; measure our own |

## What to take from Freefall

1. **Commands run as they stream.** The planner writes one command per line (`click`,
   `type`, `press`, `scroll`, `drag`, `open`, `wait`, `done`, plus `press #N` for a
   numbered on-screen element). Each line is safety-checked and run the moment it is
   complete, so the first action happens while the model is still writing.
2. **Safety gate.** Hard-denied text (destructive shell commands), always-ask actions
   (send, delete, pay, quit, passwords), a risk score, and three modes: dry-run (shows
   what it would do), background (acts inside one app, pointer stays put) and drive
   (real mouse and keyboard). Esc twice stops everything; touching the mouse pauses it.
   A retried model reply never repeats a click.
3. **Decision model.** Small bounded questions (is this speech for me, is the request
   complete, is the step done, is this risky) go to a fast model with a typed answer,
   with an offline rule-based fallback. This is a good fit for Qwen3 0.6B.
4. **Instant commands.** "Scroll down", "next tab", "press ctrl+t", "open Notepad",
   "type hello" run in about a millisecond with no model at all, through the same gate.
5. **Voice pipeline.** Voice-activity detection, transcription that starts before you
   finish speaking, cloud speech-to-text or a local Whisper server, spoken replies.
6. **Screen handling.** Only changed frames are sent, downscaled and timestamped; a
   click is refused if the pixels under it changed since the model looked.
7. **The wire protocol** between brain and client, and the per-action timing log
   (six timestamps per action) so latency can be measured, not guessed.
8. **MCP tools** so Claude and other agents can watch the screen and start tasks.

## What Upgrade has to build itself

These are the parts Freefall does not give us.

1. **A real tool-calling loop.** Today Upgrade's chat picks one handler per message
   with an extra model call, and never feeds tool results back to the model. Agents'
   "tools" are a list of flags. There is no MCP client. "Live tool calling" and "use
   any app" both need one loop that works on every provider: native function calling
   for cloud models, and schema-constrained JSON for the bundled llama.cpp models
   (the local engine already supports constrained output; it ignores `tools` today).
   The tools are Upgrade's own features (web search, image generation, knowledge base,
   workflows, agents), its app connections (Gmail, Drive, Slack, GitHub and others
   already stored encrypted), external MCP servers, and the screen.
2. **A Windows companion.** Upgrade's desktop app is Windows-first and Freefall's
   Windows client is unproven. The companion is a small Python process started by the
   existing launcher: screen capture, UI Automation (to read buttons and fields),
   input injection, a push-to-talk hotkey, the microphone, an overlay that shows where
   it will act, and audio playback. Freefall's brain already contains Windows input,
   display and capture code in Python that can be reused here.
3. **Offline vision.** Freefall sends a screenshot to every model and has no path for
   a text-only model. Upgrade's bundled models (Qwen2.5 1.5B, Qwen3 0.6B) cannot see
   images. Offline screen control therefore needs one of:
   - an element-list mode: the companion reads the app's buttons and fields through
     UI Automation and the model picks one by number, no image needed;
   - a small bundled vision model run through llama.cpp, which adds download size and
     is slow on a CPU.
   Both must be measured before anything is promised. Expect a 1.5B text model to
   handle short, single-app tasks and to fail on long ones.
4. **Offline voice.** Upgrade's speech-to-text is OpenAI only, and its text-to-speech
   uploads every clip to Google Cloud Storage, so neither works offline. The Kokoro
   voice model is wired in but its files are not in the repo. The `/voice-chat` page
   uses a third-party cloud service (Hume). Needed: a bundled local Whisper, bundled
   Kokoro files, and audio that streams straight to the client.

## Architecture

```
 Web app (chat, Live panel, confirmations, settings)
        |  WebSocket
 Backend "brain"  src/services/live/        <- ported from Freefall
   session, planner loop, command grammar, safety gate, decision model,
   instant commands, tool loop, speech-to-text, text-to-speech, timing log
        |  WebSocket on 127.0.0.1
 Desktop companion  desktop/companion/      <- new, started by the launcher
   capture, UI Automation, input, hotkey, microphone, overlay, playback
```

- New endpoint `/api/v1/live/session`. WebSocket connections skip the HTTP auth
  middleware, so it authenticates itself with the login token.
- Voice with tool calling works in the browser alone (no companion): the microphone
  comes from the page and the tools are Upgrade's own. Screen control needs the
  companion, so it is a desktop-app feature.
- Every model choice goes through Upgrade's existing model list, so any configured
  provider or bundled model can be the planner or the decision model.
- Freefall code keeps its MIT notice in the ported files.

## Phases

Sizes are relative (S, M, L), not calendar estimates.

| # | Phase | Size | Result you can use |
|---|---|---|---|
| 0 | Speed and smoothness fixes | done | See "Speed work" below |
| 1 | Tool-calling loop for every provider and the bundled models; MCP client; fix Anthropic streaming and tool parsing | M | Chat and agents call tools for real; the slow pre-answer routing call goes away |
| 2 | Voice in the web app: push to talk, streaming speech-to-text and text-to-speech, bundled Whisper and Kokoro | M | Talk to Upgrade and hear answers, online or offline, with live tool calls |
| 3 | Brain port: grammar, gate, decision model, instant commands, planner loop, protocol, timing log, with a fake client and Freefall's tests | L | Dry-run on recorded screens; safety behaviour proven before anything clicks |
| 4 | Windows companion and installer packaging: dry-run first, then background, then drive | L | Talk, it clicks, on Windows, with a cloud vision model |
| 5 | Offline screen control: element-list mode, evaluation of a bundled vision model, success-rate measurements | M | A measured answer to "what works with no internet" |
| 6 | MCP tools for the screen; per-app notes; realtime Live mode (Gemini Live, OpenAI Realtime) | M | Other agents can drive it; always-on conversation |

Phase 4 needs testing on a real Windows machine. The installer is built by GitHub
Actions, which is not running at the moment (see below).

## Decisions needed

1. **Windows only first?** Recommended: yes. A macOS version means a second native
   client.
2. **Offline screen control:** element-list mode only (no extra download), or also
   bundle a vision model (larger installer, slower)? Recommended: element-list first,
   decide on the vision model from Phase 5 measurements.
3. **Default safety mode** for the desktop app: dry-run (safest) or background (as
   Freefall's app does)? Recommended: dry-run until Phase 4 testing is done.
4. **Voice default:** local Whisper (private, offline, slower on weak machines) or a
   cloud service when a key exists?

## Speed work

Done on branch `claude/faster-smoother-upgrade`, measured on a 4-core Linux machine
with a stand-in model server that streams a fixed answer over about 5.5 seconds.

| What | Before | After |
|---|---|---|
| First words of an answer visible in the chat page | 6.2 s (the whole answer appeared at once) | 0.8 s, then word by word |
| Answer stream through the web app's own server | 2 pieces (start, then everything at the end) | 110 pieces, live |
| Backend start (warm) | 6.6 to 6.8 s | 4.8 to 5.0 s |
| Database connections opened per chat message for key lookup | 2 new, never closed | 0 new (shared pool) |
| Queries to list 10 conversations | 11 | 2 |

Also changed: provider SDK clients are reused instead of created per message; the
model card and local model list are cached until the file changes; PDF attachments
are parsed off the event loop; chat and knowledge-base tables got the indexes their
lookups need; the answer is saved before the stream closes (the page's reload could
arrive first and lose it); the launcher starts the backend and web interface side by
side; request logging no longer reads and writes request bodies, which had put
passwords, chat text and attachments in the log files.

Not done yet, in order of value:

1. The routing model call before every answer (0.5 to 2 s with a cloud model). Phase 1
   removes it.
2. Agent chat: the conversation list loads every conversation's full history; title
   generation runs on the chat model and evicts its cache; history is loaded twice.
3. Agent chat pages have the same re-draw-everything-per-word pattern the main chat
   had.
4. The deep-research feature loads LangChain at startup (about 1 s more to save).
5. No vector index on the knowledge base; ingestion embeds one chunk per call.
6. The 1.5 s splash animation on every open, and eight unused frontend packages.
7. `uvicorn[standard]` (faster HTTP parser): needs a check of the Windows build.

Found along the way, not fixed:

- The architecture check (`lint-imports`) already fails on this branch: the workflow
  API imports Celery.
- GitHub Actions is not running any job for this repository: "account is locked due
  to a billing issue". No pull request has test results until that is resolved.
- The chat page drops the logs, tool selection and image of each message when it
  prepares them for display, so "View Logs" never has anything to show.
- Reported by code reading, not yet confirmed by a test: the workflow WebSocket checks
  tokens with a different secret and claim than login uses, and Anthropic streaming
  and tool parsing do not work through the shared model layer.
