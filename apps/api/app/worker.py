"""Background transactional-outbox DB-polling assessment worker entrypoint (`python -m app.worker`)."""
from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable
from typing import Any

from app._paths import REPO_ROOT
from app.config import Settings, get_settings
from app.db.session import build_async_engine, build_session_factory
from app.main import build_examiner_resolver
from services.providers.base import ExaminerPort, ProviderPolicyError
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.quota.manager import QuotaManager
from services.scoring.retrieval import SafeBM25Retriever
from services.worker.runner import AssessmentWorker

logger = logging.getLogger("scoring_sw.worker")


def _infer_adapter_family(examiner: ExaminerPort) -> str:
    fam = getattr(examiner, "model_family", None)
    if isinstance(fam, str) and fam and fam not in {"unknown", "fixture"}:
        return fam
    from services.providers.base import infer_provider_model_family

    model = getattr(examiner, "model", None) or getattr(examiner, "model_id", None)
    resolved = infer_provider_model_family(
        model if isinstance(model, str) else None,
        provider_id=getattr(examiner, "provider_id", None),
        is_fixture=bool(getattr(examiner, "is_fixture", False)),
    )
    return "unknown" if resolved == "fixture" else resolved


def _build_fallback_dual_resolvers(
    cfg: Settings,
    *,
    breakers: CircuitBreakerRegistry,
) -> tuple[
    Callable[..., ExaminerPort],
    Callable[..., ExaminerPort | None],
    Callable[..., ExaminerPort | None],
]:
    """Fallback distinct-family resolver builder when `build_dual_examiner_resolvers` is not exported yet."""
    base_resolver = build_examiner_resolver(cfg, breakers=breakers)

    def _candidate_providers(consent_cloud_text: bool) -> list[str]:
        if not consent_cloud_text:
            return []
        ordered: list[str] = []
        if cfg.groq_api_key is not None:
            ordered.append("groq")
        if cfg.openrouter_api_key is not None and cfg.openrouter_model != "openrouter/free":
            ordered.append("openrouter")
        if cfg.gemini_api_key is not None and (
            cfg.gemini_tier.lower() != "free" or cfg.allow_training_tier_providers
        ):
            ordered.append("gemini")
        return ordered

    def _resolve_secondary(
        provider_id: str | None,
        *,
        consent_cloud_text: bool = False,
    ) -> ExaminerPort | None:
        primary_ex = base_resolver(provider_id, consent_cloud_text=consent_cloud_text)
        primary_fam = _infer_adapter_family(primary_ex)
        for cand_pid in _candidate_providers(consent_cloud_text):
            if cand_pid == getattr(primary_ex, "provider_id", None):
                continue
            cand_ex = base_resolver(cand_pid, consent_cloud_text=consent_cloud_text)
            cand_fam = _infer_adapter_family(cand_ex)
            if primary_fam != "unknown" and cand_fam != "unknown" and cand_fam != primary_fam:
                return cand_ex
        raise ProviderPolicyError(
            "dual_examiner",
            "dual_examiner_family_unavailable",
            "Dual-examiner scoring requires two configured providers from distinct verified model families.",
        )

    def _resolve_tie_breaker(
        provider_id: str | None,
        *,
        consent_cloud_text: bool = False,
    ) -> ExaminerPort | None:
        primary_ex = base_resolver(provider_id, consent_cloud_text=consent_cloud_text)
        secondary_ex = _resolve_secondary(provider_id, consent_cloud_text=consent_cloud_text)
        used_pids = {
            getattr(primary_ex, "provider_id", None),
            getattr(secondary_ex, "provider_id", None) if secondary_ex is not None else None,
        }
        used_fams = {
            _infer_adapter_family(primary_ex),
            _infer_adapter_family(secondary_ex) if secondary_ex is not None else "unknown",
        }
        for cand_pid in _candidate_providers(consent_cloud_text):
            if cand_pid in used_pids:
                continue
            cand_ex = base_resolver(cand_pid, consent_cloud_text=consent_cloud_text)
            cand_fam = _infer_adapter_family(cand_ex)
            if cand_fam != "unknown" and cand_fam not in used_fams:
                return cand_ex
        return None

    return base_resolver, _resolve_secondary, _resolve_tie_breaker


