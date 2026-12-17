"""The assistant working inside Upgrade: planning workflows from words, the
tools that make and run things, and asking for them without a model."""

import json

import pytest

from src.schemas.workflow.workflow import WorkflowGraph
from src.services.live import studio, tools
from src.services.live.agent import Agent
from src.services.live.instant import instant
from src.services.workflow_engine.nodes.tool_whatsapp import address, pick_session

from .test_agent import Recorder, Script

LOCAL = "qwen2.5:1.5b"

PLANS = [
    # request, what starts it, its steps, what it still needs (a word from each)
    ("Build me a workflow that connects WhatsApp and YouTube", "whatsapp",
     "WhatsApp message, then YouTube search, then AI, then Reply on WhatsApp", ["YouTube"]),
    ("create a workflow that connects YouTube and WhatsApp", "manual",
     "Start, then YouTube search, then AI, then Send on WhatsApp", ["YouTube", "phone number"]),
    ("create a workflow that sends me the latest AI news on WhatsApp every morning at 7am", "schedule",
     "On schedule, then Web search, then AI, then Send on WhatsApp", ["Perplexity", "phone number"]),
    ("make an automation that summarizes new emails and posts them to Slack", "manual",
     "Start, then Read Gmail, then AI, then Post to Slack", ["Gmail", "Slack"]),
    ("build a workflow that searches YouTube for a topic and emails the results to sam@example.com", "manual",
     "Start, then YouTube search, then AI, then Send email", ["YouTube", "Gmail"]),
    ("I need a workflow that answers questions", "manual", "Start, then AI", []),
    ("build a workflow that sends a WhatsApp message to +977 9812345678 saying hello", "manual",
     "Start, then Send on WhatsApp", []),
    ("make a workflow: when I get a WhatsApp message, search the web and reply", "whatsapp",
     "WhatsApp message, then Web search, then AI, then Reply on WhatsApp", ["Perplexity"]),
    ("create a workflow called Lead Catcher that takes a webhook and adds it to notion and discord", "manual",
     "Start, then Add to Notion, then Post to Discord", ["Notion", "Discord"]),
    ("make a workflow that calls a webhook at https://example.com/hook when it runs", "manual",
     "Start, then Call webhook", []),
    ("build a workflow that texts me a summary of unread email every monday at 8:30 am", "schedule",
     "On schedule, then Read Gmail, then AI, then Send SMS", ["Gmail", "Twilio"]),
    ("create a workflow that reads https://example.com/prices and saves it to google sheets every 2 hours", "schedule",
     "On schedule, then Read web page, then AI, then Add to Google Sheets", ["Google Sheets"]),
]


@pytest.mark.parametrize(("request_text", "trigger", "steps", "needs"), PLANS, ids=[p[0][:60] for p in PLANS])
def test_a_description_becomes_a_workflow(request_text, trigger, steps, needs):
    p = studio.plan(request_text, local_model=LOCAL)
    assert (p.trigger, p.summary) == (trigger, steps)
    assert len(p.needs) == len(needs) and all(word in need for word, need in zip(needs, p.needs, strict=True))


def test_what_is_in_the_request_is_used():
    p = studio.plan("build a workflow that sends a WhatsApp message to +977 9812345678 saying hello")
    assert p.steps[-1].values["to"] == "9779812345678"
    p = studio.plan("build a workflow that searches YouTube for a topic and emails the results to sam@example.com", local_model=LOCAL)
    assert p.steps[-1].values["to_email"] == "sam@example.com"
    assert p.steps[-1].values["body"] == "{{ steps['ai'].content }}"  # the AI's text is what gets sent
    p = studio.plan("make a workflow that calls a webhook at https://example.com/hook when it runs")
    assert p.steps[-1].values["url"] == "https://example.com/hook"


def test_a_conversation_on_whatsapp_is_answered_where_it_came_from():
    p = studio.plan("Build me a workflow that connects WhatsApp and YouTube", local_model=LOCAL)
    youtube, ai, reply = p.steps[1:]
    assert youtube.values["query"] == studio.SUBJECT
    assert "steps['youtube'].videos" in ai.values["user_content"] and ai.values["model"] == LOCAL
    assert reply.values == {"to": "{{ steps['start'].initial_input.from }}", "message": "{{ steps['ai'].content }}",
                            "agent_id": "{{ steps['start'].initial_input.agent_id }}"}
    assert p.name == "WhatsApp and YouTube"
    assert [(e["sourceHandle"], e["targetHandle"]) for e in studio.graph(p)["edges"]] == [
        ("initial_input", "input"), ("videos", "user_content"), ("content", "message")]


