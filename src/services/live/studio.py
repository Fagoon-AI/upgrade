"""The assistant's hands inside Upgrade itself.

"Build me a workflow that connects WhatsApp and YouTube", "create an agent
called Max that answers shipping questions", "run the daily digest workflow",
"open my agents": these do not need the screen. They are done through
Upgrade's own API, as the signed-in user, so the result is exactly what the
user would have made by hand and every permission check still applies.

Three parts:

* plan() turns a description into the steps of a workflow. It works from the
  words alone, so it needs no model and runs offline; a capable model can pass
  the steps it wants instead.
* The tools (create_workflow, create_agent, run_workflow, list_items,
  show_page, deploy_whatsapp) are registered with tools.py.
* intent() recognises the common ways of asking, so a request reaches the
  right tool without a model (and so with the small local one).
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from .commands import Command
from .tools import Tool, ToolContext, register


class StudioError(Exception):
    """Something that went wrong, in words the user can be told."""


# --------------------------------------------------------------------------- Upgrade's own API

class Upgrade:
    """Upgrade's API, called inside this process as one user."""

    def __init__(self, app: Any, user_id: str) -> None:
        if app is None or not user_id:
            raise StudioError("I can only do that when you are signed in to Upgrade")
        self.app, self.user_id = app, str(user_id)

    async def call(self, method: str, path: str, *, body: Any = None, params: dict | None = None) -> Any:
        import httpx

        from src.core.settings import system_setting
        from src.utils.upgrade_auth.auth_utils import create_access_token

        token = await create_access_token(self.user_id)
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://upgrade.internal", timeout=25) as client:
            response = await client.request(
                method, system_setting.API_V1_STR.rstrip("/") + path, json=body, params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if response.status_code >= 400:
            raise StudioError(_reason(answer) or f"Upgrade answered with an error ({response.status_code})")
        if isinstance(answer, dict) and "data" in answer:
            return answer["data"]
        return answer

    async def get(self, path: str, **params: Any) -> Any:
        return await self.call("GET", path, params=params or None)

    async def post(self, path: str, body: Any = None) -> Any:
        return await self.call("POST", path, body=body)

    async def put(self, path: str, body: Any = None) -> Any:
        return await self.call("PUT", path, body=body)

    async def agents(self) -> list[dict[str, str]]:
        data = await self.get("/agent")
        rows = data.get("agents", []) if isinstance(data, dict) else (data or [])
        out = []
        for a in rows:
            profile = a.get("profile") or {}
            agent_id = a.get("id") or a.get("agent_id") or a.get("_id")
            if agent_id:
                out.append({"id": str(agent_id), "name": str(a.get("name") or profile.get("agent_name") or "Agent")})
        return out

    async def workflows(self) -> list[dict[str, str]]:
        data = await self.get("/workflows", limit=100)
        rows = data.get("workflows") or data.get("items") or [] if isinstance(data, dict) else (data or [])
        return [{"id": str(w.get("id")), "name": str(w.get("name") or "Workflow")} for w in rows if w.get("id")]


def _reason(answer: Any) -> str:
    if not isinstance(answer, dict):
        return ""
    for key in ("detail", "message", "error"):
        value = answer.get(key)
        if isinstance(value, dict):
            value = value.get("message") or value.get("error") or value.get("detail")
        if isinstance(value, list) and value:  # validation errors
            first = value[0]
            value = first.get("msg") if isinstance(first, dict) else first
        if isinstance(value, str) and value.strip():
            return value.strip().rstrip(".")
    return ""


# --------------------------------------------------------------------------- planning a workflow

SUBJECT = "{{ steps['start'].initial_input.message }}"

# What people call each service. Order matters only for ties.
_SERVICES: list[tuple[str, str]] = [
    ("whatsapp", r"whats ?app"),
    ("youtube", r"you ?tube"),
    ("gmail", r"g ?mail|e-?mails?|inbox"),
    ("slack", r"slack"),
    ("discord", r"discord"),
    ("sms", r"sms|text messages?|texts? (?:me|us)|twilio"),
    ("sheets", r"(?:google )?sheets?|spreadsheets?"),
    ("notion", r"notion"),
    ("search", r"perplexity|search (?:the )?(?:web|internet|online)|web search|research|(?:latest |today'?s )?news"),
    ("web", (r"(?:read|open|fetch|visit|check|scrape|get|load|monitor|watch)\w*\s+(?:(?:the|this|a)\s+)?(?:page\s+)?https?://\S+"
             r"|web ?(?:site|page)s?|scrape")),
    ("http", r"webhooks?|api call|http request"),
]
_NAMES = {"whatsapp": "WhatsApp", "youtube": "YouTube", "gmail": "Gmail", "slack": "Slack", "discord": "Discord",
          "sms": "SMS", "sheets": "Google Sheets", "notion": "Notion", "search": "Web search", "web": "Web page",
          "http": "Webhook", "ai": "AI", "schedule": "Schedule", "gmail_read": "Gmail", "sheets_read": "Google Sheets"}
_SOURCES = ("youtube", "search", "web", "gmail_read", "sheets_read")
_SINKS = ("whatsapp", "gmail", "slack", "discord", "sms", "sheets", "notion", "http")
KEYS = (*_SOURCES, "ai", *_SINKS, "schedule")

_THINK = re.compile(r"\b(?:summari[sz]e|summary|answer|repl(?:y|ies)|respond|write|draft|explain|analy[sz]e|translate|"
                    r"classif(?:y|ies)|rewrite|describe|extract|decide|ai|agent|assistant|digest|recommend|suggest)\b",
                    re.IGNORECASE)
_VERB = r"(?:send|post|forward|share|notif|messag|text|email|mail|sav|writ|add|append|log|put|repl|answer|push|deliver)\w*"
_READ = r"(?:read|check|fetch|get|pull|take|watch|monitor|new|unread|incoming|from|when(?:ever)?)\w*\b[^.,;]{0,40}?"
_SEND = rf"{_VERB}\b[^.;]{{0,80}}?\b(?:to|on|in|into|via|over|through|by)\s+(?:(?:my|the|a|our)\s+)?"
_LEAD = (r"^(?:please\s+)?(?:build|create|make|set up|setup|design|generate|put together|give me|i need|i want|i'd like|add)"
         r"\s+(?:(?:me|us)\s+)?(?:(?:an?|the|one|new|another|simple|quick|little|small)\s+)*(?:workflow|automation|flow|pipeline)s?"
         r"\s*[:,-]?\s*(?:(?:called|named)\s+\S+(?:\s+\S+)?\s+)?(?:(?:that|which|to|for|and)\s+)?")
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"https?://\S+")

