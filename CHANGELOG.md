# Changelog

All notable changes to the Fagoon AI Agents Workflow project will be documented in this file.

This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [2.2.0] - 2026-12-17

### Added
*   **The assistant on standby**: Live now waits for "Hey" and the name you give it, takes what you say until you pause, and keeps listening for a few seconds after it answers. It has a profile (its name, what it calls you, its manner, its voice) and two bundled voices. See `docs/live.md`.
*   **The assistant works inside Upgrade**: "build me a workflow that connects WhatsApp and YouTube", "create an agent called Max", "run the daily digest workflow" and "put Max on WhatsApp" are done through Upgrade's own API as the signed-in user. They need no model, so they also work offline.
*   **First run**: signing in lands on Live, and a first visit sets up the assistant (names, voice, model, microphone check).
*   **New look**: a dark redesign of the whole web app with a navigation rail, a status bar that shows what the assistant is doing, a command palette (Ctrl+K), and the assistant as an orb on every page.
*   **Native companion**: the part of Live that sees and controls Windows is now a small Rust program (`desktop/native`, `upgrade.exe`). The Python companion stays installed as a fallback (`UPGRADE_COMPANION=python`).
*   **Pair a phone**: the desktop app shows a code that Upgrade for iPhone scans. The phone talks to a second, TLS-only port on the local network (8443; `UPGRADE_PHONE_PORT=0` turns it off) that answers only pairing and paired phones.
*   **Upgrade for iPhone** (`ios/`): a remote for the assistant, built and installed with xtool. Not yet built with Apple's SDK or run on a phone; see `ios/README.md`.
*   **WhatsApp gateway** (`whatsapp-bridge/`): linking an agent to WhatsApp by QR code no longer needs a separate Evolution API server. A linked number can start a workflow, and a new workflow step sends WhatsApp messages. This uses the WhatsApp Web protocol, not the official Business API.
*   **Claude models**: a model list to pick from and a Test button in Add Model; `GET /llm-models/catalog` and `POST /llm-models/test`.

### Fixed
*   **Claude models did not work**: every request failed before it reached Anthropic, because the connector sent settings the current SDK and models reject. The connector was rewritten for current models. Requires `anthropic>=2.21`.
*   **WhatsApp QR code never appeared**: the page connected after the code had already been sent. The last code and status are now replayed, and a failed start reports its reason.
*   **Failed workflow runs showed no error**: the reason of a failed, paused or cancelled run was never saved.
*   **Local model answered with noise while the microphone was on** (processors with AMX): the chat engine now runs on a thread of its own, and one local model runs at a time.
*   **A WhatsApp contact got a new conversation for every message.**
*   **Sign-in forms**: a click before the page was ready could put the password in the address bar. The forms now post.

### Changed
*   **Sign-in required**: `POST /whatsapp-session/start` (and ownership of the agent) and `GET /live/status`. The WhatsApp update socket needs a short-lived ticket, and the WhatsApp webhook needs a token (`WHATSAPP_WEBHOOK_TOKEN_REQUIRED=false` turns that check off for an existing Evolution API setup).
*   **Voices**: the bundled voice "Amy" was replaced by "John" and "Cori", which are trained on public-domain recordings.
*   **Windows installer**: bundles the native companion, the WhatsApp gateway, the two voices and the wake-word model.

---

## [2.1.7] - 2026-06-22

### Fixed
*   **LifeSpan Global Imports**: Resolved a critical test and startup exception (`UnboundLocalError: cannot access local variable 'asyncio'`) by promoting the `asyncio` import globally to the top of `src/launch_server.py`.
*   **Open Source Readiness**: Purged historical occurrences of raw credentials and metadata across all git branches.

---

## [2.1.6] - 2026-06-22

### Added
*   **Graceful RAI Safety Handling**: Intercepted Google's strict Responsible AI (RAI) safety filter blocks inside the Veo video generator tool handler. It now dynamically streams a polite, helpful prompt-rephrase recommendation inside the chat bubble instead of throwing a technical traceback.

---

## [2.1.5] - 2026-06-22

### Fixed
*   **Variable Scoping Conflict**: Resolved an `UnboundLocalError: cannot access local variable 'uuid'` scoping collision inside the `VideoGenerationHandler` by removing a redundant local `import uuid` statement.

---

## [2.1.4] - 2026-06-22

### Added
*   **Dynamic WebSearch Resolver**: Completely removed the hardcoded Groq and LLaMA dependencies from the web search handler. The system now dynamically resolves the user's active, database-configured selected model and provider (e.g. Gemini 2.5) to generate query alternatives on-the-fly.
*   **Veo Credentials Resolution**: Fixed a video generator crash by dynamically resolving the user's custom database-configured Gemini API key and passing it to the Veo generator config on initialization.

---

## [2.1.3] - 2026-06-22

### Added
*   **Image Generation Rule-Based Path**: Added a high-speed, direct rule-based matcher for image generation prompts. This bypasses the LLM classification pipeline entirely for direct instructions (e.g. "draw a cat"), improving response time and providing 100% routing accuracy.
*   **Tool Analyzer Key Resolution**: Refactored the query analyzer LLM setup to dynamically resolve and use the user's custom database-configured API keys. This prevents tool-select failovers from falling back to local Ollama models when system-wide keys are absent.

---

## [2.1.2] - 2026-06-22

### Fixed
*   **Ollama Fallback Model**: Registered `FALLBACK_MODEL_NAME` and `FALLBACK_MODEL_PROVIDER` directly in the settings class to dynamically load options from `config.json`. Refactored `llm.py` failover logic to request the user's CLI-selected fallback model instead of the deprecated, hardcoded `gemma:2b` model.

---

## [2.1.0] - 2026-06-22

### Added
*   **General CORS Support**: Replaced hardcoded origins in `src/launch_server.py` with an adaptive combination of system configurations and a dynamic regex that seamlessly matches and allows any secure ngrok tunnel subdomains (`*.ngrok-free.dev`, `*.ngrok.io`, `*.ngrok-free.app`), enabling smooth self-hosting and multi-user configurations.
*   **Alembic Migration Stamp**: Aligned database schema versioning with PostgreSQL heads using `alembic stamp heads` to prevent duplicate-table collisions on startup.

---

## [2.0.6] - 2026-06-20

### Fixed
*   **Security & Credential Removal**: Scrubbed commented OpenAI API keys and removed untracked local metadata and configuration outputs from the repository before open sourcing.
