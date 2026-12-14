"""The desktop app's built-in models in chat, the model list, agents and workflows."""
import json
import uuid
from types import SimpleNamespace

import pytest

import src.services.query_analyzer as qa
from src.api.v1.routers.workspace import llm_models
from src.llms import local_engine
from src.schemas.llm import BaseLLMConfig
from src.services.map_model_provider import get_model_provider
from src.services.workflow_engine.nodes.logic_router import RouterNode
from src.services.workflow_engine.nodes.tool_agent import AgentNode

BUILT_IN = [
    {"model_id": "qwen2.5:1.5b", "label": "Qwen2.5 1.5B (local)"},
    {"model_id": "qwen3:0.6b", "label": "Qwen3 0.6B (local, fastest)"},
]


@pytest.fixture
def built_in(monkeypatch):
    """Pretend the app has the two built-in chat models."""
    ids = {m["model_id"] for m in BUILT_IN}
    monkeypatch.setattr(local_engine, "chat_models", lambda: BUILT_IN)
    monkeypatch.setattr(local_engine, "serves", lambda model: (model or "").removesuffix(":latest") in ids)
    calls = []

    async def chat_with_usage(model, messages, **options):
        calls.append((model, messages, options))
        return '{"answer": "Paris"}' if options.get("response_format") else "Paris", {
            "input_tokens": 20, "output_tokens": 2}

    async def chat(model, messages, **options):
        return (await chat_with_usage(model, messages, **options))[0]

    monkeypatch.setattr(local_engine, "chat_with_usage", chat_with_usage)
    monkeypatch.setattr(local_engine, "chat", chat)
    return calls


@pytest.mark.asyncio
async def test_chat_skips_tool_selection_with_a_local_model(built_in, monkeypatch):
    class FakeService:
        def __init__(self, config):
            self.config = BaseLLMConfig(provider="ollama", model="qwen2.5:1.5b")

        async def chat_completion(self, **kwargs):
            raise AssertionError("the local model should not be asked to pick a tool")

    async def no_key(**kwargs):
        return None

    monkeypatch.setattr(qa, "LLMService", FakeService)
    import src.services.api_key_resolver as resolver
    monkeypatch.setattr(resolver, "resolve_api_key", no_key)
    history = [{"role": "user", "content": "Can you make the second tip more detailed?"}]
    assert await qa.analyze_and_select_tools(history, False, local_default="general") == ["general"]


def test_agents_route_built_in_models_to_the_local_engine(built_in):
    assert get_model_provider("qwen3:0.6b") == "ollama"
    with pytest.raises(ValueError):
        get_model_provider("no-such-model")


@pytest.mark.asyncio
async def test_local_models_endpoint(built_in):
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id=uuid.uuid4())))
    assert await llm_models.list_local_models(request) == [
        {"model_id": "qwen2.5:1.5b", "name": "Qwen2.5 1.5B (local)", "provider": "ollama"},
        {"model_id": "qwen3:0.6b", "name": "Qwen3 0.6B (local, fastest)", "provider": "ollama"},
    ]


class FakeModelStore:
    def __init__(self, rows):
        self.rows, self.created = rows, []

    async def get_llm_model_configs_by_user_id(self, user_id, include_deleted=False):
        assert include_deleted
        return self.rows

    async def create_llm_model_config(self, data):
        self.created.append(data)


@pytest.mark.asyncio
async def test_built_in_models_are_added_to_each_account_once(built_in, monkeypatch):
    monkeypatch.setattr(llm_models, "_builtin_done", set())
    user = uuid.uuid4()
    # Already has the 1.5B model (added by an older version of the app).
    store = FakeModelStore([SimpleNamespace(model_id="qwen2.5:1.5b", provider="ollama", is_deleted=False)])
    await llm_models._add_builtin_models(store, user)
    assert [(c["model_id"], c["name"], c["provider"]) for c in store.created] == [
        ("qwen3:0.6b", "Qwen3 0.6B (local, fastest)", "ollama")]
    assert set(store.created[0]["features"]) == {"chat", "agents", "workflow", "vibe_coder"}
    await llm_models._add_builtin_models(store, user)  # nothing more on the next listing
    assert len(store.created) == 1


