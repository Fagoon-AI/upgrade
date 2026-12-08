"""The Upgrade MCP connector (upgrade_mcp) against a fake Upgrade API."""
import json

import httpx
import pytest

import upgrade_mcp.server as srv


def fake_upgrade(state):
    """A tiny stand-in for Upgrade's REST API."""

    def handler(request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        state["calls"].append((method, path))
        if path == "/api/v1/auth/login":
            body = json.loads(request.content)
            if body["password"] != "pw":
                return httpx.Response(400, json={"detail": "Invalid credentials"})
            state["logins"] += 1
            return httpx.Response(200, json={"token": f"t{state['logins']}", "id": "user-1"})
        if request.headers.get("authorization") != f"Bearer t{state['logins']}" or state.pop("expire", False):
            return httpx.Response(401, json={"detail": "expired"})
        if path == "/api/v1/upgrade/chat" and method == "POST":
            return httpx.Response(201, json={"data": {"conversation_id": "c1"}})
        if path == "/api/v1/upgrade/chat/stream":
            state["chat_body"] = json.loads(request.content)
            sse = ('data: {"type": "tool_selection", "data": "Selected tool: General"}\n\n'
                   'data: {"type": "llm_response", "data": "Par"}\n\n'
                   'data: {"type": "llm_response", "data": "is."}\n\n')
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        if path == "/api/v1/agent" and method == "GET":
            return httpx.Response(200, json={"data": {"agents": [{
                "id": "a1", "name": "Pirate", "profile": {"description": "Arr"},
                "model_settings": {"llm_model": "qwen2.5:1.5b"}}]}})
        if path == "/api/v1/agent/chat" and method == "POST":
            assert json.loads(request.content) == {"user_id": "user-1", "agent_id": "a1"}
            return httpx.Response(201, json={"data": {"conversation_id": "ac1"}})
        if path == "/api/v1/agent/chat/stream":
            # A token with a newline arrives as two data lines of one event.
            return httpx.Response(200, text="data: Ahoy\n\ndata: , matey\ndata: Line two\n\n")
        if path == "/api/v1/executions/w1/run":
            assert json.loads(request.content) == {"initial_input": {"x": 1}}
            return httpx.Response(202, json={"data": {"execution_id": "e1", "status": "PENDING"}})
        if path == "/api/v1/executions/e1/status":
            state["polls"] += 1
            done = state["polls"] >= 2
            return httpx.Response(200, json={"data": {
                "status": "COMPLETED" if done else "RUNNING",
                "results": {"start": {"ok": True}} if done else None}})
        if path == "/api/v1/file/knowledge/search":
            assert request.url.params["q"] == "cat"
            return httpx.Response(200, json={"status": "success", "results": [
                {"file_name": "handbook.pdf", "page": 1, "score": 0.66, "content": "The cat is Biscuit."}]})
        return httpx.Response(404, json={"detail": "Not Found"})

    return httpx.MockTransport(handler)


@pytest.fixture
def upgrade(monkeypatch):
    state = {"calls": [], "logins": 0, "polls": 0}
    client = srv.UpgradeClient(base_url="http://upgrade.test", email="me@example.com", password="pw",
                               transport=fake_upgrade(state))
    monkeypatch.setattr(srv, "client", client)
    monkeypatch.setattr(srv.asyncio, "sleep", lambda s: _noop())
    return state


async def _noop():
    return None


@pytest.mark.asyncio
async def test_chat_starts_a_conversation_and_joins_the_reply(upgrade):
    out = await srv.chat("Capital of France?")
    assert out == {"reply": "Paris.", "conversation_id": "c1"}
    assert upgrade["chat_body"]["message"] == "Capital of France?"
    assert upgrade["chat_body"]["conversation_id"] == "c1"


@pytest.mark.asyncio
async def test_expired_token_signs_in_again(upgrade):
    await srv.list_agents()
    upgrade["expire"] = True
    agents = await srv.list_agents()
    assert agents == [{"agent_id": "a1", "name": "Pirate", "description": "Arr", "model": "qwen2.5:1.5b"}]
    assert upgrade["logins"] == 2


@pytest.mark.asyncio
async def test_chat_with_agent_keeps_multiline_tokens(upgrade):
    out = await srv.chat_with_agent("a1", "hello")
    assert out == {"reply": "Ahoy, matey\nLine two", "conversation_id": "ac1"}


@pytest.mark.asyncio
async def test_run_workflow_waits_for_the_result(upgrade):
    out = await srv.run_workflow("w1", {"x": 1}, wait_seconds=30)
    assert out["status"] == "COMPLETED"
    assert out["results"] == {"start": {"ok": True}}
    assert out["execution_id"] == "e1"


@pytest.mark.asyncio
async def test_search_knowledge_base(upgrade):
    hits = await srv.search_knowledge_base("cat")
    assert hits[0]["file_name"] == "handbook.pdf"


@pytest.mark.asyncio
async def test_wrong_password_gives_a_readable_error(upgrade, monkeypatch):
    srv.client.password = "nope"
    with pytest.raises(RuntimeError, match="Could not sign in to Upgrade as me@example.com: Invalid credentials"):
        await srv.list_models()


@pytest.mark.asyncio
async def test_upgrade_not_running(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(srv, "client", srv.UpgradeClient(base_url="http://upgrade.test", transport=httpx.MockTransport(refuse)))
    with pytest.raises(RuntimeError, match="Upgrade is not running"):
        await srv.chat("hi")


def test_chat_reply_reports_errors_when_there_is_no_text():
    with pytest.raises(srv.UpgradeError, match="model down"):
        srv.chat_reply(['{"type": "error", "data": "model down"}'])


def test_tools_are_registered():
    import asyncio

    names = {t.name for t in asyncio.run(srv.mcp.list_tools())}
    assert names == {"list_models", "chat", "list_agents", "chat_with_agent", "list_workflows",
                     "run_workflow", "get_workflow_run", "list_knowledge_files", "search_knowledge_base"}


@pytest.mark.asyncio
async def test_ollama_embeddings_are_padded_to_the_knowledge_base_size(monkeypatch):
    from src.llms.ollama_llm import EMBEDDING_DIM, OllamaLLM
    from src.schemas.llm import BaseLLMConfig

    class FakeClient:
        async def embed(self, model, input):
            assert model == "nomic-embed-text"
            return {"embeddings": [[0.5] * 768]}

    llm = OllamaLLM(BaseLLMConfig(provider="ollama", model="nomic-embed-text"))
    llm._client = FakeClient()
    vec = await llm.get_embeddings("hello")
    assert len(vec) == EMBEDDING_DIM == 1536
    assert vec[:768] == [0.5] * 768 and set(vec[768:]) == {0.0}


@pytest.mark.asyncio
async def test_embedding_service_falls_back_to_local_ollama(monkeypatch):
    import src.services.embeddings as emb
    from src.core.settings import system_setting

    async def no_key(*a, **k):
        return None

    monkeypatch.setattr(emb, "resolve_api_key", no_key)
    monkeypatch.setattr(system_setting, "OPENAI_API_KEY", None, raising=False)
    monkeypatch.setattr(system_setting, "GEMINI_API_KEY", None, raising=False)
    monkeypatch.setattr(system_setting, "OLLAMA_EMBEDDING_MODEL", "nomic-embed-text", raising=False)
    service = await emb.get_embedding_service(user_id="7d875490-9a48-482a-abf4-3c2551cd8b6d")
    assert service.config.provider == "ollama"
    assert service.config.model == "nomic-embed-text"
