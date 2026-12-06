"""Schemathesis OpenAPI 3.1 conformance & fuzzing suite (unauthenticated + authenticated passes) (`#20 B5`, `#23`)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
import schemathesis
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from hypothesis import given, settings


@pytest.mark.contract
def test_schemathesis_openapi_31_fuzz_conformance(tmp_path: Path) -> None:
    """Fuzz all 10 `sw-api-v1` OpenAPI 3.1 operations both unauthenticated and authenticated via ASGI."""
    db_file = tmp_path / "schemathesis.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        RATE_LIMIT_RPM=10_000,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(cfg)

    async def _init_and_login() -> tuple[str, str]:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        learner = next(a for a in accounts if a["email"] == "learner1@example.invalid")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
            pre_csrf = (await c.get("/api/v1/auth/csrf")).json()["csrf_token"]
            lg = await c.post(
                "/api/v1/auth/login",
                headers={"X-CSRF-Token": pre_csrf},
                json={"email": learner["email"], "password": learner["password"]},
            )
            assert lg.status_code == 200
            sess_cookie = str(c.cookies.get("sw_session"))
            return str(lg.json()["csrf_token"]), sess_cookie

    auth_csrf, auth_cookie = asyncio.run(_init_and_login())

    openapi_path = REPO_ROOT / "packages" / "contracts" / "openapi.json"
    schema = schemathesis.openapi.from_path(openapi_path)
    schema.app = app

    operations = [op_res.ok() for op_res in schema.get_all_operations()]
    assert len(operations) == 10

    for operation in operations:
        assert operation is not None

        # Pass 1: Unauthenticated fuzzing
        @settings(max_examples=6, deadline=None)
        @given(case=operation.as_strategy())
        def _run_unauth(case: schemathesis.Case) -> None:
            response = case.call()
            assert response.status_code < 500, (
                f"Unexpected 5xx ({response.status_code}) on {case.method} {case.path}: {response.text}"
            )
            case.validate_response(response)

        _run_unauth()

        # Pass 2: Authenticated + valid CSRF fuzzing (skipping `/logout` so session stays active across examples)
        if operation.path != "/api/v1/auth/logout":

            @settings(max_examples=6, deadline=None)
            @given(case=operation.as_strategy())
            def _run_auth(case: schemathesis.Case) -> None:
                hdrs = dict(case.headers or {})
                hdrs["X-CSRF-Token"] = auth_csrf
                hdrs.pop("Origin", None)
                response = case.call(headers=hdrs, cookies={"sw_session": auth_cookie})
                assert response.status_code < 500, (
                    f"Unexpected authenticated 5xx ({response.status_code}) on {case.method} {case.path}: {response.text}"
                )
                case.validate_response(response)

            _run_auth()

    asyncio.run(app.state.engine.dispose())
