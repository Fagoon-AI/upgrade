"""The things that keep Upgrade fast: shared pools and clients, cached files,
streams that are not buffered, and SDKs that load only when used."""
import asyncio
import json
import subprocess
import sys
import uuid
from types import SimpleNamespace

import pytest

import src.core.database as database
import src.core.settings as settings_module
from src.llms import local_engine
from src.providers import shared_async_client
from src.services import api_key_resolver
from src.utils import misc
from src.utils.common import SSE_HEADERS


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeManager:
    def __init__(self):
        self.sessions = 0

    def get_session(self):
        self.sessions += 1
        return FakeSession()


@pytest.fixture
def one_config(monkeypatch):
    config = SimpleNamespace(provider="OpenAI", api_key="sk-user", features=["chat"], agent_ids=[], workflow_ids=[])

    async def configs(self, user_id, include_deleted=False):
        return [config]

    monkeypatch.setattr(api_key_resolver.PostgresServices, "get_llm_model_configs_by_user_id", configs)
    return config


async def test_key_lookup_uses_the_apps_pool(monkeypatch, one_config):
    """A lookup on the server's event loop must not open a database engine of its own."""
    manager = FakeManager()
    monkeypatch.setattr(database, "_manager", manager)
    monkeypatch.setattr(database, "_manager_loop", asyncio.get_running_loop())

    def no_new_engine(*args, **kwargs):
        raise AssertionError("resolve_api_key opened its own database engine")

    monkeypatch.setattr(api_key_resolver, "PostgresManager", no_new_engine)

    assert await api_key_resolver.resolve_api_key(uuid.uuid4(), "openai", "chat") == "sk-user"
    assert manager.sessions == 1


async def test_key_lookup_off_the_servers_loop_closes_its_engine(monkeypatch, one_config):
    """In a worker thread (another event loop) the app's pool can't be used; the
    engine opened instead is closed again."""
    monkeypatch.setattr(database, "_manager", FakeManager())
    monkeypatch.setattr(database, "_manager_loop", object())  # some other loop
    made = []

    class OwnManager(FakeManager):
        def __init__(self, url):
            super().__init__()
            self.disposed = False
            self.engine = SimpleNamespace(dispose=self._dispose)
            made.append(self)

        async def _dispose(self):
            self.disposed = True

    monkeypatch.setattr(api_key_resolver, "PostgresManager", OwnManager)

    assert await api_key_resolver.resolve_api_key(uuid.uuid4(), "openai", "chat") == "sk-user"
    assert len(made) == 1 and made[0].disposed


async def test_sdk_client_is_shared_per_provider_and_key():
    made = []

    def make():
        made.append(object())
        return made[-1]

    first = shared_async_client("test-provider", "key-1", make)
    assert shared_async_client("test-provider", "key-1", make) is first
    assert shared_async_client("test-provider", "key-2", make) is not first
    assert len(made) == 2


def test_sdk_client_is_not_shared_without_an_event_loop():
    assert shared_async_client("test-provider", "k", object) is not shared_async_client("test-provider", "k", object)


def test_model_card_is_read_once_until_the_file_changes(tmp_path, monkeypatch):
    card = tmp_path / "card.yml"
    card.write_text("openai:\n  models:\n    - {id: gpt-a, name: GPT A}\n")
    reads = []
    real = misc.read_yml_file
    monkeypatch.setattr(misc, "read_yml_file", lambda path: reads.append(path) or real(path))

    assert misc.get_model_id_and_service(str(card), "GPT A") == ("gpt-a", "openai")
    assert misc.get_model_id_and_service(str(card), "gpt-a") == ("gpt-a", "openai")
    assert len(reads) == 1

    card.write_text("groq:\n  models:\n    - {id: llama-b, name: Llama B, extra: field}\n")
    assert misc.get_model_id_and_service(str(card), "llama-b") == ("llama-b", "groq")
    assert len(reads) == 2


def test_local_model_list_is_read_once_until_the_file_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_module.system_setting, "LOCAL_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(local_engine, "_manifest_cache", None)
    manifest = tmp_path / "models.json"
    assert not local_engine.serves("tiny")  # no file yet

    manifest.write_text(json.dumps({"tiny": {"file": "tiny.gguf"}}))
    reads = []
    real = type(manifest).read_text
    monkeypatch.setattr(type(manifest), "read_text", lambda self, *a, **k: reads.append(self) or real(self, *a, **k))

    assert local_engine.serves("tiny") and local_engine.serves("tiny:latest")
    assert len(reads) == 1

    manifest.write_text(json.dumps({"tiny": {"file": "tiny.gguf"}, "small": {"file": "small.gguf"}}))
    assert local_engine.serves("small")
    assert len(reads) == 2


def test_event_streams_forbid_compression():
    """A proxy that compresses the stream (the web app's own server does, unless
    told not to) delivers the whole answer at once at the end."""
    assert "no-transform" in SSE_HEADERS["Cache-Control"]


def test_slow_sdks_are_not_loaded_at_startup():
    """anthropic and elevenlabs take about a second each to import; they load on
    first use. A fresh interpreter, because other tests may have imported them."""
    code = (
        "import sys; import src.services.llm, src.text_to_speech.eleven_labs, src.speech_to_text.eleven_labs; "
        "print([m for m in ('anthropic', 'elevenlabs', 'fitz') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip() == "[]"


async def test_anthropic_client_still_loads_on_first_use():
    from src.providers.anthropic_client import aget_client

    assert type(aget_client("sk-test")).__name__ == "AsyncAnthropic"