_SCHEDULES: list[tuple[str, str, dict[str, Any], str]] = [
    # pattern, kind, schedule, in words
    (r"every (\d+) minutes?", "interval", {}, ""),
    (r"every (\d+) hours?", "interval", {}, ""),
    (r"hourly|every hour|each hour", "cron", {"cron_expression": "0 * * * *"}, "every hour"),
    (r"every (monday|tuesday|wednesday|thursday|friday|saturday|sunday)", "cron", {}, ""),
    (r"weekly|every week|each week|once a week", "cron", {"cron_expression": "0 9 * * 1"}, "every Monday at 9:00"),
    (r"every evening|each evening|every night|nightly", "cron", {"cron_expression": "0 19 * * *"}, "every day at 19:00"),
    (r"daily|every day|each day|every morning|each morning|once a day", "cron", {"cron_expression": "0 9 * * *"},
     "every day at 9:00"),
]
_AT = re.compile(r"\bat (\d{1,2})(?::(\d\d))? ?(am|pm|a\.m\.|p\.m\.)?(?!\d)", re.IGNORECASE)
_DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]


@dataclass
class Step:
    id: str
    node: str                  # the step's type in the workflow engine
    label: str
    values: dict[str, Any] = field(default_factory=dict)
    text: str = ""             # template for what this step produces, as text


@dataclass
class Plan:
    name: str
    steps: list[Step]
    trigger: str = "manual"    # manual | whatsapp | schedule
    schedule: dict[str, Any] | None = None  # for the schedules API
    schedule_words: str = ""
    needs: list[str] = field(default_factory=list)  # what the user still has to set, in plain words

    @property
    def summary(self) -> str:
        return ", then ".join(s.label for s in self.steps)


def _schedule(text: str) -> tuple[dict[str, Any], str] | None:
    low = text.lower()
    at = _AT.search(low)
    hour, minute = 9, 0
    if at:
        hour, minute = int(at.group(1)) % 24, int(at.group(2) or 0)
        half = (at.group(3) or "").replace(".", "")
        if half == "pm" and hour < 12:
            hour += 12
        if half == "am" and hour == 12:
            hour = 0
    clock = f"{hour}:{minute:02d}"
    for pattern, kind, schedule, words in _SCHEDULES:
        m = re.search(rf"\b(?:{pattern})\b", low)
        if not m:
            continue
        if kind == "interval":
            n = int(m.group(1))
            seconds = n * (3600 if "hour" in m.group(0) else 60)
            if seconds < 60:
                continue
            return ({"schedule_type": "INTERVAL", "interval_seconds": seconds},
                    f"every {n} {'hour' if 'hour' in m.group(0) else 'minute'}{'s' if n != 1 else ''}")
        if m.lastindex and m.group(1) in _DAYS:
            return ({"schedule_type": "CRON", "cron_expression": f"{minute} {hour} * * {_DAYS.index(m.group(1))}"},
                    f"every {m.group(1).capitalize()} at {clock}")
        cron = schedule["cron_expression"]
        if at and cron != "0 * * * *":
            parts = cron.split()
            cron, words = " ".join([str(minute), str(hour), *parts[2:]]), re.sub(r"at \d+:\d\d", f"at {clock}", words)
        return {"schedule_type": "CRON", "cron_expression": cron}, words
    if at and re.search(r"\b(?:remind|every|each)\b", low):
        return {"schedule_type": "CRON", "cron_expression": f"{minute} {hour} * * *"}, f"every day at {clock}"
    return None


