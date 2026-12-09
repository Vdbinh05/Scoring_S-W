"""TDD remediation suite for Gateway, Provider Policy, Benchmark CLI/Metrics & Ops Security:
- BE-011: RFC 9110 Retry-After HTTP-date + delta-seconds parsing; unified capability/resolver free-only & tier verification policy.
- BE-002: Adapter `model_family` & `is_fixture`, upstream `resolved_model` provenance, `build_dual_examiner_resolvers` distinct families.
- BE-001 (capabilities): `writing.task2.scoring` excludes `"mock"` unless verified mock calibration + distinct-family dual examiners exist.
- BE-012 (H7): `sw-bench` cloud registry opt-in + item consent + free-only gating; fixture runs report `live_rerun_count=0` and `not_measured`.
- BE-013: Hard `--max-requests` adapter call budget (counting repairs) + criterion-only paired accuracy metrics when `human_overall` is null.
- BE-014: `/api/v1/privacy/export` & `/api/v1/privacy/delete` stay `503 capability_disabled` even when `ENABLE_PRIVACY_SELF_SERVICE=True`.
- INT-008: `CORSMiddleware` wraps outermost layer so oversized payloads include CORS headers for allowlisted origins.
- OPS-001: Fail-closed production/staging guards (`COOKIE_SECURE`, fixture examiner, default dev DB password, `seed-dev-users` CLI).
- OPS-002: `docs/lanes/be/plan.md` clarifies SQL outbox DB-polling worker (`python -m app.worker`) as active runtime consumer.
"""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_dev_users_main, seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import build_examiner_resolver, create_app
from tests.conftest import authenticate_client

from services.benchmark.cli import main as bench_cli_main
from services.benchmark.cli import run_benchmark
from services.benchmark.metrics import BenchmarkItemRecord, summarize_benchmark_run
from services.providers.adapters import (
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
    _parse_retry_after,
)
from services.providers.base import (
    ProviderPolicyError,
    ProviderRateLimitError,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.prompts import BlindScoringInput

SYNTHETIC_TAG = "synthetic_input; not an accuracy measurement"


def _valid_examiner_json_text(quote: str = "Public transit", start: int = 0, end: int = 14) -> str:
    return json.dumps(
        {
            "criteria": [
                {"code": "TR", "band": 6.5, "rationale": "Addresses prompt."},
                {"code": "CC", "band": 6.5, "rationale": "Coherent structure."},
                {"code": "LR", "band": 6.5, "rationale": "Clear vocabulary."},
                {"code": "GRA", "band": 6.5, "rationale": "Controlled grammar."},
            ],
            "evidence": [
                {
                    "id": "ev-tr-1",
                    "criterion": "TR",
                    "quote": quote,
                    "start": start,
                    "end": end,
                }
            ],
        }
    )


@pytest.mark.unit
async def test_be_011_parse_retry_after_numeric_and_rfc9110_http_date() -> None:
    ref_now = datetime(2026, 12, 7, 8, 10, 0, tzinfo=UTC)

    assert _parse_retry_after(httpx.Headers({"Retry-After": "42"}), now_utc=ref_now) == 42
    assert _parse_retry_after(httpx.Headers({"Retry-After": "0"}), now_utc=ref_now) == 1
    assert _parse_retry_after(
        httpx.Headers({"Retry-After": "Mon, 07 Dec 2026 08:15:30 GMT"}),
        now_utc=ref_now,
    ) == 330
    # Past HTTP-date clamps to 1s (retry immediately after minimum floor) instead of 30s fallback
    assert _parse_retry_after(
        httpx.Headers({"Retry-After": "Mon, 07 Dec 2026 08:05:00 GMT"}),
        now_utc=ref_now,
    ) == 1
    assert _parse_retry_after(httpx.Headers({"Retry-After": "not-a-valid-date"}), default=25, now_utc=ref_now) == 25

    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt=f"[{SYNTHETIC_TAG}] Transit vs highways.",
        answer="Public transit reduces city congestion.",
        locale="en",
    )
    future_hdr = "Mon, 20 Dec 2027 00:00:00 GMT"
    adapter = OpenRouterAdapter(
        api_key_getter=lambda: "or_dummy_key",
        model="google/gemma-4-31b-it:free",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(429, headers={"Retry-After": future_hdr}, json={"error": "rate_limited"})
        ),
    )
    with pytest.raises(ProviderRateLimitError) as exc_info:
        await adapter.evaluate(inp, consent_cloud_text=True)
    assert exc_info.value.retry_after_seconds > 3600

    # BE-12-008: Huge malformed Retry-After headers (e.g. epoch-ms > int32 or 1e30) clamp safely <= 31_536_000
    assert (
        _parse_retry_after(httpx.Headers({"Retry-After": "1796714600000"}), now_utc=ref_now)
        == 31_536_000
    )
    assert (
        _parse_retry_after(httpx.Headers({"Retry-After": "1e30"}), now_utc=ref_now)
        == 31_536_000
    )


@pytest.mark.integration
async def test_be_011_unified_policy_free_only_retired_groq_unverified_gemini_claude_ollama_consistency(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'policy.db').as_posix()}"

    # 1. Claude paid route + Ollama unimplemented + Gemini paid/unverified + Groq retired default ID:
    # ALL must report unavailable in /capabilities AND fail-closed in build_examiner_resolver (0 outbound calls).
    s_blocked = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_CLAUDE_PROVIDER=True,
        CLAUDE_API_KEY="sk-ant-dummy",
        ENABLE_OLLAMA_LOCAL=True,
        OLLAMA_MODEL="llama3.3",
        GEMINI_API_KEY="AIzaDummyPaidProject",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="paid",
        GROQ_API_KEY="gsk_dummy",
        GROQ_MODEL="llama-3.3-70b-versatile",
        GROQ_FREE_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy",
        OPENROUTER_MODEL="anthropic/claude-3.7-sonnet",
    )
    app_blocked = create_app(s_blocked)
    resolver_blocked = build_examiner_resolver(s_blocked)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_blocked), base_url="http://testserver"
        ) as c:
            cap = (await c.get("/api/v1/capabilities")).json()

        feat_by_id = {f["id"]: f for f in cap["features"]}
        prov_by_id = {p["provider_id"]: p for p in cap["providers"]}
        assert feat_by_id["writing.task2.scoring"]["status"] == "unavailable"

        for pid in ("claude", "ollama_local", "gemini", "groq", "openrouter"):
            assert prov_by_id[pid]["status"] == "unavailable", f"Expected {pid} unavailable, got {prov_by_id[pid]}"
            with pytest.raises(ProviderPolicyError):
                resolver_blocked(pid, consent_cloud_text=True)
    finally:
        await app_blocked.state.engine.dispose()

    # 2. Gemini free tier without GEMINI_TIER_VERIFIED=True stays blocked even if ALLOW_TRAINING_TIER_PROVIDERS=True
    s_gem_unverified = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GEMINI_API_KEY="AIzaDummyUnverified",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="free",
        ALLOW_TRAINING_TIER_PROVIDERS=True,
        GEMINI_TIER_VERIFIED=False,
    )
    from app.services.provider_policy import evaluate_provider_policy

    assert evaluate_provider_policy("gemini", s_gem_unverified).status == "unavailable"
    with pytest.raises(ProviderPolicyError) as exc_gem_unv:
        build_examiner_resolver(s_gem_unverified)("gemini", consent_cloud_text=True)
    assert exc_gem_unv.value.reason_code == "unverified_provider_tier"

    # 3. Verified free-tier configs align 1:1 between /capabilities and build_examiner_resolver
    outbound_calls = 0

    def _forbid_network(_req: httpx.Request) -> httpx.Response:
        nonlocal outbound_calls
        outbound_calls += 1
        raise AssertionError("No network call permitted when consent_cloud_text=False")

    s_verified = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GROQ_API_KEY="gsk_dummy_free",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
        GEMINI_API_KEY="AIzaDummyVerifiedFree",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="free",
        ALLOW_TRAINING_TIER_PROVIDERS=True,
        GEMINI_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy-free",
        OPENROUTER_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free",
    )
    app_verified = create_app(s_verified)
    resolver_verified = build_examiner_resolver(s_verified, transport=httpx.MockTransport(_forbid_network))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_verified), base_url="http://testserver"
        ) as c2:
            cap_ok = (await c2.get("/api/v1/capabilities")).json()

        prov_ok = {p["provider_id"]: p for p in cap_ok["providers"]}
        for pid in ("groq", "gemini", "openrouter"):
            assert prov_ok[pid]["status"] == "ready"
            adapter = resolver_verified(pid, consent_cloud_text=True)
            assert adapter.provider_id == pid
            # Without cloud consent, resolver MUST refuse before constructing/calling cloud adapter
            with pytest.raises(ProviderPolicyError) as exc_consent:
                resolver_verified(pid, consent_cloud_text=False)
            assert exc_consent.value.reason_code == "consent_required"

        assert outbound_calls == 0
    finally:
        await app_verified.state.engine.dispose()


