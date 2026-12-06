"""Shared pytest fixtures for loopback HTTP, disposable SQLite dev DB, ephemeral Argon2id users, and Postgres probe."""
from __future__ import annotations

import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app


def is_tcp_open(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@pytest_asyncio.fixture
async def test_env(tmp_path: Path) -> AsyncIterator[dict[str, Any]]:
    db_file = tmp_path / "loopback_test.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        PRIVATE_STORAGE_DIR=tmp_path / "private_storage",
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    by_email = {acc["email"]: acc for acc in accounts}

    yield {
        "app": app,
        "settings": settings,
        "db_url": db_url,
        "accounts": by_email,
        "tmp_path": tmp_path,
    }
    await app.state.engine.dispose()


async def authenticate_client(client: httpx.AsyncClient, email: str, password: str) -> str:
    """Perform real pre-session CSRF bootstrap + cookie login (zero auth bypass)."""
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200, csrf_resp.text
    pre_csrf = csrf_resp.json()["csrf_token"]

    login_resp = await client.post(
        "/api/v1/auth/login",
        headers={"X-CSRF-Token": pre_csrf},
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200, login_resp.text
    return str(login_resp.json()["csrf_token"])