def keys_from(description: str) -> tuple[list[str], str]:
    """The steps a description asks for, in the order they should run, and what
    starts the workflow."""
    low = " ".join(description.lower().split())
    found: list[tuple[int, str]] = []
    for key, pattern in _SERVICES:
        m = re.search(rf"\b(?:{pattern})\b", low)
        if m:
            found.append((m.start(), key))
    found.sort()
    mentioned = [key for _, key in found]

    def reads(key: str) -> bool:
        pattern = dict(_SERVICES)[key]
        return bool(re.search(rf"{_READ}\b(?:{pattern})\b", low)) and not sends(key)

    def sends(key: str) -> bool:
        pattern = dict(_SERVICES)[key]
        if re.search(rf"\b{_SEND}(?:{pattern})\b", low) or re.search(rf"\b(?:{pattern}) me\b", low):
            return True
        # "sends a WhatsApp message to ...": the channel named right after the verb
        return key == "whatsapp" and bool(re.search(rf"\b{_VERB}\b[^.;]{{0,30}}?\b(?:{pattern})\b", low))

    trigger = "manual"
    sources: list[str] = []
    sinks: list[str] = []
    for key in mentioned:
        if key == "whatsapp":
            comes_in = bool(re.search(r"(?:when(?:ever)?|if|every time|each time|once|incoming|receiv\w+|gets?|from)\b[^.;]{0,50}?whats ?app", low)
                            or re.search(r"whats ?app (?:message|msg|text|chat)s? (?:comes?|arrives?|is received|are received)", low))
            outgoing = sends("whatsapp") or bool(_PHONE.search(description))
            if comes_in or not outgoing and (mentioned[0] == "whatsapp" or len(mentioned) == 1):
                trigger = "whatsapp"
            sinks.append("whatsapp")  # a WhatsApp conversation is answered where it came from
        elif key in ("gmail", "sheets"):
            if reads(key):
                sources.append(f"{key}_read")
            else:
                sinks.append(key)
        elif key in _SOURCES:
            sources.append(key)
        elif key == "http" and not sends("http") and not re.search(r"\b(?:calls?|calling|hits?|pings?)\b[^.;]{0,30}(?:webhook|api)", low):
            continue  # a webhook that comes in is a trigger, set in the editor
        else:
            sinks.append(key)
    if trigger != "whatsapp" and _schedule(description):
        trigger = "schedule"

    think = bool(_THINK.search(low)) or bool(sources and sinks) or trigger == "whatsapp" or not (sources or sinks)
    return [*sources, *(["ai"] if think else []), *sinks], trigger


def _topic(description: str) -> str:
    """What a scheduled workflow is about: there is no message to take it from.
    The description with everything about how and when taken out."""
    t = re.sub(_LEAD, "", description, flags=re.IGNORECASE)
    t = _AT.sub(" ", t)
    for pattern, *_ in _SCHEDULES:
        t = re.sub(rf"\b(?:{pattern})\b", " ", t, flags=re.IGNORECASE)
    places = "|".join(pattern for key, pattern in _SERVICES if key not in ("search", "web"))
    t = re.sub(rf"\b(?:on|to|via|in|into|over|through|by|from|with)\s+(?:(?:my|the|a|our)\s+)?(?:{places}|me|us)\b", " ", t,
               flags=re.IGNORECASE)
    t = re.sub(rf"\b(?:{places})\b", " ", t, flags=re.IGNORECASE)
    t = re.sub(r"^\s*(?:(?:that|which|to|and)\s+)?(?:sends?|posts?|emails?|texts?|messages?|shares?|forwards?|gets?|fetch(?:es)?|"
               r"finds?|search(?:es)?(?: for)?|looks? up|summari[sz]es?|checks?|reads?|tells?|gives?|writes?)\s+(?:(?:me|us)\s+)?",
               "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:a|an|the)\s+", "", " ".join(t.split()).strip(" ,.;:-"), flags=re.IGNORECASE)
    return t


