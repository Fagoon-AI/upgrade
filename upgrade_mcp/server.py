"""Upgrade MCP connector: use a local Upgrade from Claude Desktop or Claude Code.

A stdio MCP server that talks to Upgrade's REST API (by default the desktop app
at http://127.0.0.1:8000). It signs in with an Upgrade account and offers tools
to chat with the configured models, talk to agents, run workflows and search
the knowledge base. Nothing is exposed to the network: the MCP client starts
this process and talks to it over stdin/stdout.

Settings (environment variables):
    UPGRADE_URL       Upgrade's backend, default http://127.0.0.1:8000
    UPGRADE_EMAIL     account to sign in with, default admin@fagoon.ai
    UPGRADE_PASSWORD  its password, default adminpassword123
    UPGRADE_TIMEOUT   seconds to wait for a model or agent reply, default 300

Run:  python -m upgrade_mcp
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get("UPGRADE_URL", "http://127.0.0.1:8000").rstrip("/")
EMAIL = os.environ.get("UPGRADE_EMAIL", "admin@fagoon.ai")
PASSWORD = os.environ.get("UPGRADE_PASSWORD", "adminpassword123")
TIMEOUT = float(os.environ.get("UPGRADE_TIMEOUT", "300"))
API = "/api/v1"

DONE_STATES = {"COMPLETED", "SUCCESS", "SUCCEEDED", "FAILED", "CANCELLED", "CANCELED", "TIMEOUT", "ERROR"}


class UpgradeError(Exception):
    """An error to show to the MCP client as the tool's result."""


