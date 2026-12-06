"""Background outbox & ARQ-compatible assessment worker entrypoint (`python -m app.worker`)."""
from __future__ import annotations

import argparse
import asyncio
from typing import Any

from app._paths import REPO_ROOT
from app.config import Settings, get_settings
from app.db.session import build_async_engine, build_session_factory
from app.main import build_examiner_resolver
from services.scoring.retrieval import SafeBM25Retriever
from services.worker.runner import AssessmentWorker


def create_worker_from_settings(settings: Settings | None = None) -> tuple[AssessmentWorker, Any]:
    cfg = settings or get_settings()
    engine = build_async_engine(cfg.database_url)
    session_factory = build_session_factory(engine)
    dataset_path = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(dataset_path) if dataset_path.exists() else None
    resolver = build_examiner_resolver(cfg)
    secondary = resolver if cfg.enable_dual_examiner else None
    worker = AssessmentWorker(
        session_factory=session_factory,
        examiner_resolver=resolver,
        secondary_examiner_resolver=secondary,
        retriever=retriever,
        calibration_version=cfg.calibration_version,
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
            await worker.reconcile_stale_leases()
            outcome = await worker.process_one()
            if not outcome.processed:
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
