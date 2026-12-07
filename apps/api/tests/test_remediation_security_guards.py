"""Reusable Security, Ownership, Result Identity & Target Post-Fix Guard Suite (`test_security_guards.py`).

Designed for Phase 2 post-integration verification: every test in this file asserts the REQUIRED
target post-fix behavior (zero baseline bug expectations).
All synthetic inputs carry `synthetic_input; not an accuracy measurement`.
Zero live cloud calls, zero Docker/port-5432 probes.
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select


def _discover_repo_root() -> Path:
    env_root = os.environ.get("SW_REPO_ROOT")
    candidates = ([Path(env_root)] if env_root else []) + [Path.cwd(), *Path.cwd().parents]
    for candidate in candidates:
        if (candidate / "apps" / "api" / "app" / "main.py").exists():
            return candidate.resolve()
    raise RuntimeError("Could not locate repository root containing apps/api/app/main.py")


REPO_ROOT = _discover_repo_root()
for _path_str in (str(REPO_ROOT), str(REPO_ROOT / "apps" / "api")):
    if _path_str not in sys.path:
        sys.path.insert(0, _path_str)

from app.cli import seed_ephemeral_dev_users  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import (  # noqa: E402
    Assessment,
    AssessmentJob,
    Dispute,
    OutboxEvent,
    QuotaLedger,
    Submission,
    UsageEvent,
)
from app.db.session import build_async_engine, build_session_factory  # noqa: E402
from app.main import create_app  # noqa: E402
from app.worker import create_worker_from_settings  # noqa: E402

from services.benchmark.cli import run_benchmark  # noqa: E402
from services.benchmark.metrics import BenchmarkItemRecord, summarize_benchmark_run  # noqa: E402
from services.providers.base import (  # noqa: E402
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer  # noqa: E402
from services.quota.manager import QuotaManager  # noqa: E402
from services.scoring.adjudicator import adjudicate_blind_evaluations  # noqa: E402
from services.scoring.engine import execute_blind_task2_scoring  # noqa: E402
from services.scoring.invariants import ScoringInvariantError, normalize_band_or_none  # noqa: E402
from services.scoring.prompts import BlindScoringInput  # noqa: E402
from services.worker.runner import AssessmentWorker  # noqa: E402

SYNTHETIC_LABEL = "synthetic_input; not an accuracy measurement"

ESSAY_1_PROMPT = (
    f"{SYNTHETIC_LABEL}. Some planners argue cities should expand metropolitan commuter rail corridors "
    "rather than widen urban expressways. Discuss both views and give your opinion."
)
ESSAY_1_ANSWER = (
    f"{SYNTHETIC_LABEL}.\r\n"
    "Investing in metropolitan commuter rail corridors reduces peak congestion 🚄 and supports "
    "pho\u0309ng tha\u0309i giao tho\u0302ng be\u0302\u0300n vu\u031b\u0303ng across dense districts.\r\n"
    "Although highway expansion seems faster initially, dedicated metropolitan commuter rail corridors "
    "deliver predictable travel times and cleaner urban air over decades."
)

ESSAY_2_PROMPT = (
    f"{SYNTHETIC_LABEL}. Many municipalities convert vacant lots into neighborhood rooftop horticulture plots "
    "and community gardens. Do the advantages outweigh the disadvantages?"
)
ESSAY_2_ANSWER = (
    f"{SYNTHETIC_LABEL}.\r\n"
    "Establishing neighborhood rooftop horticulture plots improves local microclimates and teaches "
    "practical agronomy to school-age residents.\r\n"
    "Even when land-use budgets are tight, neighborhood rooftop horticulture plots strengthen food "
    "literacy without displacing essential housing."
)


class _ScriptedDistinctFamilyExaminer:
    """Fake non-fixture examiner stub with explicit model family metadata for offline scoring tests."""

    is_fixture = False

    def __init__(
        self,
        *,
        provider_id: str,
        model: str,
        model_family: str,
        responses: list[RawExaminerEvaluation],
    ) -> None:
        self.provider_id = provider_id
        self.model = model
        self.model_id = f"{provider_id}:{model}"
        self.model_family = model_family
        self._responses = list(responses)

    async def evaluate(self, inp: BlindScoringInput, **kwargs: Any) -> RawExaminerEvaluation:
        return self._responses.pop(0)


async def _setup_sqlite_env(tmp_path: Path, **settings_overrides: Any) -> dict[str, Any]:
    db_file = tmp_path / "security_guards.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    base_kwargs: dict[str, Any] = {
        "APP_ENV": "test",
        "DATABASE_URL": db_url,
        "COOKIE_SECURE": False,
        "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER": True,
        "ENABLE_DUAL_EXAMINER": False,
        "PRIVATE_STORAGE_DIR": tmp_path / "private_storage",
        "GROQ_API_KEY": None,
        "GEMINI_API_KEY": None,
        "OPENROUTER_API_KEY": None,
        "CLAUDE_API_KEY": None,
        "AZURE_SPEECH_KEY": None,
        "BYOK_MASTER_KEY_B64": None,
    }
    base_kwargs.update(settings_overrides)
    settings = Settings(**base_kwargs)
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    by_email = {acc["email"]: acc for acc in accounts}
    worker, worker_engine = create_worker_from_settings(settings)
    return {
        "app": app,
        "settings": settings,
        "db_url": db_url,
        "accounts": by_email,
        "worker": worker,
        "worker_engine": worker_engine,
    }


async def _teardown_sqlite_env(env: dict[str, Any]) -> None:
    await env["worker_engine"].dispose()
    await env["app"].state.engine.dispose()


async def _login(client: httpx.AsyncClient, account: dict[str, str]) -> str:
    csrf_res = await client.get("/api/v1/auth/csrf")
    assert csrf_res.status_code == 200, csrf_res.text
    pre_csrf = csrf_res.json()["csrf_token"]
    login_res = await client.post(
        "/api/v1/auth/login",
        headers={"X-CSRF-Token": pre_csrf},
        json={"email": account["email"], "password": account["password"]},
    )
    assert login_res.status_code == 200, login_res.text
    return str(login_res.json()["csrf_token"])


async def _table_count(session_factory: Any, model_cls: Any) -> int:
    async with session_factory() as db:
        val = (await db.execute(select(func.count()).select_from(model_cls))).scalar_one()
        return int(val)


# ==============================================================================
# 1. Core Security, Ownership & Result Identity Regression Guards
# ==============================================================================


@pytest.mark.asyncio
async def test_guard_reverse_order_materialization_result_identity_and_polling(tmp_path: Path) -> None:
    """Reverse-order worker execution binds strictly to each job's submission_id, assessment_id, and quotes."""
    env = await _setup_sqlite_env(tmp_path)
    try:
        user_a = env["accounts"]["learner1@example.invalid"]
        worker: AssessmentWorker = env["worker"]
        transport = httpx.ASGITransport(app=env["app"])

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_a:
            csrf_a = await _login(client_a, user_a)

            r_sub1 = await client_a.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-rev-sub-1"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": ESSAY_1_PROMPT,
                    "answer": ESSAY_1_ANSWER,
                    "locale": "vi",
                    "consent": {"cloud_text": False},
                },
            )
            assert r_sub1.status_code == 201
            sub_1 = r_sub1.json()["submission_id"]

            r_sub2 = await client_a.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-rev-sub-2"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": ESSAY_2_PROMPT,
                    "answer": ESSAY_2_ANSWER,
                    "locale": "en",
                    "consent": {"cloud_text": False},
                },
            )
            assert r_sub2.status_code == 201
            sub_2 = r_sub2.json()["submission_id"]
            assert sub_1 != sub_2

            r_ass1 = await client_a.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-rev-assess-1"},
                json={"submission_id": sub_1},
            )
            assert r_ass1.status_code == 202
            assess_1, job_1 = r_ass1.json()["assessment_id"], r_ass1.json()["job_id"]

            r_ass2 = await client_a.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-rev-assess-2"},
                json={"submission_id": sub_2},
            )
            assert r_ass2.status_code == 202
            assess_2, job_2 = r_ass2.json()["assessment_id"], r_ass2.json()["job_id"]
            assert assess_1 != assess_2 and job_1 != job_2

            # Materialize job_2 FIRST (reverse order)
            out_2 = await worker.process_one(target_job_id=job_2)
            assert out_2.processed is True and out_2.final_state == "succeeded"

            assert (await client_a.get(f"/api/v1/jobs/{job_1}")).json()["state"] == "queued"
            assert (await client_a.get(f"/api/v1/assessments/{assess_1}")).status_code == 409

            res_2 = (await client_a.get(f"/api/v1/assessments/{assess_2}")).json()
            assert res_2["assessment_id"] == assess_2
            assert res_2["submission_id"] == sub_2
            for ev in res_2["evidence"]:
                assert ESSAY_2_ANSWER[ev["start"] : ev["end"]] == ev["quote"]
                assert "metropolitan commuter rail corridors" not in ev["quote"]

            # Materialize job_1 SECOND
            out_1 = await worker.process_one(target_job_id=job_1)
            assert out_1.processed is True and out_1.final_state == "succeeded"

            res_1 = (await client_a.get(f"/api/v1/assessments/{assess_1}")).json()
            assert res_1["assessment_id"] == assess_1
            assert res_1["submission_id"] == sub_1
            for ev in res_1["evidence"]:
                assert ESSAY_1_ANSWER[ev["start"] : ev["end"]] == ev["quote"]
                assert "neighborhood rooftop horticulture plots" not in ev["quote"]

            # Re-verify assess_2 remained bound to sub_2
            res_2_recheck = (await client_a.get(f"/api/v1/assessments/{assess_2}")).json()
            assert res_2_recheck["assessment_id"] == assess_2
            assert res_2_recheck["submission_id"] == sub_2
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_guard_cross_user_bola_isolation(tmp_path: Path) -> None:
    """User B knowing exact UUIDs of User A's submission/job/assessment gets 404 with zero data mutation."""
    env = await _setup_sqlite_env(tmp_path)
    try:
        user_a = env["accounts"]["learner1@example.invalid"]
        user_b = env["accounts"]["learner2@example.invalid"]
        worker: AssessmentWorker = env["worker"]
        sf = env["app"].state.session_factory
        transport = httpx.ASGITransport(app=env["app"])

        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_a,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_b,
        ):
            csrf_a = await _login(client_a, user_a)
            csrf_b = await _login(client_b, user_b)

            sub_1 = (
                await client_a.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-bola-sub-a"},
                    json={
                        "skill": "writing",
                        "task": "task2",
                        "mode": "daily",
                        "prompt": ESSAY_1_PROMPT,
                        "answer": ESSAY_1_ANSWER,
                        "locale": "en",
                        "consent": {"cloud_text": False},
                    },
                )
            ).json()["submission_id"]

            r_ass = (
                await client_a.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-bola-assess-a"},
                    json={"submission_id": sub_1},
                )
            ).json()
            assess_1, job_1 = r_ass["assessment_id"], r_ass["job_id"]
            await worker.process_one(target_job_id=job_1)
            ev_id = (await client_a.get(f"/api/v1/assessments/{assess_1}")).json()["evidence"][0]["id"]

            before_counts = (
                await _table_count(sf, Assessment),
                await _table_count(sf, AssessmentJob),
                await _table_count(sf, OutboxEvent),
                await _table_count(sf, Dispute),
            )

            assert (await client_b.get(f"/api/v1/jobs/{job_1}")).status_code == 404
            assert (await client_b.get(f"/api/v1/assessments/{assess_1}")).status_code == 404
            assert (
                await client_b.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": "guard-bola-b-assess"},
                    json={"submission_id": sub_1},
                )
            ).status_code == 404
            assert (
                await client_b.post(
                    f"/api/v1/assessments/{assess_1}/disputes",
                    headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": "guard-bola-b-disp"},
                    json={
                        "criterion": "TR",
                        "reason": "cross_user_probe",
                        "description": f"{SYNTHETIC_LABEL}. Cross-user BOLA probe.",
                        "evidence_id": ev_id,
                        "reference_kind": "self_report",
                        "reported_band": 8.0,
                    },
                )
            ).status_code == 404
            assert (await client_b.get(f"/api/v1/assessments/{assess_1}/disputes")).status_code == 404

            after_counts = (
                await _table_count(sf, Assessment),
                await _table_count(sf, AssessmentJob),
                await _table_count(sf, OutboxEvent),
                await _table_count(sf, Dispute),
            )
            assert after_counts == before_counts
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_guard_session_revocation_and_clean_user_switch(tmp_path: Path) -> None:
    """Logged-out session cookie + CSRF token cannot be replayed (401); User B logs in cleanly."""
    env = await _setup_sqlite_env(tmp_path)
    try:
        user_a = env["accounts"]["learner1@example.invalid"]
        user_b = env["accounts"]["learner2@example.invalid"]
        transport = httpx.ASGITransport(app=env["app"])

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            csrf_a = await _login(client, user_a)
            old_cookie = client.cookies.get("sw_session")
            assert old_cookie

            sub = (
                await client.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-logout-sub-1"},
                    json={
                        "skill": "writing",
                        "task": "task2",
                        "mode": "daily",
                        "prompt": ESSAY_1_PROMPT,
                        "answer": ESSAY_1_ANSWER,
                        "locale": "en",
                        "consent": {"cloud_text": False},
                    },
                )
            ).json()
            job_1 = (
                await client.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-logout-assess-1"},
                    json={"submission_id": sub["submission_id"]},
                )
            ).json()["job_id"]

            assert (await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_a})).status_code == 200

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1:8000",
                cookies={"sw_session": old_cookie},
            ) as replay:
                assert (await replay.get("/api/v1/auth/me")).status_code == 401
                assert (
                    await replay.post(
                        "/api/v1/submissions",
                        headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "guard-logout-replay-sub"},
                        json={
                            "skill": "writing",
                            "task": "task2",
                            "mode": "daily",
                            "prompt": ESSAY_2_PROMPT,
                            "answer": ESSAY_2_ANSWER,
                            "locale": "en",
                            "consent": {"cloud_text": False},
                        },
                    )
                ).status_code == 401
                assert (await replay.get(f"/api/v1/jobs/{job_1}")).status_code == 401

            await _login(client, user_b)
            me_b = await client.get("/api/v1/auth/me")
            assert me_b.status_code == 200
            assert me_b.json()["user"]["email"] == user_b["email"]
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_guard_idempotency_replay_and_mutated_field_conflicts(tmp_path: Path) -> None:
    """Idempotent replay returns exact IDs with 0 duplicates; mutated locale/reported_band/evidence_id/answer -> 409."""
    env = await _setup_sqlite_env(tmp_path)
    try:
        user_a = env["accounts"]["learner1@example.invalid"]
        worker: AssessmentWorker = env["worker"]
        sf = env["app"].state.session_factory
        transport = httpx.ASGITransport(app=env["app"])

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            csrf = await _login(client, user_a)
            sub_body = {
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": ESSAY_1_PROMPT,
                "answer": ESSAY_1_ANSWER,
                "locale": "en",
                "consent": {"cloud_text": False},
            }
            s1 = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-sub-1"},
                json=sub_body,
            )
            sub_id = s1.json()["submission_id"]
            s1_replay = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-sub-1"},
                json=sub_body,
            )
            assert s1_replay.status_code == 201 and s1_replay.json()["submission_id"] == sub_id
            assert await _table_count(sf, Submission) == 1

            for mut in ({**sub_body, "locale": "vi"}, {**sub_body, "answer": ESSAY_2_ANSWER}):
                c_res = await client.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-sub-1"},
                    json=mut,
                )
                assert c_res.status_code == 409

            sub_id_2 = (
                await client.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-sub-2"},
                    json={**sub_body, "answer": ESSAY_2_ANSWER},
                )
            ).json()["submission_id"]

            a1 = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-assess-1"},
                json={"submission_id": sub_id},
            )
            assess_id, job_id = a1.json()["assessment_id"], a1.json()["job_id"]
            a1_replay = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-assess-1"},
                json={"submission_id": sub_id},
            )
            assert a1_replay.status_code == 202 and a1_replay.json() == {
                "assessment_id": assess_id,
                "job_id": job_id,
            }
            assert await _table_count(sf, Assessment) == 1
            assert await _table_count(sf, AssessmentJob) == 1
            assert await _table_count(sf, OutboxEvent) == 1

            assert (
                await client.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-assess-1"},
                    json={"submission_id": sub_id_2},
                )
            ).status_code == 409

            await worker.process_one(target_job_id=job_id)
            mat = (await client.get(f"/api/v1/assessments/{assess_id}")).json()
            ev_1, ev_2 = mat["evidence"][0]["id"], mat["evidence"][1]["id"]

            disp_body = {
                "criterion": "TR",
                "reason": "score_check",
                "description": f"{SYNTHETIC_LABEL}. Idempotent dispute guard.",
                "evidence_id": ev_1,
                "reference_kind": "human_same_submission",
                "reported_band": 7.0,
            }
            d1 = await client.post(
                f"/api/v1/assessments/{assess_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-disp-1"},
                json=disp_body,
            )
            disp_id = d1.json()["dispute_id"]
            d1_replay = await client.post(
                f"/api/v1/assessments/{assess_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-disp-1"},
                json=disp_body,
            )
            assert d1_replay.status_code == 201 and d1_replay.json()["dispute_id"] == disp_id
            assert await _table_count(sf, Dispute) == 1

            for mut_d in ({**disp_body, "reported_band": 7.5}, {**disp_body, "evidence_id": ev_2}):
                assert (
                    await client.post(
                        f"/api/v1/assessments/{assess_id}/disputes",
                        headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-guard-disp-1"},
                        json=mut_d,
                    )
                ).status_code == 409
    finally:
        await _teardown_sqlite_env(env)