@pytest.mark.asyncio
async def test_a_deleted_built_in_model_stays_deleted(built_in, monkeypatch):
    monkeypatch.setattr(llm_models, "_builtin_done", set())
    store = FakeModelStore([
        SimpleNamespace(model_id="qwen2.5:1.5b", provider="ollama", is_deleted=True),
        SimpleNamespace(model_id="qwen3:0.6b", provider="Ollama", is_deleted=True),
    ])
    await llm_models._add_builtin_models(store, uuid.uuid4())
    assert store.created == []


def test_workflow_nodes_offer_local_models(built_in):
    agent = {f["name"]: f for f in AgentNode.get_manifest()["fields"]}
    assert agent["model"]["default"] == "qwen2.5:1.5b"
    assert agent["model"]["options"][:2] == [
        {"label": "Qwen2.5 1.5B (local) - on this computer", "value": "qwen2.5:1.5b"},
        {"label": "Qwen3 0.6B (local, fastest) - on this computer", "value": "qwen3:0.6b"},
    ]
    assert "gemini-2.5-flash" in agent["model"]["options"]
    assert agent["connection_id"]["required"] is False
    router = {f["name"]: f for f in RouterNode.get_manifest()["fields"]}
    assert router["model"]["default"] == "qwen2.5:1.5b"
    assert router["model"]["options"][1]["value"] == "qwen3:0.6b"


def test_without_local_models_the_nodes_are_unchanged(monkeypatch):
    monkeypatch.setattr(local_engine, "chat_models", list)
    agent = {f["name"]: f for f in AgentNode.get_manifest()["fields"]}
    assert agent["model"]["default"] == "gemini-2.5-flash"
    assert agent["connection_id"]["required"] is True
    assert all(isinstance(o, str) for o in agent["model"]["options"])


@pytest.mark.asyncio
async def test_ai_agent_node_runs_a_local_model_without_a_connection(built_in):
    out = await AgentNode().execute(None, None, {
        "model": "qwen3:0.6b", "user_content": "Capital of France?", "system_instruction": "Be brief.",
        "temperature": 0.2, "max_output_tokens": 100000,
    })
    assert out["status"] == "success" and out["content"] == "Paris" and out["model"] == "qwen3:0.6b"
    assert out["usage"]["input_tokens"] == 20 and out["usage"]["cost_usd"] == "0"
    model, messages, options = built_in[0]
    assert model == "qwen3:0.6b"
    assert messages[0] == {"role": "system", "content": "Be brief."}
    assert messages[1]["content"].endswith("Capital of France?")
    assert options == {"temperature": 0.2, "max_tokens": 2048}  # capped to the local output limit


@pytest.mark.asyncio
async def test_ai_agent_node_defaults_to_the_first_local_model(built_in):
    out = await AgentNode().execute(None, None, {"user_content": "hi"})
    assert out["model"] == "qwen2.5:1.5b"


@pytest.mark.asyncio
async def test_ai_agent_node_json_answers(built_in, monkeypatch):
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    out = await AgentNode().execute(None, None, {
        "model": "qwen3:0.6b", "user_content": "Capital of France?", "response_format": schema})
    assert json.loads(out["content"]) == {"answer": "Paris"}
    assert built_in[0][2]["response_format"] == {"type": "json_object", "schema": schema}


@pytest.mark.asyncio
async def test_router_node_classifies_with_a_local_model(built_in, monkeypatch):
    async def classify(model, messages, **options):
        assert options["response_format"]["schema"]["properties"]["branch"]["enum"] == ["sales", "support", "other"]
        return '{"branch": "support"}'

    monkeypatch.setattr(local_engine, "chat", classify)
    out = await RouterNode().execute(None, None, {
        "prompt": "My order arrived broken", "branches": ["sales", "support"], "model": "qwen3:0.6b"})
    assert out["selected_branch"] == "support" and out["method"] == "ai"


@pytest.mark.asyncio
async def test_router_node_falls_back_to_rules_if_the_answer_is_unusable(built_in, monkeypatch):
    async def nonsense(model, messages, **options):
        return "not json"

    monkeypatch.setattr(local_engine, "chat", nonsense)
    node = RouterNode()
    assert await node._route_with_local_model("hi", "", ["a", "b"], "qwen3:0.6b") is None
