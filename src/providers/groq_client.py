from groq import Groq, AsyncGroq
from groq.types.chat.chat_completion import ChatCompletion


from src.core.settings import system_setting
from src.providers import shared_async_client


def get_client(api_key: str | None = None):
    return Groq(api_key=api_key or system_setting.GROQ_API_KEY)


def aget_client(api_key: str | None = None):
    key = api_key or system_setting.GROQ_API_KEY
    return shared_async_client("groq", key, lambda: AsyncGroq(api_key=key))

# Response Completion Type of Groq for Non Streaming Response
GroqChatCompletion = ChatCompletion

