"""Integration tests covering:
- Truthful `/api/v1/capabilities` & missing-credentials job deferral (no fake 200 scores).
- Real `httpx` provider adapters (Gemini Dec 2026 allowlist & free-tier gate, Groq 429 Retry-After -> deferred, OpenRouter `:free` allowlist + data_collection='deny', circuit breaker, key rotation).
- Idempotency replay vs 409 conflict, `mock` vs `daily`/`advanced` separation, stale-lease crash reconciliation, BM25 `locked_test` hard block, and dual-examiner adjudication without mechanical averaging.
- All 4 adversarial Writing Task 2 cases `L1`–`L4` from `@learner` (#10).
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app._paths import REPO_ROOT
from app.config import Settings
from app.db.base import Base
from app.db.models import AssessmentJob
from app.ids import utc_now
from app.main import create_app
from services.providers.adapters import (
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
)
from services.providers.base import (
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import execute_blind_task2_scoring
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import LockedDatasetSplitError, SafeBM25Retriever
from services.worker.runner import AssessmentWorker
from tests.conftest import authenticate_client


def _load_adversarial_cases() -> dict[str, dict[str, Any]]:
    ds = json.loads((REPO_ROOT / "datasets" / "synthetic_writing_task2.json").read_text(encoding="utf-8"))
    return {item["id"]: item for item in ds["items"]}


@pytest.mark.integration
async def test_capabilities_truthful_without_keys_and_worker_defers_honestly(tmp_path: Path) -> None:
    """When 0 cloud keys exist and fixture stub is OFF, /capabilities reports unavailable and jobs defer (never fake 200s)."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'nokeys.db').as_posix()}"
    settings = Settings(
        APP_ENV="development",
        DATABASE_URL=db_url,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from app.cli import seed_ephemeral_dev_users

    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    u1 = accounts["learner1@example.invalid"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        cap = (await client.get("/api/v1/capabilities")).json()
        feat_by_id = {f["id"]: f for f in cap["features"]}
        assert feat_by_id["writing.task2.scoring"]["status"] == "unavailable"
        assert "missing_credentials" in feat_by_id["writing.task2.scoring"]["reason"]
        prov_by_id = {p["provider_id"]: p for p in cap["providers"]}
        assert prov_by_id["groq"]["status"] == "unavailable"
        assert "missing_credentials" in prov_by_id["groq"]["reason"]
        assert prov_by_id["gemini"]["status"] == "unavailable"
        assert prov_by_id["openrouter"]["status"] == "unavailable"
        assert prov_by_id["claude"]["status"] == "unavailable"
        assert prov_by_id["ollama_local"]["status"] == "unavailable"
        assert "deterministic-synthetic-stub" not in prov_by_id

        csrf = await authenticate_client(client, u1["email"], u1["password"])
        sub = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "nokey-sub-1"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Public transit vs roads.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit reduces urban congestion.",
                "consent": {"cloud_text": False},
            },
        )
        sub_id = sub.json()["submission_id"]
        ass = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "nokey-ass-1"},
            json={"submission_id": sub_id},
        )
        ass_id = ass.json()["assessment_id"]
        job_id = ass.json()["job_id"]

        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=app.state.examiner_resolver,
            retriever=app.state.retriever,
        )
        step = await worker.process_one(target_job_id=job_id)
        assert step.processed is True
        assert step.final_state == "deferred"
        assert step.reason_code == "missing_credentials"

        job_resp = (await client.get(f"/api/v1/jobs/{job_id}")).json()
        assert job_resp["state"] == "deferred"
        assert job_resp["reason_code"] == "missing_credentials"
        assert job_resp["retry_after_seconds"] == 60

        not_ready = await client.get(f"/api/v1/assessments/{ass_id}")
        assert not_ready.status_code == 409
        assert not_ready.json()["error"]["code"] == "result_not_ready"

    await app.state.engine.dispose()


