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
