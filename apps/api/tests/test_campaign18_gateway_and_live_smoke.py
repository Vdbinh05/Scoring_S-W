"""Campaign 18 AI Gateway contract matrix, scoped evaluation cache, benchmark honesty, and `live_smoke.py` suite.

Covers (`BENCHMARK_HARNESS`, `LIVE_SMOKE_HARNESS_READY`, `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=NOT_MEASURED`):
1. `MockTransport` provider contract matrix across Gemini (`gemini-3.6-flash` / `gemini-3.8-flash`, deprecated
   `gemini-2.5-flash` block, free training-tier block, safety-block/invalid-JSON post-200 usage commit, `429 Retry-After`,
   `408` post-dispatch timeout -> `reconcile_pending_unknown_usage` with 0 blind retry, `401/403` `provider_auth_halted`,
   missing `modelVersion` -> `unverified-config`), Groq (`openai/gpt-oss-120b` + `qwen/qwen3.8-27b`, retired
   `qwen/qwen3.6-27b` block, `GROQ_FREE_TIER_VERIFIED=false` block, `<think>` stripping), OpenRouter (`:free`
   `data_collection="deny"` + `allow_fallbacks=false`, `404` privacy exhaustion, paid model block), Ollama loopback
   SSRF guard, and Claude default-disabled policy.
2. `ScopedEvaluationCache` strict isolation across `owner_user_id`, `consent`, `mode`, `model_version`, and
   `calibration_version`, plus `QuotaMeteredExaminer` integration and `sw-bench --no-cache` / `--dry-run` honesty.
3. `scripts/live_smoke.py` default `--dry-run` (`outbound_requests_sent == 0`, secret redaction), `--execute-live`
   without `--opt-in-cloud` fail-closed exit code `2`, abort guards (`ALLOW_PAID_PROVIDERS=true`,
   `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`, budget > `--max-requests`), and full 5-vertical `MockTransport`
   smoke (`writing_task2`, `writing_gt_task1`, `writing_academic_visual`, `speaking_stt_rubric`, `speaking_pa_byok`).
"""
from __future__ import annotations

import base64
import json
import os
import socket
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import (
    Assessment,
    AssessmentJob,
    OutboxEvent,
    QuotaLedger,
    QuotaReservation,
    Submission,
)
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.services.provider_policy import evaluate_provider_policy
from sqlalchemy import select

from scripts import live_smoke
from services.benchmark.cli import run_benchmark
from services.providers.adapters import (
    DisabledProviderAdapter,
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
    validate_ollama_local_url,
)
from services.providers.base import (
    ExaminerOutputParseError,
    ProviderPolicyError,
    ProviderRateLimitError,
)
from services.providers.cache import (
    ScopedEvalCacheKey,
    ScopedEvaluationCache,
    build_consent_fingerprint,
    build_input_sha256,
)
from services.quota.manager import QuotaManager
from services.scoring.calibration import VERIFIED_CALIBRATION_ARTIFACTS
from services.scoring.prompts import BlindScoringInput
from services.worker.runner import AssessmentWorker, QuotaMeteredExaminer, _JobDispatchMeterContext

SYNTH = "synthetic_input; not an accuracy measurement"