def test_a_scheduled_workflow_knows_when_and_about_what():
    p = studio.plan("create a workflow that sends me the latest AI news on WhatsApp every morning at 7am", local_model=LOCAL)
    assert p.schedule == {"schedule_type": "CRON", "cron_expression": "0 7 * * *"} and p.schedule_words == "every day at 7:00"
    assert p.steps[1].values["prompt"] == "latest AI news"
    p = studio.plan("build a workflow that texts me a summary of unread email every monday at 8:30 am", local_model=LOCAL)
    assert p.schedule["cron_expression"] == "30 8 * * 1"
    p = studio.plan("create a workflow that reads https://example.com/prices and saves it to google sheets every 2 hours")
    assert p.schedule == {"schedule_type": "INTERVAL", "interval_seconds": 7200}
    assert studio.plan("post youtube videos about cooking to discord hourly").schedule["cron_expression"] == "0 * * * *"


def test_without_a_model_on_this_computer_the_ai_step_says_what_it_needs():
    p = studio.plan("I need a workflow that answers questions")
    assert "model" not in p.steps[1].values and "Google AI" in p.needs[0]


def test_a_model_may_give_the_steps_itself():
    p = studio.plan("anything", steps=["whatsapp", "youtube", "ai"], local_model=LOCAL)
    assert (p.trigger, p.summary) == ("whatsapp", "WhatsApp message, then YouTube search, then AI, then Reply on WhatsApp")
    p = studio.plan("digest", steps=["schedule", "gmail_read", "ai", "slack", "nonsense"], local_model=LOCAL)
    assert (p.trigger, p.summary) == ("schedule", "On schedule, then Read Gmail, then AI, then Post to Slack")
    # steps that are all unknown: the words decide
    assert studio.plan("connect whatsapp and youtube", steps=["x"], local_model=LOCAL).trigger == "whatsapp"


# What the engine does not read from a step's top level (executor.py); a value
# stored under one of these names would be lost.
ENGINE_IGNORES = {"inputs", "fields", "outputs", "type", "display_name", "icon", "category", "description", "label",
                  "outputs_schema", "version", "tags"}


@pytest.mark.parametrize("request_text", [p[0] for p in PLANS], ids=[p[0][:60] for p in PLANS])
def test_the_graph_is_one_the_editor_and_the_engine_both_read(request_text):
    p = studio.plan(request_text, local_model=LOCAL)
    g = studio.graph(p)
    WorkflowGraph.model_validate(g)  # what the workflows API checks on save
    json.dumps(g)
    assert [n["id"] for n in g["nodes"]] == [s.id for s in p.steps] and len({n["id"] for n in g["nodes"]}) == len(g["nodes"])
    for node, step in zip(g["nodes"], p.steps, strict=True):
        data = node["data"]
        assert node["type"] == "custom" and data["type"] == step.node  # the engine takes the type from data.type
        assert isinstance(data["fields"], list) and data["label"] == step.label
        assert not set(step.values) & ENGINE_IGNORES
        known = {f["name"] for f in data["fields"]}
        assert set(step.values) <= known, f"{step.node} has no field {set(step.values) - known}"
        shown = {f["name"]: f.get("default") for f in data["fields"]}
        for name, value in step.values.items():
            assert data[name] == value   # on top: where the engine and the editor's settings panel look
            assert shown[name] == value  # and as the field's default: what the step's card shows
    assert [(e["source"], e["target"]) for e in g["edges"]] == [(a.id, b.id) for a, b in zip(p.steps, p.steps[1:], strict=False)]
    by_id = {n["id"]: n["data"] for n in g["nodes"]}
    for edge in g["edges"]:  # each end is a point the editor draws: an output, and a text field or "input"
        assert edge["sourceHandle"] in by_id[edge["source"]]["outputs"]
        texts = [f["name"] for f in by_id[edge["target"]]["fields"] if f["type"] == "textarea"]
        assert edge["targetHandle"] in (texts or ["input"])


