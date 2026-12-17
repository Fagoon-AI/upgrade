"""Claude, through Anthropic's SDK.

The rest of the app speaks one dialect to every provider: messages in OpenAI's
shape, tools in OpenAI's shape, an answer that is a string (or
``{"content", "tool_calls"}`` when tools were offered) and a stream of text.
This class translates both ways, and builds a request the chosen Claude model
accepts (see ``claude_models``).
"""

from __future__ import annotations

import contextlib
import json
import re
from typing import TYPE_CHECKING, Any, AsyncIterator, Dict, List, Optional, Tuple, Union

from loguru import logger

from src.llms import claude_models
from src.llms.base import BaseLLM
from src.providers.anthropic_client import aget_client
from src.schemas.llm import BaseLLMConfig

if TYPE_CHECKING:  # the SDK is slow to import; see src/providers/anthropic_client.py
    from src.providers.anthropic_client import AsyncAnthropic

DECLINED = "Claude declined to answer this request."
JSON_ONLY = "Answer with a single JSON value and nothing else: no explanation, no code fence."


class ClaudeError(RuntimeError):
    """A Claude request failed; the message is fit to show to the user.
    ``retryable``: the same request may work if sent again later."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class AnthropicLLM(BaseLLM):
    def __init__(self, config: BaseLLMConfig):
        super().__init__(config)
        assert config.provider == "anthropic", "requires provider as 'anthropic'"
        self._client = None

    @property
    def client(self) -> AsyncAnthropic:
        if self._client is None:
            self._client = aget_client(self.config.api_key)
        return self._client

    async def generate(
        self,
        messages: List[Dict[str, Any]],
        is_stream: bool = False,
        tools: Optional[List[Dict]] = None,
        response_format: Any = None,
        tool_choice: str = "auto",
        **kwargs,
    ):
        """The model's answer: a string, or {"content", "tool_calls"} when tools
        were offered. With is_stream, an async iterator of the answer's text."""
        request = self.request(messages, tools, response_format, tool_choice)
        if is_stream:
            return self._stream(request)
        message = await self.send(request)
        return self._parse(message, bool(tools), bool(response_format))

    # -- building the request ------------------------------------------------

    def request(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict]] = None,
        response_format: Any = None,
        tool_choice: str = "auto",
        thinking: bool = False,
    ) -> Dict[str, Any]:
        """The request for these messages, in the form the configured model
        takes. ``thinking`` asks a model that does not think on its own to."""
        model, note = claude_models.resolve(self.config.model)
        if note:
            logger.info(f"Claude: {note}")
        system, turns = to_claude_messages(messages)
        if response_format:
            system = "\n\n".join(part for part in (system, _json_instruction(response_format)) if part)
        effort = claude_models.effort(model, getattr(self.config, "effort", None))
        limit = claude_models.max_tokens(model, self.config.max_tokens, effort, thinking=True)
        think = claude_models.thinking(model, thinking, claude_models.thinking_room(model, effort), limit)
        if not think and not claude_models.thinks_by_default(model):
            limit = claude_models.max_tokens(model, self.config.max_tokens, effort, thinking=False)
        request: Dict[str, Any] = {"model": model, "messages": turns, "max_tokens": limit}
        if system:
            request["system"] = system
        if think:
            request["thinking"] = think
        if effort:
            request["output_config"] = {"effort": effort}
        if tools:
            request["tools"] = to_claude_tools(tools)
            if tool_choice == "none":
                request["tool_choice"] = {"type": "none"}
            # Anything else is "auto", the default. Forcing a call is refused by
            # the newest models, so it is never asked for.
        return request

    # -- sending ---------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def _open(self, request: Dict[str, Any]):
        """An open stream for the request. Models that can decline a request on
        policy grounds are asked with a fallback, so the API answers with
        another model instead of returning the refusal."""
        import anthropic

        entered = False
        try:
            if claude_models.takes_fallbacks(request["model"]):
                try:
                    async with self.client.beta.messages.stream(
                        **request, betas=[claude_models.FALLBACK_BETA], fallbacks="default"
                    ) as stream:
                        entered = True
                        yield stream
                    return
                except (anthropic.BadRequestError, TypeError) as e:
                    if entered or not re.search(r"fallback|beta", str(e), re.I):
                        raise
                    logger.info(f"Claude: asking again without a fallback ({e})")
            async with self.client.messages.stream(**request) as stream:
                entered = True
                yield stream
        except anthropic.APIError as e:
            raise ClaudeError(describe_error(e, request["model"]), retryable(e)) from e

    async def send(self, request: Dict[str, Any]):
        """The model's whole message for a request built by ``request``."""
        async with self._open(request) as stream:
            return await stream.get_final_message()

    async def _stream(self, request: Dict[str, Any]) -> AsyncIterator[str]:
        said = False
        async with self._open(request) as stream:
            async for text in stream.text_stream:
                if text:
                    said = True
                    yield text
            message = await stream.get_final_message()
        _log_usage(message)
        if message.stop_reason == "refusal" and not said:
            yield DECLINED

    # -- reading the answer ----------------------------------------------------

    def _parse(self, message: Any, with_tools: bool, as_json: bool = False) -> Union[str, Dict[str, Any]]:
        _log_usage(message)
        # The content is a list of blocks: thinking, text, tool calls. Only the
        # text blocks are the answer.
        text = "".join(block.text for block in message.content if block.type == "text")
        if message.stop_reason == "refusal" and not text:
            text = DECLINED
        if as_json:
            text = _strip_fence(text)
        if not with_tools:
            return text
        # When another model took over part-way (a "fallback" block marks the
        # switch), tool calls from before the switch were never finished.
        blocks = list(message.content)
        switched = max((i for i, block in enumerate(blocks) if block.type == "fallback"), default=-1)
        return {
            "content": text,
            "tool_calls": [
                {"name": block.name, "arguments": block.input}
                for block in blocks[switched + 1:]
                if block.type == "tool_use"
            ],
        }


