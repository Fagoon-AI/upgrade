import asyncio
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.core.globals import get_postgres_services
from src.llms import claude_models, local_engine
from src.models.auth_models.user_model import UserInDB
from src.schemas.llm import (
    BaseLLMConfig,
    LLMModelConfigCreate,
    LLMModelConfigResponse,
    LLMModelConfigUpdate,
    LLMModelTest,
)
from src.services.nosql.postgres_services import PostgresServices
from src.utils.upgrade_auth.app_error import AppError

router = APIRouter()

SUPPORTED_PROVIDERS = ["openai", "hugging_face", "groq", "anthropic", "localhost", "gemini", "perplexity", "ollama", "cloudflare"]
SUPPORTED_FEATURES = ["chat", "agents", "workflow", "vibe_coder"]


def _get_authenticated_user(request: Request) -> UserInDB:
    if not getattr(request.state, "user", None):
        raise AppError(
            "Unauthorized: user must be authenticated.",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return request.state.user


def _mask_api_key(api_key: Optional[str]) -> Optional[str]:
    if not api_key:
        return None
    if len(api_key) <= 8:
        return "*" * len(api_key)
    return "*" * (len(api_key) - 4) + api_key[-4:]


def _to_response(model_config: "LLMModelConfig") -> LLMModelConfigResponse:
    return LLMModelConfigResponse(
        id=str(model_config.id),
        name=model_config.name,
        provider=model_config.provider,
        model_id=model_config.model_id,
        masked_api_key=_mask_api_key(model_config.api_key),
        features=model_config.features or [],
        agent_ids=model_config.agent_ids or [],
        workflow_ids=model_config.workflow_ids or [],
        is_enabled=not model_config.is_deleted,
        created_at=model_config.created_at,
        updated_at=model_config.updated_at,
    )


@router.get("/providers", status_code=status.HTTP_200_OK)
async def list_supported_providers() -> dict:
    return {
        "providers": SUPPORTED_PROVIDERS,
        "features": SUPPORTED_FEATURES,
    }


@router.get("/local", status_code=status.HTTP_200_OK)
async def list_local_models(request: Request) -> list[dict]:
    """The models that run inside the app itself (desktop app; empty elsewhere)."""
    _get_authenticated_user(request)
    return [
        {"model_id": m["model_id"], "name": m["label"], "provider": local_engine.PROVIDER}
        for m in local_engine.chat_models()
    ]


@router.get("/catalog", status_code=status.HTTP_200_OK)
async def list_model_catalog(request: Request) -> dict:
    """Model ids to offer when adding a model, by provider, best first. A
    provider that is not listed takes whatever id the user types."""
    _get_authenticated_user(request)
    return {"anthropic": claude_models.catalog()}


NO_KEY_PROVIDERS = ("ollama", "localhost")


@router.post("/test", status_code=status.HTTP_200_OK)
async def test_llm_model(
    input_data: LLMModelTest,
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
) -> dict:
    """Ask a model for one word, to check that its key and model id work.

    Takes a saved model (``id``) or the details of one being added. Answers
    {"ok", "message", "model"}; a model that fails is an answer, not an error."""
    from src.services.llm import LLMService

    current_user = _get_authenticated_user(request)
    provider, model, api_key = input_data.provider, input_data.model_id, input_data.api_key
    if input_data.id:
        try:
            saved = await postgres_services.get_llm_model_config_by_id(
                uuid.UUID(input_data.id), uuid.UUID(str(current_user.id))
            )
        except ValueError:
            saved = None
        if not saved:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LLM model configuration not found.")
        provider = provider or saved.provider
        model = model or saved.model_id
        api_key = api_key or saved.api_key
    provider = (provider or "").lower()
    if provider not in LLMService._provider_map:
        return {"ok": False, "message": f"Upgrade cannot test '{provider or 'this'}' models.", "model": model}
    if provider == "anthropic":
        model, note = claude_models.resolve(model)
    else:
        note = ""
    if not model:
        return {"ok": False, "message": "Enter a model id first.", "model": model}
    if not api_key and provider not in NO_KEY_PROVIDERS:
        return {"ok": False, "message": "Enter an API key first.", "model": model}

    # The provider's own class, not LLMService: that one quietly answers with
    # another model when a key is missing, which is the opposite of a test.
    llm = LLMService._provider_map[provider](
        BaseLLMConfig(model=model, provider=provider, api_key=api_key, max_tokens=64, effort="low")
    )
    try:
        answer = await asyncio.wait_for(
            llm.generate(messages=[{"role": "user", "content": "Reply with the single word: ready"}]),
            timeout=60,
        )
    except asyncio.TimeoutError:
        return {"ok": False, "message": "No answer within a minute.", "model": model}
    except Exception as e:
        return {"ok": False, "message": (str(e) or type(e).__name__)[:400], "model": model}
    if isinstance(answer, dict):
        answer = answer.get("content")
    if not str(answer or "").strip():
        return {"ok": False, "message": "The model answered with nothing.", "model": model}
    message = f"{model} answered."
    if note:
        message += f" Note: {note}."
    return {"ok": True, "message": message, "model": model}


_builtin_lock = asyncio.Lock()
_builtin_done: set[str] = set()


async def _add_builtin_models(postgres_services: PostgresServices, user_id: uuid.UUID) -> None:
    """Desktop app: list the built-in local models under each account's models.

    Each one is added once per account; one the user deleted stays deleted.
    """
    builtin = local_engine.chat_models()
    if not builtin or str(user_id) in _builtin_done:
        return
    async with _builtin_lock:
        if str(user_id) in _builtin_done:
            return
        configs = await postgres_services.get_llm_model_configs_by_user_id(user_id, include_deleted=True)
        have = {
            (c.model_id or "").removesuffix(":latest")
            for c in configs
            if (c.provider or "").lower() == local_engine.PROVIDER
        }
        for model in builtin:
            if model["model_id"] not in have:
                await postgres_services.create_llm_model_config({
                    "user_id": user_id,
                    "name": model["label"],
                    "provider": local_engine.PROVIDER,
                    "model_id": model["model_id"],
                    "api_key": None,
                    "features": list(SUPPORTED_FEATURES),
                    "agent_ids": [],
                    "workflow_ids": [],
                    "is_deleted": False,
                })
        _builtin_done.add(str(user_id))


@router.post("", response_model=LLMModelConfigResponse, status_code=status.HTTP_201_CREATED)
async def create_llm_model_config(
    input_data: LLMModelConfigCreate,
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
):
    current_user = _get_authenticated_user(request)

    if input_data.provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported provider '{input_data.provider}'. Supported providers: {SUPPORTED_PROVIDERS}",
        )

    if any(feature not in SUPPORTED_FEATURES for feature in input_data.features or []):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Supported features are {SUPPORTED_FEATURES}.",
        )

    model_config = await postgres_services.create_llm_model_config(
        {
            "user_id": uuid.UUID(str(current_user.id)),
            "name": input_data.name,
            "provider": input_data.provider,
            "model_id": input_data.model_id,
            "api_key": input_data.api_key,
            "features": input_data.features or [],
            "agent_ids": input_data.agent_ids or [],
            "workflow_ids": input_data.workflow_ids or [],
            "is_deleted": False,
        }
    )

    return _to_response(model_config)