ASKED = [
    ("Build me a workflow that connects WhatsApp and YouTube", "create_workflow",
     {"description": "Build me a workflow that connects WhatsApp and YouTube"}),
    ("Hey Upgrade, please create a new automation called Lead Catcher that posts to Slack", "create_workflow",
     {"description": "create a new automation called Lead Catcher that posts to Slack", "name": "Lead Catcher"}),
    ("automate sending my unread email to slack every morning", "create_workflow",
     {"description": "automate sending my unread email to slack every morning"}),
    ("create an agent called Max that answers customer questions about shipping", "create_agent",
     {"name": "Max", "instructions": "answer customer questions about shipping"}),
    ("make me a chatbot for my bakery", "create_agent", {"name": "", "instructions": "my bakery"}),
    ("run the daily digest workflow", "run_workflow", {"name": "daily digest", "input": ""}),
    ("run my workflow Lead Catcher with hello there", "run_workflow", {"name": "Lead Catcher", "input": "hello there"}),
    ("list my agents", "list_items", {"what": "agents"}),
    ("how many workflows do I have?", "list_items", {"what": "workflows"}),
    ("deploy Max on WhatsApp", "deploy_whatsapp", {"agent": "Max"}),
    ("connect my whatsapp", "deploy_whatsapp", {"agent": ""}),
    ("open my workflows", "show_page", {"page": "workflows"}),
    ("go to the knowledge base page", "show_page", {"page": "knowledge base"}),
    ("show the Max agent", "show_page", {"page": "max agent"}),
]


@pytest.mark.parametrize(("said", "tool", "arguments"), ASKED, ids=[a[0][:50] for a in ASKED])
def test_asking_for_it_needs_no_model(said, tool, arguments):
    plan = instant(said)
    assert plan and [c.kind for c in plan] == ["tool", "done"]
    assert plan[0].target == tool and json.loads(plan[0].text) == arguments


@pytest.mark.parametrize("said", ["open settings", "open notepad", "open files", "go to youtube", "show the desktop",
                                  "open the start menu", "run notepad", "connect to the wifi", "make the window bigger"])
def test_the_computer_keeps_what_is_meant_for_it(said):
    assert not any(c.kind == "tool" for c in instant(said) or [] if not isinstance(c, str))


class FakeUpgrade:
    """Upgrade's API, as far as the tools use it."""

    def __init__(self, app=None, user_id=None) -> None:
        self.calls = CALLS

    async def get(self, path, **params):
        self.calls.append(("GET", path, params or None))
        return STATE["get"].get(path, [])

    async def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        if path == "/workflows":
            return {"id": "wf-1"}
        if path == "/agent":
            return {"agent_id": "agent-new"}
        if path.endswith("/run"):
            return {"execution_id": "run-1"}
        return {}

    async def put(self, path, body=None):
        self.calls.append(("PUT", path, body))
        return {}

    async def agents(self):
        return STATE["agents"]

    async def workflows(self):
        return STATE["workflows"]


CALLS: list = []
STATE: dict = {}


@pytest.fixture
def upgrade(monkeypatch):
    CALLS.clear()
    STATE.clear()
    STATE.update(get={}, agents=[], workflows=[])
    monkeypatch.setattr(studio, "Upgrade", FakeUpgrade)
    monkeypatch.setattr(studio, "_local_model", lambda: LOCAL)
    shown: list[str] = []

    async def navigate(path):
        shown.append(path)

    return tools.ToolContext(user_id="user-1", app=object(), navigate=navigate), shown


async def test_building_a_workflow_saves_it_and_opens_it(upgrade):
    ctx, shown = upgrade
    said = await tools.run("create_workflow", json.dumps({"description": "summarize new emails and post them to Slack"}), ctx)
    saved = next(body for method, path, body in CALLS if (method, path) == ("POST", "/workflows"))
    assert saved["name"] == "Gmail and Slack" and len(saved["graph_definition"]["nodes"]) == 4
    assert shown == ["/workflow/app?id=wf-1"]
    assert said.startswith('I built the workflow "Gmail and Slack": Start, then Read Gmail, then AI, then Post to Slack.')
    assert "Before it can run it needs a Gmail connection; and a Slack webhook address." in said


