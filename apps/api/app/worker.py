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
    model = str(getattr(examiner, "model", "") or getattr(examiner, "model_id", "")).lower()
    if not model or model == "openrouter/free" or "synthetic-stub" in model:
        return "unknown"
    if "llama" in model:
        return "meta-llama"
    if "gpt-oss" in model or "openai/" in model:
        return "openai-oss"
    if "gemini" in model or "gemma" in model or "google/" in model:
        return "google"
    if "nemotron" in model or "nvidia/" in model:
        return "nvidia-nemotron"
    if "lfm" in model or "liquid/" in model:
        return "liquid"
    if "ernie" in model or "baidu/" in model:
        return "baidu"
    return "unknown"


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


def create_worker_from_settings(settings: Settings | None = None) -> tuple[AssessmentWorker, Any]:
    cfg = settings or get_settings()
    engine = build_async_engine(cfg.database_url)
    session_factory = build_session_factory(engine)
    dataset_path = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(dataset_path) if dataset_path.exists() else None
    quota_manager = QuotaManager(session_factory)
    primary_resolver, secondary_resolver, tie_breaker_resolver = _resolve_worker_examiner_resolvers(cfg)

    worker = AssessmentWorker(
        session_factory=session_factory,
        examiner_resolver=primary_resolver,
        secondary_examiner_resolver=secondary_resolver,
        tie_breaker_resolver=tie_breaker_resolver,
        retriever=retriever,
        calibration_version=cfg.calibration_version,
        quota_manager=quota_manager,
    )
    return worker, engine


async def _run_cli(once: bool, reconcile_only: bool, poll_seconds: float) -> None:
    worker, engine = create_worker_from_settings()
    try:
        await worker.reconcile_stale_leases()
        if reconcile_only:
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Run IELTS AI Lab background assessment worker.")
    parser.add_argument("--once", action="store_true", help="Drain currently ready jobs and exit.")
    parser.add_argument("--reconcile-only", action="store_true", help="Reconcile expired leases and exit.")
    parser.add_argument("--poll-seconds", type=float, default=1.0, help="Idle sleep interval between outbox checks.")
    args = parser.parse_args()
    asyncio.run(_run_cli(once=args.once, reconcile_only=args.reconcile_only, poll_seconds=args.poll_seconds))


if __name__ == "__main__":
    main()