def _resolve_worker_examiner_resolvers(
    cfg: Settings,
) -> tuple[
    Callable[..., ExaminerPort],
    Callable[..., ExaminerPort | None] | None,
    Callable[..., ExaminerPort | None] | None,
]:
    breakers = CircuitBreakerRegistry()

    # Always wire shared mode-aware dual-family resolvers so `advanced` & `mock` enforce dual families
    # while `daily` honors `cfg.enable_dual_examiner` and single local fixture policy (`BE-RR-002`).
    dual_builder: Callable[..., Any] | None = None
    try:
        from app.main import build_dual_examiner_resolvers as _main_dual  # type: ignore[attr-defined]

        dual_builder = _main_dual
    except ImportError:
        try:
            from app.services.provider_policy import (  # type: ignore[attr-defined]
                build_dual_examiner_resolvers as _policy_dual,
            )

            dual_builder = _policy_dual
        except ImportError:
            dual_builder = None

    if dual_builder is not None:
        return dual_builder(cfg, breakers=breakers)
    if not cfg.enable_dual_examiner:
        return build_examiner_resolver(cfg, breakers=breakers), None, None
    return _build_fallback_dual_resolvers(cfg, breakers=breakers)


def satisfied_config_hold_reasons(cfg: Settings) -> tuple[str, ...]:
    """Return ONLY those `CONFIG_HOLD_REASONS` whose runtime capability is currently satisfied (`BE-12-010`),
    preventing unconfigured jobs from tight-loop waking while automatically unparking remediated holds.
    """
    from app.services.provider_policy import (
        has_distinct_dual_examiner_families,
        is_task2_daily_mode_ready,
        is_task2_mock_mode_ready,
    )

    satisfied: list[str] = []
    if is_task2_daily_mode_ready(cfg):
        satisfied.append("missing_credentials")
    if has_distinct_dual_examiner_families(cfg):
        satisfied.append("dual_examiner_family_unavailable")
    if is_task2_mock_mode_ready(cfg):
        satisfied.append("mock_calibration_unavailable")
    return tuple(satisfied)


def create_worker_from_settings(settings: Settings | None = None) -> tuple[AssessmentWorker, Any]:
    cfg = settings or get_settings()
    engine = build_async_engine(cfg.database_url)
    session_factory = build_session_factory(engine)
    dataset_path = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(dataset_path) if dataset_path.exists() else None
    quota_manager = QuotaManager(session_factory)
    primary_resolver, secondary_resolver, tie_breaker_resolver = _resolve_worker_examiner_resolvers(cfg)

    from app.services.provider_policy import is_task1_local_vertical_ready
    from services.byok.vault import ByokError, ByokVaultService, decode_master_key_b64
    from services.providers.cache import ScopedEvaluationCache
    from services.providers.speech_adapters import (
        AzurePronunciationAdapter,
        FakeWhisperAsrAdapter,
        GroqWhisperAsrAdapter,
    )
    from services.scoring.visual_grounding import (
        DeterministicVisualFixtureExtractor,
        GroqVisionExtractor,
    )

    shared_breakers = CircuitBreakerRegistry()
    eval_cache = ScopedEvaluationCache() if cfg.enable_scoped_eval_cache else None

    def _resolve_visual_extractor(claimed: Any) -> Any:
        if (
            cfg.groq_api_key is not None
            and (cfg.groq_free_tier_verified or cfg.allow_paid_providers)
            and cfg.groq_vision_model in cfg.groq_free_tier_model_allowlist
            and bool(getattr(claimed, "consent_cloud_image", False))
        ):
            return GroqVisionExtractor(
                api_key_getter=lambda: cfg.groq_api_key.get_secret_value() if cfg.groq_api_key else None,
                model=cfg.groq_vision_model,
                enforce_free_only=not cfg.allow_paid_providers,
                free_tier_verified=cfg.groq_free_tier_verified,
                free_tier_allowlist=cfg.groq_free_tier_model_allowlist,
                breakers=shared_breakers,
                quota_manager=quota_manager,
                quota_budget_limit=cfg.quota_budget_limit,
                quota_max_concurrent=cfg.quota_max_concurrent,
            )
        if cfg.enable_deterministic_fixture_examiner:
            return DeterministicVisualFixtureExtractor(enable_deterministic_fixture_examiner=True)
        return None

    def _resolve_asr_adapter(claimed: Any) -> Any:
        if (
            cfg.groq_api_key is not None
            and (cfg.groq_free_tier_verified or cfg.allow_paid_providers)
            and bool(getattr(claimed, "consent_cloud_audio", False))
        ):
            return GroqWhisperAsrAdapter(
                api_key_getter=lambda: cfg.groq_api_key.get_secret_value() if cfg.groq_api_key else None,
                model=cfg.groq_whisper_model,
                enforce_free_only=not cfg.allow_paid_providers,
                free_tier_verified=cfg.groq_free_tier_verified or cfg.allow_paid_providers,
                min_billed_seconds=cfg.groq_whisper_min_billed_seconds,
                breakers=shared_breakers,
            )
        if cfg.enable_deterministic_fixture_examiner:
            return FakeWhisperAsrAdapter()
        if cfg.groq_api_key is not None and not bool(getattr(claimed, "consent_cloud_audio", False)):
            raise ProviderPolicyError(
                "groq_whisper",
                "audio_consent_required",
                "Explicit cloud_audio consent is required before dispatching audio to Groq Whisper ASR.",
            )
        from services.providers.base import ProviderMissingCredentialsError

        raise ProviderMissingCredentialsError("groq_whisper")

    def _resolve_pa_adapter(_claimed: Any) -> Any:
        if cfg.byok_master_key_b64 is None:
            return None
        if cfg.enable_deterministic_fixture_examiner and cfg.groq_api_key is None:
            # In offline local fixture mode without live cloud keys, let runner use FakeAzurePronunciationAdapter
            return None
        try:
            mk_bytes = decode_master_key_b64(cfg.byok_master_key_b64.get_secret_value())
        except ByokError:
            return None
        return AzurePronunciationAdapter(
            vault=ByokVaultService(master_key_bytes=mk_bytes),
            session_factory=session_factory,
            require_verified_f0_tier=True,
            breakers=shared_breakers,
        )

    worker = AssessmentWorker(
        session_factory=session_factory,
        examiner_resolver=primary_resolver,
        secondary_examiner_resolver=secondary_resolver,
        tie_breaker_resolver=tie_breaker_resolver,
        retriever=retriever,
        calibration_version=cfg.calibration_version,
        quota_manager=quota_manager,
        quota_budget_limit=cfg.quota_budget_limit,
        quota_max_concurrent=cfg.quota_max_concurrent,
        lease_ttl_seconds=cfg.worker_lease_ttl_seconds,
        call_timeout_seconds=cfg.worker_call_timeout_seconds,
        enable_writing_task1_local_vertical=is_task1_local_vertical_ready(cfg),
        enable_deterministic_fixture_examiner=cfg.enable_deterministic_fixture_examiner,
        private_storage_dir=cfg.private_storage_dir,
        visual_extractor_resolver=_resolve_visual_extractor,
        chart_tesseract_path=cfg.chart_tesseract_path,
        chart_tessdata_dir=cfg.chart_tessdata_dir,
        asr_adapter_resolver=_resolve_asr_adapter,
        pa_adapter_resolver=_resolve_pa_adapter,
        min_billed_stt_seconds=cfg.groq_whisper_min_billed_seconds,
        eval_cache=eval_cache,
        enable_scoped_eval_cache=cfg.enable_scoped_eval_cache,
    )
    return worker, engine