# ==============================================================================
# 2. Target Post-Fix Security, Policy, Quota & Scoring Integrity Guards
# ==============================================================================


@pytest.mark.asyncio
async def test_target_be_001_mock_refuses_unverified_calibration_and_fixture(tmp_path: Path) -> None:
    """BE-001 target: Arbitrary CALIBRATION_VERSION + fixture must NEVER emit quality='calibrated' or unlock Mock."""
    env = await _setup_sqlite_env(tmp_path, CALIBRATION_VERSION="synthetic-unverified-v1")
    try:
        worker: AssessmentWorker = env["worker"]
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            caps = (await client.get("/api/v1/capabilities")).json()
            t2_cap = next(f for f in caps["features"] if f["id"] == "writing.task2.scoring")
            assert "mock" not in t2_cap["modes"]

            csrf = await _login(client, env["accounts"]["learner1@example.invalid"])
            sub = (
                await client.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "target-be001-sub"},
                    json={
                        "skill": "writing",
                        "task": "task2",
                        "mode": "mock",
                        "prompt": ESSAY_1_PROMPT,
                        "answer": ESSAY_1_ANSWER,
                        "locale": "en",
                        "consent": {"cloud_text": False},
                    },
                )
            ).json()
            ass = (
                await client.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "target-be001-assess"},
                    json={"submission_id": sub["submission_id"]},
                )
            ).json()
            await worker.process_one(target_job_id=ass["job_id"])
            res = await client.get(f"/api/v1/assessments/{ass['assessment_id']}")
            if res.status_code == 200:
                body = res.json()
                assert body["quality"] != "calibrated"
                assert body["overall_estimate"] is None
            else:
                assert res.status_code == 409
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_target_be_003_exact_half_band_criterion_delta_triggers_adjudication() -> None:
    """BE-003 target: Exact 0.5 delta on any criterion ([6,6,6,6] vs [6.5,6,6,6]) withholds without tie-breaker."""
    ans = f"{SYNTHETIC_LABEL}. Transit investment reduces metropolitan congestion."
    start = ans.index("Transit")
    ev = RawEvidenceItem("ev-tr-1", "TR", "Transit", start, start + len("Transit"))

    eval_a = RawExaminerEvaluation(
        model_id="groq:llama-3.3-70b-versatile",
        criteria=[RawCriterionScore(c, b, "Rationale A.") for c, b in zip(("TR", "CC", "LR", "GRA"), [6, 6, 6, 6], strict=True)],
        evidence=[ev],
    )
    eval_b = RawExaminerEvaluation(
        model_id="gemini:gemini-3.8-flash",
        criteria=[
            RawCriterionScore(c, b, "Rationale B.")
            for c, b in zip(("TR", "CC", "LR", "GRA"), [6.5, 6, 6, 6], strict=True)
        ],
        evidence=[ev],
    )

    adj = await adjudicate_blind_evaluations(eval_a, eval_b, tie_breaker=None)
    assert adj.needs_human_review is True
    assert adj.selected is None

    res = await execute_blind_task2_scoring(
        prompt=f"{SYNTHETIC_LABEL}. Discuss public transit.",
        answer=ans,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=_ScriptedDistinctFamilyExaminer(
            provider_id="groq",
            model="llama-3.3-70b-versatile",
            model_family="meta-llama",
            responses=[eval_a],
        ),
        secondary_examiner=_ScriptedDistinctFamilyExaminer(
            provider_id="gemini",
            model="gemini-3.8-flash",
            model_family="google",
            responses=[eval_b],
        ),
    )
    assert res.quality == "needs_human_review"
    assert res.overall_estimate is None