async def _seed_job_for_user(
    sf: Any,
    *,
    uid: str,
    job_id: str,
    inp: BlindScoringInput,
) -> None:
    now = utc_now()
    sub_id = uuid7_str()
    ass_id = uuid7_str()
    async with sf() as db:
        async with db.begin():
            db.add(
                Submission(
                    id=sub_id,
                    user_id=uid,
                    skill="writing",
                    task=inp.task,
                    mode=inp.mode,
                    module="academic",
                    prompt=inp.prompt,
                    answer=inp.answer,
                    answer_sha256="b" * 64,
                    answer_code_points=len(inp.answer),
                    consent_cloud_text=True,
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                Assessment(
                    id=ass_id,
                    user_id=uid,
                    submission_id=sub_id,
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
                    assessment_id=ass_id,
                    state="queued",
                    pipeline_stage="queued",
                    attempt_count=0,
                    max_attempts=3,
                    next_attempt_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.flush()
            db.add(
                OutboxEvent(
                    event_type="assessment.requested.v2",
                    job_id=job_id,
                    payload_json=json.dumps({"job_id": job_id}),
                    created_at=now,
                )
            )


def _valid_examiner_json_str(answer: str, *, task: str = "task2") -> str:
    quote = "metropolitan rail transit" if "metropolitan rail transit" in answer else answer[:24]
    start = answer.index(quote)
    end = start + len(quote)
    first_code = "TA" if task == "task1" else "TR"
    return json.dumps(
        {
            "criteria": [
                {"code": first_code, "band": 6.5, "rationale": f"{first_code} grounded in text."},
                {"code": "CC", "band": 6.5, "rationale": "Cohesive progression."},
                {"code": "LR", "band": 6.5, "rationale": "Appropriate lexical range."},
                {"code": "GRA", "band": 6.5, "rationale": "Controlled complex structures."},
            ],
            "evidence": [
                {
                    "id": "ev-1",
                    "criterion": first_code,
                    "quote": quote,
                    "start": start,
                    "end": end,
                    "comment": "Exact verbatim quote.",
                }
            ],
        }
    )


async def test_c18_provider_adapter_policy_and_mocktransport_contract_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _deny_net(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Real network sockets forbidden in Campaign 18 gateway tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny_net)
    monkeypatch.setattr(socket, "create_connection", _deny_net)

    essay = f"[{SYNTH}] Investing in metropolitan rail transit reduces daily urban congestion."
    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt=f"[{SYNTH}] Public rail transit versus highway expansion.",
        answer=essay,
        locale="en",
    )

    # --- 1. Gemini Policy & MockTransport Matrix ---
    with pytest.raises(ProviderPolicyError) as dep_exc:
        GeminiAdapter(api_key_getter=lambda: "gem_fake_key", model="gemini-2.5-flash", tier="paid")
    assert dep_exc.value.reason_code == "deprecated_or_unallowlisted_model"

    gem_free_blocked = GeminiAdapter(
        api_key_getter=lambda: "gem_fake_key",
        model="gemini-3.6-flash",
        tier="free",
        allow_training_tier=False,
    )
    with pytest.raises(ProviderPolicyError) as train_exc:
        await gem_free_blocked.evaluate(inp, consent_cloud_text=True)
    assert train_exc.value.reason_code == "training_tier_blocked"

    gem_calls: list[httpx.Request] = []
    gem_mode = {"scenario": "ok_with_version"}

    def _gem_handler(req: httpx.Request) -> httpx.Response:
        gem_calls.append(req)
        assert req.headers.get("x-goog-api-key") == "gem_fake_key_123"
        payload = json.loads(req.content.decode("utf-8"))
        assert payload["generationConfig"]["responseMimeType"] == "application/json"
        assert "responseJsonSchema" in payload["generationConfig"]

        sc = gem_mode["scenario"]
        if sc == "ok_with_version":
            return httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-3.6-flash-001",
                    "usageMetadata": {"totalTokenCount": 412},
                    "candidates": [{"content": {"parts": [{"text": _valid_examiner_json_str(essay)}]}}],
                },
            )
        if sc == "missing_model_version":
            return httpx.Response(
                200,
                json={
                    "usageMetadata": {"totalTokenCount": 390},
                    "candidates": [{"content": {"parts": [{"text": _valid_examiner_json_str(essay)}]}}],
                },
            )
        if sc == "safety_blocked_200":
            return httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-3.6-flash-001",
                    "usageMetadata": {"totalTokenCount": 185},
                    "candidates": [{"finishReason": "SAFETY"}],
                },
            )
        if sc == "rate_limit_429":
            return httpx.Response(429, headers={"Retry-After": "47"}, json={"error": "rate_limited"})
        if sc == "auth_401":
            return httpx.Response(401, json={"error": "invalid_api_key"})
        return httpx.Response(408, json={"error": "timeout"})

    gem_adapter = GeminiAdapter(
        api_key_getter=lambda: "gem_fake_key_123",
        model="gemini-3.6-flash",
        tier="paid",
        allow_paid_tier=True,
        tier_verified=True,
        transport=httpx.MockTransport(_gem_handler),
    )
    ev_gem = await gem_adapter.evaluate(inp, consent_cloud_text=True)
    assert ev_gem.model_id == "gemini:gemini-3.6-flash-001"
    assert ev_gem.provider_reported_units == 412

    gem_mode["scenario"] = "missing_model_version"
    ev_gem_unver = await gem_adapter.evaluate(inp, consent_cloud_text=True)
    assert ev_gem_unver.model_id == "gemini:unverified-config:gemini-3.6-flash"

    # Verify QuotaMeteredExaminer commits HTTP 200 usage on safety-block parse failure, releases 429, halts 401,
    # and transitions 408 post-dispatch timeout to reconcile_pending_unknown_usage with 0 blind worker retry!
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c18_gw.db').as_posix()}"
    eng = build_async_engine(db_url)
    sf = build_session_factory(eng)
    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        seeded = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        uid = seeded[0]["user_id"]

        qm = QuotaManager(sf)
        job_safety_id = uuid7_str()
        job_429_id = uuid7_str()
        job_401_id = uuid7_str()
        job_408_id = uuid7_str()
        for j_id in (job_safety_id, job_429_id, job_401_id, job_408_id):
            await _seed_job_for_user(sf, uid=uid, job_id=j_id, inp=inp)

        # (a) Safety block HTTP 200 -> ExaminerOutputParseError + 1 request unit committed
        gem_mode["scenario"] = "safety_blocked_200"
        ctx_safety = _JobDispatchMeterContext()
        metered_safety = QuotaMeteredExaminer(
            inner=gem_adapter,
            quota_manager=qm,
            ctx=ctx_safety,
            job_id=job_safety_id,
            user_id=uid,
            attempt_count=1,
            period_bucket=utc_now().strftime("%Y-%m-%d"),
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: _true_async(),
            lease_token="w1:aaaa1111bbbb2222",
        )
        with pytest.raises(ExaminerOutputParseError):
            await metered_safety.evaluate(inp, consent_cloud_text=True)

        # (b) HTTP 429 -> Retry-After=47 + 0 units added
        gem_mode["scenario"] = "rate_limit_429"
        metered_429 = QuotaMeteredExaminer(
            inner=gem_adapter,
            quota_manager=qm,
            ctx=_JobDispatchMeterContext(),
            job_id=job_429_id,
            user_id=uid,
            attempt_count=1,
            period_bucket=utc_now().strftime("%Y-%m-%d"),
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: _true_async(),
            lease_token="w1:cccc3333dddd4444",
        )
        with pytest.raises(ProviderRateLimitError) as rl_exc:
            await metered_429.evaluate(inp, consent_cloud_text=True)
        assert rl_exc.value.retry_after_seconds == 47

        # (c) HTTP 401 -> provider_auth_halted
        gem_mode["scenario"] = "auth_401"
        metered_401 = QuotaMeteredExaminer(
            inner=gem_adapter,
            quota_manager=qm,
            ctx=_JobDispatchMeterContext(),
            job_id=job_401_id,
            user_id=uid,
            attempt_count=1,
            period_bucket=utc_now().strftime("%Y-%m-%d"),
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: _true_async(),
            lease_token="w1:eeee5555ffff6666",
        )
        with pytest.raises(ProviderPolicyError) as auth_exc:
            await metered_401.evaluate(inp, consent_cloud_text=True)
        assert auth_exc.value.reason_code == "provider_auth_rejected"

        # (d) HTTP 408 inside AssessmentWorker -> reconcile_pending_unknown_usage & state='failed' (0 blind retries!)
        gem_mode["scenario"] = "timeout_408"

        calls_before_408 = len(gem_calls)
        worker_408 = AssessmentWorker(
            session_factory=sf,
            examiner_resolver=lambda *_a, **_kw: gem_adapter,
            quota_manager=qm,
        )
        out_408 = await worker_408.process_one(target_job_id=job_408_id)
        assert out_408.final_state == "failed"
        assert out_408.reason_code == "upstream_timeout"
        assert len(gem_calls) == calls_before_408 + 1

        async with sf() as db:
            res_rows = (
                await db.execute(select(QuotaReservation).order_by(QuotaReservation.id.asc()))
            ).scalars().all()
            by_job = {r.job_id: r.state for r in res_rows}
            assert by_job[job_safety_id] == "committed"
            assert by_job[job_429_id] == "committed"
            assert by_job[job_401_id] == "provider_auth_halted"
            assert by_job[job_408_id] == "reconcile_pending_unknown_usage"

            ledger = (await db.execute(select(QuotaLedger))).scalar_one()
            assert ledger.app_observed_usage == 1  # only safety_blocked_200 consumed 1 unit; 429 consumed 0
            assert ledger.unknown_reconcile_usage == 1  # job_408_id unknown usage accounted honestly

    finally:
        await eng.dispose()

    # --- 2. Groq Dec 2026 Allowlist (`qwen/qwen3.8-27b`), Retired Block, Free-Tier Gate & <think> Strip ---
    with pytest.raises(ProviderPolicyError) as groq_ret:
        GroqAdapter(
            api_key_getter=lambda: "gsk_fake",
            model="qwen/qwen3.6-27b",
            enforce_free_only=True,
            free_tier_verified=True,
        )
    assert groq_ret.value.reason_code in {"unallowlisted_model", "retired_free_tier_model"}

    with pytest.raises(ProviderPolicyError) as groq_unver:
        GroqAdapter(
            api_key_getter=lambda: "gsk_fake",
            model="qwen/qwen3.8-27b",
            enforce_free_only=True,
            free_tier_verified=False,
        )
    assert groq_unver.value.reason_code == "unverified_free_tier"

    def _groq_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        assert body["model"] == "qwen/qwen3.8-27b"
        raw_content = f"<think>Internal rubric scratchpad...</think>\n```json\n{_valid_examiner_json_str(essay)}\n```"
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen3.8-27b",
                "usage": {"total_tokens": 333},
                "choices": [{"message": {"content": raw_content}}],
            },
        )

    groq_qwen = GroqAdapter(
        api_key_getter=lambda: "gsk_fake_key_123",
        model="qwen/qwen3.8-27b",
        enforce_free_only=True,
        free_tier_verified=True,
        transport=httpx.MockTransport(_groq_handler),
    )
    assert groq_qwen.model_family == "qwen"
    ev_groq = await groq_qwen.evaluate(inp, consent_cloud_text=True)
    assert ev_groq.model_id == "groq:qwen/qwen3.8-27b"
    assert ev_groq.provider_reported_units == 333

    # --- 3. OpenRouter `:free` `data_collection="deny"`, `allow_fallbacks=false`, Paid Block & 404 Exhaustion ---
    with pytest.raises(ProviderPolicyError) as or_paid:
        OpenRouterAdapter(api_key_getter=lambda: "or_fake", model="openai/gpt-4o")
    assert or_paid.value.reason_code == "paid_model_disallowed_in_free_adapter"

    or_status = {"code": 200}

    def _or_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        assert body["provider"] == {"data_collection": "deny", "allow_fallbacks": False}
        if or_status["code"] == 404:
            return httpx.Response(404, json={"error": "No endpoints found matching data policy"})
        return httpx.Response(
            200,
            json={
                "model": "openrouter/free",
                "usage": {"total_tokens": 290},
                "choices": [{"message": {"content": _valid_examiner_json_str(essay)}}],
            },
        )

    or_adapter = OpenRouterAdapter(
        api_key_getter=lambda: "or_fake_key_123",
        model="google/gemma-4-31b-it:free",
        transport=httpx.MockTransport(_or_handler),
    )
    assert or_adapter.model_family == "google"
    ev_or = await or_adapter.evaluate(inp, consent_cloud_text=True)
    assert ev_or.model_id == "openrouter:unverified-config:google/gemma-4-31b-it:free"

    or_status["code"] = 404
    with pytest.raises(ProviderPolicyError) as or_404:
        await or_adapter.evaluate(inp, consent_cloud_text=True)
    assert or_404.value.reason_code == "no_privacy_compliant_free_endpoint"

    # --- 4. Ollama Loopback SSRF Guard & Claude Default-Disabled Policy ---
    assert validate_ollama_local_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    for bad_url in ("http://192.168.1.20:11434", "http://169.254.169.254/latest", "https://evil.example.com"):
        with pytest.raises(ProviderPolicyError) as ssrf_exc:
            validate_ollama_local_url(bad_url)
        assert ssrf_exc.value.reason_code == "provider_url_not_allowlisted"

    claude_dec = evaluate_provider_policy("claude", Settings(APP_ENV="test"))
    assert claude_dec.status == "unavailable"
    claude_disabled = DisabledProviderAdapter("claude", "Claude disabled by default free-only policy.")
    with pytest.raises(ProviderPolicyError) as cl_exc:
        await claude_disabled.evaluate(inp, consent_cloud_text=True)
    assert cl_exc.value.reason_code == "disabled_by_policy"


