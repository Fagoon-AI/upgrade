"""Tools the Live brain can call to look things up: `tool NAME {json}`.

Offered to models that can be trusted with them (not the small local ones).
Add one with register(Tool(...)); a tool takes a dict of arguments and returns
text for the model to read.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

MAX_RESULT = 1500


@dataclass
class ToolContext:
    user_id: str | None = None
    app_state: Any = None
    navigate: Callable[[str], Awaitable[None]] | None = None  # show a page of the web app
    app: Any = None  # the ASGI app, for Upgrade's own API (studio.py)


@dataclass
class Tool:
    name: str
    description: str
    arguments: dict[str, str]  # name -> what it is
    run: Callable[[dict[str, Any], ToolContext], Awaitable[str]]
    needs_network: bool = False
    available: Callable[[ToolContext], bool] = field(default=lambda ctx: True)
    doing: str = ""  # what a person is shown while it runs ("Building the workflow")


REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    REGISTRY[tool.name] = tool
    return tool


def doing(name: str) -> str:
    """What to show while the tool runs, in words; empty for a tool that has none."""
    tool = REGISTRY.get(name)
    return tool.doing if tool else ""


def describe(ctx: ToolContext) -> str:
    lines = []
    for tool in REGISTRY.values():
        if tool.available(ctx):
            args = json.dumps({k: f"<{v}>" for k, v in tool.arguments.items()})
            lines.append(f"tool {tool.name} {args}    {tool.description}")
    return "\n".join(lines)


async def run(name: str, arguments: str, ctx: ToolContext) -> str:
    """Run a tool; errors come back as text the model can read."""
    tool = REGISTRY.get(name)
    if tool is None or not tool.available(ctx):
        return f"error: there is no tool named {name}"
    try:
        args = json.loads(arguments or "{}")
        result = await asyncio.wait_for(tool.run(args, ctx), timeout=30)
    except TimeoutError:
        return "error: the tool took too long"
    except Exception as e:  # noqa: BLE001 - the model reads the error and carries on
        logger.warning(f"Live tool {name} failed: {e}")
        return f"error: {e}"
    result = " ".join(str(result).split())
    return result[:MAX_RESULT] or "no result"


async def _web_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        return "error: no query"

    def fetch() -> list[dict[str, Any]]:
        from ddgs import DDGS

        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=5))

    hits = await asyncio.to_thread(fetch)
    return " | ".join(f"{h.get('title', '')}: {h.get('body', '')} ({h.get('href', '')})" for h in hits) or "no results"


async def _knowledge(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        return "error: no query"
    from src.services.embeddings import get_embedding_service
    from src.storages.vectordb_storages.base import VectorDBQuery

    embeddings = await get_embedding_service(user_id=ctx.user_id, agent_id="general_knowledge")
    vector = await embeddings.get_embeddings(query)
    hits = await ctx.app_state.vector_store.query(
        VectorDBQuery(query_vector=vector, top_k=3), "agent_general_knowledge",
        filter_conditions={"user_id": str(ctx.user_id)},
    )
    return " | ".join(
        f"{(h.payload or {}).get('file_name', 'file')}: {(h.payload or {}).get('content', '')[:400]}" for h in hits
    ) or "nothing found in the knowledge base"


register(Tool("web_search", "Search the web (needs internet).", {"query": "what to search for"}, _web_search,
              needs_network=True, doing="Searching the web"))
register(Tool("knowledge", "Search the user's own Knowledge Base files.", {"query": "what to look for"}, _knowledge,
              available=lambda ctx: bool(ctx.user_id and getattr(ctx.app_state, "vector_store", None) is not None),
              doing="Looking in your knowledge base"))
