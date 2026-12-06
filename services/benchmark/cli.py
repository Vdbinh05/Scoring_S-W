"""`sw-bench` CLI for manifest validation, dry-run / cached / `--no-cache` benchmark execution, and reporting."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
API_ROOT = REPO_ROOT / "apps" / "api"
for _p in (str(REPO_ROOT), str(API_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from services.benchmark.metrics import (
    BenchmarkItemRecord,
    render_benchmark_markdown,
    summarize_benchmark_run,
)
from services.benchmark.validator import (
    ManifestValidationError,
    load_and_validate_manifest,
)
from services.providers.base import ExaminerPort
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import execute_blind_task2_scoring
from services.scoring.retrieval import SafeBM25Retriever
from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION


def _cache_key(item: dict[str, Any], model_tag: str) -> str:
    payload = json.dumps(
        {
            "item_id": item["item_id"],
            "prompt": item["prompt"],
            "answer": item["answer"],
            "rubric": RUBRIC_VERSION,
            "protocol": PROTOCOL_VERSION,
            "model": model_tag,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def run_benchmark(
    manifest_path: Path,
    *,
    dry_run: bool = False,
    no_cache: bool = False,
    max_requests: int | None = None,
    cache_dir: Path | None = None,
    examiner: ExaminerPort | None = None,
    allow_fixture_examiner: bool = False,
) -> dict[str, Any]:
    manifest = load_and_validate_manifest(manifest_path)
    dataset_id = str(manifest["dataset_id"])

    active_examiner: ExaminerPort | None = examiner
    if not dry_run and active_examiner is None and allow_fixture_examiner:
        active_examiner = DeterministicFixtureExaminer()

    ds_ref = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(ds_ref) if ds_ref.exists() else None
    records: list[BenchmarkItemRecord] = []
    live_calls_made = 0

    for item in manifest["items"]:
        item_id = str(item["item_id"])
        split = str(item["split"])
        source_kind = str(item["source_kind"])
        task = str(item["task"])
        hl = item.get("human_labels") if source_kind == "human_scored_sample" else None
        h_overall = float(hl["overall"]) if isinstance(hl, dict) and hl.get("overall") is not None else None
        h_criteria: dict[str, float | None] = {}
        if isinstance(hl, dict) and isinstance(hl.get("criteria"), dict):
            h_criteria = {
                k: (float(v) if v is not None else None)
                for k, v in hl["criteria"].items()
            }

        if dry_run:
            records.append(
                BenchmarkItemRecord(
                    item_id=item_id,
                    split=split,
                    source_kind=source_kind,
                    task=task,
                    execution_status="dry_run",
                    human_overall=h_overall,
                    human_criteria=h_criteria,
                )
            )
            continue

        if task != "task2":
            records.append(
                BenchmarkItemRecord(
                    item_id=item_id,
                    split=split,
                    source_kind=source_kind,
                    task=task,
                    execution_status="skipped",
                    skip_reason="task_feature_gated",
                    human_overall=h_overall,
                    human_criteria=h_criteria,
                )
            )
            continue

        if active_examiner is None:
            records.append(
                BenchmarkItemRecord(
                    item_id=item_id,
                    split=split,
                    source_kind=source_kind,
                    task=task,
                    execution_status="skipped",
                    skip_reason="missing_credentials",
                    human_overall=h_overall,
                    human_criteria=h_criteria,
                )
            )
            continue

        model_tag = getattr(active_examiner, "model_id", active_examiner.provider_id)
        ckey = _cache_key(item, str(model_tag))
        cache_file = (cache_dir / f"{ckey}.json") if cache_dir is not None else None

        if not no_cache and cache_file is not None and cache_file.exists():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            records.append(
                BenchmarkItemRecord(
                    item_id=item_id,
                    split=split,
                    source_kind=source_kind,
                    task=task,
                    execution_status="scored",
                    cache_mode="cache_hit",
                    quality=cached["quality"],
                    predicted_overall=cached["predicted_overall"],
                    predicted_criteria=cached["predicted_criteria"],
                    human_overall=h_overall,
                    human_criteria=h_criteria,
                )
            )
            continue

        if max_requests is not None and live_calls_made >= max_requests:
            records.append(
                BenchmarkItemRecord(
                    item_id=item_id,
                    split=split,
                    source_kind=source_kind,
                    task=task,
                    execution_status="skipped",
                    skip_reason="max_requests_budget_reached",
                    human_overall=h_overall,
                    human_criteria=h_criteria,
                )
            )
            continue

        live_calls_made += 1
        res = await execute_blind_task2_scoring(
            prompt=str(item["prompt"]),
            answer=str(item["answer"]),
            mode="daily",
            locale="en",
            consent_cloud_text=False,
            primary_examiner=active_examiner,
            retriever=retriever,
        )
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
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

        records.append(
            BenchmarkItemRecord(
                item_id=item_id,
                split=split,
                source_kind=source_kind,
                task=task,
                execution_status="scored",
                cache_mode="live_rerun",
                quality=res.quality,
                predicted_overall=p_overall,
                predicted_criteria=p_crit,
                human_overall=h_overall,
                human_criteria=h_criteria,
            )
        )

    return summarize_benchmark_run(records, dataset_id=dataset_id, dry_run=dry_run)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sw-bench", description="IELTS AI Lab Benchmark & Split-Leakage Runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate-manifest", help="Validate manifest schema, label honesty, and split leakage.")
    p_val.add_argument("manifest", type=Path)

    p_run = sub.add_parser("run", help="Execute benchmark run (supports --dry-run, --no-cache, --max-requests).")
    p_run.add_argument("manifest", type=Path)
    p_run.add_argument("--dry-run", action="store_true", help="Validate and summarize with 0 inference calls.")
    p_run.add_argument("--no-cache", action="store_true", help="Bypass cache for consistency / live rerun checks.")
    p_run.add_argument("--max-requests", type=int, default=None, help="Hard cap on inference calls.")
    p_run.add_argument("--cache-dir", type=Path, default=None, help="Optional directory for benchmark cache.")
    p_run.add_argument("--allow-fixture-examiner", action="store_true", help="Use deterministic local fixture examiner.")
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