@pytest.mark.unit
async def test_be_002_adapter_model_family_provenance_and_dual_examiner_distinct_families(tmp_path: Path) -> None:
    fix = DeterministicFixtureExaminer()
    assert fix.is_fixture is True
    assert fix.model_family == "fixture"

    gem = GeminiAdapter(api_key_getter=lambda: "k", model="gemini-3.8-flash")
    or_gemma = OpenRouterAdapter(api_key_getter=lambda: "k", model="google/gemma-4-31b-it:free")
    or_free_router = OpenRouterAdapter(api_key_getter=lambda: "k", model="openrouter/free")
    or_nemotron = OpenRouterAdapter(api_key_getter=lambda: "k", model="nvidia/nemotron-3-ultra-550b-a55b:free")
    groq_oss = GroqAdapter(api_key_getter=lambda: "k", model="openai/gpt-oss-120b")
    groq_llama = GroqAdapter(api_key_getter=lambda: "k", model="llama-3.3-70b-versatile")

    for cloud_adapter in (gem, or_gemma, or_free_router, or_nemotron, groq_oss, groq_llama):
        assert cloud_adapter.is_fixture is False

    # Gemini and OpenRouter Gemma share canonical family "google"!
    assert gem.model_family == "google"
    assert or_gemma.model_family == "google"
    assert or_free_router.model_family == "unknown"
    assert or_nemotron.model_family == "nvidia-nemotron"
    assert groq_oss.model_family == "openai-oss"
    assert groq_llama.model_family == "meta-llama"

    # Provenance check: upstream resolved model vs missing upstream model field
    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt=f"[{SYNTHETIC_TAG}] Transit.",
        answer="Public transit improves air quality.",
        locale="en",
    )
    or_with_upstream = OpenRouterAdapter(
        api_key_getter=lambda: "k",
        model="nvidia/nemotron-3-ultra-550b-a55b:free",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "model": "nvidia/nemotron-3-ultra-550b-a55b-0926:free",
                    "choices": [{"message": {"content": _valid_examiner_json_text()}}],
                },
            )
        ),
    )
    ev_verified = await or_with_upstream.evaluate(inp, consent_cloud_text=True)
    assert ev_verified.model_id == "openrouter:nvidia/nemotron-3-ultra-550b-a55b-0926:free"

    or_no_upstream_model = OpenRouterAdapter(
        api_key_getter=lambda: "k",
        model="openrouter/free",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={"choices": [{"message": {"content": _valid_examiner_json_text()}}]},
            )
        ),
    )
    ev_unverified = await or_no_upstream_model.evaluate(inp, consent_cloud_text=True)
    assert "unverified-config:" in ev_unverified.model_id

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'dual.db').as_posix()}"

    # Same-family pair (Gemini + OpenRouter Gemma -> both "google") + openrouter/free CANNOT form dual examiners!
    s_same_family = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GEMINI_API_KEY="AIzaDummy",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="free",
        ALLOW_TRAINING_TIER_PROVIDERS=True,
        GEMINI_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy",
        OPENROUTER_MODEL="google/gemma-4-31b-it:free",
    )
    from app.main import build_dual_examiner_resolvers

    p_res, s_res, tb_res = build_dual_examiner_resolvers(s_same_family)
    assert tb_res is None
    primary_same = p_res(None, consent_cloud_text=True)
    assert primary_same.model_family == "google"
    with pytest.raises(ProviderPolicyError) as exc_same_fam:
        s_res(None, consent_cloud_text=True)
    assert exc_same_fam.value.reason_code == "dual_examiner_family_unavailable"

    # openrouter/free rejected from dual-examiner / Mock
    s_random_router = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GROQ_API_KEY="gsk_dummy",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy",
        OPENROUTER_MODEL="openrouter/free",
    )
    _, s_res_rand, _ = build_dual_examiner_resolvers(s_random_router)
    with pytest.raises(ProviderPolicyError) as exc_rand:
        s_res_rand("groq", consent_cloud_text=True)
    assert exc_rand.value.reason_code == "dual_examiner_family_unavailable"

    # Three genuinely distinct verified families -> primary, secondary, tie-breaker all distinct!
    s_three_families = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GROQ_API_KEY="gsk_dummy",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy",
        OPENROUTER_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free",
        GEMINI_API_KEY="AIzaDummy",
        GEMINI_MODEL="gemini-3.8-flash",
        GEMINI_TIER="free",
        ALLOW_TRAINING_TIER_PROVIDERS=True,
        GEMINI_TIER_VERIFIED=True,
    )
    p3, s3, tb3 = build_dual_examiner_resolvers(s_three_families)
    assert tb3 is not None
    a_ex = p3("groq", consent_cloud_text=True)
    b_ex = s3("groq", consent_cloud_text=True)
    c_ex = tb3("groq", consent_cloud_text=True)
    assert len({a_ex.model_family, b_ex.model_family, c_ex.model_family}) == 3


