from openai import AsyncClient
from src.core.settings import system_setting
from src.providers import shared_async_client

def aget_client(api_key: str | None = None):
    key = api_key or system_setting.GEMINI_API_KEY
    return shared_async_client("gemini", key, lambda: AsyncClient(
        api_key=key,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    ))