@pytest.mark.asyncio
async def test_target_be_004_evidence_repair_never_mutates_adjudicated_band_to_8_0() -> None:
    """BE-004 target: Repair proposing 8.0 after adjudicated 6.0 consensus MUST NOT mutate score to 8.0."""
    ans = f"{SYNTHETIC_LABEL}. Transit investment reduces metropolitan congestion."
    start = ans.index("Transit")
    bad_ev = RawEvidenceItem("ev-tr-bad", "TR", "nonexistent span", 0, 16)
    good_ev = RawEvidenceItem("ev-tr-ok", "TR", "Transit", start, start + len("Transit"))

    def _mk(model: str, bands: list[float], ev: RawEvidenceItem, rationale: str) -> RawExaminerEvaluation:
        return RawExaminerEvaluation(
            model_id=model,
            criteria=[RawCriterionScore(c, b, rationale) for c, b in zip(("TR", "CC", "LR", "GRA"), bands, strict=True)],
            evidence=[ev],
        )

    res = await execute_blind_task2_scoring(
        prompt=f"{SYNTHETIC_LABEL}. Discuss public transit.",
        answer=ans,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=_ScriptedDistinctFamilyExaminer(
            provider_id="groq",
            model="llama-3.3-70b-versatile",
            model_family="meta-llama",
            responses=[
                _mk("groq:llama-3.3-70b-versatile", [6, 6, 6, 6], bad_ev, "Adjudicated consensus rationale."),
                _mk("groq:llama-3.3-70b-versatile", [8, 8, 8, 8], good_ev, "Mutated repair rationale."),
            ],
        ),
        secondary_examiner=_ScriptedDistinctFamilyExaminer(
            provider_id="gemini",
            model="gemini-3.8-flash",
            model_family="google",
            responses=[_mk("gemini:gemini-3.8-flash", [6, 6, 6, 6], good_ev, "Adjudicated consensus rationale.")],
        ),
    )
    assert res.overall_estimate != Decimal("8.0")
    assert res.overall_estimate in {None, Decimal("6.0")}
    assert all(c.rationale != "Mutated repair rationale." for c in res.criteria)