@pytest.mark.integration
async def test_be_001_capabilities_excludes_mock_mode_without_verified_calibration(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'cap_mock.db').as_posix()}"
    s = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        CALIBRATION_VERSION="unverified-arbitrary-string-v1",
        GROQ_API_KEY="gsk_dummy",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-dummy",
        OPENROUTER_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free",
    )
    app = create_app(s)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            cap = (await client.get("/api/v1/capabilities")).json()
        t2 = next(f for f in cap["features"] if f["id"] == "writing.task2.scoring")
        assert t2["status"] == "ready"
        assert t2["modes"] == ["daily", "advanced"]
        assert "mock" not in t2["modes"]
    finally:
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_be_012_benchmark_cloud_gating_mixed_manifest_and_fixture_honesty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical_path = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    base_manifest = json.loads(canonical_path.read_text(encoding="utf-8"))

    # Item 0: explicit consent_cloud_text=True
    # Item 1: explicit consent_cloud_text=False
    # Item 2: omitted consent_cloud_text (must default to False!)
    base_manifest["items"][0]["consent_cloud_text"] = True
    base_manifest["items"][1]["consent_cloud_text"] = False
    mixed_path = tmp_path / "mixed_consent_manifest.json"
    mixed_path.write_text(json.dumps(base_manifest, indent=2), encoding="utf-8")

    http_calls = 0

    def _cloud_mock(req: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        payload = json.loads(req.content.decode("utf-8"))
        user_msg = payload["messages"][1]["content"]
        # Extract verbatim quote "Electrified bus corridors" from item 0 answer
        target = "Electrified bus corridors"
        assert target in user_msg
        start = str(base_manifest["items"][0]["answer"]).index(target)
        return httpx.Response(
            200,
            json={
                "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
                "choices": [{"message": {"content": _valid_examiner_json_text(target, start, start + len(target))}}],
            },
        )

    s_cloud_ok = Settings(
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'bench.db').as_posix()}",
        OPENROUTER_API_KEY="sk-or-dummy-free",
        OPENROUTER_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free",
    )

    # 1. Default opt_in_cloud=False -> ZERO outbound calls!
    res_no_optin = await run_benchmark(
        mixed_path,
        provider_id="openrouter",
        opt_in_cloud=False,
        settings=s_cloud_ok,
        transport=httpx.MockTransport(_cloud_mock),
    )
    assert http_calls == 0
    assert res_no_optin["counts"]["scored_count"] == 0
    assert res_no_optin["counts"]["skip_reasons"] == {"cloud_opt_in_required": 3}

    # 2. Dry-run even with opt_in_cloud=True -> ZERO outbound calls!
    res_dry = await run_benchmark(
        mixed_path,
        dry_run=True,
        provider_id="openrouter",
        opt_in_cloud=True,
        settings=s_cloud_ok,
        transport=httpx.MockTransport(_cloud_mock),
    )
    assert http_calls == 0
    assert res_dry["counts"]["scored_count"] == 0

    # 3. Paid / unverified route (Claude or paid Gemini) with opt_in_cloud=True -> ZERO outbound calls!
    s_paid = Settings(
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'bench_paid.db').as_posix()}",
        ENABLE_CLAUDE_PROVIDER=True,
        CLAUDE_API_KEY="sk-ant-paid",
    )
    res_paid = await run_benchmark(
        mixed_path,
        provider_id="claude",
        opt_in_cloud=True,
        settings=s_paid,
        transport=httpx.MockTransport(_cloud_mock),
    )
    assert http_calls == 0
    assert res_paid["counts"]["skip_reasons"] == {"paid_provider_blocked_by_free_only_policy": 3}

    # 3b. Learner BYOK / Speech provider IDs are strictly refused by sw-bench (`0` calls)
    res_byok = await run_benchmark(
        mixed_path,
        provider_id="byok:learner-connection-123",
        opt_in_cloud=True,
        settings=s_cloud_ok,
        transport=httpx.MockTransport(_cloud_mock),
    )
    assert http_calls == 0
    assert res_byok["counts"]["skip_reasons"] == {"byok_or_non_text_provider_disallowed": 3}

    # 4. Verified free-only route + opt_in_cloud=True -> ONLY item 0 (consent_cloud_text=True) dispatches (1 call)!
    res_mixed = await run_benchmark(
        mixed_path,
        provider_id="openrouter",
        opt_in_cloud=True,
        settings=s_cloud_ok,
        transport=httpx.MockTransport(_cloud_mock),
    )
    assert http_calls == 1
    assert res_mixed["counts"]["scored_count"] == 1
    assert res_mixed["counts"]["live_rerun_count"] == 1
    assert res_mixed["counts"]["skip_reasons"] == {"item_cloud_consent_missing": 2}

    # 5. CLI entrypoint flags `--provider` and `--opt-in-cloud` default to zero-call
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-cli-dummy")
    monkeypatch.setenv("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
    cli_out = tmp_path / "cli_zero_call.json"
    rc = await asyncio.to_thread(
        bench_cli_main,
        ["run", str(mixed_path), "--provider", "openrouter", "--output-json", str(cli_out)],
    )
    assert rc == 0
    cli_doc = json.loads(cli_out.read_text(encoding="utf-8"))
    assert cli_doc["counts"]["scored_count"] == 0
    assert cli_doc["counts"]["skip_reasons"] == {"cloud_opt_in_required": 3}

    # 6. Fixture honesty (BE-012): even with human_scored_sample shape, fixture NEVER produces live_rerun or measured accuracy!
    human_shape_manifest = json.loads(canonical_path.read_text(encoding="utf-8"))
    probe_item = human_shape_manifest["items"][-1]
    probe_item.update(
        source_kind="human_scored_sample",
        synthetic_label=None,
        human_labels={"overall": 6.5, "criteria": {"TR": 6.5}},
        self_reported_band=None,
    )
    human_shape_manifest["dataset_id"] = "synthetic-review-fixture-honesty-probe"
    human_shape_manifest["items"] = [probe_item]
    probe_path = tmp_path / "fixture_human_shape.json"
    probe_path.write_text(json.dumps(human_shape_manifest, indent=2), encoding="utf-8")

    fix_summary = await run_benchmark(probe_path, allow_fixture_examiner=True)
    assert fix_summary["counts"]["live_rerun_count"] == 0
    assert fix_summary["counts"]["fixture_simulation_count"] == 1
    assert fix_summary["accuracy_status"] == "not_measured"
    assert fix_summary["overall_accuracy"]["status"] == "not_measured"
    assert fix_summary["overall_accuracy"]["exact_agreement"] is None


@pytest.mark.unit
async def test_be_013_benchmark_hard_request_budget_includes_repairs_and_criterion_only_metrics() -> None:
    canonical_path = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"

    class _RepairCountingExaminer:
        provider_id = "review-synthetic-mock"
        is_fixture = False
        model_family = "openai-oss"

        def __init__(self) -> None:
            self.calls = 0

        async def evaluate(self, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ValueError("Simulated malformed JSON on first attempt.")
            return await DeterministicFixtureExaminer().evaluate(*args, **kwargs)

    ex_cap_1 = _RepairCountingExaminer()
    res_cap_1 = await run_benchmark(canonical_path, examiner=ex_cap_1, max_requests=1)
    assert ex_cap_1.calls == 1
    assert res_cap_1["counts"]["skip_reasons"]["max_requests_budget_reached"] == 3

    ex_cap_2 = _RepairCountingExaminer()
    res_cap_2 = await run_benchmark(canonical_path, examiner=ex_cap_2, max_requests=2)
    assert ex_cap_2.calls == 2
    assert res_cap_2["counts"]["scored_count"] == 1
    assert res_cap_2["counts"]["skip_reasons"] == {"max_requests_budget_reached": 2}

    # Criterion-only human labels (human_overall=None) MUST contribute to by_criterion with accurate denominators!
    rec_crit_only = BenchmarkItemRecord(
        item_id="crit-only-1",
        split="locked_test",
        source_kind="human_scored_sample",
        task="task2",
        execution_status="scored",
        cache_mode="live_rerun",
        quality="provisional",
        predicted_overall=6.0,
        predicted_criteria={"TR": 6.0, "CC": 6.5},
        human_overall=None,
        human_criteria={"TR": 6.0, "CC": 6.0},
    )
    rec_abstained = BenchmarkItemRecord(
        item_id="crit-abstained-2",
        split="locked_test",
        source_kind="human_scored_sample",
        task="task2",
        execution_status="scored",
        cache_mode="live_rerun",
        quality="needs_human_review",
        predicted_overall=None,
        predicted_criteria={"TR": None, "CC": None},
        human_overall=None,
        human_criteria={"TR": 7.0},
    )
    stats = summarize_benchmark_run([rec_crit_only, rec_abstained], dataset_id="crit-only-probe", dry_run=False)
    assert stats["overall_accuracy"]["status"] == "not_measured"
    assert stats["overall_accuracy"]["paired_count"] == 0
    tr_block = stats["stratified"]["by_criterion"]["TR"]
    cc_block = stats["stratified"]["by_criterion"]["CC"]
    assert tr_block["status"] == "measured"
    assert tr_block["paired_count"] == 1
    assert tr_block["denominator_human_labeled"] == 2
    assert tr_block["exact_agreement"] == 1.0
    assert cc_block["paired_count"] == 1
    assert cc_block["denominator_human_labeled"] == 1
    assert cc_block["within_0_5"] == 1.0


@pytest.mark.security
async def test_be_014_privacy_endpoints_stay_503_even_when_flag_enabled(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'privacy.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_PRIVACY_SELF_SERVICE=True,
    )
    app = create_app(settings)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            csrf = await authenticate_client(client, u1["email"], u1["password"])
            for route in ("/api/v1/privacy/export", "/api/v1/privacy/delete"):
                resp = await client.post(route, headers={"X-CSRF-Token": csrf})
                assert resp.status_code == 503
                assert resp.json()["error"]["code"] == "capability_disabled"
    finally:
        await app.state.engine.dispose()


@pytest.mark.security
async def test_int_008_oversized_body_from_allowlisted_origin_includes_cors_headers(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'cors_limit.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        MAX_BODY_SIZE_BYTES=2048,
        CORS_ALLOWED_ORIGINS="http://127.0.0.1:3000",
    )
    app = create_app(settings)
    oversized = ("x" * 4096).encode("utf-8")

    async def _chunked_oversized():
        for _ in range(5):
            yield b"x" * 1024

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            allowed_resp = await client.post(
                "/api/v1/submissions",
                headers={"Origin": "http://127.0.0.1:3000", "Content-Type": "application/json"},
                content=oversized,
            )
            assert allowed_resp.status_code == 422
            assert allowed_resp.json()["error"]["code"] == "payload_too_large"
            assert allowed_resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
            assert allowed_resp.headers.get("access-control-allow-credentials") == "true"

            stream_resp = await client.post(
                "/api/v1/submissions",
                headers={"Origin": "http://127.0.0.1:3000", "Content-Type": "application/json"},
                content=_chunked_oversized(),
            )
            assert stream_resp.status_code == 422
            assert stream_resp.json()["error"]["code"] == "payload_too_large"
            assert stream_resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
            assert stream_resp.headers.get("access-control-allow-credentials") == "true"

            blocked_resp = await client.post(
                "/api/v1/submissions",
                headers={"Origin": "https://evil.attacker.invalid", "Content-Type": "application/json"},
                content=oversized,
            )
            assert blocked_resp.status_code == 422
            assert "access-control-allow-origin" not in blocked_resp.headers
    finally:
        await app.state.engine.dispose()


@pytest.mark.security
async def test_ops_001_production_fail_closed_settings_and_seed_dev_users_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    safe_prod_db = "postgresql+asyncpg://sw_prod_user:StrongNonDefaultSecret_2026!@127.0.0.1:5432/scoring_sw_prod"

    for env_name in ("production", "staging", "prod"):
        # 1. Rejects cookie_secure=False
        with pytest.raises(ValueError, match="COOKIE_SECURE"):
            Settings(APP_ENV=env_name, DATABASE_URL=safe_prod_db, COOKIE_SECURE=False)

        # 2. Rejects enable_deterministic_fixture_examiner=True
        with pytest.raises(ValueError, match="ENABLE_DETERMINISTIC_FIXTURE_EXAMINER"):
            Settings(
                APP_ENV=env_name,
                DATABASE_URL=safe_prod_db,
                COOKIE_SECURE=True,
                ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
            )

        # 3. Rejects default dev DB password marker
        with pytest.raises(ValueError, match="password"):
            Settings(
                APP_ENV=env_name,
                COOKIE_SECURE=True,
                ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
            )

        # 4. Valid hardened production config succeeds
        valid_prod = Settings(
            APP_ENV=env_name,
            DATABASE_URL=safe_prod_db,
            COOKIE_SECURE=True,
            ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        )
        assert valid_prod.cookie_secure is True

    # 5. seed_ephemeral_dev_users and seed-dev-users CLI refuse outside {"development", "dev", "test", "review"}
    sqlite_url = f"sqlite+aiosqlite:///{(tmp_path / 'seed_guard.db').as_posix()}"
    for forbidden_env in ("production", "staging", "prod", "qa"):
        with pytest.raises(RuntimeError):
            await seed_ephemeral_dev_users(
                database_url=sqlite_url,
                create_schema_if_sqlite=True,
                app_env=forbidden_env,
            )

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", sqlite_url)
    monkeypatch.setattr("sys.argv", ["seed-dev-users", "--init-sqlite"])
    with pytest.raises(RuntimeError):
        seed_dev_users_main()


@pytest.mark.unit
def test_ops_002_plan_documents_sql_outbox_polling_worker_truthfully() -> None:
    plan_text = (REPO_ROOT / "docs" / "lanes" / "be" / "plan.md").read_text(encoding="utf-8")
    assert "python -m app.worker" in plan_text
    assert "not on the active runtime consumer path" in plan_text


# ==============================================================================
# CAMPAIGN 12 C1 — Cloud Adapter Usage Extraction, URL Allowlist, Family Consolidation & Error Mapping
# ==============================================================================
@pytest.mark.unit
async def test_be12_018_cloud_adapter_token_usage_extraction_post200_parse_settlement_and_gemini_provenance_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    from app.db.session import build_async_engine, build_session_factory

    from services.providers.adapters import GEMINI_DEPRECATED_MODELS
    from services.quota.manager import QuotaManager
    from services.scoring.calibration import resolve_model_family
    from services.worker.runner import QuotaMeteredExaminer, _JobDispatchMeterContext

    def _forbid_live_socket(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Live socket connections are strictly forbidden in cloud adapter tests!")

    monkeypatch.setattr(socket.socket, "connect", _forbid_live_socket)
    monkeypatch.setattr(socket, "create_connection", _forbid_live_socket)

    assert "gemini-4-argon" in GEMINI_DEPRECATED_MODELS
    with pytest.raises(ProviderPolicyError) as exc_dep:
        GeminiAdapter(api_key_getter=lambda: "k", model="gemini-4-argon")
    assert exc_dep.value.reason_code == "deprecated_or_unallowlisted_model"

    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt=f"[{SYNTHETIC_TAG}] Transit funding.",
        answer="Public transit reduces city congestion.",
        locale="en",
    )

    # 1. Groq usage.total_tokens extraction
    groq_ok = GroqAdapter(
        api_key_getter=lambda: "gsk_mock_only",
        model="openai/gpt-oss-120b",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "model": "openai/gpt-oss-120b",
                    "usage": {"prompt_tokens": 400, "completion_tokens": 250, "total_tokens": 650},
                    "choices": [{"message": {"content": _valid_examiner_json_text()}}],
                },
            )
        ),
    )
    ev_groq = await groq_ok.evaluate(inp, consent_cloud_text=True)
    assert ev_groq.provider_reported_units == 650

    # 2. OpenRouter usage.total_tokens extraction
    or_ok = OpenRouterAdapter(
        api_key_getter=lambda: "or_mock_only",
        model="nvidia/nemotron-3-ultra-550b-a55b:free",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "usage": {"total_tokens": 820},
                    "choices": [{"message": {"content": _valid_examiner_json_text()}}],
                },
            )
        ),
    )
    ev_or = await or_ok.evaluate(inp, consent_cloud_text=True)
    assert ev_or.provider_reported_units == 820

    # 3. Gemini flat responseJsonSchema, usageMetadata.totalTokenCount, & fail-closed missing modelVersion
    seen_gem_bodies: list[dict[str, Any]] = []

    def _gem_handler(req: httpx.Request) -> httpx.Response:
        seen_gem_bodies.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                # Intentionally omit modelVersion to verify fail-closed unverified-config provenance
                "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 210, "totalTokenCount": 710},
                "candidates": [{"content": {"parts": [{"text": _valid_examiner_json_text()}]}}],
            },
        )

    gem_no_ver = GeminiAdapter(
        api_key_getter=lambda: "AIzaMockOnly",
        model="gemini-3.8-flash",
        tier="paid",
        allow_paid_tier=True,
        tier_verified=True,
        transport=httpx.MockTransport(_gem_handler),
    )
    ev_gem = await gem_no_ver.evaluate(inp, consent_cloud_text=True)
    assert ev_gem.provider_reported_units == 710
    assert ev_gem.model_id == "gemini:unverified-config:gemini-3.8-flash"
    assert resolve_model_family(ev_gem.model_id) is None
    gen_cfg = seen_gem_bodies[0]["generationConfig"]
    assert gen_cfg["responseMimeType"] == "application/json"
    assert isinstance(gen_cfg.get("responseJsonSchema"), dict)
    assert "criteria" in gen_cfg["responseJsonSchema"]["properties"]
    assert "evidence" in gen_cfg["responseJsonSchema"]["properties"]

    # 4. Post-dispatch QuotaMeteredExaminer accounting on HTTP 200 success, HTTP 200 malformed JSON, and post-dispatch timeout
    from app.db.models import Assessment, AssessmentJob, Submission
    from app.ids import utc_now, uuid7_str
    from app.security import sha256_hex

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be12_018_meter.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        uid = accounts[0]["user_id"]
        now = utc_now()
        async with sf() as db:
            async with db.begin():
                for jid in ("job-ok-1", "job-bad200-1", "job-timeout-1"):
                    sid = uuid7_str()
                    aid = uuid7_str()
                    txt = f"[{SYNTHETIC_TAG}] Synthetic test essay."
                    db.add(
                        Submission(
                            id=sid,
                            user_id=uid,
                            skill="writing",
                            task="task2",
                            mode="daily",
                            prompt=txt,
                            answer=txt,
                            answer_sha256=sha256_hex(txt),
                            answer_code_points=len(txt),
                            consent_cloud_text=True,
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
                            id=jid,
                            user_id=uid,
                            assessment_id=aid,
                            state="processing",
                            attempt_count=1,
                            max_attempts=3,
                            reconciled_count=0,
                            created_at=now,
                            updated_at=now,
                        )
                    )
        qm = QuotaManager(sf)

        metered_ok = QuotaMeteredExaminer(
            inner=groq_ok,
            quota_manager=qm,
            ctx=_JobDispatchMeterContext(),
            job_id="job-ok-1",
            user_id=uid,
            attempt_count=1,
            period_bucket="2026-12-08",
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
        )
        await metered_ok.evaluate(inp, consent_cloud_text=True)

        groq_bad_json_200 = GroqAdapter(
            api_key_getter=lambda: "gsk_mock_only",
            model="openai/gpt-oss-120b",
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "model": "openai/gpt-oss-120b",
                        "usage": {"total_tokens": 512},
                        "choices": [{"message": {"content": "{not-valid-examiner-json"}}],
                    },
                )
            ),
        )
        metered_bad_200 = QuotaMeteredExaminer(
            inner=groq_bad_json_200,
            quota_manager=qm,
            ctx=_JobDispatchMeterContext(),
            job_id="job-bad200-1",
            user_id=uid,
            attempt_count=1,
            period_bucket="2026-12-08",
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
        )
        with pytest.raises(ValueError):
            await metered_bad_200.evaluate(inp, consent_cloud_text=True)

        def _raise_read_timeout(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Simulated post-dispatch upstream timeout", request=req)

        groq_timeout = GroqAdapter(
            api_key_getter=lambda: "gsk_mock_only",
            model="openai/gpt-oss-120b",
            transport=httpx.MockTransport(_raise_read_timeout),
        )
        ctx_timeout = _JobDispatchMeterContext()
        metered_timeout = QuotaMeteredExaminer(
            inner=groq_timeout,
            quota_manager=qm,
            ctx=ctx_timeout,
            job_id="job-timeout-1",
            user_id=uid,
            attempt_count=1,
            period_bucket="2026-12-08",
            budget_limit=50,
            max_concurrent=2,
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
        )
        from services.providers.base import ProviderTransientError

        with pytest.raises(ProviderTransientError):
            await metered_timeout.evaluate(inp, consent_cloud_text=True)
        assert ctx_timeout.post_dispatch_ambiguity is True

        ledger_id = await qm.ensure_ledger(
            stable_resource_key="provider:groq",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=50,
            max_concurrent=2,
        )
        snap = await qm.get_ledger_snapshot(ledger_id)
        # Both HTTP 200 responses consumed upstream inference -> 2 observed requests & 650 + 512 = 1162 tokens;
        # Post-dispatch timeout is NEVER blindly refunded -> held in unknown_reconcile_usage == 1!
        assert snap["app_observed_usage"] == 2
        assert snap["provider_reported_usage"] == 650 + 512
        assert snap["unknown_reconcile_usage"] == 1
        assert snap["reserved_usage"] == 0
        assert snap["active_in_flight"] == 0
    finally:
        await engine.dispose()


@pytest.mark.unit
async def test_be12_019_cloud_url_ssrf_allowlist_family_consolidation_think_strip_and_408_404_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    from app.worker import _infer_adapter_family

    from services.providers.adapters import (
        parse_structured_examiner_json,
        validate_ollama_local_url,
        validate_provider_endpoint_url,
    )
    from services.providers.base import ProviderTransientError, infer_provider_model_family
    from services.scoring.calibration import resolve_model_family

    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("No live socket allowed!")),
    )

    # 1. Strict cloud URL allowlist (HTTPS official hosts only) & loopback-only ollama_local
    assert (
        validate_provider_endpoint_url("groq", "https://api.groq.com/openai/v1/chat/completions")
        == "https://api.groq.com/openai/v1/chat/completions"
    )
    for bad_cloud_url in (
        "http://api.groq.com/openai/v1/chat/completions",
        "https://127.0.0.1/openai/v1/chat/completions",
        "https://169.254.169.254/latest/meta-data",
        "https://api.groq.com:8443/openai/v1/chat/completions",
        "https://secret@api.groq.com/openai/v1/chat/completions",
        "https://evil.attacker.invalid/openai/v1/chat/completions",
    ):
        with pytest.raises(ProviderPolicyError) as exc_url:
            GroqAdapter(api_key_getter=lambda: "gsk_k", base_url=bad_cloud_url)
        assert exc_url.value.reason_code == "provider_url_not_allowlisted"

    with pytest.raises(ProviderPolicyError):
        GeminiAdapter(api_key_getter=lambda: "AIza_k", base_url="http://generativelanguage.googleapis.com/v1beta")
    with pytest.raises(ProviderPolicyError):
        OpenRouterAdapter(api_key_getter=lambda: "or_k", base_url="https://localhost/api/v1/chat/completions")

    assert validate_ollama_local_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert validate_ollama_local_url("http://localhost:11434") == "http://localhost:11434"
    for bad_ollama in ("http://169.254.169.254:11434", "https://remote.ollama.invalid:11434", "ftp://127.0.0.1:11434"):
        with pytest.raises(ProviderPolicyError):
            validate_ollama_local_url(bad_ollama)

    # 2. Canonical model-family consolidation across base.py, calibration.py, and app/worker.py
    class _DummyEx:
        def __init__(self, model: str, provider_id: str = "openrouter") -> None:
            self.model = model
            self.provider_id = provider_id

    for slug, expected_fam in (
        ("openai/whisper-large-v3", "unknown"),
        ("openai/gpt-oss-120b", "openai-oss"),
        ("google/gemma-4-31b-it:thinking", "google"),
        ("meta-llama/llama-4-maverick:nitro", "meta-llama"),
        ("qwen/qwen3-32b:free", "qwen"),
        ("mistralai/mixtral-8x22b:free", "mistral"),
    ):
        cal_fam = resolve_model_family(slug) or "unknown"
        assert cal_fam == expected_fam
        assert infer_provider_model_family(slug) == expected_fam
        assert _infer_adapter_family(_DummyEx(slug)) == expected_fam  # type: ignore[arg-type]

    # 3. Reasoning <think>...</think> strip + fenced JSON extraction
    raw_reasoning = (
        "<think>\nLet us check TR, CC, LR, GRA carefully without altering quotes.\n</think>\n"
        "```json\n"
        + _valid_examiner_json_text()
        + "\n```"
    )
    parsed_reasoning = parse_structured_examiner_json(raw_reasoning, model_id="openrouter:nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
    assert len(parsed_reasoning.criteria) == 4
    with pytest.raises(ValueError):
        parse_structured_examiner_json("<think>unclosed reasoning" + _valid_examiner_json_text(), model_id="m")

    # 4. HTTP 408 -> ProviderTransientError, OpenRouter 404 -> no_privacy_compliant_free_endpoint, consent_cloud_text=False pre-dispatch gate
    inp = BlindScoringInput(
        task="task2",
        mode="daily",
        prompt=f"[{SYNTHETIC_TAG}] Prompt.",
        answer="Public transit reduces traffic.",
        locale="en",
    )
    key_reads = 0

    def _counting_key() -> str:
        nonlocal key_reads
        key_reads += 1
        return "mock_key"

    groq_408 = GroqAdapter(
        api_key_getter=_counting_key,
        transport=httpx.MockTransport(lambda _r: httpx.Response(408, json={"error": "timeout"})),
    )
    with pytest.raises(ProviderPolicyError) as exc_consent:
        await groq_408.evaluate(inp, consent_cloud_text=False)
    assert exc_consent.value.reason_code == "consent_required"
    assert key_reads == 0  # Fail-closed before even reading credentials or building payload!

    with pytest.raises(ProviderTransientError) as exc_408:
        await groq_408.evaluate(inp, consent_cloud_text=True)
    assert exc_408.value.reason_code == "upstream_timeout"

    or_404 = OpenRouterAdapter(
        api_key_getter=lambda: "or_k",
        model="google/gemma-4-31b-it:free",
        transport=httpx.MockTransport(lambda _r: httpx.Response(404, json={"error": {"message": "No endpoints found"}})),
    )
    with pytest.raises(ProviderPolicyError) as exc_404:
        await or_404.evaluate(inp, consent_cloud_text=True)
    assert exc_404.value.reason_code == "no_privacy_compliant_free_endpoint"


@pytest.mark.integration
async def test_be12_020_submission_fixture_disabled_guard_logging_redaction_groq_free_allowlist_and_audio_consent_policy(
    tmp_path: Path,
) -> None:
    import logging

    from app.logging_utils import RedactingLogFilter, configure_safe_logging, redact_text, sanitize_mapping
    from app.services.provider_policy import evaluate_audio_provider_policy

    # 1. Submission intake rejects explicit provider_id="deterministic-synthetic-stub" when fixture examiner is disabled
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be12_020.db').as_posix()}"
    cfg_no_fix = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app_no_fix = create_app(cfg_no_fix)
    try:
        async with app_no_fix.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        u1 = accounts[0]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_no_fix),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, u1["email"], u1["password"])
            res_stub = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "sub-stub-disabled"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": f"[{SYNTHETIC_TAG}] Prompt.",
                    "answer": f"[{SYNTHETIC_TAG}] Answer.",
                    "provider_id": "deterministic-synthetic-stub",
                    "consent": {"cloud_text": False},
                },
            )
            assert res_stub.status_code == 403, res_stub.text
            assert res_stub.json()["error"]["code"] == "provider_not_allowed"
    finally:
        await app_no_fix.state.engine.dispose()

    # 2. Logging redaction covers BYOK keys, Azure Ocp-Apim-Subscription-Key, sk-ant-*, and attaches to worker/httpx/httpcore
    configure_safe_logging()
    for log_name in ("scoring_sw", "scoring_sw.worker", "httpx", "httpcore"):
        lg = logging.getLogger(log_name)
        assert any(isinstance(f, RedactingLogFilter) for f in lg.filters), f"Missing RedactingLogFilter on {log_name}"

    scrubbed_map = sanitize_mapping(
        {
            "byok_master_key_b64": "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
            "plaintext_api_key": "az_secret_key_value_123456",
            "new_plaintext_api_key": "az_rotated_secret_key_value_123456",
            "ciphertext_b64": "Y2lwaGVydGV4dA==",
            "nonce_b64": "bm9uY2U=",
            "Ocp-Apim-Subscription-Key": "az_header_secret_999",
            "safe_field": "ok",
        }
    )
    for secret_k in (
        "byok_master_key_b64",
        "plaintext_api_key",
        "new_plaintext_api_key",
        "ciphertext_b64",
        "nonce_b64",
        "Ocp-Apim-Subscription-Key",
    ):
        assert scrubbed_map[secret_k] == "[REDACTED]"
    assert scrubbed_map["safe_field"] == "ok"

    raw_line = (
        "Headers: Ocp-Apim-Subscription-Key: azSecret0123456789abcdef "
        "sk-ant-api03-secretTokenValue123456 gsk_secretGroqKey123456"
    )
    redacted_line = redact_text(raw_line)
    assert "azSecret0123456789abcdef" not in redacted_line
    assert "sk-ant-api03-secretTokenValue123456" not in redacted_line
    assert "gsk_secretGroqKey123456" not in redacted_line

    # 3. Configurable GROQ_FREE_TIER_MODEL_ALLOWLIST unlocks verified free model when explicitly configured
    s_groq_custom = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GROQ_API_KEY="gsk_dummy_free",
        GROQ_MODEL="llama-3.3-70b-versatile",
        GROQ_FREE_TIER_VERIFIED=True,
        GROQ_FREE_TIER_MODEL_ALLOWLIST="openai/gpt-oss-120b,llama-3.3-70b-versatile",
    )
    app_groq = create_app(s_groq_custom)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_groq),
            base_url="http://testserver",
        ) as c_groq:
            caps = (await c_groq.get("/api/v1/capabilities")).json()
            groq_cap = next(p for p in caps["providers"] if p["provider_id"] == "groq")
            assert groq_cap["status"] == "ready"
        ex = build_examiner_resolver(s_groq_custom)("groq", consent_cloud_text=True)
        assert ex.provider_id == "groq"
    finally:
        await app_groq.state.engine.dispose()

    # 4. Separate consent_cloud_audio policy evaluation (distinct from consent_cloud_text)
    s_audio = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        GROQ_API_KEY="gsk_dummy_free",
        GROQ_FREE_TIER_VERIFIED=True,
    )
    denied_asr = evaluate_audio_provider_policy("groq", s_audio, consent_cloud_audio=False)
    assert denied_asr.status == "unavailable"
    assert denied_asr.reason_code == "audio_consent_required"

    ready_asr = evaluate_audio_provider_policy("groq", s_audio, consent_cloud_audio=True)
    assert ready_asr.status == "ready"
    assert ready_asr.modality == "audio_asr"

    denied_pa = evaluate_audio_provider_policy(
        "azure-speech", s_audio, consent_cloud_audio=False, has_owner_byok=True
    )
    assert denied_pa.reason_code == "audio_consent_required"

    local_asr = evaluate_audio_provider_policy("local_cpu_asr", s_audio, consent_cloud_audio=False)
    assert local_asr.requires_cloud_consent is False
    assert local_asr.is_cloud is False


