from typing import Any, Dict, List, Optional

from src.schemas.agent_enums import SYSTEM_PROMPTS, SystemPrompt
from src.schemas.llm import BaseLLMConfig
from src.services.llm import LLMService
from src.services.map_model_provider import get_model_provider


def _chunk_text(chunk: Any) -> Optional[str]:
    """Text of one streamed chunk: OpenAI-style chunks carry it in
    choices[0].delta.content, while some providers (e.g. Ollama) stream plain strings."""
    if isinstance(chunk, str):
        return chunk
    choices = getattr(chunk, "choices", None)
    if not choices:
        return None
    return choices[0].delta.content


# async def generate_general_response(
#     messages: List[Dict[str, Any]], model_name: str, max_tokens: int = 1000):
#
#     llm_service = LLMService(
#         config=BaseLLMConfig(
#             model=model_name,
#             provider=get_model_provider(model_id=model_name),
#             max_tokens=max_tokens
#         )
#     )
#
#     response_stream = await llm_service.chat_completion(
#         conversations=messages, is_streaming=True
#     )
#
#     async for chunk in response_stream:
#         content = chunk.choices[0].delta.content
#         if content is not None:
#             yield content


# This is for agent chat
async def generate_general_response(
    messages: List[Dict[str, Any]], llm_config: BaseLLMConfig
):
    if llm_config.model == "o4-mini":
        llm_config.temperature = 1.0
        llm_config.top_p = None

    llm_service = LLMService(config=llm_config)

    response_stream = await llm_service.chat_completion(
        conversations=messages,
        is_streaming=True
    )

    async for chunk in response_stream:
        content = _chunk_text(chunk)
        if content:
            yield content


# This is for general chat
async def generate_general_chat_response(
    messages: List[Dict[str, Any]], 
    model_name: str, 
    max_tokens: int = 1000,
    user_id: Optional[str] = None,
    feature: str = "chat",
    agent_id: Optional[str] = None
):

    # 1. Try to get the provider from your YAML config
    try:
        provider = get_model_provider(model_id=model_name)
    except ValueError:
        provider = None
        
    # --- CRITICAL FIX: Safe Fallback Routing ---
    # If the config file misses the model, prevent the Hugging Face crash
    if not provider or provider == "hugging_face":
        if "claude" in model_name.lower():
            provider = "anthropic"
        elif "gemini" in model_name.lower():
            provider = "openai"  # Google's API uses the OpenAI client structure
        elif "llama" in model_name.lower():
            provider = "groq"
        else:
            provider = "openai"  # Ultimate safe default
    # -------------------------------------------

    # Resolve user's API key if user_id is provided
    api_key = None
    if user_id:
        import uuid
        from src.services.api_key_resolver import resolve_api_key
        try:
            api_key = await resolve_api_key(
                user_id=uuid.UUID(str(user_id)),
                provider=provider,
                feature=feature,
                specific_id=agent_id
            )
        except Exception as e:
            from loguru import logger
            logger.error(f"Failed to resolve custom API key for general chat: {e}")

    config_params = {
        "model": model_name,
        "provider": provider,
        "api_key": api_key,
    }

    if model_name == "o4-mini":
        config_params["temperature"] = 1.0
        config_params["top_p"] = None
    else:
        config_params["max_tokens"] = max_tokens

    llm_service = LLMService(
        config=BaseLLMConfig(**config_params)
    )

    response_stream = await llm_service.chat_completion(
        conversations=messages, is_streaming=True
    )

    async for chunk in response_stream:
        content = _chunk_text(chunk)
        if content:
            yield content

async def acreate_title_from_history(conversations: List[Dict[str, Any]]):
    """
    Create a title from the given conversation history
    """
    from src.core.settings import system_setting
    
    title_generation_prompt = "    You are an extremely smart and helpful title generator assistant. Given a conversation, extract the subject of the conversation. Crisp, informative, ten words or less."
    prepared_message = SYSTEM_PROMPTS[SystemPrompt.CHAT_TITLE_GENERATION].format(
        chat_history=conversations
    )
    llm_service = LLMService(
        BaseLLMConfig(
            model=system_setting.FAST_MODEL_ID,
            provider=system_setting.FAST_MODEL_PROVIDER,
        )
    )

    result = await llm_service.chat_completion(
        user_query=prepared_message,
        system_prompt=title_generation_prompt,
        is_streaming=False,
    )
    return result
