# Upgrade MCP connector

Use Upgrade from **Claude Desktop** or **Claude Code** on the same computer.
The connector is a small [MCP](https://modelcontextprotocol.io) server that
Claude starts on your computer. It talks to Upgrade's API at
`http://127.0.0.1:8000`. Nothing is exposed to the internet, and with the
desktop app everything works offline.

## Tools

| Tool | What it does |
| --- | --- |
| `list_models` | Lists the AI models configured in Upgrade. |
| `chat` | Sends a message to Upgrade's chat and returns the reply. Pass `conversation_id` to continue a conversation. |
| `list_agents` | Lists your agents. |
| `chat_with_agent` | Sends a message to one of your agents, which answers with its own instructions, model and knowledge. |
| `list_workflows` | Lists your workflows. `search` filters them. |
| `run_workflow` | Runs a workflow with an input object and waits for the result (up to `wait_seconds`). |
| `get_workflow_run` | Gets the status and results of a run. |
| `list_knowledge_files` | Lists the files in your knowledge base. |
| `search_knowledge_base` | Finds the passages in your knowledge base that are most relevant to a question. |

Example requests to Claude:

- "Ask Upgrade's local model to summarise this paragraph."
- "What does my Upgrade knowledge base say about expense reports?"
- "Run my *Echo order* workflow with item = pizza."
- "Ask my Pirate Helper agent for a lunch idea."

## Set up with the Windows desktop app

Upgrade must be running, so start it first.

**Claude Desktop:** open the Start menu and choose **Upgrade → Connect Upgrade
to Claude**. You can also right-click the Upgrade tray icon and choose
**Connect to Claude Desktop**. Then quit and reopen Claude Desktop. This adds an
`upgrade` entry to `%APPDATA%\Claude\claude_desktop_config.json`, keeps your
other settings, and saves a `.bak` copy of the old file.

**Claude Code:** the same window shows a command to run once in a terminal. It
looks like this:

```bash
claude mcp add upgrade --scope user -e UPGRADE_URL="http://127.0.0.1:8000" -- "%LOCALAPPDATA%\Programs\Upgrade\python\python.exe" -m upgrade_mcp
```

## Set up from source

From the repository root, with the project's virtual environment:

```bash
claude mcp add upgrade --scope user -e PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m upgrade_mcp
```

For Claude Desktop, add this to `claude_desktop_config.json`, adjusting the
paths:

```json
{
  "mcpServers": {
    "upgrade": {
      "command": "/path/to/upgrade/.venv/bin/python",
      "args": ["-m", "upgrade_mcp"],
      "env": { "PYTHONPATH": "/path/to/upgrade" }
    }
  }
}
```

## Settings

All are optional environment variables in the MCP server config.

| Variable | Default |
| --- | --- |
| `UPGRADE_URL` | `http://127.0.0.1:8000` |
| `UPGRADE_EMAIL` | `admin@fagoon.ai` |
| `UPGRADE_PASSWORD` | `adminpassword123` |
| `UPGRADE_TIMEOUT` | `300` (seconds to wait for a reply) |

If you changed the admin password, or use another account, set
`UPGRADE_EMAIL` and `UPGRADE_PASSWORD`.

## Notes

- The knowledge base accepts PDF files. On the desktop app they are embedded
  locally with the bundled `nomic-embed-text` model, so upload and search need
  no API key. On other installs, set `OLLAMA_EMBEDDING_MODEL`, or configure an
  OpenAI or Gemini key.
- Workflows run exactly as in Upgrade. Nodes that call cloud services (Gemini,
  Slack, Gmail and others) need those connections set up in Upgrade first.
