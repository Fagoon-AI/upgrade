"""Provider SDK clients."""
import asyncio
import weakref
from typing import Any, Callable

# One async client per (provider, key) and event loop. A client owns a connection
# pool, so making a new one for every message meant a new TLS handshake with the
# provider before each answer, and pools that were never closed.
_async_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict]" = weakref.WeakKeyDictionary()


def shared_async_client(provider: str, api_key: str | None, make: Callable[[], Any]) -> Any:
    """The async SDK client for this provider and key on the running event loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return make()  # no loop yet: nothing safe to share the client with
    clients = _async_clients.setdefault(loop, {})
    key = (provider, api_key)
    if key not in clients:
        clients[key] = make()
    return clients[key]
