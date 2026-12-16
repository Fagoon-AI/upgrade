from openai import OpenAI, AsyncClient
from openai.types.chat.chat_completion import ChatCompletion
from openai.types.audio.transcription import Transcription


from src.core.settings import system_setting
from src.providers import shared_async_client


def get_client(api_key: str | None = None):
    return OpenAI(api_key=api_key or system_setting.OPENAI_API_KEY)


def aget_client(api_key: str | None = None):
    key = api_key or system_setting.OPENAI_API_KEY
    return shared_async_client("openai", key, lambda: AsyncClient(api_key=key))


# Response Completion Type of OpenAI for Non Streaming Response
OpenAIChatCompletion = ChatCompletion
OpenAIAudioCompletion = Transcription
