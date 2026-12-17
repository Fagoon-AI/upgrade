"""Claude through Anthropic's SDK: the request each model takes, and reading the answer.

The SDK is real and only the network is replaced, so a request the SDK itself
would refuse to build (a setting it no longer has) fails here too.
"""
import json
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import anthropic
import httpx2 as httpx
import pytest

from src.api.v1.routers.workspace import llm_models
from src.llms import claude_models
from src.llms.anthropic_llm import (
    DECLINED,
    AnthropicLLM,
    ClaudeError,
    to_claude_messages,
    to_claude_tools,
)
from src.schemas.llm import BaseLLMConfig
from src.services.agents import llm_tasks
from src.services.map_model_provider import get_model_provider
from src.services.workflow.cost_tracking import CostCalculator
from src.services.workflow_engine.nodes.tool_anthropic import AnthropicNode

HELLO = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say hello."}]
WEATHER = [{"type": "function", "function": {
    "name": "get_weather", "description": "The weather in a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
}}]


def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def reply(*blocks, model="claude-opus-5-5", stop="end_turn"):
    """The stream of a message with these content blocks: ("text", "Hi"),
    ("thinking", "..."), ("tool_use", name, input) or ("fallback", from, to)."""
    events = [{"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 11, "output_tokens": 1}}}]
    for i, block in enumerate(blocks):
        kind = block[0]
        if kind == "text":
            start, deltas = {"type": "text", "text": ""}, [
                {"type": "text_delta", "text": part} for part in (block[1][:3], block[1][3:]) if part]
        elif kind == "thinking":
            start, deltas = {"type": "thinking", "thinking": "", "signature": ""}, [
                {"type": "thinking_delta", "thinking": block[1]}, {"type": "signature_delta", "signature": "sig"}]
        elif kind == "tool_use":
            start, deltas = {"type": "tool_use", "id": f"toolu_{i}", "name": block[1], "input": {}}, [
                {"type": "input_json_delta", "partial_json": json.dumps(block[2])}]
        else:
            start, deltas = {"type": "fallback", "from": {"model": block[1]}, "to": {"model": block[2]}}, []
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                   "usage": {"output_tokens": 7}})
    events.append({"type": "message_stop"})
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse(events))


def error(status, kind, message):
    return httpx.Response(status, json={"type": "error", "error": {"type": kind, "message": message}})