async def test_c18_scoped_evaluation_cache_isolation_and_benchmark_no_cache_honesty(
    tmp_path: Path,
) -> None:
    cache = ScopedEvaluationCache(max_entries=16, ttl_seconds=300.0)
    base_inp_sha = build_input_sha256(
        skill="writing",
        task="task2",
        module="academic",
        prompt=f"[{SYNTH}] Prompt A",
        answer=f"[{SYNTH}] Answer A",
    )
    k_user_a = ScopedEvalCacheKey(
        owner_user_id="user-a",
        input_sha256=base_inp_sha,
        consent_fingerprint=build_consent_fingerprint(cloud_text=True),
        mode="daily",
        protocol_version="v1",
        provider_id="groq",
        model_version="openai/gpt-oss-120b",
        rubric_version="sw-clean-v1",
        calibration_version="",
        examiner_role="examiner_a",
    )
    cache.put(k_user_a, {"band": "6.5"})
    assert cache.get(k_user_a) == {"band": "6.5"}

    # Changing ANY scoping dimension (owner, consent, mode, model, calibration, role) MUST miss!
    for mutated in (
        replace(k_user_a, owner_user_id="user-b"),
        replace(k_user_a, consent_fingerprint=build_consent_fingerprint(cloud_text=False)),
        replace(k_user_a, mode="advanced"),
        replace(k_user_a, model_version="qwen/qwen3.8-27b"),
        replace(k_user_a, calibration_version="cal-v2"),
        replace(k_user_a, examiner_role="examiner_b"),
    ):
        assert cache.get(mutated) is None
    assert cache.get(k_user_a, bypass_cache=True) is None

    # Verify QuotaMeteredExaminer serves exact same-owner cached evaluation with 0 duplicate HTTP dispatches
    essay = f"[{SYNTH}] Investing in metropolitan rail transit reduces daily urban congestion."
    inp = BlindScoringInput(task="task2", mode="daily", prompt=f"[{SYNTH}] Transit.", answer=essay, locale="en")
    http_hits = 0

    def _counting_groq(_req: httpx.Request) -> httpx.Response:
        nonlocal http_hits
        http_hits += 1
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "usage": {"total_tokens": 250},
                "choices": [{"message": {"content": _valid_examiner_json_str(essay)}}],
            },
        )

    groq_ad = GroqAdapter(
        api_key_getter=lambda: "gsk_cache_test_key",
        model="openai/gpt-oss-120b",
        enforce_free_only=True,
        free_tier_verified=True,
        transport=httpx.MockTransport(_counting_groq),
    )
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c18_cache.db').as_posix()}"
    eng = build_async_engine(db_url)
    sf = build_session_factory(eng)
    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        seeded_cache = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        uid_1 = seeded_cache[0]["user_id"]
        uid_2 = seeded_cache[1]["user_id"]
        qm = QuotaManager(sf)
        shared_eval_cache = ScopedEvaluationCache()

        for owner in (uid_1, uid_1, uid_2):
            jid = uuid7_str()
            await _seed_job_for_user(sf, uid=owner, job_id=jid, inp=inp)
            m_ex = QuotaMeteredExaminer(
                inner=groq_ad,
                quota_manager=qm,
                ctx=_JobDispatchMeterContext(),
                job_id=jid,
                user_id=owner,
                attempt_count=1,
                period_bucket="2026-12-08",
                budget_limit=20,
                max_concurrent=2,
                verify_lease_fn=lambda: _true_async(),
                lease_token=f"w1:{jid.replace('-', '')[:16]}",
                eval_cache=shared_eval_cache,
                claimed_mode="daily",
                claimed_module="academic",
            )
            res = await m_ex.evaluate(inp, consent_cloud_text=True)
            assert res.model_id == "groq:openai/gpt-oss-120b"

        # uid_1 hit network once and served second call from scoped cache; uid_2 did NOT reuse uid_1's cache!
        assert http_hits == 2
    finally:
        await eng.dispose()

    # Verify sw-bench --dry-run and --allow-fixture-examiner --no-cache honesty & closed calibration registry
    assert len(VERIFIED_CALIBRATION_ARTIFACTS) == 0
    manifest_path = Path(__file__).resolve().parents[3] / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    dry_summary = await run_benchmark(
        manifest_path,
        dry_run=True,
        no_cache=True,
        cache_dir=tmp_path / "bench_cache",
    )
    assert dry_summary["accuracy_status"] == "not_measured"
    assert dry_summary["harness_status"] == "ready"

    fix_summary = await run_benchmark(
        manifest_path,
        dry_run=False,
        no_cache=True,
        allow_fixture_examiner=True,
        cache_dir=tmp_path / "bench_cache",
    )
    assert fix_summary["accuracy_status"] == "not_measured"
    assert fix_summary["counts"]["live_rerun_count"] == 0
    assert fix_summary["counts"]["fixture_simulation_count"] > 0