@pytest.mark.asyncio
async def test_target_be_005_validation_boundary_rejects_off_step_band_wrong_criterion_and_long_id(
    tmp_path: Path,
) -> None:
    """BE-005 target: Rejects 6.03 off-step band, Speaking 'P' criterion in Task 2, and >128-char evidence ID."""
    with pytest.raises(ScoringInvariantError):
        normalize_band_or_none(6.03)

    ans = f"{SYNTHETIC_LABEL}. Transit investment reduces metropolitan congestion."
    start = ans.index("Transit")
    eval_p = RawExaminerEvaluation(
        model_id="synthetic-a",
        criteria=[RawCriterionScore(c, 6.0, "Synthetic rationale.") for c in ("TR", "CC", "LR", "GRA")],
        evidence=[RawEvidenceItem("ev-p-1", "P", "Transit", start, start + len("Transit"))],
    )
    res_p = await execute_blind_task2_scoring(
        prompt=f"{SYNTHETIC_LABEL}. Discuss transit.",
        answer=ans,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=DeterministicFixtureExaminer(scripted_responses=[eval_p]),
    )
    assert not any(e.criterion == "P" for e in res_p.evidence)

    env = await _setup_sqlite_env(tmp_path)
    try:
        eval_long = RawExaminerEvaluation(
            model_id="synthetic-a",
            criteria=[RawCriterionScore(c, 6.0, "Synthetic rationale.") for c in ("TR", "CC", "LR", "GRA")],
            evidence=[RawEvidenceItem("e" * 140, "TR", "Transit", start, start + len("Transit"))],
        )
        custom_worker = AssessmentWorker(
            session_factory=env["app"].state.session_factory,
            examiner_resolver=lambda _p, **_kw: DeterministicFixtureExaminer(scripted_responses=[eval_long]),
        )
        transport = httpx.ASGITransport(app=env["app"], raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            csrf = await _login(client, env["accounts"]["learner1@example.invalid"])
            sub = (
                await client.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "target-be005-sub"},
                    json={
                        "skill": "writing",
                        "task": "task2",
                        "mode": "daily",
                        "prompt": f"{SYNTHETIC_LABEL}. Discuss transit.",
                        "answer": ans,
                        "locale": "en",
                        "consent": {"cloud_text": False},
                    },
                )
            ).json()
            ass = (
                await client.post(
                    "/api/v1/assessments",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "target-be005-assess"},
                    json={"submission_id": sub["submission_id"]},
                )
            ).json()
            await custom_worker.process_one(target_job_id=ass["job_id"])
            get_res = await client.get(f"/api/v1/assessments/{ass['assessment_id']}")
            assert get_res.status_code != 503
            if get_res.status_code == 200:
                assert get_res.json()["quality"] == "needs_human_review"
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_target_be_007_quota_records_full_actual_usage_exceeding_reservation(tmp_path: Path) -> None:
    """BE-007 target: Reserve 60 on budget 100, commit actual 80 records 80 on both ledger and UsageEvent."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'target_quota_h5.db').as_posix()}"
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=True)
    uid = accounts[0]["user_id"]
    engine = build_async_engine(db_url)
    try:
        factory = build_session_factory(engine)
        manager = QuotaManager(factory)
        ledger_id = await manager.ensure_ledger(
            stable_resource_key="synthetic-target-h5",
            modality_meter="writing_text",
            period_bucket="2026-12-07",
            user_id=uid,
            budget_limit=100,
            max_concurrent=2,
        )
        handle = await manager.reserve(
            ledger_id=ledger_id,
            user_id=uid,
            usage_event_key="target-h5-event-1",
            amount=60,
        )
        await manager.mark_dispatch_started(handle.reservation_id)
        await manager.commit_usage(reservation_id=handle.reservation_id, actual_units=80)
        # Idempotent duplicate commit must not double-charge
        await manager.commit_usage(reservation_id=handle.reservation_id, actual_units=80)

        async with factory() as db:
            ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_id))).scalar_one()
            event = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_id))).scalar_one()
            assert ledger.app_observed_usage == 80
            assert ledger.reserved_usage == 0
            assert event.app_observed_units == 80
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_target_be_012_013_benchmark_fixture_honesty_call_budget_and_criterion_pairs(tmp_path: Path) -> None:
    """BE-012/013 target: Fixture never produces measured/live_rerun; max_requests caps evaluate calls; criterion-only pairs counted."""
    canonical = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    manifest_data = json.loads(canonical.read_text(encoding="utf-8"))
    item = dict(manifest_data["items"][-1])
    item.update(
        source_kind="human_scored_sample",
        synthetic_label=None,
        human_labels={"overall": 4.0, "criteria": {"TR": 3.5}},
        self_reported_band=None,
    )
    manifest_data["dataset_id"] = "synthetic-target-probe-not-accuracy"
    manifest_data["items"] = [item]
    probe_manifest = tmp_path / "target_fixture_human_shape.json"
    probe_manifest.write_text(json.dumps(manifest_data, ensure_ascii=False), encoding="utf-8")

    fixture_summary = await run_benchmark(probe_manifest, allow_fixture_examiner=True)
    assert fixture_summary["accuracy_status"] == "not_measured"
    assert fixture_summary["counts"]["live_rerun_count"] == 0

    class RepairTriggerExaminer:
        provider_id = "synthetic-repair-probe"

        def __init__(self) -> None:
            self.calls = 0

        async def evaluate(self, *args: Any, **kwargs: Any) -> RawExaminerEvaluation:
            self.calls += 1
            if self.calls == 1:
                raise ValueError("Synthetic first-call parse error.")
            return await DeterministicFixtureExaminer().evaluate(*args, **kwargs)

    ex = RepairTriggerExaminer()
    await run_benchmark(canonical, examiner=ex, max_requests=1)
    assert ex.calls == 1

    rec = BenchmarkItemRecord(
        item_id="synthetic-crit-only",
        split="locked_test",
        source_kind="human_scored_sample",
        task="task2",
        execution_status="scored",
        predicted_overall=6.0,
        predicted_criteria={"TR": 6.0},
        human_overall=None,
        human_criteria={"TR": 6.0},
    )
    summary = summarize_benchmark_run([rec], dataset_id="synthetic-crit-probe", dry_run=False)
    assert summary["stratified"]["by_criterion"].get("TR", {}).get("paired_count", 0) == 1


@pytest.mark.asyncio
async def test_target_be_014_privacy_endpoints_remain_gated_503(tmp_path: Path) -> None:
    """BE-014 target: Privacy export/delete must remain gated (503) when no real job/receipt pipeline exists."""
    env = await _setup_sqlite_env(tmp_path, ENABLE_PRIVACY_SELF_SERVICE=True)
    try:
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            csrf = await _login(client, env["accounts"]["learner1@example.invalid"])
            assert (await client.post("/api/v1/privacy/export", headers={"X-CSRF-Token": csrf})).status_code == 503
            assert (await client.post("/api/v1/privacy/delete", headers={"X-CSRF-Token": csrf})).status_code == 503
    finally:
        await _teardown_sqlite_env(env)


@pytest.mark.asyncio
async def test_target_int_008_oversized_body_includes_cors_headers_for_allowed_origin(tmp_path: Path) -> None:
    """INT-008 target: Oversized payload rejection from allowlisted Origin includes CORS headers."""
    env = await _setup_sqlite_env(tmp_path, MAX_BODY_SIZE_BYTES=1024)
    try:
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            oversized = json.dumps({"padding": "x" * 2048})
            res = await client.post(
                "/api/v1/submissions",
                content=oversized.encode("utf-8"),
                headers={
                    "Origin": "http://127.0.0.1:3000",
                    "Content-Type": "application/json",
                },
            )
            assert res.status_code in {413, 422}
            assert res.json()["error"]["code"] == "payload_too_large"
            assert res.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
            assert res.headers.get("access-control-allow-credentials") == "true"
    finally:
        await _teardown_sqlite_env(env)


def test_target_ops_001_production_settings_fail_closed() -> None:
    """OPS-001 target: Production settings reject insecure cookies, default dev DB password, and fixture examiner."""
    safe_db = "postgresql+asyncpg://sw_prod:StrongNonDefaultProdSecret99!@127.0.0.1:5432/scoring_prod"

    with pytest.raises((ValidationError, ValueError, RuntimeError)):
        cfg = Settings(APP_ENV="production", COOKIE_SECURE=False, DATABASE_URL=safe_db)
        create_app(cfg)

    with pytest.raises((ValidationError, ValueError, RuntimeError)):
        cfg = Settings(
            APP_ENV="production",
            COOKIE_SECURE=True,
            DATABASE_URL=safe_db,
            ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        )
        create_app(cfg)

    with pytest.raises((ValidationError, ValueError, RuntimeError)):
        cfg = Settings(APP_ENV="production", COOKIE_SECURE=True)
        create_app(cfg)