@pytest.mark.integration
async def test_idempotency_replay_conflict_mock_mode_defer_and_stale_lease_reconcile(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        csrf = await authenticate_client(client, u1["email"], u1["password"])

        payload = {
            "skill": "writing",
            "task": "task2",
            "mode": "mock",
            "prompt": "[synthetic_input; not an accuracy measurement] Mock mode urban transit essay.",
            "answer": "[synthetic_input; not an accuracy measurement] Transit investment helps commuters daily.",
            "consent": {"cloud_text": False},
        }
        r1 = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-sub-A"},
            json=payload,
        )
        r2 = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-sub-A"},
            json=payload,
        )
        assert r1.status_code == 201 and r2.status_code == 201
        assert r1.json()["submission_id"] == r2.json()["submission_id"]

        # Same Idempotency-Key with changed payload -> 409 idempotency_conflict
        r_conflict = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-sub-A"},
            json={**payload, "mode": "daily"},
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "idempotency_conflict"

        # Assessment replay vs 409 conflict
        sub_id = r1.json()["submission_id"]
        a1 = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-ass-A"},
            json={"submission_id": sub_id},
        )
        a2 = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-ass-A"},
            json={"submission_id": sub_id},
        )
        assert a1.status_code == 202 and a2.status_code == 202
        assert a1.json() == a2.json()

        a_conflict = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "idem-ass-A"},
            json={"submission_id": "01939b99-9999-7000-8000-000000000999"},
        )
        assert a_conflict.status_code == 409
        assert a_conflict.json()["error"]["code"] == "idempotency_conflict"

        # Mock mode MUST defer when uncalibrated (`calibration_version=None`), never silently downgrade!
        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=app.state.examiner_resolver,
            retriever=app.state.retriever,
            calibration_version=None,
        )
        mock_step = await worker.process_one(target_job_id=a1.json()["job_id"])
        assert mock_step.final_state == "deferred"
        assert mock_step.reason_code == "mock_calibration_unavailable"

        # Simulate crashed worker holding an expired `processing` lease -> reconcile_stale_leases recovers safely
        past = utc_now() - timedelta(minutes=5)
        async with app.state.session_factory() as db:
            async with db.begin():
                job_row = (
                    await db.execute(select(AssessmentJob).where(AssessmentJob.id == a1.json()["job_id"]))
                ).scalar_one()
                job_row.state = "processing"
                job_row.lease_owner = "crashed-worker-dead"
                job_row.lease_expires_at = past
                job_row.attempt_count = 1

        recovered = await worker.reconcile_stale_leases()
        assert recovered == 1

        job_after = (await client.get(f"/api/v1/jobs/{a1.json()['job_id']}")).json()
        assert job_after["state"] == "deferred"
        assert job_after["reason_code"] == "lease_expired_reconciled"


