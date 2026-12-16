"""Compatibility bridge for workflow database imports."""
import asyncio
from typing import AsyncGenerator, Optional
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from src.core.database.postgres import PostgresManager


# Singleton reference (set during app startup)
_manager: Optional[PostgresManager] = None
_manager_loop: Optional[asyncio.AbstractEventLoop] = None
SessionLocal = None


def set_manager(manager: PostgresManager):
    global _manager, _manager_loop, SessionLocal
    _manager = manager
    SessionLocal = manager.session_factory
    try:
        _manager_loop = asyncio.get_running_loop()
    except RuntimeError:
        _manager_loop = None


def shared_manager_for_this_loop() -> Optional[PostgresManager]:
    """The app's connection pool, if the caller runs on the event loop that owns it.

    A pool's connections belong to one event loop, so code that may also run in a
    worker thread or a task process (with a loop of its own) asks here and opens
    its own short-lived engine when this returns None."""
    if _manager is None or _manager_loop is None:
        return None
    try:
        return _manager if asyncio.get_running_loop() is _manager_loop else None
    except RuntimeError:
        return None


def get_database_manager() -> PostgresManager:
    if _manager is None:
        raise RuntimeError("Database not initialized. Call set_manager() at startup.")
    return _manager


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yields a DB session from request.app.state.postgres_manager."""
    postgres_manager = getattr(request.app.state, "postgres_manager", None)
    if postgres_manager is None:
        raise RuntimeError("PostgresManager not initialized in app.state.")
    async with postgres_manager.get_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