def plan(description: str, *, name: str = "", steps: list[str] | None = None, local_model: str = "") -> Plan:
    """The workflow for a description.

    steps, when given (by a model that planned it), are step keys from KEYS in
    running order; a leading "whatsapp" or "schedule" is what starts it."""
    description = " ".join(str(description or "").split())
    if steps:
        keys = [str(k).lower().strip() for k in steps if str(k).lower().strip() in KEYS]
        trigger = "manual"
        if keys and keys[0] == "schedule":
            trigger, keys = "schedule", keys[1:]
        elif len(keys) > 1 and keys[0] == "whatsapp":
            trigger, keys = "whatsapp", keys[1:]
            if "whatsapp" not in keys:
                keys.append("whatsapp")
        keys = [k for k in keys if k != "schedule"]
        if not keys:
            keys, trigger = keys_from(description)
    else:
        keys, trigger = keys_from(description)
    if not keys:
        keys = ["ai"]

    needs: list[str] = []
    schedule, schedule_words = None, ""
    if trigger == "schedule":
        schedule, schedule_words = _schedule(description) or ({"schedule_type": "CRON", "cron_expression": "0 9 * * *"},
                                                               "every day at 9:00")
    subject = SUBJECT
    if trigger == "schedule":
        subject = _topic(description) or description

    out = [Step("start", "startNode", {"whatsapp": "WhatsApp message", "schedule": "On schedule"}.get(trigger, "Start"))]
    used: dict[str, int] = {}
    material: list[str] = []
    said = ""   # the text to pass on: the AI's answer once there is one

    def new_id(key: str) -> str:
        used[key] = used.get(key, 0) + 1
        return key if used[key] == 1 else f"{key}{used[key]}"

    phone = _PHONE.search(description)
    email = _EMAIL.search(description)
    url = _URL.search(description)

    for key in keys:
        sid = new_id(key.removesuffix("_read"))
        ref = f"steps['{sid}']"
        message = said or ("\n\n".join(material) if material else subject)
        if key == "youtube":
            if re.search(r"transcript|captions|subtitles", description, re.IGNORECASE):
                step = Step(sid, "youtubeNode", "YouTube transcript",
                            {"operation": "get_transcript", "video_id": subject}, f"{{{{ {ref}.transcript }}}}")
            else:
                step = Step(sid, "youtubeNode", "YouTube search",
                            {"operation": "search_videos", "query": subject, "max_results": 5, "order": "relevance"},
                            f"{{{{ {ref}.videos }}}}")
            needs.append("a YouTube API key or Google connection on the YouTube step")
        elif key == "search":
            step = Step(sid, "perplexityNode", "Web search", {"prompt": subject}, f"{{{{ {ref}.answer }}}}")
            needs.append("a Perplexity connection on the Web search step")
        elif key == "web":
            step = Step(sid, "browserUseNode", "Read web page",
                        {"url": url.group(0).rstrip(".,)") if url else subject, "operation": "extract_text"},
                        f"{{{{ {ref}.text_content }}}}")
        elif key == "gmail_read":
            step = Step(sid, "gmailNode", "Read Gmail",
                        {"operation": "read_emails", "query": "is:unread", "max_results": 5}, f"{{{{ {ref}.messages }}}}")
            needs.append("a Gmail connection")
        elif key == "sheets_read":
            step = Step(sid, "googleSheetsNode", "Read Google Sheets",
                        {"operation": "READ_DATA", "spreadsheet_id": "", "range": "Sheet1!A:Z"}, f"{{{{ {ref}.rows }}}}")
            needs.append("a Google Sheets connection and the spreadsheet's id")
        elif key == "ai":
            task = ("Summarise the material in a few short sentences." if re.search(r"summar|digest|brief", description, re.IGNORECASE)
                    else "Use the material to answer the request." if material else "Answer the request.")
            content = subject if not material else (
                f"Request: {subject}\n\nMaterial:\n" + "\n\n".join(material))
            values: dict[str, Any] = {
                "system_instruction": (f"You are a step in an automated workflow. Its goal: {description or 'help the user'}. "
                                       f"{task} Write plain text that can be sent as a message. Be brief and clear."),
                "user_content": content, "temperature": 0.3,
            }
            if local_model:
                values["model"] = local_model
            else:
                needs.append("a Google AI connection on the AI step (or pick a model that runs on this computer)")
            step = Step(sid, "agentNode", "AI", values, f"{{{{ {ref}.content }}}}")
        elif key == "whatsapp":
            if trigger == "whatsapp":
                step = Step(sid, "whatsappNode", "Reply on WhatsApp", {
                    "to": "{{ steps['start'].initial_input.from }}", "message": message,
                    "agent_id": "{{ steps['start'].initial_input.agent_id }}"})
            else:
                number = re.sub(r"\D", "", phone.group(0)) if phone else ""
                step = Step(sid, "whatsappNode", "Send on WhatsApp", {"to": number, "message": message})
                if not number:
                    needs.append("the phone number to send to, on the WhatsApp step")
        elif key == "gmail":
            step = Step(sid, "gmailNode", "Send email", {
                "operation": "send_email", "to_email": email.group(0) if email else "", "subject": name or "From your Upgrade workflow",
                "body": message})
            needs.append("a Gmail connection" + ("" if email else " and who to email"))
        elif key == "slack":
            step = Step(sid, "slackNode", "Post to Slack", {
                "operation": "send_message", "authentication_method": "webhook", "webhook_url": "", "message": message})
            needs.append("a Slack webhook address")
        elif key == "discord":
            step = Step(sid, "discordNode", "Post to Discord", {
                "operation": "send_webhook", "auth_method": "webhook", "webhook_url": "", "content": message})
            needs.append("a Discord webhook address")
        elif key == "sms":
            number = "+" + re.sub(r"\D", "", phone.group(0)) if phone else ""
            step = Step(sid, "twilioNode", "Send SMS", {"operation": "send_sms", "to": number, "message": message})
            needs.append("a Twilio connection" + ("" if number else " and the number to text"))
        elif key == "sheets":
            step = Step(sid, "googleSheetsNode", "Add to Google Sheets", {
                "operation": "APPEND_DATA", "spreadsheet_id": "", "range": "Sheet1!A:Z", "values": [[message]]})
            needs.append("a Google Sheets connection and the spreadsheet's id")
        elif key == "notion":
            step = Step(sid, "notionNode", "Add to Notion", {"operation": "append_content", "page_id": ""})
            needs.append("a Notion connection, and the page and content on the Notion step")
        elif key == "http":
            step = Step(sid, "webhookNode", "Call webhook", {
                "url": url.group(0).rstrip(".,)") if url else "", "method": "POST", "payload": {"text": message}})
            if not url:
                needs.append("the web address to call, on the Webhook step")
        else:
            continue
        out.append(step)
        if key == "ai":
            said = step.text
        elif key in _SOURCES:
            material.append(step.text)

    seen: list[str] = []
    for n in needs:
        if n not in seen:
            seen.append(n)
    return Plan(name=(name or _name(keys, trigger, description))[:80], steps=out, trigger=trigger, schedule=schedule,
                schedule_words=schedule_words, needs=seen)


