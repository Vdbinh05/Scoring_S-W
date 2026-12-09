"""`sw-bench` CLI for manifest validation, dry-run / cached / `--no-cache` benchmark execution, and reporting.

Enforces (`BE-012`, `BE-013`, `BE-12-025`):
- Authoritative cloud provider resolution via `app.services.provider_policy` (never accessing learner BYOK vault keys).
- Triple gate on every cloud item: `(opt_in_cloud AND item_consent_cloud_text AND verified_free_only_provider_policy)`.
  Zero outbound calls by default (`--opt-in-cloud` defaults to `False`).
- Fixture honesty: `DeterministicFixtureExaminer` (`is_fixture=True`) records `cache_mode="fixture_simulation"`,
  `live_rerun_count=0`, and `accuracy_status="not_measured"` (`harness_status="ready"`) regardless of manifest metadata.
- Hard `--max-requests` budget counted at the adapter `evaluate()` dispatch boundary (including repairs).
- Per-item `ProviderError` resilience (`429`/`5xx`/policy errors recorded into structured skip reasons rather than crashing).
- Task & mode cache-key isolation + opt-in local fixture `task="task1"` support when `ENABLE_WRITING_TASK1_LOCAL_VERTICAL=true`.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
API_ROOT = REPO_ROOT / "apps" / "api"
for _p in (str(REPO_ROOT), str(API_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.config import Settings
from app.services.provider_policy import (
    CLOUD_PROVIDER_IDS,
    build_examiner_resolver,
    evaluate_provider_policy,
    first_cloud_policy_block_decision,
    list_ready_cloud_text_providers,
)

from services.benchmark.metrics import (
    BenchmarkItemRecord,
    render_benchmark_markdown,
    summarize_benchmark_run,
)
from services.benchmark.validator import (
    ManifestValidationError,
    extract_item_cloud_consent,
    item_has_synthetic_marker,
    load_and_validate_manifest,
)
from services.providers.base import (
    ExaminerPort,
    ProviderError,
    RawExaminerEvaluation,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import (
    execute_blind_task2_scoring,
    execute_blind_writing_scoring,
)
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import SafeBM25Retriever
from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION


class _BenchmarkRequestBudgetExceeded(Exception):
    """Raised when an adapter `evaluate()` call (including repair) would exceed `--max-requests`."""


class _BudgetedExaminerWrapper:
    """Enforces `--max-requests` across every `evaluate()` invocation (initial + repair) (`BE-013`)."""

    def __init__(self, inner: ExaminerPort, *, max_requests: int | None) -> None:
        self._inner = inner
        self._max_requests = max_requests
        self.calls_made = 0

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def is_fixture(self) -> bool:
        return bool(
            getattr(self._inner, "is_fixture", False)
            or isinstance(self._inner, DeterministicFixtureExaminer)
            or self._inner.provider_id == "deterministic-synthetic-stub"
        )

    @property
    def is_cloud(self) -> bool:
        return bool(
            not self.is_fixture
            and (
                self._inner.provider_id in CLOUD_PROVIDER_IDS
                or getattr(self._inner, "is_cloud", False)
            )
        )

    @property
    def model_family(self) -> str:
        return str(getattr(self._inner, "model_family", "unknown"))

    @property
    def model_id(self) -> str:
        return str(getattr(self._inner, "model_id", getattr(self._inner, "model", self._inner.provider_id)))

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        if self._max_requests is not None and self.calls_made >= self._max_requests:
            raise _BenchmarkRequestBudgetExceeded()
        self.calls_made += 1
        return await self._inner.evaluate(
            inp,
            consent_cloud_text=consent_cloud_text,
            examiner_role=examiner_role,
            repair_feedback=repair_feedback,
        )


def _cache_key(item: dict[str, Any], model_tag: str, *, is_fixture: bool) -> str:
    payload = json.dumps(
        {
            "item_id": item["item_id"],
            "task": str(item.get("task") or "task2"),
            "mode": str(item.get("mode") or "daily"),
            "prompt": item["prompt"],
            "answer": item["answer"],
            "rubric": RUBRIC_VERSION,
            "protocol": PROTOCOL_VERSION,
            "model": f"fixture:{model_tag}" if is_fixture else model_tag,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _resolve_benchmark_examiner(
    *,
    examiner: ExaminerPort | None,
    allow_fixture_examiner: bool,
    provider_id: str | None,
    opt_in_cloud: bool,
    settings: Settings | None,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[ExaminerPort | None, str]:
    """Resolve benchmark examiner via authoritative server provider policy (never learner BYOK vault)."""
    if examiner is not None:
        return examiner, ""

    if provider_id is not None:
        pid_norm = provider_id.strip()
        if pid_norm.lower().startswith("byok") or pid_norm == "azure-speech":
            return None, "byok_or_non_text_provider_disallowed"
        if pid_norm == "deterministic-synthetic-stub":
            if allow_fixture_examiner or (settings is not None and settings.enable_deterministic_fixture_examiner):
                return DeterministicFixtureExaminer(), ""
            return None, "fixture_examiner_not_enabled"

        cfg = settings if settings is not None else Settings()
        decision = evaluate_provider_policy(pid_norm, cfg)
        if decision.status != "ready":
            return None, decision.reason_code
        if decision.is_cloud and not opt_in_cloud:
            return None, "cloud_opt_in_required"
        resolver = build_examiner_resolver(cfg, transport=transport)
        return resolver(pid_norm, consent_cloud_text=True), ""

    if allow_fixture_examiner:
        return DeterministicFixtureExaminer(), ""

    cfg = settings if settings is not None else Settings()
    ready_cloud = list_ready_cloud_text_providers(cfg)
    if ready_cloud:
        if not opt_in_cloud:
            return None, "cloud_opt_in_required"
        resolver = build_examiner_resolver(cfg, transport=transport)
        return resolver(ready_cloud[0].provider_id, consent_cloud_text=True), ""

    blocked = first_cloud_policy_block_decision(cfg)
    if blocked is not None:
        return None, blocked.reason_code
    return None, "missing_credentials"


async def run_benchmark(
    manifest_path: Path,
    *,
    dry_run: bool = False,
    no_cache: bool = False,
    max_requests: int | None = None,
    cache_dir: Path | None = None,
    examiner: ExaminerPort | None = None,
    allow_fixture_examiner: bool = False,
    provider_id: str | None = None,
    opt_in_cloud: bool = False,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    cfg = settings if settings is not None else Settings()
    manifest = load_and_validate_manifest(
        manifest_path,
        allow_synthetic_fixture_probe=bool(allow_fixture_examiner),
    )
    dataset_id = str(manifest["dataset_id"])

    active_examiner: ExaminerPort | None = None
    provider_skip_reason = "missing_credentials"
    if not dry_run:
        active_examiner, provider_skip_reason = _resolve_benchmark_examiner(
            examiner=examiner,
            allow_fixture_examiner=allow_fixture_examiner,
            provider_id=provider_id,
            opt_in_cloud=opt_in_cloud,
            settings=cfg,
            transport=transport,
        )

    budgeted_examiner = (
        _BudgetedExaminerWrapper(active_examiner, max_requests=max_requests)
        if active_examiner is not None
        else None
    )
    examiner_is_fixture = bool(budgeted_examiner.is_fixture) if budgeted_examiner is not None else False
    task1_local_allowed = bool(examiner_is_fixture and cfg.enable_writing_task1_local_vertical)

    ds_ref = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(ds_ref) if ds_ref.exists() else None
    records: list[BenchmarkItemRecord] = []

    for item in manifest["items"]:
        item_id = str(item["item_id"])
        split = str(item["split"])
        source_kind = str(item["source_kind"])
        task = str(item["task"])
        mode = str(item.get("mode") or "daily")
        prompt_str = str(item["prompt"])
        answer_str = str(item["answer"])
        word_count = len(re.findall(r"\S+", answer_str))
        prompt_group = str(item["prompt_group"]) if item.get("prompt_group") else None
        slice_tag = str(item["slice_tag"]) if item.get("slice_tag") else None
        has_syn = item_has_synthetic_marker(manifest, item)

        hl = item.get("human_labels") if source_kind == "human_scored_sample" else None
        h_overall = float(hl["overall"]) if isinstance(hl, dict) and hl.get("overall") is not None else None
        h_criteria: dict[str, float | None] = {}
        if isinstance(hl, dict) and isinstance(hl.get("criteria"), dict):
            h_criteria = {
                k: (float(v) if v is not None else None)
                for k, v in hl["criteria"].items()
            }

        common_meta: dict[str, Any] = {
            "item_id": item_id,
            "split": split,
            "source_kind": source_kind,
            "task": task,
            "human_overall": h_overall,
            "human_criteria": h_criteria,
            "has_synthetic_marker": has_syn,
            "word_count": word_count,
            "prompt_group": prompt_group,
            "slice_tag": slice_tag,
        }

        if dry_run:
            records.append(BenchmarkItemRecord(execution_status="dry_run", **common_meta))
            continue

        if task == "task1":
            if not task1_local_allowed or mode != "daily":
                records.append(
                    BenchmarkItemRecord(
                        execution_status="skipped",
                        skip_reason="task_feature_gated",
                        **common_meta,
                    )
                )
                continue
        elif task != "task2":
            records.append(
                BenchmarkItemRecord(
                    execution_status="skipped",
                    skip_reason="task_feature_gated",
                    **common_meta,
                )
            )
            continue

        if budgeted_examiner is None:
            records.append(
                BenchmarkItemRecord(
                    execution_status="skipped",
                    skip_reason=provider_skip_reason or "missing_credentials",
                    **common_meta,
                )
            )
            continue

        if budgeted_examiner.is_cloud:
            if not opt_in_cloud:
                records.append(
                    BenchmarkItemRecord(
                        execution_status="skipped",
                        skip_reason="cloud_opt_in_required",
                        **common_meta,
                    )
                )
                continue
            if not extract_item_cloud_consent(item):
                records.append(
                    BenchmarkItemRecord(
                        execution_status="skipped",
                        skip_reason="item_cloud_consent_missing",
                        **common_meta,
                    )
                )
                continue
            effective_consent = True
        else:
            effective_consent = False

        ckey = _cache_key(item, budgeted_examiner.model_id, is_fixture=examiner_is_fixture)
        cache_file = (cache_dir / f"{ckey}.json") if cache_dir is not None else None

        if not no_cache and cache_file is not None and cache_file.exists():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            cached_is_fix = bool(cached.get("is_fixture", examiner_is_fixture))
            records.append(
                BenchmarkItemRecord(
                    execution_status="scored",
                    cache_mode="cache_hit",
                    quality=cached["quality"],
                    predicted_overall=cached["predicted_overall"],
                    predicted_criteria=cached["predicted_criteria"],
                    is_fixture=cached_is_fix,
                    **common_meta,
                )
            )
            continue

        if max_requests is not None and (max_requests <= 0 or budgeted_examiner.calls_made >= max_requests):
            records.append(
                BenchmarkItemRecord(
                    execution_status="skipped",
                    skip_reason="max_requests_budget_reached",
                    **common_meta,
                )
            )
            continue

        try:
            if task == "task1":
                res = await execute_blind_writing_scoring(
                    task="task1",
                    prompt=prompt_str,
                    answer=answer_str,
                    mode="daily",
                    locale="en",
                    consent_cloud_text=False,
                    primary_examiner=budgeted_examiner,
                    retriever=None,
                )
            else:
                res = await execute_blind_task2_scoring(
                    prompt=prompt_str,
                    answer=answer_str,
                    mode=mode,
                    locale="en",
                    consent_cloud_text=effective_consent,
                    primary_examiner=budgeted_examiner,
                    retriever=retriever,
                )
        except _BenchmarkRequestBudgetExceeded:
            records.append(
                BenchmarkItemRecord(
                    execution_status="skipped",
                    skip_reason="max_requests_budget_reached",
                    **common_meta,
                )
            )
            continue
        except ProviderError as exc:
            reason_tag = getattr(exc, "reason_code", None) or type(exc).__name__
            records.append(
                BenchmarkItemRecord(
                    execution_status="skipped",
                    skip_reason=f"provider_error:{reason_tag}",
                    **common_meta,
                )
            )
            continue

        p_overall = float(res.overall_estimate) if res.overall_estimate is not None else None
        p_crit = {
            c.code: (float(c.band) if c.band is not None else None)
            for c in res.criteria
        }
        if cache_file is not None:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {
                        "quality": res.quality,
                        "predicted_overall": p_overall,
                        "predicted_criteria": p_crit,
                        "is_fixture": examiner_is_fixture,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

        records.append(
            BenchmarkItemRecord(
                execution_status="scored",
                cache_mode="fixture_simulation" if examiner_is_fixture else "live_rerun",
                quality=res.quality,
                predicted_overall=p_overall,
                predicted_criteria=p_crit,
                is_fixture=examiner_is_fixture,
                **common_meta,
            )
        )

    return summarize_benchmark_run(
        records,
        dataset_id=dataset_id,
        dry_run=dry_run,
        examiner_is_fixture=examiner_is_fixture,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sw-bench", description="IELTS AI Lab Benchmark & Split-Leakage Runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate-manifest", help="Validate manifest schema, label honesty, and split leakage.")
    p_val.add_argument("manifest", type=Path)

    p_run = sub.add_parser("run", help="Execute benchmark run (supports --dry-run, --no-cache, --max-requests).")
    p_run.add_argument("manifest", type=Path)
    p_run.add_argument("--dry-run", action="store_true", help="Validate and summarize with 0 inference calls.")
    p_run.add_argument("--no-cache", action="store_true", help="Bypass cache for consistency / live rerun checks.")
    p_run.add_argument("--max-requests", type=int, default=None, help="Hard cap on adapter evaluate() calls.")
    p_run.add_argument("--cache-dir", type=Path, default=None, help="Optional directory for benchmark cache.")
    p_run.add_argument("--allow-fixture-examiner", action="store_true", help="Use deterministic local fixture examiner.")
    p_run.add_argument(
        "--provider",
        dest="provider_id",
        type=str,
        default=None,
        help="Server text provider ID resolved via free-only provider policy registry.",
    )
    p_run.add_argument(
        "--opt-in-cloud",
        action="store_true",
        help="Explicit run-level cloud inference opt-in (default False -> zero outbound calls).",
    )
    p_run.add_argument("--output-json", type=Path, default=None)
    p_run.add_argument("--output-md", type=Path, default=None)

    p_rep = sub.add_parser("report", help="Render Markdown report from an existing JSON benchmark summary.")
    p_rep.add_argument("summary_json", type=Path)
    p_rep.add_argument("--output-md", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "validate-manifest":
            manifest = load_and_validate_manifest(args.manifest)
            print(
                json.dumps(
                    {
                        "status": "PASS",
                        "dataset_id": manifest["dataset_id"],
                        "items_verified": len(manifest["items"]),
                    },
                    indent=2,
                )
            )
            return 0

        if args.cmd == "run":
            summary = asyncio.run(
                run_benchmark(
                    args.manifest,
                    dry_run=args.dry_run,
                    no_cache=args.no_cache,
                    max_requests=args.max_requests,
                    cache_dir=args.cache_dir,
                    allow_fixture_examiner=args.allow_fixture_examiner,
                    provider_id=args.provider_id,
                    opt_in_cloud=args.opt_in_cloud,
                )
            )
            if args.output_json:
                args.output_json.parent.mkdir(parents=True, exist_ok=True)
                args.output_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
            md = render_benchmark_markdown(summary)
            if args.output_md:
                args.output_md.parent.mkdir(parents=True, exist_ok=True)
                args.output_md.write_text(md, encoding="utf-8")
            print(json.dumps(summary, indent=2))
            return 0

        if args.cmd == "report":
            summary = json.loads(args.summary_json.read_text(encoding="utf-8"))
            md = render_benchmark_markdown(summary)
            if args.output_md:
                args.output_md.parent.mkdir(parents=True, exist_ok=True)
                args.output_md.write_text(md, encoding="utf-8")
            print(md)
            return 0
    except ManifestValidationError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