async def test_a_whatsapp_workflow_is_linked_to_the_number_already_connected(upgrade):
    ctx, shown = upgrade
    STATE["get"]["/whatsapp-session/linked"] = [{"agent_id": "a1", "state": "connected", "phone_number": "9779800000000"}]
    said = await tools.run("create_workflow", json.dumps({"description": "connect WhatsApp and YouTube"}), ctx)
    assert ("PUT", "/whatsapp-session/a1/workflow", {"workflow_id": "wf-1"}) in CALLS
    assert "Messages to your WhatsApp number (9779800000000) now start it." in said
    assert shown == ["/workflow/app?id=wf-1"]


async def test_a_whatsapp_workflow_without_a_linked_number_shows_the_qr_code(upgrade):
    ctx, shown = upgrade
    said = await tools.run("create_workflow", json.dumps({"description": "connect WhatsApp and YouTube"}), ctx)
    # nobody to hold the link yet: an agent is made for it, and its QR code is shown
    assert any((method, path) == ("POST", "/agent") for method, path, _ in CALLS)
    assert ("PUT", "/whatsapp-session/agent-new/workflow", {"workflow_id": "wf-1"}) in CALLS
    assert shown == ["/agents?deploy=agent-new&channel=whatsapp"] and "scan the QR code" in said


async def test_a_scheduled_workflow_gets_its_schedule(upgrade):
    ctx, _ = upgrade
    said = await tools.run("create_workflow", json.dumps({"description": "post youtube videos about cooking to discord daily"}), ctx)
    schedule = next(body for method, path, body in CALLS if (method, path) == ("POST", "/schedules"))
    assert schedule == {"name": "YouTube and Discord", "workflow_id": "wf-1", "timezone": "UTC",
                        "schedule_type": "CRON", "cron_expression": "0 9 * * *"}
    assert "It runs every day at 9:00, UTC." in said


async def test_creating_an_agent(upgrade):
    ctx, shown = upgrade
    said = await tools.run("create_agent", json.dumps({"name": "Max", "instructions": "answer customer questions about shipping"}), ctx)
    body = next(body for method, path, body in CALLS if (method, path) == ("POST", "/agent"))
    assert body["profile"]["agent_name"] == "Max" and body["model_settings"]["llm_model"] == LOCAL
    assert body["system_prompt"] == ("You are Max, an AI agent. Your job: answer customer questions about shipping. "
                                     "Be helpful, accurate and brief.")
    assert shown == ["/agents/agent-new/chat"] and said.startswith('I created the agent "Max"')
    await tools.run("create_agent", json.dumps({"name": "", "instructions": "my bakery"}), ctx)
    assert CALLS[-1][2]["profile"]["agent_name"] == "Bakery agent"


async def test_running_a_workflow_by_its_spoken_name(upgrade, monkeypatch):
    ctx, _ = upgrade
    STATE["workflows"] = [{"id": "w1", "name": "Daily Digest"}, {"id": "w2", "name": "Lead Catcher"}]
    STATE["get"]["/executions/run-1/status"] = {"status": "SUCCESS", "results": {
        "start": {"status": "started"}, "ai": {"content": "Three  new emails,\nnone urgent."}}}

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(studio.asyncio, "sleep", no_wait)
    said = await tools.run("run_workflow", json.dumps({"name": "the daily digest", "input": "today"}), ctx)
    assert ("POST", "/executions/w1/run", {"initial_input": {"message": "today"}}) in CALLS
    assert said == '"Daily Digest" finished. It says: Three new emails, none urgent.'

    STATE["get"]["/executions/run-1/status"] = {"status": "FAILED", "error": "No Gmail connection."}
    assert await tools.run("run_workflow", json.dumps({"name": "digest"}), ctx) == '"Daily Digest" did not finish: No Gmail connection.'
    assert await tools.run("run_workflow", json.dumps({"name": "payroll"}), ctx) == (
        'error: I found no workflow called "payroll". You have Daily Digest and Lead Catcher')