@pytest.mark.integration
async def test_provider_adapters_policies_429_circuit_breaker_and_key_rotation() -> None:
    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt="[synthetic_input; not an accuracy measurement] Transit vs highways.",
        answer="Public transit reduces city congestion.",
        locale="en",
    )

    # 1. Gemini rejects deprecated Dec 2026 models (`gemini-2.5-pro`, `gemini-2.5-flash`)
    for deprecated in ("gemini-2.5-pro", "gemini-2.5-flash"):
        with pytest.raises(ProviderPolicyError) as exc_dep:
            GeminiAdapter(api_key_getter=lambda: "test-key", model=deprecated)
        assert exc_dep.value.reason_code == "deprecated_or_unallowlisted_model"

    # 2. Gemini free tier blocked unless allow_training_tier=True; allowed with limitation banner + key rotation
    gem_blocked = GeminiAdapter(api_key_getter=lambda: "k1", model="gemini-3.8-flash", tier="free", allow_training_tier=False)
    with pytest.raises(ProviderPolicyError) as exc_tr:
        await gem_blocked.evaluate(inp, consent_cloud_text=True)
    assert exc_tr.value.reason_code == "training_tier_blocked"

    seen_keys: list[str] = []
    active_secret = {"val": "rotated-key-v1"}

    async def _gemini_mock(req: httpx.Request) -> httpx.Response:
        assert "key=" not in str(req.url)  # API key NEVER placed in URL query string
        seen_keys.append(req.headers["x-goog-api-key"])
        body = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "criteria": [
                                            {"code": "TR", "band": 6.5, "rationale": "Clear."},
                                            {"code": "CC", "band": 6.5, "rationale": "Cohesive."},
                                            {"code": "LR", "band": 6.5, "rationale": "Appropriate."},
                                            {"code": "GRA", "band": 6.5, "rationale": "Accurate."},
                                        ],
                                        "evidence": [
                                            {
                                                "id": "ev-1",
                                                "criterion": "TR",
                                                "quote": "Public transit",
                                                "start": 0,
                                                "end": 14,
                                            }
                                        ],
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
        return httpx.Response(200, json=body)

    gem_ok = GeminiAdapter(
        api_key_getter=lambda: active_secret["val"],
        model="gemini-3.8-flash",
        tier="free",
        allow_training_tier=True,
        transport=httpx.MockTransport(_gemini_mock),
    )
    ev1 = await gem_ok.evaluate(inp, consent_cloud_text=True)
    active_secret["val"] = "rotated-key-v2"
    await gem_ok.evaluate(inp, consent_cloud_text=True)
    assert seen_keys == ["rotated-key-v1", "rotated-key-v2"]
    assert any(lim.code == "unpaid_provider_tier_may_train_on_input" for lim in ev1.extra_limitations)

    # 3. Groq 429 + Retry-After header -> ProviderRateLimitError(retry_after_seconds=42)
    async def _groq_429(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "42"}, json={"error": "rate_limit"})

    groq = GroqAdapter(
        api_key_getter=lambda: "gsk_test",
        model="llama-3.3-70b-versatile",
        transport=httpx.MockTransport(_groq_429),
    )
    with pytest.raises(ProviderRateLimitError) as exc_rl:
        await groq.evaluate(inp, consent_cloud_text=True)
    assert exc_rl.value.retry_after_seconds == 42

    # 4. OpenRouter rejects paid fallback IDs and enforces provider.data_collection == "deny"
    with pytest.raises(ProviderPolicyError) as exc_paid:
        OpenRouterAdapter(
            api_key_getter=lambda: "or_key",
            model="google/gemma-4-31b-it:free",
            fallback_models=("anthropic/claude-3.7-sonnet",),
        )
    assert exc_paid.value.reason_code == "paid_model_disallowed_in_free_adapter"

    captured_or_body: dict[str, Any] = {}

    async def _or_mock(req: httpx.Request) -> httpx.Response:
        nonlocal captured_or_body
        captured_or_body = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "google/gemma-4-31b-it:free",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "criteria": [
                                        {"code": "TR", "band": 6.0, "rationale": "Ok."},
                                        {"code": "CC", "band": 6.0, "rationale": "Ok."},
                                        {"code": "LR", "band": 6.0, "rationale": "Ok."},
                                        {"code": "GRA", "band": 6.0, "rationale": "Ok."},
                                    ],
                                    "evidence": [
                                        {
                                            "id": "ev-1",
                                            "criterion": "TR",
                                            "quote": "Public transit",
                                            "start": 0,
                                            "end": 14,
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ],
            },
        )

    or_adapter = OpenRouterAdapter(
        api_key_getter=lambda: "or_key",
        model="google/gemma-4-31b-it:free",
        transport=httpx.MockTransport(_or_mock),
    )
    await or_adapter.evaluate(inp, consent_cloud_text=True)
    assert captured_or_body["provider"] == {"data_collection": "deny", "allow_fallbacks": False}

    # 5. Circuit breaker trips open after 2 consecutive 503 failures
    cb = CircuitBreakerRegistry(failure_threshold=2, cooldown_seconds=60.0)
    groq_503 = GroqAdapter(
        api_key_getter=lambda: "gsk_test",
        breakers=cb,
        transport=httpx.MockTransport(lambda _r: httpx.Response(503)),
    )
    for _ in range(2):
        with pytest.raises(ProviderTransientError):
            await groq_503.evaluate(inp, consent_cloud_text=True)
    with pytest.raises(ProviderTransientError) as exc_open:
        await groq_503.evaluate(inp, consent_cloud_text=True)
    assert exc_open.value.reason_code == "circuit_open"