class Wire:
    """Stands in for api.anthropic.com: answers in turn, remembers what was asked."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(SimpleNamespace(
            body=json.loads(request.content), beta=request.headers.get("anthropic-beta", ""), url=str(request.url)))
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]

    @property
    def body(self):
        return self.requests[-1].body


def claude(wire, model="claude-opus-5-5", **config):
    llm = AnthropicLLM(BaseLLMConfig(model=model, provider="anthropic", api_key="test-key", **config))
    llm._client = anthropic.AsyncAnthropic(
        api_key="test-key", max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(wire)))
    return llm


# -- the request ------------------------------------------------------------


@pytest.mark.parametrize("model", [
    "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2", "claude-opus-4-8",
    "claude-sonnet-4-6", "claude-haiku-4-5", "claude-3-5-sonnet-20241022", "Claude Opus 5.5",
])
async def test_every_model_gets_a_request_it_accepts(model):
    wire = Wire(reply(("text", "Hello")))
    # The app's default config carries temperature and top_p, and no max_tokens.
    assert await claude(wire, model).generate(HELLO) == "Hello"
    body = wire.body
    assert not {"temperature", "top_p", "top_k"} & set(body), "current models reject sampling settings"
    assert isinstance(body["max_tokens"], int) and body["max_tokens"] > 0
    assert body["system"] == "Be brief."
    assert body["messages"] == [{"role": "user", "content": "Say hello."}]
    assert body["model"] in {m.id for m in claude_models.CATALOG}
    if "thinking" in body:
        assert body["thinking"] == {"type": "adaptive"}, "the budget form is rejected by current models"
    assert "tool_choice" not in body


async def test_room_to_think_is_added_to_a_small_limit():
    wire = Wire(reply(("text", "Hi")))
    await claude(wire, "claude-opus-5-5", max_tokens=400, effort="low").generate(HELLO)
    assert wire.body["max_tokens"] == 2_400  # thinking counts against the same limit as the answer
    assert wire.body["output_config"] == {"effort": "low"}
    await claude(wire, "claude-haiku-4-5", max_tokens=400).generate(HELLO)  # does not think unless asked
    assert wire.body["max_tokens"] == 400 and "thinking" not in wire.body and "output_config" not in wire.body
    await claude(wire, "claude-fable-5-2", max_tokens=500_000).generate(HELLO)
    assert wire.body["max_tokens"] == 128_000


def test_thinking_takes_the_form_the_model_accepts():
    assert claude_models.thinking("claude-opus-5-5", asked=True) is None  # always on
    assert claude_models.thinking("claude-opus-4-8") == {"type": "adaptive"}
    assert claude_models.thinking("claude-haiku-4-5") is None
    assert claude_models.thinking("claude-haiku-4-5", asked=True, budget=6_000, limit=10_000) == {
        "type": "enabled", "budget_tokens": 6_000}
    assert claude_models.effort("claude-opus-5-5", "xhigh") == "xhigh"
    assert claude_models.effort("claude-sonnet-4-6", "xhigh") == "high"  # has no xhigh
    assert claude_models.effort("claude-haiku-4-5", "low") is None  # takes no effort level
    assert claude_models.effort("claude-opus-5-5", "turbo") is None


def test_what_people_type_becomes_a_model_anthropic_serves(monkeypatch):
    resolve = claude_models.resolve
    assert resolve("Claude Opus 5.5")[0] == "claude-opus-5-5"
    assert resolve("opus")[0] == "claude-opus-5-5"
    assert resolve("claude-opus-5-5-20260401")[0] == "claude-opus-5-5"  # these ids take no date
    assert resolve("claude-haiku-4-5-20251001")[0] == "claude-haiku-4-5-20251001"  # this one does
    assert resolve("claude-3-5-sonnet-20241022") == (
        "claude-sonnet-5-5", "claude-3-5-sonnet-20241022 is retired; using claude-sonnet-5-5")
    assert resolve("claude-3-opus-latest")[0] == "claude-opus-5-5"
    assert resolve("claude-sonnet-4-20250514")[0] == "claude-sonnet-5-5"
    assert resolve("")[0] == claude_models.DEFAULT
    assert resolve("claude-opus-7-1") == ("claude-opus-7-1", "")  # a later model goes through as typed
    # Opus 4.5 is served until its announced end date.
    assert resolve("claude-opus-4-5")[0] == "claude-opus-4-5"

    class After(date):
        @classmethod
        def today(cls):
            return date(2027, 1, 22)

    monkeypatch.setattr(claude_models, "date", After)
    assert resolve("claude-opus-4-5")[0] == "claude-opus-5-5"


def test_claude_models_are_routed_to_anthropic():
    for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-7-1", "claude-3-5-sonnet-latest"):
        assert get_model_provider(model) == "anthropic"
    with pytest.raises(ValueError):
        get_model_provider("no-such-model")


# -- the answer ---------------------------------------------------------------


async def test_the_answer_is_the_text_not_the_thinking_before_it():
    wire = Wire(reply(("thinking", "The user wants a greeting."), ("text", "Hello"), ("text", " there")))
    assert await claude(wire).generate(HELLO) == "Hello there"


async def test_streaming_yields_plain_text():
    wire = Wire(reply(("thinking", "hmm"), ("text", "Hello there")))
    stream = await claude(wire).generate(HELLO, is_stream=True)
    chunks = [chunk async for chunk in stream]
    assert chunks and all(isinstance(chunk, str) for chunk in chunks)
    assert "".join(chunks) == "Hello there"
    assert wire.body["stream"] is True


async def test_chat_streams_claude_through_the_llm_service(monkeypatch):
    """The path a chat message takes: the service, this class, the chunk reader."""
    wire = Wire(reply(("thinking", "hmm"), ("text", "Hello there")))
    monkeypatch.setattr("src.llms.anthropic_llm.aget_client", lambda key: anthropic.AsyncAnthropic(
        api_key=key, max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(wire))))
    config = BaseLLMConfig(model="claude-opus-5-5", provider="anthropic", api_key="test-key")
    said = [chunk async for chunk in llm_tasks.generate_general_response(HELLO, config)]
    assert "".join(said) == "Hello there"


async def test_tools_are_translated_both_ways():
    wire = Wire(reply(("thinking", "weather"), ("text", "Checking."), ("tool_use", "get_weather", {"city": "Pune"}),
                      stop="tool_use"))
    answer = await claude(wire).generate(HELLO, tools=WEATHER)
    assert wire.body["tools"] == [{
        "name": "get_weather", "description": "The weather in a city.",
        "input_schema": WEATHER[0]["function"]["parameters"]}]
    assert answer == {"content": "Checking.", "tool_calls": [{"name": "get_weather", "arguments": {"city": "Pune"}}]}


async def test_tool_calls_from_before_a_fallback_are_dropped():
    wire = Wire(reply(("tool_use", "get_weather", {"city": "A"}), ("fallback", "claude-opus-5-5", "claude-opus-4-8"),
                      ("text", "Done."), ("tool_use", "get_weather", {"city": "B"}), model="claude-opus-4-8",
                      stop="tool_use"))
    answer = await claude(wire).generate(HELLO, tools=WEATHER)
    assert answer["tool_calls"] == [{"name": "get_weather", "arguments": {"city": "B"}}]


async def test_json_is_asked_for_in_the_prompt_and_unfenced():
    wire = Wire(reply(("text", '```json\n{"city": "Pune"}\n```')))
    schema = {"type": "object", "properties": {"city": {"type": "string"}}}
    answer = await claude(wire).generate(HELLO, response_format={"type": "json_object", "schema": schema})
    assert json.loads(answer) == {"city": "Pune"}
    assert "JSON" in wire.body["system"] and json.dumps(schema) in wire.body["system"]


def test_conversations_are_translated_to_claude_shapes():
    system, turns = to_claude_messages([
        {"role": "system", "content": "One."},
        {"role": "assistant", "content": "Earlier answer."},  # a conversation must open with the user
        {"role": "user", "content": [
            {"type": "text", "text": "What is this?"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "look", "arguments": '{"at": "it"}'}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": "a cat"},
        {"role": "user", "content": "   "},  # empty turns are refused by the API
        {"role": "system", "content": "Two."},
        {"role": "assistant", "content": "A cat."},  # ...and it must not end on the assistant
    ])
    assert system == "One.\n\nTwo."
    assert [turn["role"] for turn in turns] == ["user", "assistant", "user", "assistant", "user", "assistant", "user"]
    assert turns[2]["content"][1] == {"type": "image", "source": {
        "type": "base64", "media_type": "image/png", "data": "QUJD"}}
    assert turns[3]["content"] == [{"type": "tool_use", "id": "call_1", "name": "look", "input": {"at": "it"}}]
    assert turns[4]["content"] == [{"type": "tool_result", "tool_use_id": "call_1", "content": "a cat"}]
    assert to_claude_tools([{"name": "x", "input_schema": {"type": "object"}}])[0]["name"] == "x"


# -- declined requests and errors -------------------------------------------------


async def test_a_fallback_is_named_only_for_models_that_take_one():
    wire = Wire(reply(("text", "Hi")))
    await claude(wire, "claude-opus-5-5").generate(HELLO)
    assert wire.body["fallbacks"] == "default" and claude_models.FALLBACK_BETA in wire.requests[-1].beta
    for model in ("claude-haiku-5-5", "claude-opus-4-8", "claude-sonnet-5"):
        await claude(wire, model).generate(HELLO)
        assert "fallbacks" not in wire.body and claude_models.FALLBACK_BETA not in wire.requests[-1].beta


async def test_a_request_is_sent_again_plain_when_the_fallback_is_not_accepted():
    wire = Wire(error(400, "invalid_request_error", "fallbacks: this organization cannot use the beta"),
                reply(("text", "Hi")))
    assert await claude(wire).generate(HELLO) == "Hi"
    assert "fallbacks" in wire.requests[0].body and "fallbacks" not in wire.requests[1].body


async def test_a_declined_request_says_so():
    wire = Wire(reply(stop="refusal"))
    assert await claude(wire).generate(HELLO) == DECLINED
    stream = await claude(wire).generate(HELLO, is_stream=True)
    assert [chunk async for chunk in stream] == [DECLINED]


@pytest.mark.parametrize("response, words, again", [
    (error(401, "authentication_error", "invalid x-api-key"), "did not accept the API key", False),
    (error(404, "not_found_error", "model: claude-opus-9"), "Current models include claude-opus-5-5", False),
    (error(400, "invalid_request_error", "messages: too long"), "messages: too long", False),
    (error(429, "rate_limit_error", "slow down"), "rate limit", True),
    (error(529, "overloaded_error", "Overloaded"), "Try again", True),
])
async def test_errors_say_what_to_do(response, words, again):
    for streaming in (False, True):
        with pytest.raises(ClaudeError) as raised:
            answer = await claude(Wire(response), "claude-haiku-5-5").generate(HELLO, is_stream=streaming)
            if streaming:
                [chunk async for chunk in answer]
        assert words in str(raised.value) and raised.value.retryable is again


# -- the workflow step ----------------------------------------------------------


async def test_the_workflow_step_runs_a_workflow_saved_with_a_retired_model(monkeypatch):
    wire = Wire(reply(("thinking", "..."), ("text", "Summary."), model="claude-sonnet-5-5"))
    monkeypatch.setattr("src.llms.anthropic_llm.aget_client", lambda key: anthropic.AsyncAnthropic(
        api_key=key, max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(wire))))
    out = await AnthropicNode().execute(None, SimpleNamespace(user_id=uuid.uuid4()), {
        "connection_id": "sk-ant-raw-key",  # not a connection's id: used as the key itself
        "model": "claude-3-5-sonnet-20241022", "prompt": "Summarise this.", "system_prompt": "Be short.",
        "temperature": 0.7, "max_tokens": 4096, "extended_thinking": True, "effort": "low",
    })
    assert out["status"] == "success" and out["content"] == "Summary." and out["model"] == "claude-sonnet-5-5"
    assert out["usage"]["input_tokens"] == 11 and out["usage"]["output_tokens"] == 7
    body = wire.body
    assert body["model"] == "claude-sonnet-5-5" and "temperature" not in body and "thinking" not in body
    assert body["max_tokens"] == 4096 + 2_000 and body["output_config"] == {"effort": "low"}
    assert body["system"] == "Be short."


def test_the_workflow_step_offers_current_models_only():
    fields = {field["name"]: field for field in AnthropicNode.get_manifest()["fields"]}
    assert "temperature" not in fields
    assert fields["model"]["default"] == "claude-opus-5-5"
    assert [option["value"] for option in fields["model"]["options"]] == [m.id for m in claude_models.CATALOG]


def test_claude_usage_is_priced_from_the_catalog():
    million = 1_000_000
    assert CostCalculator.calculate("anthropic", "claude-opus-5-5", million, million) == 24
    assert CostCalculator.calculate("anthropic", "claude-haiku-5-5", million, million) == Decimal("0.6")
    assert CostCalculator.calculate("anthropic", "claude-haiku-4-5-20251001", million, 0) == 1  # a dated id
    assert CostCalculator.calculate("anthropic", "claude-3-5-sonnet", million, 0) == 2  # runs on Sonnet 5.5


# -- settings: the model list and the test button -------------------------------------


def request_from(user_id):
    return SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id=user_id)))


async def test_the_catalog_lists_claude_models_best_first():
    listed = (await llm_models.list_model_catalog(request_from(uuid.uuid4())))["anthropic"]
    assert listed[0] == {"id": "claude-opus-5-5", "name": "Claude Opus 5.5",
                         "note": "Recommended: the most capable Opus"}
    assert all(set(entry) == {"id", "name", "note"} for entry in listed)


async def test_testing_a_model_reports_what_happened(monkeypatch):
    user = uuid.uuid4()
    wire = Wire(reply(("text", "ready"), model="claude-opus-5-5"))
    monkeypatch.setattr("src.llms.anthropic_llm.aget_client", lambda key: anthropic.AsyncAnthropic(
        api_key=key, max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(wire))))
    test = llm_models.test_llm_model
    Test = llm_models.LLMModelTest

    ok = await test(Test(provider="anthropic", model_id="Claude Opus 5.5", api_key="k"), request_from(user), None)
    assert ok == {"ok": True, "model": "claude-opus-5-5",
                  "message": "claude-opus-5-5 answered. Note: 'Claude Opus 5.5' means claude-opus-5-5."}
    assert wire.body["model"] == "claude-opus-5-5"

    missing = await test(Test(provider="anthropic", model_id="claude-opus-5-5"), request_from(user), None)
    assert missing["ok"] is False and "API key" in missing["message"]
    assert len(wire.requests) == 1, "nothing is sent without a key, and no other model answers in its place"

    wire.responses = [error(401, "authentication_error", "invalid x-api-key")]
    bad = await test(Test(provider="anthropic", model_id="claude-opus-5-5", api_key="k"), request_from(user), None)
    assert bad["ok"] is False and "did not accept the API key" in bad["message"]

    # A saved model is tested with its stored key, which never leaves the server.
    saved = SimpleNamespace(provider="anthropic", model_id="claude-sonnet-5-5", api_key="stored")

    class Store:
        async def get_llm_model_config_by_id(self, model_id, user_id):
            return saved if user_id == user else None

    wire.responses = [reply(("text", "ready"), model="claude-sonnet-5-5")]
    again = await test(Test(id=str(uuid.uuid4())), request_from(user), Store())
    assert again["ok"] is True and wire.body["model"] == "claude-sonnet-5-5"
