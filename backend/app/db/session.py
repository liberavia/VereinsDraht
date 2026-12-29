"""Lazy async SQLAlchemy engine and session management."""

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine_from_url(url: str) -> AsyncEngine:
    """Create a configured async SQLAlchemy engine for the given database URL."""
    return create_async_engine(url, pool_pre_ping=True)


def get_engine() -> AsyncEngine:
    """Lazily create and return the shared async engine."""
    global _engine
    if _engine is None:
        _engine = create_engine_from_url(get_settings().database_url)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Lazily create and return the shared async session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async SQLAlchemy session."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session


async def check_db_connection(session: AsyncSession) -> bool:
    """Execute a lightweight SELECT 1 query to verify database connectivity."""
    result = await session.execute(text("SELECT 1"))
    return result.scalar_one() == 1


async def dispose_engine() -> None:
    """Dispose the cached async engine and clear the session factory."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    _session_factory = None