def _log_usage(message: Any) -> None:
    usage = getattr(message, "usage", None)
    if usage is not None:
        logger.debug(
            f"Claude {message.model}: {usage.input_tokens} tokens in, {usage.output_tokens} out, "
            f"stopped on {message.stop_reason}"
        )


def retryable(error: Exception) -> bool:
    import anthropic

    if isinstance(error, (anthropic.RateLimitError, anthropic.APIConnectionError)):
        return True
    return isinstance(error, anthropic.APIStatusError) and error.status_code >= 500


def describe_error(error: Exception, model: str) -> str:
    """What went wrong with a Claude request, for the person who asked."""
    import anthropic

    detail = getattr(error, "message", None) or str(error)
    if isinstance(error, anthropic.AuthenticationError):
        return "Anthropic did not accept the API key. Check the key saved for this Claude model."
    if isinstance(error, anthropic.PermissionDeniedError):
        return f"This Anthropic API key may not use {model}: {detail}"
    if isinstance(error, anthropic.NotFoundError):
        names = ", ".join(m.id for m in claude_models.CATALOG[:4])
        return f"Anthropic has no model called '{model}'. Current models include {names}."
    if isinstance(error, anthropic.RateLimitError):
        return "Anthropic's rate limit was reached. Wait a moment and try again."
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach Anthropic. Check the internet connection."
    if isinstance(error, anthropic.APIStatusError) and error.status_code >= 500:
        return f"Anthropic had a problem ({error.status_code}). Try again in a moment."
    return f"Claude did not accept the request: {detail}"


# -- translating to Claude's shapes ------------------------------------------


def to_claude_messages(messages: List[Dict[str, Any]]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """(system prompt, turns) from messages in OpenAI's shape.

    System messages become the system prompt. Empty turns are dropped (the API
    refuses them), tool calls and tool results become their Claude blocks, and
    the conversation is made to open with the user and not end on the
    assistant, which the API also refuses."""
    system: List[str] = []
    turns: List[Dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role == "system":
            text = _text_of(content)
            if text:
                system.append(text)
        elif role == "tool":
            turns.append({"role": "user", "content": [{
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id") or "",
                "content": _text_of(content) or "(no output)",
            }]})
        elif role in ("user", "assistant"):
            blocks = _blocks(content)
            for call in message.get("tool_calls") or []:
                function = call.get("function") or call
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments or "{}")
                    except ValueError:
                        arguments = {}
                blocks.append({"type": "tool_use", "id": call.get("id") or "", "name": function.get("name") or "",
                               "input": arguments or {}})
            if not blocks:
                continue
            if len(blocks) == 1 and blocks[0]["type"] == "text":
                turns.append({"role": role, "content": blocks[0]["text"]})
            else:
                turns.append({"role": role, "content": blocks})
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": "(The conversation starts here.)"})
    if turns[-1]["role"] == "assistant":
        turns.append({"role": "user", "content": "Please continue."})
    return ("\n\n".join(system) or None), turns


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(
            part if isinstance(part, str) else str(part.get("text") or "")
            for part in content
            if isinstance(part, str) or (isinstance(part, dict) and part.get("type") in ("text", "input_text"))
        ).strip()
    return str(content).strip()


def _blocks(content: Any) -> List[Dict[str, Any]]:
    """Claude content blocks for one message's content."""
    if content is None:
        return []
    if not isinstance(content, list):
        text = str(content).strip()
        return [{"type": "text", "text": text}] if text else []
    blocks: List[Dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            part = {"type": "text", "text": part}
        kind = part.get("type")
        if kind in ("text", "input_text"):
            text = str(part.get("text") or "").strip()
            if text:
                blocks.append({"type": "text", "text": text})
        elif kind in ("image_url", "input_image"):
            image = part.get("image_url")
            url = image.get("url") if isinstance(image, dict) else image
            source = _image_source(url or "")
            if source:
                blocks.append({"type": "image", "source": source})
        else:
            blocks.append(part)  # already a Claude block (image, document, tool_result, ...)
    return blocks


def _image_source(url: str) -> Optional[Dict[str, str]]:
    match = re.match(r"^data:(image/[\w.+-]+);base64,(.+)$", url, re.S)
    if match:
        return {"type": "base64", "media_type": match[1], "data": re.sub(r"\s+", "", match[2])}
    if url.startswith(("http://", "https://")):
        return {"type": "url", "url": url}
    return None


def to_claude_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Tool definitions in Claude's shape, from OpenAI's (or Claude's own)."""
    converted = []
    for tool in tools:
        if "input_schema" in tool or tool.get("type") not in (None, "function"):
            converted.append(tool)  # Claude's shape already, or one of Anthropic's own tools
            continue
        function = tool.get("function") or tool
        definition: Dict[str, Any] = {
            "name": function.get("name") or "",
            "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
        }
        if function.get("description"):
            definition["description"] = function["description"]
        converted.append(definition)
    return converted


def _json_instruction(response_format: Any) -> str:
    schema = None
    if isinstance(response_format, dict):
        schema = response_format.get("schema") or (response_format.get("json_schema") or {}).get("schema")
    if schema:
        return f"{JSON_ONLY} It must match this JSON Schema:\n{json.dumps(schema)}"
    return JSON_ONLY


def _strip_fence(text: str) -> str:
    match = re.match(r"^\s*```(?:json)?\s*\n(.*?)\n?```\s*$", text, re.S)
    return match[1].strip() if match else text.strip()