class UpgradeClient:
    """Minimal Upgrade REST client: signs in, and signs in again when the token expires."""

    def __init__(self, base_url: str = BASE_URL, email: str = EMAIL, password: str = PASSWORD,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.email, self.password = email, password
        self.token: str | None = None
        self.user_id: str | None = None
        # trust_env=False: Upgrade runs on this computer, so never send it through a proxy.
        self.http = httpx.AsyncClient(base_url=base_url, trust_env=False, transport=transport,
                                      timeout=httpx.Timeout(TIMEOUT, connect=10))

    async def login(self) -> None:
        try:
            r = await self.http.post(f"{API}/auth/login", json={"email": self.email, "password": self.password})
        except httpx.ConnectError:
            raise UpgradeError(
                f"Upgrade is not running at {self.http.base_url}. Start the Upgrade app and try again."
            ) from None
        if r.status_code != 200 or "token" not in r.json():
            raise UpgradeError(f"Could not sign in to Upgrade as {self.email}: {_detail(r)}. "
                               "Set UPGRADE_EMAIL and UPGRADE_PASSWORD in the MCP server config.")
        body = r.json()
        self.token, self.user_id = body["token"], body.get("id")

    async def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        if self.token is None:
            await self.login()
        for attempt in (1, 2):
            try:
                r = await self.http.request(method, API + path, headers={"Authorization": f"Bearer {self.token}"}, **kw)
            except httpx.ConnectError:
                raise UpgradeError(
                    f"Upgrade is not running at {self.http.base_url}. Start the Upgrade app and try again."
                ) from None
            if r.status_code == 401 and attempt == 1:
                await self.login()
                continue
            if r.status_code >= 400:
                raise UpgradeError(f"Upgrade answered {r.status_code} for {method} {path}: {_detail(r)}")
            return r
        raise AssertionError("unreachable")

    async def get(self, path: str, **kw: Any) -> Any:
        return (await self.request("GET", path, **kw)).json()

    async def post(self, path: str, body: Any = None) -> Any:
        return (await self.request("POST", path, json=body if body is not None else {})).json()

    async def stream(self, path: str, body: dict) -> list[str]:
        """POST to a server-sent-events endpoint and return the `data:` payloads."""
        if self.token is None:
            await self.login()
        for attempt in (1, 2):
            events: list[str] = []
            try:
                async with self.http.stream("POST", API + path, json=body,
                                            headers={"Authorization": f"Bearer {self.token}"}) as r:
                    if r.status_code == 401 and attempt == 1:
                        await self.login()
                        continue
                    if r.status_code >= 400:
                        await r.aread()
                        raise UpgradeError(f"Upgrade answered {r.status_code} for POST {path}: {_detail(r)}")
                    data: list[str] = []
                    async for line in r.aiter_lines():
                        if line.startswith("data:"):
                            data.append(line[5:].removeprefix(" "))
                        elif not line and data:  # a blank line ends the event
                            events.append("\n".join(data))
                            data = []
                    if data:
                        events.append("\n".join(data))
            except httpx.ConnectError:
                raise UpgradeError(
                    f"Upgrade is not running at {self.http.base_url}. Start the Upgrade app and try again."
                ) from None
            except httpx.ReadTimeout:
                raise UpgradeError(f"No reply from Upgrade within {TIMEOUT:.0f} s (set UPGRADE_TIMEOUT to wait longer).") from None
            return events
        raise AssertionError("unreachable")


def _detail(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:300] or r.reason_phrase
    if isinstance(body, dict):
        for key in ("detail", "message", "error"):
            if body.get(key):
                return str(body[key])[:300]
    return json.dumps(body)[:300]


def _data(body: Any) -> Any:
    """Upgrade wraps most results in {"data": ...}."""
    return body.get("data", body) if isinstance(body, dict) else body


def chat_reply(events: list[str]) -> str:
    """Assemble the assistant's reply from /upgrade/chat/stream events.

    Events are JSON objects such as {"type": "llm_response", "data": "Par"}; text
    comes in llm_response (and similar) events, while tool_selection and status
    events only describe progress.
    """
    text: list[str] = []
    errors: list[str] = []
    for raw in events:
        try:
            ev = json.loads(raw)
        except ValueError:
            if raw and raw != "[DONE]":
                text.append(raw)
            continue
        if not isinstance(ev, dict):
            continue
        kind, data = str(ev.get("type", "")), ev.get("data")
        if kind in ("error", "llm_error"):
            errors.append(str(data))
        elif isinstance(data, str) and kind not in ("tool_selection", "status", "title", "conversation_id", "audio"):
            text.append(data)
    reply = "".join(text).strip()
    if not reply and errors:
        raise UpgradeError("Upgrade could not answer: " + "; ".join(errors))
    return reply


def agent_reply(events: list[str]) -> str:
    """/agent/chat/stream sends each text token as one event."""
    return "".join(e for e in events if e != "[DONE]").strip()


logging.getLogger("httpx").setLevel(logging.WARNING)

client = UpgradeClient()
mcp = FastMCP(
    "upgrade",
    log_level="WARNING",
    instructions=(
        "Tools for Upgrade, a self-hosted AI platform running on this computer. Use them to chat "
        "with Upgrade's models (including its offline local model), talk to the user's Upgrade "
        "agents, run their workflows and search their knowledge base. Start with the list_* tools "
        "to find ids."
    ),
)


def _call(fn):
    """Turn UpgradeError into a readable tool error instead of a traceback."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except UpgradeError as e:
            raise RuntimeError(str(e)) from None
    return wrapper


# --------------------------------------------------------------------------- models / chat

@mcp.tool()
@_call
async def list_models() -> list[dict]:
    """List the AI models configured in Upgrade (provider, model id and the features they serve)."""
    models = await client.get("/llm-models")
    return [{"name": m.get("name"), "provider": m.get("provider"), "model_id": m.get("model_id"),
             "features": m.get("features"), "enabled": m.get("is_enabled")} for m in models]


@mcp.tool()
@_call
async def chat(message: str, conversation_id: str | None = None, web_search: bool = False) -> dict:
    """Send a message to Upgrade's general chat and return its reply.

    Upgrade answers with the model configured for chat (on the desktop app, the
    built-in local models work offline). Pass the returned conversation_id to
    continue the same conversation; leave it out to start a new one.
    web_search lets Upgrade search the internet, if it is configured for that.
    """
    if not conversation_id:
        conversation_id = _data(await client.post("/upgrade/chat"))["conversation_id"]
    events = await client.stream("/upgrade/chat/stream", {
        "conversation_id": conversation_id,
        "message": message,
        "internet_search": web_search,
        "web_search_enabled": web_search,
    })
    return {"reply": chat_reply(events), "conversation_id": conversation_id}


# --------------------------------------------------------------------------- agents

@mcp.tool()
@_call
async def list_agents() -> list[dict]:
    """List the user's Upgrade agents with their ids, names and descriptions."""
    data = _data(await client.get("/agent"))
    agents = data.get("agents", []) if isinstance(data, dict) else data
    out = []
    for a in agents or []:
        profile = a.get("profile") or {}
        out.append({
            "agent_id": a.get("id") or a.get("agent_id"),
            "name": a.get("name") or profile.get("agent_name"),
            "description": profile.get("description"),
            "model": (a.get("model_settings") or {}).get("llm_model"),
        })
    return out


@mcp.tool()
@_call
async def chat_with_agent(agent_id: str, message: str, conversation_id: str | None = None) -> dict:
    """Send a message to one of the user's Upgrade agents and return its reply.

    The agent answers with its own instructions, model and knowledge files.
    Pass the returned conversation_id to continue the conversation.
    """
    if not conversation_id:
        if client.user_id is None:
            await client.login()
        created = _data(await client.post("/agent/chat", {"user_id": client.user_id, "agent_id": agent_id}))
        conversation_id = created["conversation_id"]
    events = await client.stream("/agent/chat/stream", {
        "conversation_id": conversation_id, "agent_id": agent_id, "message": message,
    })
    return {"reply": agent_reply(events), "conversation_id": conversation_id}


# --------------------------------------------------------------------------- workflows

@mcp.tool()
@_call
async def list_workflows(search: str | None = None, limit: int = 50) -> list[dict]:
    """List the user's Upgrade workflows (id, name, description, status). search filters by name or description."""
    params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
    if search:
        params["search"] = search
    workflows = _data(await client.get("/workflows", params=params)) or []
    return [{"workflow_id": w.get("id"), "name": w.get("name"), "description": w.get("description"),
             "status": w.get("status"), "runnable": w.get("is_runnable"), "updated_at": w.get("updated_at")} for w in workflows]


@mcp.tool()
@_call
async def run_workflow(workflow_id: str, inputs: dict[str, Any] | None = None, wait_seconds: int = 120) -> dict:
    """Run an Upgrade workflow and return its result.

    inputs is the workflow's initial input (a JSON object; what it expects depends
    on the workflow's trigger node). Waits up to wait_seconds for the run to
    finish; if it is still running then, returns its execution_id so you can
    check on it later with get_workflow_run.
    """
    started = _data(await client.post(f"/executions/{workflow_id}/run", {"initial_input": inputs or {}}))
    execution_id = started["execution_id"]
    deadline = time.monotonic() + max(0, wait_seconds)
    status = await _run_status(execution_id)
    while str(status.get("status", "")).upper() not in DONE_STATES and time.monotonic() < deadline:
        await asyncio.sleep(1.5)
        status = await _run_status(execution_id)
    return status


@mcp.tool()
@_call
async def get_workflow_run(execution_id: str) -> dict:
    """Get the status and results of a workflow run started with run_workflow."""
    return await _run_status(execution_id)


async def _run_status(execution_id: str) -> dict:
    s = _data(await client.get(f"/executions/{execution_id}/status"))
    return {"execution_id": execution_id, "status": s.get("status"), "results": s.get("results"),
            "error": s.get("error"), "duration_ms": s.get("duration_ms")}


# --------------------------------------------------------------------------- knowledge base

@mcp.tool()
@_call
async def list_knowledge_files() -> list[dict]:
    """List the files in the user's Upgrade knowledge base."""
    files = (await client.get("/file/knowledge")).get("files", [])
    return [{"file_name": (f.get("metadata") or {}).get("file_name") or f.get("file_id", "").rsplit("/", 1)[-1],
             "file_id": f.get("file_id"), "added": f.get("created_at")} for f in files]


@mcp.tool()
@_call
async def search_knowledge_base(query: str, limit: int = 5) -> list[dict]:
    """Search the user's Upgrade knowledge base and return the most relevant passages, with their file names."""
    body = await client.get("/file/knowledge/search", params={"q": query, "limit": max(1, min(limit, 20))})
    return body.get("results", [])


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