def _name(keys: list[str], trigger: str, description: str) -> str:
    names: list[str] = ["WhatsApp"] if trigger == "whatsapp" else []
    for key in keys:
        label = _NAMES.get(key, key)
        if key != "ai" and label not in names:
            names.append(label)
    if len(names) >= 2:
        return f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 2 else f"{names[0]} and {names[1]}"
    if names:
        return f"{names[0]} on schedule" if trigger == "schedule" else f"{names[0]} workflow"
    title = " ".join(re.sub(_LEAD, "", description, flags=re.IGNORECASE).split()[:5]).strip(" .,!?:")
    return (title[:1].upper() + title[1:]) if title else "My workflow"


_MAIN_TEXT = ("user_content", "prompt", "message", "body", "content")  # where a step takes its text


def graph(p: Plan) -> dict[str, Any]:
    """The plan as the workflow editor stores a graph: each step carries its
    type's definition (so the editor can draw and edit it) with the values on
    top (which is also where the engine reads them)."""
    from src.services.workflow_engine.registry import NodeRegistry

    nodes, edges = [], []
    came_from: tuple[str, str] | None = None   # the step before, and the output it passes on
    for i, step in enumerate(p.steps):
        manifest = json.loads(json.dumps(NodeRegistry.get_manifest(step.node), default=str))
        for f in manifest.get("fields") or []:
            if f.get("name") in step.values:  # the step's card in the editor shows a field's "default"
                f["default"] = step.values[f["name"]]
        nodes.append({
            "id": step.id, "type": "custom", "position": {"x": 80 + i * 340, "y": 180},
            "data": {**manifest, "label": step.label, **step.values},
        })
        if came_from:
            # The editor draws a connection between named points: an output of
            # the step before, and a text field of this one (or its one "input").
            texts = [f["name"] for f in manifest.get("fields") or [] if f.get("type") == "textarea"]
            into = next((name for name in (*_MAIN_TEXT, *texts) if name in texts and name in step.values),
                        texts[0] if texts else "input")
            edges.append({"id": f"e-{came_from[0]}-{step.id}", "source": came_from[0], "target": step.id,
                          "sourceHandle": came_from[1], "targetHandle": into})
        outputs = manifest.get("outputs") or ["output"]
        named = re.search(r"\.(\w+) \}\}$", step.text)
        out = named.group(1) if named and named.group(1) in outputs else ("initial_input" if "initial_input" in outputs else outputs[0])
        came_from = (step.id, out)
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}


# --------------------------------------------------------------------------- the tools

DONE_STATES = {"SUCCESS", "COMPLETED", "FAILED", "ERROR", "CANCELLED", "TIMEOUT", "TIMED_OUT"}
RUN_WAIT = 20.0

PAGES = {
    "live": "/live", "live page": "/live",
    "chat": "/chat", "upgrade chat": "/chat", "chats": "/chat",
    "agents": "/agents", "agent": "/agents", "my agents": "/agents",
    "workflows": "/workflow", "workflow": "/workflow", "automations": "/workflow", "my workflows": "/workflow",
    "new workflow": "/workflow/new", "workflow editor": "/workflow/new",
    "knowledge base": "/knowledge-base", "knowledge": "/knowledge-base",
    "models": "/manage-models", "manage models": "/manage-models", "model settings": "/manage-models",
    "vibe coder": "/coder", "coder": "/coder",
}


def _local_model() -> str:
    try:
        from src.llms import local_engine

        models = local_engine.chat_models()
        return models[0]["model_id"] if models else ""
    except Exception:  # noqa: BLE001 - no local models is a normal state
        return ""


def _match(name: str, items: list[dict[str, str]], what: str) -> dict[str, str]:
    """The item the user means by a spoken name."""
    import difflib

    wanted = re.sub(r"\b(?:the|my|workflow|automation|agent|called|named)\b", " ", name.lower())
    wanted = " ".join(wanted.split())
    if not items:
        raise StudioError(f"you have no {what}s yet")
    if not wanted:
        if len(items) == 1:
            return items[0]
        raise StudioError(f"tell me which {what}: you have {_listed(items)}")
    lowered = {i["name"].lower(): i for i in items}
    if wanted in lowered:
        return lowered[wanted]
    part = [i for i in items if wanted in i["name"].lower() or i["name"].lower() in wanted]
    if len(part) == 1:
        return part[0]
    close = difflib.get_close_matches(wanted, list(lowered), n=1, cutoff=0.6)
    if close:
        return lowered[close[0]]
    raise StudioError(f'I found no {what} called "{name.strip()}". You have {_listed(items)}')


def _listed(items: list[dict[str, str]], limit: int = 6) -> str:
    names = [i["name"] for i in items[:limit]]
    more = len(items) - len(names)
    text = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1] if names else ""
    return text + (f", and {more} more" if more > 0 else "")


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else "; ".join(parts[:-1]) + "; and " + parts[-1]


async def _show(ctx: ToolContext, path: str) -> None:
    if ctx.navigate is not None:
        try:
            await ctx.navigate(path)
        except Exception as e:  # noqa: BLE001 - showing the page is a courtesy
            logger.debug(f"Live: page {path} not shown: {e}")