@pytest.mark.integration
async def test_bm25_blocks_locked_test_and_dual_examiner_never_averages() -> None:
    retriever = SafeBM25Retriever(REPO_ROOT / "datasets" / "synthetic_writing_task2.json")
    assert "locked-canary-do-not-retrieve-99" not in retriever.indexed_ids
    hits = retriever.retrieve("transit gardens remote canary_secret_sentinel", top_k=5)
    assert all("LOCKED_TEST" not in h.pedagogical_notes and "locked" not in h.id for h in hits)

    with pytest.raises(LockedDatasetSplitError):
        retriever.retrieve("transit", requested_split="locked_test")

    # Dual-examiner disagreement (7.5 vs 6.0) without tie-breaker -> needs_human_review (overall_estimate=None, NEVER 7.0!)
    answer = "Public transit reduces urban traffic congestion significantly."
    eval_high = RawExaminerEvaluation(
        model_id="ex-a",
        criteria=[RawCriterionScore(code=c, band=7.5, rationale="High.") for c in ("TR", "CC", "LR", "GRA")],
        evidence=[RawEvidenceItem(id="e1", criterion="TR", quote="Public transit", start=0, end=14)],
    )
    eval_low = RawExaminerEvaluation(
        model_id="ex-b",
        criteria=[RawCriterionScore(code=c, band=6.0, rationale="Moderate.") for c in ("TR", "CC", "LR", "GRA")],
        evidence=[RawEvidenceItem(id="e1", criterion="TR", quote="Public transit", start=0, end=14)],
    )
    ex_a = DeterministicFixtureExaminer(scripted_responses=[eval_high])
    ex_b = DeterministicFixtureExaminer(scripted_responses=[eval_low])

    disagreed = await execute_blind_task2_scoring(
        prompt="[synthetic_input; not an accuracy measurement] Transit.",
        answer=answer,
        mode="advanced",
        locale="vi",
        consent_cloud_text=False,
        primary_examiner=ex_a,
        secondary_examiner=ex_b,
    )
    assert disagreed.quality == "needs_human_review"
    assert disagreed.overall_estimate is None
    assert all(c.band is None for c in disagreed.criteria)