@router.get("", response_model=List[LLMModelConfigResponse], status_code=status.HTTP_200_OK)
async def list_llm_model_configs(
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
):
    current_user = _get_authenticated_user(request)
    user_id = uuid.UUID(str(current_user.id))
    await _add_builtin_models(postgres_services, user_id)
    model_configs = await postgres_services.get_llm_model_configs_by_user_id(user_id)
    return [_to_response(config) for config in model_configs]


@router.get("/{model_id}", response_model=LLMModelConfigResponse, status_code=status.HTTP_200_OK)
async def get_llm_model_config(
    model_id: str,
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
):
    current_user = _get_authenticated_user(request)
    model_config = await postgres_services.get_llm_model_config_by_id(
        uuid.UUID(model_id), uuid.UUID(str(current_user.id))
    )
    if not model_config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LLM model configuration not found.")
    return _to_response(model_config)


@router.patch("/{model_id}", response_model=LLMModelConfigResponse, status_code=status.HTTP_200_OK)
async def update_llm_model_config(
    model_id: str,
    input_data: LLMModelConfigUpdate,
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
):
    current_user = _get_authenticated_user(request)

    if input_data.provider and input_data.provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported provider '{input_data.provider}'. Supported providers: {SUPPORTED_PROVIDERS}",
        )

    if input_data.features and any(feature not in SUPPORTED_FEATURES for feature in input_data.features):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Supported features are {SUPPORTED_FEATURES}.",
        )

    update_data = input_data.model_dump(exclude_unset=True)
    model_config = await postgres_services.update_llm_model_config(
        uuid.UUID(model_id), uuid.UUID(str(current_user.id)), update_data
    )
    if not model_config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LLM model configuration not found.")
    return _to_response(model_config)


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_model_config(
    model_id: str,
    request: Request,
    postgres_services: PostgresServices = Depends(get_postgres_services),
):
    current_user = _get_authenticated_user(request)
    deleted = await postgres_services.soft_delete_llm_model_config(
        uuid.UUID(model_id), uuid.UUID(str(current_user.id))
    )
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LLM model configuration not found.")
    return