async def _create_workflow(args: dict[str, Any], ctx: ToolContext) -> str:
    description = str(args.get("description") or args.get("request") or "").strip()
    if not description and not args.get("steps"):
        raise StudioError("tell me what the workflow should do")
    up = Upgrade(ctx.app, ctx.user_id)
    steps = args.get("steps") if isinstance(args.get("steps"), list) else None
    p = plan(description, name=str(args.get("name") or "").strip(), steps=steps, local_model=_local_model())
    created = await up.post("/workflows", {"name": p.name, "description": description[:900] or p.summary,
                                           "graph_definition": graph(p)})
    workflow_id = str((created or {}).get("id") or (created or {}).get("workflow_id") or "")
    if not workflow_id:
        raise StudioError("the workflow was not saved")

    said = [f'I built the workflow "{p.name}": {p.summary}.']
    page = f"/workflow/app?id={workflow_id}"
    if p.trigger == "whatsapp":
        linked, agent_id, note = await _link_whatsapp(up, workflow_id, p.name)
        said.append(note)
        if not linked and agent_id:
            page = f"/agents?deploy={agent_id}&channel=whatsapp"
    if p.schedule:
        try:
            await up.post("/schedules", {"name": p.name, "workflow_id": workflow_id, "timezone": "UTC", **p.schedule})
            said.append(f"It runs {p.schedule_words}, UTC.")
        except StudioError as e:
            said.append(f"I could not set its schedule: {e}.")
    if p.needs:
        said.append("Before it can run it needs " + _and(p.needs) + ".")
    await _show(ctx, page)
    return " ".join(said)


async def _link_whatsapp(up: Upgrade, workflow_id: str, name: str) -> tuple[bool, str, str]:
    """Make messages to a linked WhatsApp number start the workflow.
    (already linked, the agent that holds the link, what to tell the user)."""
    links = await up.get("/whatsapp-session/linked") or []
    connected = [link for link in links if link.get("state") == "connected"]
    if connected:
        link = connected[0]
        await up.put(f"/whatsapp-session/{link['agent_id']}/workflow", {"workflow_id": workflow_id})
        number = f" ({link['phone_number']})" if link.get("phone_number") else ""
        return True, str(link["agent_id"]), f"Messages to your WhatsApp number{number} now start it."
    agents = await up.agents()
    if links:
        agent_id = str(links[0]["agent_id"])
    elif agents:
        agent_id = agents[0]["id"]
    else:
        agent_id = await _new_agent(up, f"{name} line", "You answer WhatsApp messages briefly and helpfully.")
    await up.put(f"/whatsapp-session/{agent_id}/workflow", {"workflow_id": workflow_id})
    return False, agent_id, ("To connect your WhatsApp, scan the QR code on screen with your phone: "
                             "in WhatsApp open Settings, Linked devices, Link a device.")


async def _new_agent(up: Upgrade, name: str, instructions: str, model: str = "") -> str:
    model = model or _local_model()
    if not model:
        try:
            models = await up.get("/llm-models") or []
            enabled = [m for m in models if m.get("is_enabled", True)]
            model = str((enabled or models)[0].get("model_id") or (enabled or models)[0].get("model_name") or "") if models else ""
        except StudioError:
            model = ""
    body = {
        "profile": {"agent_name": name[:60], "description": instructions[:200], "image": ""},
        "knowledge_base": {"urls": [], "uploaded_files": []},
        "system_prompt": instructions,
        "model_settings": {"llm_model": model, "temperature": 0.3},
        "is_public": False, "tools": [],
    }
    created = await up.post("/agent", body)
    agent_id = str((created or {}).get("agent_id") or (created or {}).get("id") or "")
    if not agent_id:
        raise StudioError("the agent was not saved")
    return agent_id


async def _create_agent(args: dict[str, Any], ctx: ToolContext) -> str:
    up = Upgrade(ctx.app, ctx.user_id)
    purpose = " ".join(str(args.get("instructions") or args.get("purpose") or "").split()).rstrip(".")
    name = " ".join(str(args.get("name") or "").split()).strip(" \"'.") or _agent_name(purpose)
    if purpose:
        job = purpose if re.match(r"(?:you|your)\b", purpose, re.IGNORECASE) else f"Your job: {purpose}"
        instructions = f"You are {name}, an AI agent. {job}. Be helpful, accurate and brief."
    else:
        instructions = f"You are {name}, a helpful AI agent. Answer clearly and briefly."
    agent_id = await _new_agent(up, name, instructions, str(args.get("model") or "").strip())
    await _show(ctx, f"/agents/{agent_id}/chat")
    return f'I created the agent "{name}". It is open, so you can talk to it now.'


def _agent_name(purpose: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]+", purpose)
             if w.lower() not in {"that", "who", "which", "to", "for", "the", "a", "an", "and", "my", "our", "about",
                                  "answers", "answer", "helps", "help", "with", "can", "will", "you", "your", "is", "are"}]
    return (" ".join(words[:2]).title() + " agent") if words else "My agent"