@pytest.mark.unit
def test_be12_025a_manifest_validator_rejects_llm_pseudo_labels_synthetic_contamination_wrong_task_criteria_and_cross_split_bm25_leakage(
    tmp_path: Path,
) -> None:
    from services.benchmark.validator import ManifestValidationError, load_and_validate_manifest

    def _base_three_split_manifest() -> dict[str, Any]:
        return {
            "manifest_version": "sw-bench-manifest-v1",
            "dataset_id": "unit-hygiene-check-v1",
            "synthetic_disclaimer": "synthetic_input; not an accuracy measurement",
            "items": [
                {
                    "item_id": "tr-001",
                    "split": "train",
                    "source_kind": "synthetic_input",
                    "synthetic_label": "synthetic_input; not an accuracy measurement",
                    "writer_group": "wg_train_1",
                    "prompt_group": "pg_train_solar",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": "[synthetic_input; not an accuracy measurement] Should municipal rooftops mandate solar panels on new warehouses?",
                    "answer": "[synthetic_input; not an accuracy measurement] Commercial warehouse roofs offer unobstructed surface area for distributed photovoltaic generation near industrial load centers.",
                    "human_labels": None,
                    "self_reported_band": None,
                },
                {
                    "item_id": "cal-002",
                    "split": "calibration",
                    "source_kind": "synthetic_input",
                    "synthetic_label": "synthetic_input; not an accuracy measurement",
                    "writer_group": "wg_cal_2",
                    "prompt_group": "pg_cal_maritime",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": "[synthetic_input; not an accuracy measurement] Coastal freight operators debate wind-assisted cargo sails versus ammonia engines.",
                    "answer": "[synthetic_input; not an accuracy measurement] Rotor sails cut auxiliary fuel burn immediately on windy oceanic routes while zero-carbon marine fuels scale up port bunkering.",
                    "human_labels": None,
                    "self_reported_band": None,
                },
                {
                    "item_id": "tst-003",
                    "split": "test",
                    "source_kind": "synthetic_input",
                    "synthetic_label": "synthetic_input; not an accuracy measurement",
                    "writer_group": "wg_test_3",
                    "prompt_group": "pg_test_soil",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": "[synthetic_input; not an accuracy measurement] Agricultural colleges debate precision drip irrigation versus drought-resistant crop breeding.",
                    "answer": "[synthetic_input; not an accuracy measurement] Subsurface drip sensors conserve aquifer reserves immediately, whereas resilient seed cultivars protect harvests during multi-year rainfall deficits.",
                    "human_labels": None,
                    "self_reported_band": None,
                },
            ],
        }

    # 0. Valid train / calibration / test split manifest passes
    m_ok = _base_three_split_manifest()
    p_ok = tmp_path / "valid_three_splits.json"
    p_ok.write_text(json.dumps(m_ok), encoding="utf-8")
    validated = load_and_validate_manifest(p_ok)
    assert len(validated["items"]) == 3

    # 1. Cross-split writer_group leakage between train and calibration (non-locked splits!) -> rejected
    m_train_cal_writer = _base_three_split_manifest()
    m_train_cal_writer["items"][1]["writer_group"] = m_train_cal_writer["items"][0]["writer_group"]
    p_tc_w = tmp_path / "leak_train_cal_writer.json"
    p_tc_w.write_text(json.dumps(m_train_cal_writer), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="writer_group"):
        load_and_validate_manifest(p_tc_w)

    # 2. Cross-split answer_sha256 / normalized prompt+answer collision between train and calibration -> rejected
    m_train_cal_ans = _base_three_split_manifest()
    m_train_cal_ans["items"][1]["answer"] = m_train_cal_ans["items"][0]["answer"]
    p_tc_a = tmp_path / "leak_train_cal_ans.json"
    p_tc_a.write_text(json.dumps(m_train_cal_ans), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="Split leakage"):
        load_and_validate_manifest(p_tc_a)

    # 2b. Explicit wrong answer_sha256 integrity check -> rejected
    m_bad_sha = _base_three_split_manifest()
    m_bad_sha["items"][0]["answer_sha256"] = "0" * 64
    p_bad_sha = tmp_path / "bad_answer_sha.json"
    p_bad_sha.write_text(json.dumps(m_bad_sha), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="answer_sha256"):
        load_and_validate_manifest(p_bad_sha)

    # 3. BM25 retrieval corpus (`datasets/synthetic_writing_task2.json`) leakage into calibration/test -> rejected
    bm25_corpus = json.loads((REPO_ROOT / "datasets" / "synthetic_writing_task2.json").read_text(encoding="utf-8"))
    m_bm25_leak = _base_three_split_manifest()
    m_bm25_leak["items"][2]["answer"] = bm25_corpus["items"][0]["answer"]
    p_bm25 = tmp_path / "leak_bm25.json"
    p_bm25.write_text(json.dumps(m_bm25_leak), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match=r"BM25|corpus|leakage"):
        load_and_validate_manifest(p_bm25)

    # 4. LLM-generated or synthetic_fixture scores rejected as human_scored_sample ground truth
    for forbidden_prov in ("llm_generated", "synthetic_fixture", "self_report", "llm_pseudo_label"):
        m_llm = {
            "manifest_version": "sw-bench-manifest-v1",
            "dataset_id": "reject-llm-gt",
            "synthetic_disclaimer": None,
            "items": [
                {
                    "item_id": "h-llm-1",
                    "split": "locked_test",
                    "source_kind": "human_scored_sample",
                    "label_provenance": forbidden_prov,
                    "synthetic_label": None,
                    "writer_group": "wg_h_1",
                    "prompt_group": "pg_h_1",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": "Municipalities debate congestion pricing versus park-and-ride rail hubs.",
                    "answer": "Congestion pricing curbs peak single-occupancy traffic only when paired with frequent suburban rail shuttles.",
                    "human_labels": {
                        "overall": 6.5,
                        "criteria": {"TR": 6.5, "CC": 6.5, "LR": 6.5, "GRA": 6.5},
                    },
                    "self_reported_band": None,
                }
            ],
        }
        p_llm = tmp_path / f"llm_prov_{forbidden_prov}.json"
        p_llm.write_text(json.dumps(m_llm), encoding="utf-8")
        with pytest.raises(ManifestValidationError, match=r"provenance|ground truth|human"):
            load_and_validate_manifest(p_llm)

    # 5. Synthetic text marker inside human_scored_sample rejected on manifest validation
    m_syn_contam = {
        "manifest_version": "sw-bench-manifest-v1",
        "dataset_id": "reject-syn-in-human",
        "synthetic_disclaimer": None,
        "items": [
            {
                "item_id": "h-syn-1",
                "split": "calibration",
                "source_kind": "human_scored_sample",
                "synthetic_label": None,
                "writer_group": "wg_hs_1",
                "prompt_group": "pg_hs_1",
                "skill": "writing",
                "task": "task2",
                "prompt": "Discuss urban tree canopies.",
                "answer": "[synthetic_input; not an accuracy measurement] Street trees cool summer pavements.",
                "human_labels": {
                    "overall": 6.0,
                    "criteria": {"TR": 6.0, "CC": 6.0, "LR": 6.0, "GRA": 6.0},
                },
                "self_reported_band": None,
            }
        ],
    }
    p_syn_contam = tmp_path / "syn_contam_human.json"
    p_syn_contam.write_text(json.dumps(m_syn_contam), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="synthetic"):
        load_and_validate_manifest(p_syn_contam)

    # 6. Empty human_labels (0 non-null bands) or wrong-task criterion code (TA on task2) rejected
    m_wrong_crit = {
        "manifest_version": "sw-bench-manifest-v1",
        "dataset_id": "reject-wrong-crit",
        "synthetic_disclaimer": None,
        "items": [
            {
                "item_id": "h-wc-1",
                "split": "calibration",
                "source_kind": "human_scored_sample",
                "label_provenance": "human_examiner_rated",
                "synthetic_label": None,
                "writer_group": "wg_wc_1",
                "prompt_group": "pg_wc_1",
                "skill": "writing",
                "task": "task2",
                "prompt": "Discuss community tool libraries.",
                "answer": "Neighborhood tool libraries reduce household equipment waste.",
                "human_labels": {
                    "overall": 6.5,
                    "criteria": {"TA": 6.5},
                },
                "self_reported_band": None,
            }
        ],
    }
    p_wc = tmp_path / "wrong_crit.json"
    p_wc.write_text(json.dumps(m_wrong_crit), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match=r"criterion|TA"):
        load_and_validate_manifest(p_wc)


