"""Alembic environment supporting both offline PostgreSQL DDL (--sql) and online migrations."""
from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

import sqlalchemy as sa
from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parent.parent
for p in (str(API_ROOT), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.config import get_settings
from app.db import models as _models  # noqa: F401
from app.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolved_url(offline: bool) -> str:
    url = os.environ.get("DATABASE_URL") or get_settings().database_url
    if offline and url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return url


ALEMBIC_VERSION_NUM_LEN = 128


def _configure_wide_version_table() -> None:
    """Configure Alembic's internal version table metadata to VARCHAR(128) for descriptive revision IDs (`C13-BE-01`)."""
    ctx = context.get_context()
    vt = sa.Table(
        ctx.version_table,
        sa.MetaData(),
        sa.Column("version_num", sa.String(ALEMBIC_VERSION_NUM_LEN), nullable=False),
        schema=ctx.version_table_schema,
    )
    vt.append_constraint(
        sa.PrimaryKeyConstraint("version_num", name=f"{ctx.version_table}_pkc")
    )
    ctx._version = vt


def _ensure_existing_pg_version_table_widened(connection: Connection) -> None:
    """Widen pre-existing PostgreSQL `alembic_version.version_num` (< 128 chars, e.g. legacy 0001..0003 DBs)
    inside the active migration transaction before `context.run_migrations()` (`C13-BE-01`).
    """
    if connection.dialect.name != "postgresql":
        return
    ctx = context.get_context()
    insp = sa.inspect(connection)
    if not insp.has_table(ctx.version_table, schema=ctx.version_table_schema):
        return
    cols = insp.get_columns(ctx.version_table, schema=ctx.version_table_schema)
    for col in cols:
        if col.get("name") == "version_num":
            col_len = getattr(col.get("type"), "length", None)
            if col_len is not None and int(col_len) < ALEMBIC_VERSION_NUM_LEN:
                qualified = (
                    f'"{ctx.version_table_schema}"."{ctx.version_table}"'
                    if ctx.version_table_schema
                    else f'"{ctx.version_table}"'
                )
                connection.execute(
                    sa.text(
                        f"ALTER TABLE {qualified} ALTER COLUMN version_num TYPE VARCHAR({ALEMBIC_VERSION_NUM_LEN})"
                    )
                )
            break


def run_migrations_offline() -> None:
    url = _resolved_url(offline=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    _configure_wide_version_table()
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )
    _configure_wide_version_table()
    with context.begin_transaction():
        _ensure_existing_pg_version_table_widened(connection)
        context.run_migrations()


async def run_async_migrations() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _resolved_url(offline=False)
    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
