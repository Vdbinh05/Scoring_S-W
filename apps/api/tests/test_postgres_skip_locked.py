"""PostgreSQL-only `FOR UPDATE SKIP LOCKED` concurrency test (`@pytest.mark.postgres`).

Honesty Rule (`AGENTS.md`):
- Skips honestly when `127.0.0.1:5432` is unreachable (e.g. `com.docker.service` stopped).
- NEVER uses SQLite to claim PostgreSQL row-lock concurrency was tested.
"""
from __future__ import annotations

import asyncio
import os

import pytest

from app.db.models import Assessment, AssessmentJob, Submission, User
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.security import hash_password, sha256_hex
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.worker.runner import AssessmentWorker
from tests.conftest import is_tcp_open


@pytest.mark.postgres
async def test_postgres_for_update_skip_locked_concurrent_claim() -> None:
    if not is_tcp_open("127.0.0.1", 5432):
        pytest.skip(
            "BLOCKED: PostgreSQL 127.0.0.1:5432 is unreachable (com.docker.service stopped); "
            "SQLite is never used to claim Postgres SKIP LOCKED verification."
        )

    pg_url = os.environ.get(
        "POSTGRES_TEST_DATABASE_URL",
        "postgresql+asyncpg://sw_app:sw_dev_loopback_only_change_me@127.0.0.1:5432/scoring_sw",
    )
    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    now = utc_now()
    job_id = uuid7_str()

    try:
        async with factory() as db:
            async with db.begin():
                uid = uuid7_str()
                sid = uuid7_str()
                aid = uuid7_str()
                ans = "[synthetic_input; not an accuracy measurement] Concurrent Postgres claim test."
                db.add(
                    User(
                        id=uid,
                        email=f"pg-{uid[:8]}@example.invalid",
                        display_name="PG Tester",
                        password_hash=hash_password("TempPass123!"),
                        role="user",
                        locale="en",
                        is_active=True,
                        created_at=now,
                    )
                )
                await db.flush()
                db.add(
                    Submission(
                        id=sid,
                        user_id=uid,
                        skill="writing",
                        task="task2",
                        mode="daily",
                        prompt="[synthetic_input; not an accuracy measurement] Prompt.",
                        answer=ans,
                        answer_sha256=sha256_hex(ans),
                        answer_code_points=len(ans),
                        consent_cloud_text=False,
                        created_at=now,
                    )
                )
                await db.flush()
                db.add(
                    Assessment(
                        id=aid,
                        user_id=uid,
                        submission_id=sid,
                        is_materialized=False,
                        limitations_json="[]",
                        created_at=now,
                    )
                )
                await db.flush()
                db.add(
                    AssessmentJob(
                        id=job_id,
                        user_id=uid,
                        assessment_id=aid,
                        state="queued",
                        attempt_count=0,
                        max_attempts=3,
                        next_attempt_at=now,
                        reconciled_count=0,
                        created_at=now,
                        updated_at=now,
                    )
                )

        w1 = AssessmentWorker(session_factory=factory, examiner_resolver=lambda _: DeterministicFixtureExaminer())
        w2 = AssessmentWorker(session_factory=factory, examiner_resolver=lambda _: DeterministicFixtureExaminer())
        c1, c2 = await asyncio.gather(
            w1.claim_next_job(target_job_id=job_id),
            w2.claim_next_job(target_job_id=job_id),
        )
        claimed_non_null = [c for c in (c1, c2) if c is not None]
        assert len(claimed_non_null) == 1
    finally:
        await engine.dispose()
