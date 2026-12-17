"""
Anthropic/Claude Node.

Provides access to Anthropic's Claude models with:
- The current models (the list comes from src/llms/claude_models.py); a
  workflow saved with a retired model runs on the current model of its tier
- Thinking and an effort level for harder work
- Token usage tracking for billing
- System prompts for behavior control

Version: 2.0.0
"""

import json
import asyncio
import random
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select
from loguru import logger

from src.services.workflow_engine.nodes.base import BaseNode, NodeExecutionError, ConnectionError, ensure_string
from src.services.workflow_engine.context import ExecutionContext
from src.models.sql.workflow.connection import Connection
from src.core.encryption import crypto
from src.llms import claude_models
from src.llms.anthropic_llm import AnthropicLLM, ClaudeError
from src.schemas.llm import BaseLLMConfig
from src.services.workflow.cost_tracking import CostCalculator


# ============================================================
# MODEL CONFIGURATION
# ============================================================

DEFAULT_MODEL = claude_models.DEFAULT
EFFORT_DEFAULT = "default"  # leave the effort level to the model


# ============================================================
# RETRY CONFIGURATION
# ============================================================

@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_retries: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    exponential_base: float = 2.0
    jitter: bool = True

    def get_delay(self, attempt: int) -> float:
        """Calculate delay for given attempt with exponential backoff."""
        delay = min(
            self.base_delay * (self.exponential_base ** (attempt - 1)),
            self.max_delay
        )
        if self.jitter:
            delay *= (0.5 + random.random())
        return delay


RETRY_ERRORS = [
    "rate_limit",
    "overloaded",
    "timeout",
    "connection",
    "server_error",
    "529",
    "429",
    "500",
    "502",
    "503",
    "504",
]


# ============================================================
# USAGE TRACKING
# ============================================================

@dataclass
class ClaudeUsage:
    """Token usage from Claude API response."""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: str = "0"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd
        }


# ============================================================
# ANTHROPIC NODE IMPLEMENTATION
# ============================================================