async def _run_workflow(args: dict[str, Any], ctx: ToolContext) -> str:
    up = Upgrade(ctx.app, ctx.user_id)
    workflow = _match(str(args.get("name") or args.get("workflow") or ""), await up.workflows(), "workflow")
    started = await up.post(f"/executions/{workflow['id']}/run",
                            {"initial_input": {"message": str(args.get("input") or args.get("message") or "")}})
    execution_id = (started or {}).get("execution_id")
    if not execution_id:
        raise StudioError("the run did not start")
    waited, status = 0.0, {}
    while waited < RUN_WAIT:
        await asyncio.sleep(0.5)
        waited += 0.5
        status = await up.get(f"/executions/{execution_id}/status") or {}
        if str(status.get("status", "")).upper() in DONE_STATES:
            break
    state = str(status.get("status", "")).upper()
    name = workflow["name"]
    if state not in DONE_STATES:
        return f'"{name}" is running. You can follow it on the Workflows page.'
    if state not in ("SUCCESS", "COMPLETED"):
        why = _why(status)
        return f'"{name}" did not finish{": " + why if why else ""}.'
    result = _result_text(status.get("results"))
    return f'"{name}" finished.' + (f" It says: {result}" if result else "")


def _why(status: dict[str, Any]) -> str:
    error = status.get("error")
    if isinstance(error, dict):
        error = error.get("message") or error.get("error")
    if not error and isinstance(status.get("results"), dict):
        for value in status["results"].values():
            if isinstance(value, dict) and value.get("error"):
                error = value["error"]
    return " ".join(str(error or "").split())[:240].rstrip(".")


def _result_text(results: Any) -> str:
    """What the last step with something to say produced."""
    if not isinstance(results, dict):
        return ""
    for value in reversed(list(results.values())):
        if not isinstance(value, dict):
            continue
        for key in ("content", "answer", "output_text", "message", "text_content"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return " ".join(text.split())[:600]
    return ""


async def _list_items(args: dict[str, Any], ctx: ToolContext) -> str:
    up = Upgrade(ctx.app, ctx.user_id)
    what = "agent" if "agent" in str(args.get("what") or "").lower() else "workflow"
    items = await (up.agents() if what == "agent" else up.workflows())
    if not items:
        return f"You have no {what}s yet. Ask me to make one."
    return f"You have {len(items)} {what}{'s' if len(items) != 1 else ''}: {_listed(items)}."


async def _show_page(args: dict[str, Any], ctx: ToolContext) -> str:
    wanted = " ".join(str(args.get("page") or "").lower().split())
    wanted = re.sub(r"^(?:the|my|our)\s+|\s+(?:page|tab|screen|list|section)$", "", wanted)
    path = PAGES.get(wanted)
    if path is None:
        up = Upgrade(ctx.app, ctx.user_id)
        m = re.fullmatch(r"(.+?) (workflow|automation|agent)|(workflow|automation|agent) (.+)", wanted)
        if not m:
            raise StudioError(f'I don\'t know a page called "{wanted}"')
        name, kind = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if kind == "agent":
            agent = _match(name, await up.agents(), "agent")
            path, wanted = f"/agents/{agent['id']}/chat", f'the agent "{agent["name"]}"'
        else:
            workflow = _match(name, await up.workflows(), "workflow")
            path, wanted = f"/workflow/app?id={workflow['id']}", f'the workflow "{workflow["name"]}"'
    if ctx.navigate is None:
        raise StudioError("there is no Upgrade window open to show it in")
    await ctx.navigate(path)
    return f"Here is {wanted}." if wanted.startswith("the ") else f"Here is {wanted.capitalize() if wanted != 'chat' else 'Chat'}."


async def _deploy_whatsapp(args: dict[str, Any], ctx: ToolContext) -> str:
    up = Upgrade(ctx.app, ctx.user_id)
    agents = await up.agents()
    if not agents:
        raise StudioError("you have no agent to put on WhatsApp yet. Ask me to create one first")
    agent = _match(str(args.get("agent") or args.get("name") or ""), agents, "agent")
    await _show(ctx, f"/agents?deploy={agent['id']}&channel=whatsapp")
    return (f'To put "{agent["name"]}" on WhatsApp, scan the QR code on screen with your phone: '
            "in WhatsApp open Settings, Linked devices, Link a device.")


def _signed_in(ctx: ToolContext) -> bool:
    return bool(ctx.user_id and ctx.app is not None)


register(Tool(
    "create_workflow",
    "Build a workflow in Upgrade. Steps (optional, in running order) from: " + ", ".join(KEYS)
    + '; a leading "whatsapp" or "schedule" is what starts it.',
    {"description": "what it should do, in the user's words", "name": "a short name", "steps": "list of step keys"},
    _create_workflow, available=_signed_in, doing="Building the workflow"))
register(Tool("create_agent", "Create an AI agent in Upgrade.",
              {"name": "its name", "instructions": "what it does and how it should behave"},
              _create_agent, available=_signed_in, doing="Creating the agent"))
register(Tool("run_workflow", "Run one of the user's workflows and report what it produced.",
              {"name": "the workflow's name", "input": "text to start it with"}, _run_workflow, available=_signed_in,
              doing="Running the workflow"))
register(Tool("list_items", "Name the user's workflows or agents.", {"what": "workflows or agents"},
              _list_items, available=_signed_in, doing="Looking through your Upgrade"))
register(Tool("show_page", "Show a page of Upgrade: " + ", ".join(sorted({k for k in PAGES if " " not in k}))
              + ', or "<name> workflow" / "<name> agent".', {"page": "which page"}, _show_page, available=_signed_in,
              doing="Opening the page"))
register(Tool("deploy_whatsapp", "Put an agent on WhatsApp: shows the QR code to scan.", {"agent": "the agent's name"},
              _deploy_whatsapp, available=_signed_in, doing="Getting WhatsApp ready"))


# --------------------------------------------------------------------------- asking without a model

_MAKE = r"(?:build|create|make|set up|setup|design|generate|put together|give me|i need|i want|i'd like|add)(?: (?:me|us))?"
_A = r"(?: (?:a|an|the|one|new|another|simple|quick|little|small))*"
_WORKFLOW = r"(?:workflow|automation|flow|pipeline)s?"
_AGENT = r"(?:(?:ai|chat|new) )?(?:agent|chatbot|bot)s?"

_INTENTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"{_MAKE}{_A} {_WORKFLOW}\b(?P<rest>.*)", re.IGNORECASE), "create_workflow"),
    (re.compile(r"automate (?P<rest>\S+(?: \S+){2,})", re.IGNORECASE), "create_workflow"),
    (re.compile(rf"{_MAKE}{_A} {_AGENT}\b(?P<rest>.*)", re.IGNORECASE), "create_agent"),
    (re.compile(rf"(?:run|start|execute|trigger|launch)(?: (?:the|my))? (?P<name>.+?) {_WORKFLOW}(?: (?:with|on|for|about) (?P<input>.+))?",
                re.IGNORECASE), "run_workflow"),
    (re.compile(rf"(?:run|start|execute|trigger|launch)(?: (?:the|my))? {_WORKFLOW}(?: (?:called|named))? (?P<name>.+?)(?: (?:with|on|for|about) (?P<input>.+))?",
                re.IGNORECASE), "run_workflow"),
    (re.compile(r"(?:list|name|tell me|read out|what are)(?: me)?(?: all)?(?: of)?(?: (?:my|the|our))? (?P<what>workflows|agents|automations)",
                re.IGNORECASE), "list_items"),
    (re.compile(r"(?:what|which|how many) (?P<what>workflows|agents|automations) (?:do i have|have i got|are there)",
                re.IGNORECASE), "list_items"),
    (re.compile(r"(?:deploy|connect|link|put|publish|hook up)(?: (?:the|my))?(?: agent)? (?P<agent>.+?)(?: agent)? (?:on|to|with|onto|via|in) whats ?app",
                re.IGNORECASE), "deploy_whatsapp"),
    (re.compile(r"(?:connect|link|set up|setup|deploy)(?: (?:my|to|on))? whats ?app", re.IGNORECASE), "deploy_whatsapp"),
    (re.compile(r"(?:open|show|go to|take me to|bring up|switch to)(?: me)?(?: (?:the|my|our))? (?P<page>.+?)(?: (?:page|tab|screen|list|section))?",
                re.IGNORECASE), "show_page"),
]
_NAMED = re.compile(r"\b(?:called|named|name it|call it|with the name)\s+[\"“']?(?P<name>[^\"”',.]+?)[\"”']?"
                    r"(?=\s+(?:that|who|which|to|for|and)\b|[,.]|$)", re.IGNORECASE)


