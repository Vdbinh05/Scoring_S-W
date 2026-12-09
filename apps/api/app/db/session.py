"""Async SQLAlchemy 2.x engine and session factory with PostgreSQL and explicit SQLite dev support."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def build_async_engine(database_url: str) -> AsyncEngine:
    kwargs: dict[str, Any] = {
        "future": True,
        "pool_pre_ping": True,
    }
    if database_url.startswith("postgresql"):
        connect_args: dict[str, Any] = (
            {"options": "-c statement_timeout=30000"}
            if database_url.startswith("postgresql+psycopg")
            else {"command_timeout": 30.0}
        )
        kwargs.update(
            {
                "pool_size": 5,
                "max_overflow": 5,
                "pool_recycle": 1800,
                "connect_args": connect_args,
            }
        )
    engine = create_async_engine(database_url, **kwargs)
    if database_url.startswith("sqlite"):
        @event.listens_for(engine.sync_engine, "connect")
        def _enable_sqlite_fks(dbapi_conn: Any, _conn_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