async def test_c18_live_smoke_zero_outbound_preflight_redaction_and_5_vertical_mocktransport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _deny_net(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Real network sockets forbidden in Campaign 18 live_smoke tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny_net)
    monkeypatch.setattr(socket, "create_connection", _deny_net)

    # 1. Default --dry-run with fake secrets in --env-file -> 0 outbound calls & 0 secret leakage
    fake_groq_secret = "gsk_SUPER_SECRET_SYNTHETIC_KEY_DO_NOT_LEAK_9999"
    fake_az_secret = "az_SUPER_SECRET_SYNTHETIC_F0_KEY_888877776666"
    master_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
    env_file = tmp_path / ".env.local.synthetic"
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=test",
                f"GROQ_API_KEY={fake_groq_secret}",
                "GROQ_FREE_TIER_VERIFIED=true",
                "GROQ_VISION_MODEL=qwen/qwen3.8-27b",
                f"BYOK_MASTER_KEY_B64={master_b64}",
                f"AZURE_SPEECH_KEY={fake_az_secret}",
                "AZURE_SPEECH_REGION=eastus",
                "AZURE_SPEECH_FREE_TIER_VERIFIED=true",
                "ALLOW_PAID_PROVIDERS=false",
                "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false",
            ]
        ),
        encoding="utf-8",
    )
    out_json_path = tmp_path / "preflight_out.json"
    rc_dry = live_smoke.main(["--env-file", str(env_file), "--output-json", str(out_json_path)])
    assert rc_dry == 0
    raw_out = out_json_path.read_text(encoding="utf-8")
    assert fake_groq_secret not in raw_out
    assert fake_az_secret not in raw_out
    assert master_b64 not in raw_out

    parsed_dry = json.loads(raw_out)
    assert parsed_dry["mode"] == "preflight_zero_outbound"
    assert parsed_dry["outbound_requests_sent"] == 0
    assert parsed_dry["live_provider_status"] == "NOT_TESTED"
    assert parsed_dry["ielts_accuracy_status"] == "NOT_MEASURED"
    assert parsed_dry["calibration_registry_status"] == "CLOSED"
    assert parsed_dry["groq_vision_ready"] is True
    assert parsed_dry["groq_whisper_asr_ready"] is True
    assert parsed_dry["byok_vault_master_key_ready"] is True
    assert parsed_dry["direct_azure_f0_pa_ready"] is True

    # 2. --execute-live WITHOUT --opt-in-cloud refuses with exit code 2 and 0 requests
    rc_no_opt = live_smoke.main(["--execute-live", "--env-file", str(env_file)])
    assert rc_no_opt == 2

    # 3. Abort guards on paid providers, fixture examiner enabled, and budget overflow
    base_cfg = live_smoke.build_settings_from_env(live_smoke.load_optional_env_file(env_file))

    with pytest.raises(RuntimeError, match="ALLOW_PAID_PROVIDERS=true"):
        await live_smoke.execute_bounded_live_smoke(
            base_cfg.model_copy(update={"allow_paid_providers": True}),
            verticals=["writing_task2"],
            max_requests=6,
        )

    with pytest.raises(RuntimeError, match="ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true"):
        await live_smoke.execute_bounded_live_smoke(
            base_cfg.model_copy(update={"enable_deterministic_fixture_examiner": True}),
            verticals=["writing_task2"],
            max_requests=6,
        )

    all_five = [
        "writing_task2",
        "writing_gt_task1",
        "writing_academic_visual",
        "speaking_stt_rubric",
        "speaking_pa_byok",
    ]
    with pytest.raises(RuntimeError, match="exceeds --max-requests"):
        await live_smoke.execute_bounded_live_smoke(
            base_cfg,
            verticals=all_five,
            max_requests=4,
        )

    # 4. Bounded 5-vertical execution under httpx.MockTransport (0 real sockets!)
    dispatched_urls: list[str] = []

    def _smoke_transport(req: httpx.Request) -> httpx.Response:
        url_s = str(req.url)
        dispatched_urls.append(url_s)
        if url_s.endswith("/openai/v1/chat/completions"):
            body = json.loads(req.content.decode("utf-8"))
            msgs = body["messages"]
            # Vision vs Text chat completions on Groq
            if isinstance(msgs[-1]["content"], list):
                vis_json = json.dumps(
                    {
                        "stimulus_kind": "bar_chart",
                        "title": "Metropolitan Rail Ridership Share",
                        "unit": "percent",
                        "time_points": ["2015", "2020"],
                        "facts": ["Metropolitan rail share increased from 24% in 2015 to 35% in 2020."],
                        "stages": [],
                    }
                )
                return httpx.Response(
                    200,
                    json={
                        "model": "qwen/qwen3.8-27b",
                        "usage": {"total_tokens": 210},
                        "choices": [{"message": {"content": vis_json}}],
                    },
                )
            user_text = str(msgs[-1]["content"])
            is_gt = "Dear Sir or Madam" in user_text
            quote = "Dear Sir or Madam" if is_gt else "metropolitan rail transit"
            ans_marker = "CANDIDATE_ESSAY_START"
            # Extract exact answer substring from isolated prompt envelope
            if "Dear Sir or Madam" in user_text:
                full_ans = (
                    f"[{SYNTH}] Dear Sir or Madam, I am writing to suggest evening schedule improvements "
                    "and LED lighting repairs for our neighbourhood community hall. Yours faithfully, Alex."
                )
            else:
                full_ans = (
                    f"[{SYNTH}] Investing in metropolitan rail transit reduces daily traffic congestion "
                    "and lowers urban emissions compared with widening radial highways."
                )
            _ = ans_marker
            ex_json = _valid_examiner_json_str(full_ans, task="task1" if is_gt else "task2")
            _ = quote
            return httpx.Response(
                200,
                json={
                    "model": "openai/gpt-oss-120b",
                    "usage": {"total_tokens": 280},
                    "choices": [{"message": {"content": ex_json}}],
                },
            )
        if url_s.endswith("/openai/v1/audio/transcriptions"):
            return httpx.Response(
                200,
                json={
                    "text": f"[{SYNTH}] Synthetic Part 1 response.",
                    "language": "en",
                    "duration": 2.0,
                    "segments": [{"id": 0, "start": 0.0, "end": 2.0, "text": f"[{SYNTH}] Synthetic Part 1 response."}],
                    "words": [{"word": "Synthetic", "start": 0.0, "end": 0.8}],
                },
            )
        if "stt.speech.microsoft.com" in url_s:
            pa_hdr = json.loads(base64.b64decode(req.headers["Pronunciation-Assessment"]).decode("utf-8"))
            assert "ReferenceText" not in pa_hdr
            assert "EnableMiscue" not in pa_hdr
            return httpx.Response(
                200,
                json={
                    "RecognitionStatus": "Success",
                    "Duration": 20_000_000,
                    "DisplayText": "Synthetic speech",
                    "NBest": [
                        {
                            "PronunciationAssessment": {
                                "AccuracyScore": 84.0,
                                "FluencyScore": 82.0,
                                "PronScore": 83.0,
                            },
                            "Words": [
                                {
                                    "Word": "Synthetic",
                                    "Offset": 0,
                                    "Duration": 10_000_000,
                                    "PronunciationAssessment": {"AccuracyScore": 84.0, "ErrorType": "None"},
                                }
                            ],
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected URL in live_smoke MockTransport: {url_s}")

    smoke_res = await live_smoke.execute_bounded_live_smoke(
        base_cfg,
        verticals=all_five,
        max_requests=11,
        transport=httpx.MockTransport(_smoke_transport),
    )
    assert smoke_res["mode"] == "bounded_live_smoke"
    assert smoke_res["outbound_requests_sent"] == 5
    assert len(dispatched_urls) == 5
    assert smoke_res["ielts_accuracy_status"] == "NOT_MEASURED"
    assert smoke_res["calibration_registry_status"] == "CLOSED"
    assert set(smoke_res["vertical_results"].keys()) == set(all_five)
    assert smoke_res["vertical_results"]["speaking_stt_rubric"]["billed_audio_seconds"] == 10


async def _true_async() -> bool:
    return True
