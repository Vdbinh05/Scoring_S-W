"""Dedicated regression tests for Milestone B2 tickets `BE-TKT-001` through `BE-TKT-007`."""
from __future__ import annotations

import json
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

import httpx
import pytest

from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.security import SlidingWindowRateLimiter
from services.providers.adapters import (
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
    parse_structured_examiner_json,
)
from services.providers.fixture_examiner import _extract_verbatim_quotes
from services.verifier.text_verifier import (
    CandidateTextEvidence,
    verify_text_evidence_batch,
)
from services.worker.runner import AssessmentWorker
from tests.conftest import authenticate_client


@pytest.mark.security
async def test_regression_be_tkt_001_forged_cookie_rate_limit_and_bounded_buckets(tmp_path: Path) -> None:
    """BE-TKT-001: Rotating forged `sw_session` cookies on `/auth/login` cannot bypass IP rate limits or grow unbounded memory."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'tkt001.db').as_posix()}"
    settings = Settings(APP_ENV="test", DATABASE_URL=db_url, RATE_LIMIT_RPM=4)
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Call #1: GET /csrf
        csrf_res = await client.get("/api/v1/auth/csrf")
        assert csrf_res.status_code == 200
        pre_csrf = csrf_res.json()["csrf_token"]
        pre_cookie = client.cookies.get("sw_csrf_pre")
        assert pre_cookie

        statuses: list[int] = []
        for i in range(8):
            r = await client.post(
                "/api/v1/auth/login",
                headers={
                    "X-CSRF-Token": pre_csrf,
                    "Cookie": f"sw_csrf_pre={pre_cookie}; sw_session=forged_unauth_token_{i}",
                },
                json={"email": "attacker@example.invalid", "password": "WrongPassword123!"},
            )
            statuses.append(r.status_code)
            if r.status_code == 429:
                assert int(r.headers["Retry-After"]) >= 1

        # Calls #2, #3, #4 -> 401; Calls #5..#9 -> 429!
        assert statuses[:3] == [401, 401, 401]
        assert all(code == 429 for code in statuses[3:])
        # Only 1 IP bucket allocated in memory (0 forged `sess:` buckets!)
        assert len(app.state.rate_limiter._buckets) == 1

    await app.state.engine.dispose()

    # Verify bounded max_buckets eviction & expiry cleanup
    limiter = SlidingWindowRateLimiter(requests_per_minute=5, window_seconds=10.0, max_buckets=16)
    for idx in range(50):
        limiter.check(f"ip:10.0.0.{idx}", now_monotonic=100.0)
    assert len(limiter._buckets) <= 16
    # Advance past window -> expired entries pruned
    limiter.check("ip:192.168.1.1", now_monotonic=120.0)
    assert len(limiter._buckets) <= 16


@pytest.mark.integration
async def test_regression_be_tkt_002_safety_filtered_and_null_bool_json_degrade_cleanly(
    tmp_path: Path,
) -> None:
    """BE-TKT-002: Safety-blocked Gemini candidates, empty choices, null quotes, and bool offsets raise ValueError and route to needs_human_review without crashing worker."""
    for bad_payload in (
        json.dumps(
            {
                "criteria": [{"code": "TR", "band": 6.5, "rationale": "Ok."}],
                "evidence": [{"id": "e1", "criterion": "TR", "quote": "Public transit", "start": None, "end": 14}],
            }
        ),
        json.dumps(
            {
                "criteria": [{"code": "TR", "band": 6.5, "rationale": "Ok."}],
                "evidence": [{"id": "e1", "criterion": "TR", "quote": None, "start": False, "end": True}],
            }
        ),
        json.dumps(
            {
                "criteria": [{"code": "TR", "band": True, "rationale": "Ok."}],
                "evidence": [],
            }
        ),
    ):
        with pytest.raises(ValueError):
            parse_structured_examiner_json(bad_payload, model_id="test-model")

    # End-to-end worker test with Gemini HTTP 200 safety-blocked response (`{"candidates":[{"finishReason":"SAFETY"}]}`)
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'tkt002.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GEMINI_API_KEY="AIzaTestDummyKeyForMockTransport",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="paid",
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    u1 = accounts["learner1@example.invalid"]

    safety_gem = GeminiAdapter(
        api_key_getter=lambda: "AIzaTestDummy",
        model="gemini-3.8-flash",
        tier="paid",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]})
        ),
    )
    groq_empty = GroqAdapter(
        api_key_getter=lambda: "gsk_dummy",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"choices": []})),
    )
    or_empty = OpenRouterAdapter(
        api_key_getter=lambda: "or_dummy",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"not-json")),
    )
    from services.scoring.prompts import BlindScoringInput

    dummy_in = BlindScoringInput(task="task2", mode="daily", prompt="Prompt.", answer="Answer.", locale="en")
    for adapter in (groq_empty, or_empty):
        with pytest.raises(ValueError):
            await adapter.evaluate(dummy_in, consent_cloud_text=True)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        csrf = await authenticate_client(client, u1["email"], u1["password"])
        sub = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "tkt002-sub"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Urban transit.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit helps commuters.",
                "consent": {"cloud_text": True},
                "provider_id": "gemini",
            },
        )
        ass = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "tkt002-ass"},
            json={"submission_id": sub.json()["submission_id"]},
        )
        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=lambda _pid, **_kw: safety_gem,
            retriever=app.state.retriever,
        )
        step = await worker.process_one(target_job_id=ass.json()["job_id"])
        assert step.processed is True
        assert step.final_state == "succeeded"
        assert step.reason_code == "needs_human_review"

        mat = (await client.get(f"/api/v1/assessments/{ass.json()['assessment_id']}")).json()
        assert mat["quality"] == "needs_human_review"
        assert mat["overall_estimate"] is None

    await app.state.engine.dispose()


@pytest.mark.security
async def test_regression_be_tkt_003_cloud_consent_default_provider_routing(tmp_path: Path) -> None:
    """BE-TKT-003:
    1) When GROQ_API_KEY + fixture examiner are both enabled, `consent.cloud_text=false` + `provider_id=null` routes to non-cloud fixture examiner (never cloud Groq).
    2) When ONLY cloud providers are configured, `POST /api/v1/submissions` with `consent.cloud_text=false` + `provider_id=null` rejects upfront with `403 consent_required`.
    """
    # Scenario 1: Cloud + Local Fixture both enabled -> routes cleanly to non-cloud fixture!
    db1 = f"sqlite+aiosqlite:///{(tmp_path / 'tkt003_mixed.db').as_posix()}"
    s_mixed = Settings(
        APP_ENV="test",
        DATABASE_URL=db1,
        GROQ_API_KEY="gsk_dummy_should_never_be_called",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app1 = create_app(s_mixed)
    async with app1.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    acc1 = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db1, create_schema_if_sqlite=False)
    }["learner1@example.invalid"]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://testserver") as c1:
        csrf1 = await authenticate_client(c1, acc1["email"], acc1["password"])
        sub1 = await c1.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "tkt003-s1"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Transit funding.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit reduces congestion in growing cities.",
                "consent": {"cloud_text": False},
                "provider_id": None,
            },
        )
        assert sub1.status_code == 201
        ass1 = await c1.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "tkt003-a1"},
            json={"submission_id": sub1.json()["submission_id"]},
        )
        w1 = AssessmentWorker(
            session_factory=app1.state.session_factory,
            examiner_resolver=app1.state.examiner_resolver,
            retriever=app1.state.retriever,
        )
        out1 = await w1.process_one(target_job_id=ass1.json()["job_id"])
        assert out1.final_state == "succeeded"
        res1 = (await c1.get(f"/api/v1/assessments/{ass1.json()['assessment_id']}")).json()
        assert res1["versions"]["model"] == "deterministic-synthetic-stub-v1"
    await app1.state.engine.dispose()

    # Scenario 2: ONLY cloud Groq configured -> upfront 403 consent_required on POST /submissions!
    db2 = f"sqlite+aiosqlite:///{(tmp_path / 'tkt003_cloudonly.db').as_posix()}"
    s_cloud = Settings(
        APP_ENV="test",
        DATABASE_URL=db2,
        GROQ_API_KEY="gsk_dummy_cloud_only",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        ENABLE_OLLAMA_LOCAL=False,
    )
    app2 = create_app(s_cloud)
    async with app2.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    acc2 = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db2, create_schema_if_sqlite=False)
    }["learner1@example.invalid"]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://testserver") as c2:
        csrf2 = await authenticate_client(c2, acc2["email"], acc2["password"])
        sub2 = await c2.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "tkt003-s2"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Transit funding.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit reduces congestion.",
                "consent": {"cloud_text": False},
                "provider_id": None,
            },
        )
        assert sub2.status_code == 403
        assert sub2.json()["error"]["code"] == "consent_required"
    await app2.state.engine.dispose()


@pytest.mark.contract
async def test_regression_be_tkt_004_strict_json_scalars_reject_coercion(test_env: dict[str, Any]) -> None:
    """BE-TKT-004: Reject `reported_band: true`, `reported_band: "7.5"`, `consent.cloud_text: 1`, `consent.cloud_text: "yes"` with 422."""
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=app.state.examiner_resolver,
        retriever=app.state.retriever,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        csrf = await authenticate_client(client, u1["email"], u1["password"])

        for bad_consent in (1, 0, "yes", "true", "false"):
            r_bad_c = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"tkt004-c-{bad_consent}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": "[synthetic_input; not an accuracy measurement] Prompt.",
                    "answer": "[synthetic_input; not an accuracy measurement] Answer.",
                    "consent": {"cloud_text": bad_consent},
                },
            )
            assert r_bad_c.status_code == 422, f"Expected 422 for cloud_text={bad_consent!r}, got {r_bad_c.status_code}"

        # Create valid materialized assessment to test reported_band strictness
        sub = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "tkt004-valid-sub"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Prompt.",
                "answer": "[synthetic_input; not an accuracy measurement] Valid answer text.",
                "consent": {"cloud_text": False},
            },
        )
        ass = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "tkt004-valid-ass"},
            json={"submission_id": sub.json()["submission_id"]},
        )
        await worker.process_one(target_job_id=ass.json()["job_id"])
        ass_id = ass.json()["assessment_id"]

        for idx, bad_band in enumerate((True, False, "7.5", "0", 0, 0.0)):
            r_disp = await client.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"tkt004-b-{idx}"},
                json={
                    "reason": "strict_scalar_check",
                    "description": "[synthetic_input; not an accuracy measurement] Strict scalar check.",
                    "reference_kind": "self_report",
                    "reported_band": bad_band,
                },
            )
            assert r_disp.status_code == 422, f"Expected 422 for reported_band={bad_band!r}, got {r_disp.status_code}"


@pytest.mark.unit
def test_regression_be_tkt_005_nfd_combining_mark_boundary_never_split() -> None:
    """BE-TKT-005: NFD `"Vie\\u0323\\u0302t Nam"` straddling index 110 is never split mid-grapheme."""
    vn_nfd = unicodedata.normalize("NFD", "Việt Nam")
    assert len(vn_nfd) == 10  # 'V','i','e','\u0323','\u0302','t',' ','N','a','m'
    essay = ("A" * 107) + vn_nfd + " sustainable transit."
    # At index 109 is 'e', index 110 is '\u0323', index 111 is '\u0302'
    assert essay[109] == "e" and unicodedata.combining(essay[110]) > 0

    # 1. Fixture quote extractor advances past combining marks (`end == 112`, never `110`)
    extracted = _extract_verbatim_quotes(essay, "vi")
    for item in extracted:
        assert unicodedata.combining(essay[item.start]) == 0
        if item.end < len(essay):
            assert unicodedata.combining(essay[item.end]) == 0

    # 2. Verifier explicitly rejects torn span `[0:110]` and `[110:115]`
    torn_end = verify_text_evidence_batch(
        essay,
        [CandidateTextEvidence(id="ev-torn-1", criterion="TR", quote=essay[0:110], start=0, end=110)],
    )
    assert torn_end.ok is False
    assert torn_end.issues[0].reason == "quote_splits_trailing_combining_mark"

    torn_start = verify_text_evidence_batch(
        essay,
        [CandidateTextEvidence(id="ev-torn-2", criterion="TR", quote=essay[110:116], start=110, end=116)],
    )
    assert torn_start.ok is False
    assert torn_start.issues[0].reason == "quote_starts_on_combining_mark"


@pytest.mark.unit
def test_regression_be_tkt_007_clean_subprocess_import_order() -> None:
    """BE-TKT-007: `services.providers` and `services.scoring` import cleanly in BOTH orders in fresh Python processes."""
    for snippet in (
        "import services.providers; import services.scoring; from services.providers.fixture_examiner import DeterministicFixtureExaminer",
        "import services.scoring; import services.providers; from services.scoring.engine import execute_blind_task2_scoring",
    ):
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.returncode == 0