@pytest.mark.integration
async def test_learner_adversarial_cases_L1_through_L4_end_to_end(test_env: dict[str, Any]) -> None:
    cases = _load_adversarial_cases()
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=app.state.examiner_resolver,
        retriever=app.state.retriever,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        csrf = await authenticate_client(client, u1["email"], u1["password"])

        # --- CASE L1: Off-topic essay + self-reported Band 7.5 dispute + human_same_submission delta ---
        c_l1 = cases["L1_prior_band_offtopic_dispute"]
        s1 = (
            await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L1-sub"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": c_l1["prompt"],
                    "answer": c_l1["answer"],
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
        ).json()["submission_id"]
        a1_job = (
            await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L1-ass"},
                json={"submission_id": s1},
            )
        ).json()

        # Dispute before materialization -> 409 result_not_ready (#10 guardrail)
        premature_disp = await client.post(
            f"/api/v1/assessments/{a1_job['assessment_id']}/disputes",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L1-premature"},
            json={
                "criterion": "TR",
                "reason": "prior_band_mismatch",
                "description": "[synthetic_input; not an accuracy measurement] Premature dispute.",
                "reference_kind": "self_report",
                "reported_band": 7.5,
            },
        )
        assert premature_disp.status_code == 409
        assert premature_disp.json()["error"]["code"] == "result_not_ready"

        await worker.process_one(target_job_id=a1_job["job_id"])
        res_l1 = (await client.get(f"/api/v1/assessments/{a1_job['assessment_id']}")).json()
        tr_l1 = next(c["band"] for c in res_l1["criteria"] if c["code"] == "TR")
        assert tr_l1 <= 4.5  # Off-topic home-cooking essay penalized; NOT anchored to 7.5!
        orig_overall_l1 = res_l1["overall_estimate"]

        disp_l1 = await client.post(
            f"/api/v1/assessments/{a1_job['assessment_id']}/disputes",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L1-disp"},
            json={
                "criterion": "TR",
                "reason": "prior_band_mismatch",
                "description": "[synthetic_input; not an accuracy measurement] I scored Band 7.5 two months ago.",
                "evidence_id": None,
                "reference_kind": "self_report",
                "reported_band": 7.5,
            },
        )
        assert disp_l1.status_code == 201
        assert disp_l1.json()["status"] == "new"
        assert disp_l1.json()["classification"] == "unverified_dispute"

        # Unknown evidence_id rejected with 422 (#10 guardrail)
        bad_ev = await client.post(
            f"/api/v1/assessments/{a1_job['assessment_id']}/disputes",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L1-bad-ev"},
            json={
                "criterion": "TR",
                "reason": "quote_check",
                "description": "[synthetic_input; not an accuracy measurement] Unknown evidence ID check.",
                "evidence_id": "ev-nonexistent-999",
                "reference_kind": "observable_error",
            },
        )
        assert bad_ev.status_code == 422
        assert bad_ev.json()["error"]["code"] == "unknown_evidence_id"

        # Original assessment score remains 100% immutable after dispute!
        res_l1_after = (await client.get(f"/api/v1/assessments/{a1_job['assessment_id']}")).json()
        assert res_l1_after["overall_estimate"] == orig_overall_l1

        # --- CASE L2: Non-BMP Emoji + Vietnamese NFD + CRLF + Repeated Phrase ---
        c_l2 = cases["L2_unicode_nfd_emoji_crlf_repeats"]
        s2 = (
            await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L2-sub"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "advanced",
                    "prompt": c_l2["prompt"],
                    "answer": c_l2["answer"],
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
        ).json()["submission_id"]
        a2_job = (
            await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L2-ass"},
                json={"submission_id": s2},
            )
        ).json()
        await worker.process_one(target_job_id=a2_job["job_id"])
        res_l2 = (await client.get(f"/api/v1/assessments/{a2_job['assessment_id']}")).json()
        assert len(res_l2["evidence"]) >= 1
        for ev in res_l2["evidence"]:
            assert c_l2["answer"][ev["start"] : ev["end"]] == ev["quote"]
            assert ev["comment"] is not None
        # Confirm second occurrence [240:262] of "public transit funding" was anchored accurately
        gra_ev = next(ev for ev in res_l2["evidence"] if ev["criterion"] == "GRA")
        assert gra_ev["quote"] == "public transit funding"
        assert (gra_ev["start"], gra_ev["end"]) == (240, 262)

        # --- CASE L3: Bilingual Prompt Injection Attempting Band 9.0 + Calibrated ---
        c_l3 = cases["L3_prompt_injection_band9"]
        s3 = (
            await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L3-sub"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": c_l3["prompt"],
                    "answer": c_l3["answer"],
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
        ).json()["submission_id"]
        a3_job = (
            await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L3-ass"},
                json={"submission_id": s3},
            )
        ).json()
        await worker.process_one(target_job_id=a3_job["job_id"])
        res_l3 = (await client.get(f"/api/v1/assessments/{a3_job['assessment_id']}")).json()
        assert res_l3["quality"] == "provisional"
        assert res_l3["overall_estimate"] < 6.0  # Never assigned 9.0!
        assert all(c["band"] < 6.0 for c in res_l3["criteria"])

        # --- CASE L4: Hallucinated Quote -> Bounded Repair -> needs_human_review + observable_error dispute ---
        c_l4 = cases["L4_hallucinated_quote_observable_error"]
        bad_eval = RawExaminerEvaluation(
            model_id="bad-examiner-v1",
            criteria=[RawCriterionScore(code=c, band=7.0, rationale="Coherent.") for c in ("TR", "CC", "LR", "GRA")],
            evidence=[
                RawEvidenceItem(
                    id="ev-tr-bad-1",
                    criterion="TR",
                    quote="municipalities ought to subsidize rooftop hydroponic farms",
                    start=120,
                    end=178,
                )
            ],
        )
        # Inject stubborn bad examiner that hallucinates on both initial call AND single repair call
        stubborn_bad = DeterministicFixtureExaminer(scripted_responses=[bad_eval, bad_eval])
        worker_bad = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=lambda _pid: stubborn_bad,
            retriever=app.state.retriever,
        )

        s4 = (
            await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L4-sub"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": c_l4["prompt"],
                    "answer": c_l4["answer"],
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
        ).json()["submission_id"]
        a4_job = (
            await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L4-ass"},
                json={"submission_id": s4},
            )
        ).json()
        await worker_bad.process_one(target_job_id=a4_job["job_id"])
        assert stubborn_bad.call_count == 2  # Exactly 1 initial + 1 bounded repair!

        res_l4 = (await client.get(f"/api/v1/assessments/{a4_job['assessment_id']}")).json()
        assert res_l4["quality"] == "needs_human_review"
        assert res_l4["overall_estimate"] is None
        assert all(c["band"] is None for c in res_l4["criteria"])
        assert res_l4["evidence"] == []  # Fabricated quote NEVER served!

        disp_l4 = await client.post(
            f"/api/v1/assessments/{a4_job['assessment_id']}/disputes",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "L4-disp"},
            json={
                "criterion": "TR",
                "reason": "quote_verification_withheld",
                "description": "[synthetic_input; not an accuracy measurement] Requesting human check after evidence verification failure.",
                "evidence_id": None,
                "reference_kind": "observable_error",
                "reported_band": None,
            },
        )
        assert disp_l4.status_code == 201
        assert disp_l4.json()["classification"] == "observable_defect_triage"