@pytest.mark.unit
async def test_be12_025b_metrics_all_seven_criteria_signed_bias_abstention_100pct_stratified_splits_slices_and_cli_resilience(
    tmp_path: Path,
) -> None:
    from services.benchmark.cli import _cache_key
    from services.benchmark.metrics import (
        BenchmarkItemRecord,
        render_benchmark_markdown,
        summarize_benchmark_run,
    )
    from services.providers.base import ProviderRateLimitError

    # 1. Per-criterion (all 7: TR, TA, CC, LR, GRA, FC, P), per-task, per-split, signed_bias, and abstention_and_coverage
    records = [
        BenchmarkItemRecord(
            item_id="t2-scored-1",
            split="locked_test",
            source_kind="human_scored_sample",
            task="task2",
            execution_status="scored",
            cache_mode="live_rerun",
            quality="provisional",
            predicted_overall=7.0,
            predicted_criteria={"TR": 7.0, "CC": 6.5, "LR": 7.0, "GRA": 7.5},
            human_overall=6.5,
            human_criteria={"TR": 6.5, "CC": 6.5, "LR": 6.5, "GRA": 6.5},
            word_count=265,
            prompt_group="pg_libraries",
            slice_tag="l1_vi",
        ),
        BenchmarkItemRecord(
            item_id="t1-scored-2",
            split="locked_test",
            source_kind="human_scored_sample",
            task="task1",
            execution_status="scored",
            cache_mode="live_rerun",
            quality="provisional",
            predicted_overall=6.0,
            predicted_criteria={"TA": 5.5, "CC": 6.0, "LR": 6.0, "GRA": 6.5},
            human_overall=6.5,
            human_criteria={"TA": 6.5, "CC": 6.5, "LR": 6.0, "GRA": 6.5},
            word_count=175,
            prompt_group="pg_solar_table",
            slice_tag="l1_vi",
        ),
        BenchmarkItemRecord(
            item_id="sp-incomplete-3",
            split="locked_test",
            source_kind="human_scored_sample",
            task="speaking_full",
            execution_status="scored",
            cache_mode="live_rerun",
            quality="incomplete",
            predicted_overall=None,
            predicted_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.0, "P": None},
            human_overall=6.5,
            human_criteria={"FC": 6.0, "LR": 6.5, "GRA": 6.0, "P": 6.5},
            word_count=120,
            prompt_group="pg_commute_audio",
            slice_tag="l1_other",
        ),
        BenchmarkItemRecord(
            item_id="t2-cal-4",
            split="calibration",
            source_kind="human_scored_sample",
            task="task2",
            execution_status="scored",
            cache_mode="live_rerun",
            quality="needs_human_review",
            predicted_overall=None,
            predicted_criteria={"TR": None, "CC": None, "LR": None, "GRA": None},
            human_overall=7.0,
            human_criteria={"TR": 7.0, "CC": 7.0, "LR": 7.0, "GRA": 7.0},
            word_count=210,
            prompt_group="pg_cal_transit",
            slice_tag="l1_vi",
        ),
    ]
    summary = summarize_benchmark_run(records, dataset_id="unit-multi-crit-v1", dry_run=False)
    assert summary["harness_status"] == "ready"
    assert summary["accuracy_status"] == "measured"

    # Abstention & coverage: 4 total, 2 substantively scored (t2-scored-1, t1-scored-2), 2 abstained (incomplete + needs_human_review)
    ac = summary["abstention_and_coverage"]
    assert ac["total_items"] == 4
    assert ac["scored_items"] == 2
    assert ac["abstained_items"] == 2
    assert ac["coverage_rate"] == 0.5
    assert ac["abstention_rate"] == 0.5
    assert summary["operational"]["incomplete_rate"] == 0.25
    assert summary["operational"]["needs_human_review_rate"] == 0.25

    # Overall pairs: (7.0, 6.5) [+0.5] and (6.0, 6.5) [-0.5] -> MAE=0.5, exact=0.0, within_half_band=1.0, signed_bias=0.0
    ov = summary["overall_accuracy"]
    assert ov["paired_count"] == 2
    assert ov["denominator_human_labeled"] == 4
    assert ov["mae"] == 0.5
    assert ov["exact_agreement"] == 0.0
    assert ov["within_half_band_agreement"] == 1.0
    assert ov["signed_bias"] == 0.0

    # Stratified by_split isolates locked_test (denom=3, paired=2) from calibration (denom=1, paired=0)
    assert summary["stratified"]["by_split"]["locked_test"]["paired_count"] == 2
    assert summary["stratified"]["by_split"]["locked_test"]["denominator_human_labeled"] == 3
    assert summary["stratified"]["by_split"]["calibration"]["paired_count"] == 0
    assert summary["stratified"]["by_split"]["calibration"]["status"] == "not_measured"

    # All 7 criteria represented in by_criterion; P had predicted=None vs human=6.5 -> NEVER coerced to 0!
    by_crit = summary["stratified"]["by_criterion"]
    assert set(by_crit.keys()) == {"TR", "TA", "CC", "LR", "GRA", "FC", "P"}
    assert by_crit["TR"]["signed_bias"] == 0.5  # (7.0 - 6.5)
    assert by_crit["TA"]["signed_bias"] == -1.0  # (5.5 - 6.5)
    assert by_crit["FC"]["signed_bias"] == 0.5  # (6.5 - 6.0)
    assert by_crit["P"]["paired_count"] == 0  # P=None abstained, NOT treated as 0.0!
    assert by_crit["P"]["denominator_human_labeled"] == 1
    assert by_crit["P"]["status"] == "not_measured"

    # Subgroup / bias slices populated and rendered in Markdown
    assert "by_length_bucket" in summary["stratified"]["slices"]
    assert "by_prompt_group" in summary["stratified"]["slices"]
    md = render_benchmark_markdown(summary)
    assert "locked_test" in md
    assert "Signed Bias" in md

    # 2. 100% abstention run still pre-initializes by_task and by_band_bucket (never collapses to `{}`)
    abstained_only = summarize_benchmark_run([records[3]], dataset_id="unit-100pct-abstain", dry_run=False)
    assert abstained_only["abstention_and_coverage"]["abstention_rate"] == 1.0
    assert abstained_only["abstention_and_coverage"]["scored_items"] == 0
    assert "task2" in abstained_only["stratified"]["by_task"]
    assert abstained_only["stratified"]["by_task"]["task2"]["denominator_human_labeled"] == 1
    assert "high_7_0_to_9_0" in abstained_only["stratified"]["by_band_bucket"]

    # 3. Cache key distinguishes task & mode; CLI catches ProviderError per item; opt-in Task 1 fixture works
    item_t2 = {"item_id": "x1", "task": "task2", "mode": "daily", "prompt": "P", "answer": "A"}
    item_t1 = {"item_id": "x1", "task": "task1", "mode": "daily", "prompt": "P", "answer": "A"}
    item_adv = {"item_id": "x1", "task": "task2", "mode": "advanced", "prompt": "P", "answer": "A"}
    assert _cache_key(item_t2, "m1", is_fixture=True) != _cache_key(item_t1, "m1", is_fixture=True)
    assert _cache_key(item_t2, "m1", is_fixture=True) != _cache_key(item_adv, "m1", is_fixture=True)

    canonical_path = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"

    class _FlakyRateLimitExaminer:
        provider_id = "synthetic-rate-limit-probe"
        is_fixture = False
        model_family = "openai-oss"

        def __init__(self) -> None:
            self.calls = 0

        async def evaluate(self, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ProviderRateLimitError("groq", retry_after_seconds=12)
            return await DeterministicFixtureExaminer().evaluate(*args, **kwargs)

    flaky_res = await run_benchmark(canonical_path, examiner=_FlakyRateLimitExaminer())
    assert flaky_res["harness_status"] == "ready"
    assert flaky_res["accuracy_status"] == "not_measured"
    assert flaky_res["counts"]["scored_count"] == 2
    assert flaky_res["counts"]["skip_reasons"].get("provider_error:provider_rate_limited") == 1

    # Opt-in Task 1 local fixture run via sw-bench
    t1_manifest = {
        "manifest_version": "sw-bench-manifest-v1",
        "dataset_id": "sw-synthetic-task1-bench-v1",
        "synthetic_disclaimer": "synthetic_input; not an accuracy measurement",
        "items": [
            {
                "item_id": "syn-t1-gt-001",
                "split": "locked_test",
                "source_kind": "synthetic_input",
                "synthetic_label": "synthetic_input; not an accuracy measurement",
                "writer_group": "syn_t1_wg_A",
                "prompt_group": "syn_t1_pg_letter",
                "skill": "writing",
                "task": "task1",
                "prompt": "[synthetic_input; not an accuracy measurement] Write a letter to your landlord Mr. Pham requesting a repair to a leaking kitchen tap.",
                "answer": (
                    "[synthetic_input; not an accuracy measurement]\n"
                    "Dear Mr. Pham,\n"
                    "I am writing to report a persistent leak beneath the kitchen sink in Apartment 4B and to request "
                    "a plumber visit this week. Please let me know which morning suits your maintenance schedule.\n"
                    "Yours sincerely,\n"
                    "Minh"
                ),
                "human_labels": None,
                "self_reported_band": None,
            }
        ],
    }
    t1_path = tmp_path / "t1_bench.json"
    t1_path.write_text(json.dumps(t1_manifest), encoding="utf-8")

    # Default settings (ENABLE_WRITING_TASK1_LOCAL_VERTICAL=False) -> skipped as task_feature_gated
    t1_gated = await run_benchmark(t1_path, allow_fixture_examiner=True)
    assert t1_gated["counts"]["scored_count"] == 0
    assert t1_gated["counts"]["skip_reasons"] == {"task_feature_gated": 1}

    # Opt-in ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True + fixture -> scored, accuracy_status="not_measured"
    s_t1_opt = Settings(
        APP_ENV="test",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
    )
    t1_scored = await run_benchmark(t1_path, allow_fixture_examiner=True, settings=s_t1_opt)
    assert t1_scored["harness_status"] == "ready"
    assert t1_scored["accuracy_status"] == "not_measured"
    assert t1_scored["counts"]["scored_count"] == 1
    assert t1_scored["counts"]["fixture_simulation_count"] == 1


@pytest.mark.unit
def test_chal_12_c4_01_manifest_validator_rejects_nested_conflicting_and_uppercase_llm_provenance(
    tmp_path: Path,
) -> None:
    """CHAL-12-C4-01: `load_and_validate_manifest()` must normalize provenance case-insensitively
    and validate both `item.label_provenance` and `human_labels.label_provenance` independently,
    rejecting disguised nested `llm_generated`, uppercase `LLM_GENERATED`, conflicting provenances,
    and any `human_scored_sample` provenance outside `ALLOWED_HUMAN_LABEL_PROVENANCE`.
    """
    from services.benchmark.validator import ManifestValidationError, load_and_validate_manifest

    # 1. Disguised nested human_labels.label_provenance='llm_generated' under item.label_provenance='human_examiner_rated'
    disguised_nested = {
        "manifest_version": "sw-bench-manifest-v1",
        "dataset_id": "chal-c4-01-disguised-nested",
        "synthetic_disclaimer": None,
        "items": [
            {
                "item_id": "disg-1",
                "split": "locked_test",
                "source_kind": "human_scored_sample",
                "label_provenance": "human_examiner_rated",
                "synthetic_label": None,
                "writer_group": "wg_disg_1",
                "prompt_group": "pg_disg_1",
                "skill": "writing",
                "task": "task2",
                "prompt": "Discuss municipal composting mandates in high-density apartment districts.",
                "answer": "Municipal organic waste separation reduces landfill methane emissions when paired with weekly kerbside collection.",
                "human_labels": {
                    "label_provenance": "llm_generated",
                    "overall": 7.0,
                    "criteria": {"TR": 7.0, "CC": 7.0, "LR": 7.0, "GRA": 7.0},
                },
                "self_reported_band": None,
            }
        ],
    }
    p_nested = tmp_path / "chal_c4_nested.json"
    p_nested.write_text(json.dumps(disguised_nested), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match=r"provenance|forbidden|conflict"):
        load_and_validate_manifest(p_nested)

    # 2. Uppercase / mixed-case forbidden provenance on synthetic_input and human_scored_sample
    for bad_upper in ("LLM_GENERATED", "  Llm_Pseudo_Label  ", "SYNTHETIC_FIXTURE"):
        m_upper_syn = {
            "manifest_version": "sw-bench-manifest-v1",
            "dataset_id": "chal-c4-01-upper-syn",
            "synthetic_disclaimer": "synthetic_input; not an accuracy measurement",
            "items": [
                {
                    "item_id": "disg-upper-syn",
                    "split": "locked_test",
                    "source_kind": "synthetic_input",
                    "label_provenance": bad_upper,
                    "synthetic_label": "synthetic_input; not an accuracy measurement",
                    "writer_group": "wg_disg_2",
                    "prompt_group": "pg_disg_2",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": "[synthetic_input; not an accuracy measurement] Prompt.",
                    "answer": "[synthetic_input; not an accuracy measurement] Answer.",
                    "human_labels": None,
                    "self_reported_band": None,
                }
            ],
        }
        p_upper = tmp_path / f"chal_c4_upper_{bad_upper.strip().lower()}.json"
        p_upper.write_text(json.dumps(m_upper_syn), encoding="utf-8")
        with pytest.raises(ManifestValidationError, match=r"forbidden|provenance"):
            load_and_validate_manifest(p_upper)

    # 3. Conflicting outer vs inner human provenance -> rejected
    conflicting_human = json.loads(json.dumps(disguised_nested))
    conflicting_human["items"][0]["label_provenance"] = "human_examiner_rated"
    conflicting_human["items"][0]["human_labels"]["label_provenance"] = "blind_double_human_rated"
    p_conflict = tmp_path / "chal_c4_conflict.json"
    p_conflict.write_text(json.dumps(conflicting_human), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match=r"conflict|provenance"):
        load_and_validate_manifest(p_conflict)

    # 4. Unknown non-allowlisted nested human_labels.label_provenance -> rejected
    unknown_nested = json.loads(json.dumps(disguised_nested))
    unknown_nested["items"][0]["label_provenance"] = None
    unknown_nested["items"][0]["human_labels"]["label_provenance"] = "unverified_crowd_worker"
    p_unknown = tmp_path / "chal_c4_unknown.json"
    p_unknown.write_text(json.dumps(unknown_nested), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match=r"human_scored_sample|provenance"):
        load_and_validate_manifest(p_unknown)

    # 5. Consistent case-normalized verified human provenance -> accepted
    consistent_ok = json.loads(json.dumps(disguised_nested))
    consistent_ok["items"][0]["label_provenance"] = "HUMAN_EXAMINER_RATED"
    consistent_ok["items"][0]["human_labels"]["label_provenance"] = "human_examiner_rated"
    p_ok = tmp_path / "chal_c4_consistent_ok.json"
    p_ok.write_text(json.dumps(consistent_ok), encoding="utf-8")
    validated = load_and_validate_manifest(p_ok)
    assert len(validated["items"]) == 1


@pytest.mark.unit
def test_chal_12_p2_c4_01_case_insensitive_synthetic_marker_rejected_in_human_scored_sample_and_normalized_tokens(
    tmp_path: Path,
) -> None:
    """CHAL-12-P2-C4-01: `item_has_synthetic_marker()` and `_normalized_text_tokens()` must match
    `REQUIRED_SYNTHETIC_LABEL` case-insensitively so uppercase/mixed-case markers cannot contaminate
    `human_scored_sample` ground-truth accuracy runs or diverge answer fingerprints.
    """
    from services.benchmark.validator import (
        ManifestValidationError,
        _answer_fingerprint,
        item_has_synthetic_marker,
        load_and_validate_manifest,
    )

    variants = [
        ("SYNTHETIC_INPUT; NOT AN ACCURACY MEASUREMENT", "upper_manifest_and_text"),
        ("Synthetic_Input; Not An Accuracy Measurement", "mixed_case_marker"),
        ("SYNTHETIC_INPUT;   NOT AN ACCURACY MEASUREMENT", "upper_multispace_marker"),
    ]

    for marker_variant, tag in variants:
        manifest_doc = {
            "manifest_version": "sw-bench-manifest-v1",
            "dataset_id": f"chal-p2-c4-01-{tag}",
            "synthetic_disclaimer": marker_variant,
            "items": [
                {
                    "item_id": f"item-{tag}",
                    "split": "locked_test",
                    "source_kind": "human_scored_sample",
                    "label_provenance": "human_examiner_rated",
                    "synthetic_label": None,
                    "writer_group": "wg_p2_c4_1",
                    "prompt_group": "pg_p2_c4_1",
                    "skill": "writing",
                    "task": "task2",
                    "prompt": f"[{marker_variant}] Discuss urban rail corridors.",
                    "answer": f"[{marker_variant}] Public transit reduces urban congestion.",
                    "human_labels": {
                        "overall": 7.0,
                        "criteria": {"TR": 7.0, "CC": 7.0, "LR": 7.0, "GRA": 7.0},
                    },
                    "self_reported_band": None,
                }
            ],
        }
        assert item_has_synthetic_marker(manifest_doc, manifest_doc["items"][0]) is True

        # Also check item-only uppercase marker when manifest.synthetic_disclaimer is None
        item_only_doc = json.loads(json.dumps(manifest_doc))
        item_only_doc["synthetic_disclaimer"] = None
        assert item_has_synthetic_marker(item_only_doc, item_only_doc["items"][0]) is True

        m_path = tmp_path / f"{tag}.json"
        m_path.write_text(json.dumps(manifest_doc), encoding="utf-8")
        with pytest.raises(ManifestValidationError, match="synthetic"):
            load_and_validate_manifest(m_path)

        io_path = tmp_path / f"{tag}_item_only.json"
        io_path.write_text(json.dumps(item_only_doc), encoding="utf-8")
        with pytest.raises(ManifestValidationError, match="synthetic"):
            load_and_validate_manifest(io_path)

    fp_lower = _answer_fingerprint(
        "[synthetic_input; not an accuracy measurement] Public transit reduces urban congestion."
    )
    fp_upper = _answer_fingerprint(
        "[SYNTHETIC_INPUT; NOT AN ACCURACY MEASUREMENT] Public transit reduces urban congestion."
    )
    assert fp_lower == fp_upper
