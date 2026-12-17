# Upgrade for Windows (desktop app)

A single installer, `Upgrade-Setup-<version>.exe`, that puts the whole platform on a
Windows 10/11 PC. **No Docker, no Python, no Node and no API key are needed.**

It contains:

| Part | What it is |
|------|------------|
| Backend | The FastAPI app, on Python 3.12 (embeddable build) with all dependencies |
| Frontend | The Next.js app as a standalone Node.js server |
| Database | Postgres 16 with pgvector, from the [`pgserver`](https://pypi.org/project/pgserver/) wheel |
| Local AI | [llama.cpp](https://github.com/ggml-org/llama.cpp), run inside the backend on the CPU (it picks the fastest build for your processor; no separate model server), with the chat model **Qwen2.5 1.5B Instruct** (Q4_K_M, ~1 GB) and **nomic-embed-text** (~140 MB) for the knowledge base, preinstalled. The Linux build also carries **Qwen3 0.6B** (Q4_K_M, ~400 MB; about twice as fast, a little less accurate); the Windows installer leaves it out to stay under NSIS's 2 GB limit (`FAST_MODEL` in `build.sh`) |
| Live | The assistant: offline speech (Whisper base, two Piper voices and the wake word, run with sherpa-onnx) and the companion that sees and controls Windows apps, a small native program (`desktop/native`; the Python one in `desktop/companion` is installed as a fallback); see [docs/live.md](../docs/live.md) |
| WhatsApp | The gateway that links an agent to a WhatsApp account by QR code (`whatsapp-bridge`), run on the bundled Node.js |

Download size is about 2.1 GB; it uses about 3.5 GB on disk once installed, plus your data.

## Install and use

1. Run `Upgrade-Setup-<version>.exe`. It installs for the current user only, into
   `%LOCALAPPDATA%\Programs\Upgrade`, so no administrator rights are needed.
   The installer isn't code-signed, so Windows SmartScreen may warn about it: choose
   **More info → Run anyway**.
2. Start **Upgrade** from the Start menu or the desktop.
3. Your browser opens at <http://localhost:3000> when everything is ready (the first
   start takes a minute or two; later starts are faster). An Upgrade icon in the
   system tray has **Open Upgrade**, **Connect to Claude Desktop**, **Show logs** and
   **Quit Upgrade**.
4. Sign in with `admin@fagoon.ai` / `adminpassword123`.
   The bundled models are already listed under **Manage Models** for every account
   ("Qwen2.5 1.5B (local)", and on Linux also "Qwen3 0.6B (local, fastest)"), so chat
   works straight away: pick one in the model menu of the chat box. You can add cloud models
   (OpenAI, Gemini, Groq, Anthropic, Cloudflare Workers AI) there too.

### Local models in agents and workflows

- **Agents:** on an agent's **Model** tab, choose a model under "On this computer".
  New agents start on the first local model. No API key is needed.
- **Workflows:** the **AI Agent** and **Router** steps list the local models first
  ("… - on this computer") and use the first one by default; they don't need a Google
  connection then. Local models can't call tools, so an AI Agent step answers without
  them.

Both models are loaded when Upgrade starts, so even the first answer doesn't wait for
the disk. They run on the processor, one thread per core (set `UPGRADE_LLM_THREADS`
to change that). Without a cloud model, chat answers straight away instead of first
asking the model which tool to use; turn on **Web search** in the chat box to search
the web.

### Use Upgrade from Claude (MCP)

Claude Desktop and Claude Code on the same computer can use Upgrade through its MCP
connector: chat with its models, talk to your agents, run workflows and search your
knowledge base. To set it up, choose **Start menu → Upgrade → Connect Upgrade to
Claude**, then restart Claude Desktop. For Claude Code, run the command that window
shows. See [upgrade_mcp/README.md](../upgrade_mcp/README.md) for details.

### Talk to it, and use it from your phone

The assistant is on every page (the orb in the corner) and on the **Live** page. Say
"Hey" and its name, or hold Ctrl+Win anywhere in Windows, and ask: it controls the app
in front of you, builds workflows and agents, and answers questions. See
[docs/live.md](../docs/live.md).

**Pair a phone** on the Live page shows a code for Upgrade for iPhone
([ios/README.md](../ios/README.md)). The phone then talks to the same assistant.

Everything listens on `127.0.0.1` only, so other computers can't reach it, with one
exception: once you pair a phone, a second port (8443) accepts connections from your
local network. It answers only a pairing code and paired phones, over TLS; the rest of
Upgrade is not reachable through it. Windows asks once whether to allow it. Set
`UPGRADE_PHONE_PORT=0` to switch pairing off. To reach Upgrade from elsewhere, see
[docs/cloudflare-tunnel.md](../docs/cloudflare-tunnel.md) (change the admin password
first).

Your data (database, settings, logs) is kept in `%LOCALAPPDATA%\Upgrade`, so it
survives updates. Uninstalling asks whether to delete it.

### Ports

Upgrade uses ports 3000 (web), 8000 (API) and 54329 (Postgres) on
`127.0.0.1`. If another program uses one of them (for example a running `fagoon up`),
Upgrade tells you which one and doesn't start.

### Troubleshooting

Logs are in `%LOCALAPPDATA%\Upgrade\logs` (tray icon → **Show logs**):
`launcher.log` first, then `backend.log` (which also has the AI model's messages),
`frontend.log`, `postgres.log`, `migrations.log`.

## Build the installer

The installer is built on **Linux** (no Windows machine needed):

```bash
sudo apt-get install -y nsis unzip curl git cmake ninja-build g++ g++-mingw-w64-x86-64-posix
```

```bash
desktop/build/build.sh windows
```

It needs [uv](https://docs.astral.sh/uv/) and Node.js/npm. It downloads Python, Node and
the models once into `~/.cache/upgrade-desktop`, builds llama.cpp for Windows there with
MinGW-w64 (`build/build_llama_cpp.sh`, a few minutes the first time), and writes
`dist/Upgrade-Setup-<version>.exe`. The
[Desktop app workflow](../.github/workflows/desktop-windows.yml) does the same on
GitHub Actions and attaches the installer to a release when you push a `v*` tag.

`desktop/build/build.sh linux` builds the same app for Linux into
`dist/upgrade-linux/` (start it with `dist/upgrade-linux/upgrade`). That's how the
launcher is tested without Windows.

Files:

- `launcher/upgrade_desktop.py`: starts Postgres, migrations, backend and
  frontend, registers the bundled model, opens the browser, and stops everything on quit.
- `build/build.sh`: assembles the app folder and the installer.
- `build/build_llama_cpp.sh`: builds the `llama_cpp` package (llama-cpp-python bindings
  and llama.cpp libraries) that runs the bundled models; see `src/llms/local_engine.py`.
- `build/installer.nsi`: the NSIS installer script.
- `build/check_windows_dlls.py`: fails the build if a Windows binary imports a DLL that
  isn't shipped and isn't part of Windows.