def intent(text: str) -> list[Command] | None:
    """The plan for a request about Upgrade itself, else None. text is the
    request with greetings and politeness already removed."""
    text = " ".join(text.split()).rstrip(".!?")
    for pattern, tool in _INTENTS:
        m = pattern.fullmatch(text)
        if not m:
            continue
        groups = m.groupdict()
        if tool == "create_workflow":
            args: dict[str, Any] = {"description": text}
            named = _NAMED.search(text)
            if named:
                args["name"] = named.group("name").strip()
        elif tool == "create_agent":
            rest = (groups.get("rest") or "").strip()
            named = _NAMED.search(rest)
            args = {"name": named.group("name").strip() if named else ""}
            purpose = _NAMED.sub("", rest).strip(" ,")
            purpose = re.sub(r"^(?:that|who|which|to|for|and)\s+", "", purpose, flags=re.IGNORECASE)
            args["instructions"] = _second_person(purpose)
        elif tool == "run_workflow":
            args = {"name": groups["name"].strip(), "input": (groups.get("input") or "").strip()}
        elif tool == "list_items":
            args = {"what": "agents" if "agent" in groups["what"].lower() else "workflows"}
        elif tool == "deploy_whatsapp":
            args = {"agent": (groups.get("agent") or "").strip()}
        else:  # show_page: only pages of Upgrade, the rest is for the computer
            page = re.sub(r"^(?:the|my|our)\s+", "", groups["page"].lower()).strip()
            named_item = re.fullmatch(r".+ (?:workflow|automation|agent)|(?:workflow|automation|agent) .+", page)
            if page not in PAGES and not named_item:
                continue
            args = {"page": page}
        return [Command("tool", target=tool, text=json.dumps(args, ensure_ascii=False)), Command("done")]
    return None


def _second_person(purpose: str) -> str:
    """'answers customer questions' -> 'answer customer questions' (it follows "Your job:")."""
    words = purpose.split()
    if words and re.fullmatch(r"[a-z]+s", words[0]) and not words[0].endswith("ss"):
        first = words[0]
        words[0] = first[:-3] + "y" if first.endswith("ies") else first[:-2] if first.endswith(("ches", "shes", "sses", "xes")) else first[:-1]
    return " ".join(words)