async def _run_cli(
    once: bool,
    reconcile_only: bool,
    poll_seconds: float,
    release_config_holds: bool = False,
) -> None:
    cfg = get_settings()
    worker, engine = create_worker_from_settings(cfg)
    try:
        await worker.reconcile_stale_leases()
        if not reconcile_only or release_config_holds:
            satisfied = satisfied_config_hold_reasons(cfg)
            if satisfied:
                released = await worker.release_config_holds(reason_codes=satisfied)
                if released:
                    logger.info("Released %d satisfied config-held assessment job(s).", released)
        if reconcile_only or (release_config_holds and not once):
            return
        if once:
            while True:
                outcome = await worker.process_one()
                if not outcome.processed:
                    break
            return
        while True:
            try:
                await worker.reconcile_stale_leases()
                outcome = await worker.process_one()
                if not outcome.processed:
                    await asyncio.sleep(poll_seconds)
            except Exception as exc:
                logger.error("Worker iteration error isolated type=%s", type(exc).__name__)
                await asyncio.sleep(poll_seconds)
    finally:
        await engine.dispose()


def build_worker_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run IELTS AI Lab SQL transactional-outbox DB-polling assessment worker."
    )
    parser.add_argument("--once", action="store_true", help="Drain currently ready jobs and exit.")
    parser.add_argument("--reconcile-only", action="store_true", help="Reconcile expired leases and exit.")
    parser.add_argument(
        "--release-config-holds",
        action="store_true",
        help="Wake parked config-held jobs whose required credentials/capabilities are now satisfied.",
    )
    parser.add_argument("--poll-seconds", type=float, default=1.0, help="Idle sleep interval between outbox checks.")
    return parser


def main() -> None:
    parser = build_worker_arg_parser()
    args = parser.parse_args()
    asyncio.run(
        _run_cli(
            once=args.once,
            reconcile_only=args.reconcile_only,
            poll_seconds=args.poll_seconds,
            release_config_holds=args.release_config_holds,
        )
    )


if __name__ == "__main__":
    main()