async def test_listing_and_showing(upgrade):
    ctx, shown = upgrade
    assert await tools.run("list_items", '{"what": "agents"}', ctx) == "You have no agents yet. Ask me to make one."
    STATE["agents"] = [{"id": "a1", "name": "Max"}, {"id": "a2", "name": "Support Desk"}]
    assert await tools.run("list_items", '{"what": "agents"}', ctx) == "You have 2 agents: Max and Support Desk."
    assert await tools.run("show_page", '{"page": "my workflows"}', ctx) == "Here is Workflows."
    assert await tools.run("show_page", '{"page": "support desk agent"}', ctx) == 'Here is the agent "Support Desk".'
    assert shown == ["/workflow", "/agents/a2/chat"]
    assert (await tools.run("show_page", '{"page": "the moon"}', ctx)).startswith("error:")
    said = await tools.run("deploy_whatsapp", '{"agent": "max"}', ctx)
    assert shown[-1] == "/agents?deploy=a1&channel=whatsapp" and "scan the QR code" in said


def test_the_tools_are_offered_only_to_someone_signed_in(upgrade):
    ctx, _ = upgrade
    assert "tool create_workflow" in tools.describe(ctx) and "tool create_agent" in tools.describe(ctx)
    assert "create_workflow" not in tools.describe(tools.ToolContext())


async def test_asked_for_by_name_the_result_is_spoken_without_a_model(upgrade):
    ctx, shown = upgrade
    events, brain = Recorder(), Script()
    outcome = await Agent(brain, None, events, context=ctx).run("Hey Upgrade, build me a workflow that answers questions")
    assert outcome.ok and outcome.model_calls == 0 and not brain.prompts
    assert events.said == ['I built the workflow "Answers questions": Start, then AI.'] and outcome.summary == events.said[0]
    assert shown == ["/workflow/app?id=wf-1"]


async def test_what_went_wrong_is_spoken_too(upgrade):
    ctx, _ = upgrade
    events = Recorder()
    outcome = await Agent(Script(), None, events, context=ctx).run("run the payroll workflow")
    assert not outcome.ok and events.said == ["I couldn't do that: you have no workflows yet."]
    assert [e["state"] for e in events.events if e["type"] == "step"] == ["running", "failed"]


def test_whatsapp_step_addresses_and_picks_the_linked_number():
    assert address("+977 98-1234 5678") == "9779812345678" and address("12345") is None
    assert address("9779812345678@s.whatsapp.net") == "9779812345678@s.whatsapp.net"

    class Link:
        def __init__(self, agent_id, state):
            self.agent_id, self.state = agent_id, state

    links = [Link("a1", "disconnected"), Link("a2", "connected")]
    assert pick_session(links, "").agent_id == "a2"          # a connected one when none is named
    assert pick_session(links, "agent-a1").agent_id == "a1"  # the one a message came in on
    assert pick_session(links, "a9") is None and pick_session([], "") is None


def test_a_failed_run_keeps_its_reason():
    """The reason is assigned, not written into the old dict: SQLAlchemy does
    not save a change made inside a JSON column's value."""
    from src.models.sql.workflow import connection, schedule, user, version, workflow  # noqa: F401 - what a run refers to
    from src.models.sql.workflow.execution import WorkflowExecution

    before = {"start": {"status": "started"}}
    run = WorkflowExecution(context_data=before)
    run.mark_failed("No Gmail connection.")
    assert run.context_data == {"start": {"status": "started"}, "error": "No Gmail connection."}
    assert run.context_data is not before and "error" not in before
    run = WorkflowExecution(context_data=None)
    run.mark_cancelled()
    assert run.context_data == {"error": "Cancelled by user", "cancelled": True}


async def test_a_tool_step_says_what_it_is_doing_in_plain_words(upgrade):
    # The panel shows "Building the workflow", not the tool's name and its JSON.
    ctx, _ = upgrade
    events = Recorder()
    await Agent(Script(), None, events, context=ctx).run("build me a workflow that answers questions")
    steps = [e for e in events.events if e["type"] == "step"]
    assert [e["label"] for e in steps] == ["Building the workflow", "Building the workflow"]
    assert steps[0]["command"].startswith("tool create_workflow ")  # the command itself still travels with it
    assert tools.doing("no_such_tool") == ""
    assert all(tools.REGISTRY[name].doing for name in
               ("create_workflow", "create_agent", "run_workflow", "list_items", "show_page", "deploy_whatsapp"))