class AnthropicNode(BaseNode):
    """
    Anthropic/Claude Node.

    Features:
    - The current Claude models
    - Thinking and an effort level for complex reasoning tasks
    - System prompts for behavior control
    - Token usage and cost tracking
    - Retry logic with exponential backoff
    """

    node_type = "anthropicNode"

    @classmethod
    def get_manifest(cls) -> Dict[str, Any]:
        model_options = [
            {"value": m.id, "label": f"{m.name} ({m.note})"}
            for m in claude_models.CATALOG
        ]

        return {
            "type": cls.node_type,
            "display_name": "Anthropic / Claude",
            "icon": "Brain",
            "category": "AI & Data",
            "description": "Generate text with Anthropic's Claude models - known for nuanced, thoughtful responses.",
            "fields": [
                {
                    "name": "connection_id",
                    "label": "Anthropic Connection",
                    "type": "connection_select",
                    "required": True,
                    "provider": "ANTHROPIC",
                    "helper": "Select your Anthropic API key connection"
                },
                {
                    "name": "model",
                    "label": "Model",
                    "type": "select",
                    "options": model_options,
                    "default": DEFAULT_MODEL,
                    "helper": "Claude Opus 5.5 is recommended for most tasks"
                },
                {
                    "name": "prompt",
                    "label": "User Message",
                    "type": "textarea",
                    "placeholder": "Enter your prompt or use {{variables}}...",
                    "required": True,
                    "helper": "The main prompt/question for Claude"
                },
                {
                    "name": "system_prompt",
                    "label": "System Prompt",
                    "type": "textarea",
                    "placeholder": "You are a helpful assistant specialized in...",
                    "helper": "Define Claude's behavior, role, and response style"
                },
                {
                    "name": "effort",
                    "label": "Effort",
                    "type": "select",
                    "options": [
                        {"value": EFFORT_DEFAULT, "label": "Default"},
                        {"value": "low", "label": "Low (fastest, cheapest)"},
                        {"value": "medium", "label": "Medium"},
                        {"value": "high", "label": "High"},
                        {"value": "xhigh", "label": "Extra high"},
                        {"value": "max", "label": "Maximum (slowest, most thorough)"},
                    ],
                    "default": EFFORT_DEFAULT,
                    "helper": "How hard Claude works on the answer. Higher is slower and costs more."
                },
                {
                    "name": "max_tokens",
                    "label": "Max Output Tokens",
                    "type": "number",
                    "default": 4096,
                    "helper": "Maximum length of the response"
                },
                {
                    "name": "extended_thinking",
                    "label": "Think before answering",
                    "type": "boolean",
                    "default": False,
                    "helper": "For Claude Haiku 4.5. Newer models decide for themselves when to think."
                }
            ],
            "outputs": ["content", "model", "stop_reason", "status", "usage"],
            "outputs_schema": {
                "content": {"type": "string", "description": "Generated text response"},
                "model": {"type": "string", "description": "Model used for generation"},
                "stop_reason": {"type": "string", "description": "Why generation stopped"},
                "status": {"type": "string", "description": "Execution status"},
                "usage": {"type": "object", "description": "Token usage and cost"}
            },
            "version": "2.0.0",
            "tags": ["ai", "llm", "claude", "anthropic"]
        }

    async def execute(
            self,
            db: AsyncSession,
            context: ExecutionContext,
            input_data: Dict[str, Any],
            node_id: str = None
    ) -> Dict[str, Any]:
        """
        Executes Claude completion with retry logic and usage tracking.
        """
        # 1. Get Configuration
        connection_id = input_data.get("connection_id")
        prompt = ensure_string(input_data.get("prompt", ""))
        # The id Anthropic serves for the saved choice: a workflow built with
        # a model that has since been retired keeps running.
        model_name, note = claude_models.resolve(input_data.get("model") or DEFAULT_MODEL)
        if note:
            logger.info(f"Anthropic node: {note}")
        system_prompt = input_data.get("system_prompt")
        if system_prompt is not None:
            system_prompt = ensure_string(system_prompt)
        # A saved "temperature" is ignored: current Claude models reject it.
        effort = input_data.get("effort")
        if effort not in claude_models.EFFORTS:
            effort = None
        try:
            max_tokens = int(input_data.get("max_tokens") or 4096)
        except (TypeError, ValueError):
            max_tokens = 4096
        extended_thinking = bool(input_data.get("extended_thinking", False))

        # Validate required inputs
        if not prompt:
            raise NodeExecutionError(
                message="Anthropic Node requires a 'prompt'",
                node_type=self.node_type,
                retryable=False
            )

        # 2. Fetch API key
        api_key = await self._get_api_key(db, connection_id, context)

        # 3. Execute with retry
        result, usage = await self._execute_with_retry(
            api_key=api_key,
            model_name=model_name,
            prompt=prompt,
            system_prompt=system_prompt,
            effort=effort,
            max_tokens=max_tokens,
            extended_thinking=extended_thinking
        )

        # 4. Calculate cost, at the rates of the model that answered (another
        # model answers when the chosen one declines a request)
        served = result.get("model") or model_name
        cost = CostCalculator.calculate(
            provider="anthropic",
            model=served,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens
        )
        usage.cost_usd = str(cost)

        return {
            "status": "success",
            "content": result["content"],
            "model": served,
            "stop_reason": result.get("stop_reason", "end_turn"),
            "usage": usage.to_dict()
        }

    async def _get_api_key(self, db: AsyncSession, connection_id: Optional[str], context: ExecutionContext) -> str:
        """Fetches and decrypts API key from connection or falls back to resolved user config / system-wide setting."""
        api_key = None

        if connection_id:
            import uuid
            try:
                # Try to parse as UUID to fetch from Connection table
                uid = uuid.UUID(connection_id)
                result = await db.execute(
                    select(Connection).where(Connection.id == str(uid))
                )
                connection = result.scalars().first()
                if connection:
                    try:
                        decrypted_json = crypto.decrypt(connection.encrypted_credentials)
                        creds = json.loads(decrypted_json)
                        api_key = creds.get("api_key")
                    except Exception as e:
                        logger.warning(f"Failed to decrypt connection credentials: {e}")
            except ValueError:
                # If connection_id is not a valid UUID, treat it as a raw API key
                api_key = connection_id

        # If no connection_id was provided or decryption/lookup failed, use api_key_resolver
        if not api_key:
            from src.services.api_key_resolver import resolve_api_key
            try:
                api_key = await resolve_api_key(
                    user_id=context.user_id,
                    provider="anthropic",
                    feature="workflow"
                )
            except Exception as e:
                logger.error(f"Failed to resolve API key for provider 'anthropic': {e}")

        if not api_key:
            raise ConnectionError(
                message="Failed to resolve Anthropic API key from connection, custom model config, or system-wide .env setting.",
                node_type=self.node_type,
                provider="anthropic"
            )

        return api_key

    async def _execute_with_retry(
            self,
            api_key: str,
            model_name: str,
            prompt: str,
            system_prompt: Optional[str],
            effort: Optional[str],
            max_tokens: int,
            extended_thinking: bool
    ) -> Tuple[Dict[str, Any], ClaudeUsage]:
        """Executes API call with retry logic."""
        retry_config = RetryConfig()
        last_error = None

        for attempt in range(1, retry_config.max_retries + 1):
            try:
                result, usage = await self._call_anthropic(
                    api_key=api_key,
                    model_name=model_name,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    effort=effort,
                    max_tokens=max_tokens,
                    extended_thinking=extended_thinking
                )
                return result, usage

            except Exception as e:
                last_error = e
                error_str = str(e).lower()

                if isinstance(e, ClaudeError) and not e.retryable:
                    # Wrong key, unknown model, a request the model refuses to
                    # take: sending it again changes nothing.
                    raise NodeExecutionError(message=str(e), node_type=self.node_type, retryable=False) from e
                if not (getattr(e, "retryable", False) or self._should_retry(error_str)):
                    raise

                if attempt < retry_config.max_retries:
                    delay = retry_config.get_delay(attempt)
                    logger.warning(
                        f"Anthropic API error (attempt {attempt}): {e}. "
                        f"Retrying in {delay:.1f}s"
                    )
                    await asyncio.sleep(delay)

        raise NodeExecutionError(
            message=f"Anthropic API failed after {retry_config.max_retries} attempts: {last_error}",
            node_type=self.node_type,
            retryable=False
        )

    async def _call_anthropic(
            self,
            api_key: str,
            model_name: str,
            prompt: str,
            system_prompt: Optional[str],
            effort: Optional[str],
            max_tokens: int,
            extended_thinking: bool
    ) -> Tuple[Dict[str, Any], ClaudeUsage]:
        """Makes the actual API call to Anthropic."""
        llm = AnthropicLLM(BaseLLMConfig(
            model=model_name, provider="anthropic", api_key=api_key, max_tokens=max_tokens, effort=effort,
        ))
        messages = [{"role": "user", "content": prompt}]
        if system_prompt:
            messages.insert(0, {"role": "system", "content": system_prompt})

        # The request in the form this model takes: no sampling settings, the
        # right way of asking for thinking, room in max_tokens to think.
        response = await llm.send(llm.request(messages, thinking=extended_thinking))

        # The answer is the text blocks; thinking blocks come before them.
        content = "".join(block.text for block in response.content if block.type == "text")
        stop_reason = response.stop_reason or "end_turn"
        if stop_reason == "refusal" and not content:
            raise NodeExecutionError(
                message="Claude declined this request, so the step has no output.",
                node_type=self.node_type,
                retryable=False
            )

        # Extract usage
        usage = ClaudeUsage()
        if response.usage:
            usage.input_tokens = response.usage.input_tokens or 0
            usage.output_tokens = response.usage.output_tokens or 0
            usage.total_tokens = usage.input_tokens + usage.output_tokens

        logger.debug(
            f"Claude usage: {usage.input_tokens} in, {usage.output_tokens} out"
        )

        return {
            "content": content,
            "stop_reason": stop_reason,
            "model": response.model,
        }, usage

    def _should_retry(self, error_str: str) -> bool:
        """Determines if an error should trigger a retry."""
        return any(err in error_str for err in RETRY_ERRORS)
