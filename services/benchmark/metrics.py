"""Benchmark evaluation metrics with strict zero-human-label and fixture honesty (`not_measured`).

Rules (`#20 B3`, `BE-012`, `BE-013`):
- Primary metric: Exact Agreement on IELTS half-band scale.
- Secondary metrics: Within 0.5, MAE, Signed Bias (`pred - human`), RMSE, QWK (over 17 half-band steps 1.0..9.0),
  `|error| >= 1.0` rate, Coverage/Abstention, `needs_human_review` rate, Wilson/SE 95% CI sample uncertainty,
  and stratification by `task`, `band` bucket, and `criterion` (NEVER deriving criterion labels from `overall`!).
- Per-criterion paired metrics (`BE-013`): use every valid human+predicted pair for that criterion even when
  `human_overall` is `None`, reporting `denominator_human_labeled` and `paired_count` accurately per block.
- Strict Honesty (`BE-012`): `synthetic_input`, `self_report`, `format_example`, AND any fixture simulation
  (`is_fixture=True` / `cache_mode="fixture_simulation"`) are NEVER counted toward `live_rerun_count` or production
  model accuracy metrics (`accuracy_status="not_measured"`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True, frozen=True)
class BenchmarkItemRecord:
    item_id: str
    split: str
    source_kind: str
    task: str
    execution_status: str  # "scored" | "skipped" | "dry_run"
    skip_reason: str | None = None
    cache_mode: str | None = None  # "cache_hit" | "live_rerun" | "fixture_simulation" | None
    quality: str | None = None
    predicted_overall: float | None = None
    predicted_criteria: dict[str, float | None] = field(default_factory=dict)
    human_overall: float | None = None
    human_criteria: dict[str, float | None] = field(default_factory=dict)
    is_fixture: bool = False


def _band_to_step_index(band: float) -> int:
    # Maps 1.0 -> 0, 1.5 -> 1, ..., 9.0 -> 16 (17 ordinal categories)
    idx = round((band - 1.0) * 2.0)
    if idx < 0 or idx > 16 or abs(1.0 + idx * 0.5 - band) > 1e-6:
        raise ValueError(f"Band {band} is not on [1.0..9.0] step 0.5 scale.")
    return idx


def wilson_interval_95(successes: int, total: int) -> tuple[float, float] | None:
    if total <= 0:
        return None
    z = 1.959963984540054
    phat = successes / total
    denom = 1.0 + (z * z) / total
    center = (phat + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((phat * (1.0 - phat) + (z * z) / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def mean_se_interval_95(values: list[float]) -> tuple[float, float] | None:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    se = math.sqrt(var / n)
    margin = 1.959963984540054 * se
    return (round(mean - margin, 4), round(mean + margin, 4))


def compute_quadratic_weighted_kappa(pairs: list[tuple[float, float]]) -> float | None:
    """Compute Quadratic Weighted Kappa over the 17 discrete half-band steps `[1.0..9.0]`."""
    n = len(pairs)
    if n < 2:
        return None
    k = 17
    obs = [[0.0] * k for _ in range(k)]
    hist_human = [0.0] * k
    hist_pred = [0.0] * k

    for pred, human in pairs:
        pi = _band_to_step_index(pred)
        hi = _band_to_step_index(human)
        obs[hi][pi] += 1.0
        hist_human[hi] += 1.0
        hist_pred[pi] += 1.0

    num = 0.0
    den = 0.0
    denom_scale = float((k - 1) ** 2)
    for i in range(k):
        for j in range(k):
            w = ((i - j) ** 2) / denom_scale
            exp_ij = (hist_human[i] * hist_pred[j]) / float(n)
            num += w * obs[i][j]
            den += w * exp_ij

    if den <= 1e-12:
        return None
    return round(1.0 - (num / den), 4)


def compute_paired_accuracy_block(
    pairs: list[tuple[float, float]],
    *,
    denominator_human_labeled: int | None = None,
) -> dict[str, Any]:
    """Compute agreement and error metrics for `(predicted, human)` pairs.

    Returns `status="not_measured"` and `None` metrics whenever `len(pairs) == 0`.
    """
    n = len(pairs)
    denom = denominator_human_labeled if denominator_human_labeled is not None else n
    if n == 0:
        return {
            "status": "not_measured",
            "paired_count": 0,
            "denominator_human_labeled": denom,
            "exact_agreement": None,
            "exact_agreement_ci95": None,
            "within_0_5": None,
            "within_0_5_ci95": None,
            "mae": None,
            "mae_ci95": None,
            "signed_bias": None,
            "rmse": None,
            "qwk": None,
            "large_error_rate_ge_1_0": None,
        }

    exact_hits = sum(1 for p, h in pairs if abs(p - h) < 1e-9)
    within_half_hits = sum(1 for p, h in pairs if abs(p - h) <= 0.5 + 1e-9)
    large_err_hits = sum(1 for p, h in pairs if abs(p - h) >= 1.0 - 1e-9)
    abs_errors = [abs(p - h) for p, h in pairs]
    signed_errors = [p - h for p, h in pairs]
    sq_errors = [(p - h) ** 2 for p, h in pairs]

    return {
        "status": "measured",
        "paired_count": n,
        "denominator_human_labeled": denom,
        "exact_agreement": round(exact_hits / n, 4),
        "exact_agreement_ci95": wilson_interval_95(exact_hits, n),
        "within_0_5": round(within_half_hits / n, 4),
        "within_0_5_ci95": wilson_interval_95(within_half_hits, n),
        "mae": round(sum(abs_errors) / n, 4),
        "mae_ci95": mean_se_interval_95(abs_errors),
        "signed_bias": round(sum(signed_errors) / n, 4),
        "rmse": round(math.sqrt(sum(sq_errors) / n), 4),
        "qwk": compute_quadratic_weighted_kappa(pairs),
        "large_error_rate_ge_1_0": round(large_err_hits / n, 4),
    }


def _band_stratum(human_band: float) -> str:
    if human_band <= 4.5:
        return "low_1_0_to_4_5"
    if human_band <= 6.5:
        return "mid_5_0_to_6_5"
    return "high_7_0_to_9_0"


def _is_fixture_record(record: BenchmarkItemRecord, *, examiner_is_fixture: bool) -> bool:
    return bool(examiner_is_fixture or record.is_fixture or record.cache_mode == "fixture_simulation")


def _has_any_human_label(record: BenchmarkItemRecord) -> bool:
    return record.source_kind == "human_scored_sample" and (
        record.human_overall is not None or any(v is not None for v in record.human_criteria.values())
    )


def summarize_benchmark_run(
    records: list[BenchmarkItemRecord],
    *,
    dataset_id: str,
    dry_run: bool,
    examiner_is_fixture: bool = False,
) -> dict[str, Any]:
    total = len(records)
    scored_records = [r for r in records if r.execution_status == "scored"]
    skipped_records = [r for r in records if r.execution_status == "skipped"]

    skip_reasons: dict[str, int] = {}
    for r in skipped_records:
        key = r.skip_reason or "unspecified"
        skip_reasons[key] = skip_reasons.get(key, 0) + 1

    cache_hits = sum(1 for r in scored_records if r.cache_mode == "cache_hit")
    fixture_simulations = sum(
        1
        for r in scored_records
        if r.cache_mode == "fixture_simulation" or (r.is_fixture and r.cache_mode != "cache_hit")
    )
    live_reruns = sum(
        1
        for r in scored_records
        if r.cache_mode == "live_rerun" and not _is_fixture_record(r, examiner_is_fixture=examiner_is_fixture)
    )

    # Coverage / abstention / needs_human_review over attempted (`scored`) items
    if scored_records:
        with_band = sum(1 for r in scored_records if r.predicted_overall is not None)
        nhr_count = sum(1 for r in scored_records if r.quality == "needs_human_review")
        coverage_rate: float | None = round(with_band / len(scored_records), 4)
        abstention_rate: float | None = round(1.0 - (with_band / len(scored_records)), 4)
        nhr_rate: float | None = round(nhr_count / len(scored_records), 4)
    else:
        coverage_rate = None
        abstention_rate = None
        nhr_rate = None

    # STRICT HONESTY: ONLY `source_kind == 'human_scored_sample'` with explicit human labels counts,
    # and fixture simulations NEVER produce measured model accuracy (`BE-012`).
    human_labeled_records = [r for r in records if _has_any_human_label(r)]
    synthetic_or_non_human_count = sum(1 for r in records if r.source_kind != "human_scored_sample")

    eligible_human_records = [
        r for r in human_labeled_records if not _is_fixture_record(r, examiner_is_fixture=examiner_is_fixture)
    ]

    overall_denom = sum(1 for r in eligible_human_records if r.human_overall is not None)
    overall_pairs: list[tuple[float, float]] = [
        (r.predicted_overall, r.human_overall)
        for r in eligible_human_records
        if r.execution_status == "scored" and r.predicted_overall is not None and r.human_overall is not None
    ]
    overall_metrics = compute_paired_accuracy_block(
        overall_pairs,
        denominator_human_labeled=overall_denom,
    )

    # Stratification: task, human band bucket, and explicit criterion labels (independent of human_overall! BE-013)
    by_task: dict[str, list[tuple[float, float]]] = {}
    by_task_denom: dict[str, int] = {}
    by_band_bucket: dict[str, list[tuple[float, float]]] = {}
    by_band_denom: dict[str, int] = {}
    by_criterion: dict[str, list[tuple[float, float]]] = {}
    by_criterion_denom: dict[str, int] = {}

    for r in eligible_human_records:
        if r.human_overall is not None:
            by_task_denom[r.task] = by_task_denom.get(r.task, 0) + 1
            bucket = _band_stratum(r.human_overall)
            by_band_denom[bucket] = by_band_denom.get(bucket, 0) + 1
            if r.execution_status == "scored" and r.predicted_overall is not None:
                by_task.setdefault(r.task, []).append((r.predicted_overall, r.human_overall))
                by_band_bucket.setdefault(bucket, []).append((r.predicted_overall, r.human_overall))

        for crit_code, h_val in r.human_criteria.items():
            if h_val is not None:
                by_criterion_denom[crit_code] = by_criterion_denom.get(crit_code, 0) + 1
                by_criterion.setdefault(crit_code, [])
                if r.execution_status == "scored":
                    p_val = r.predicted_criteria.get(crit_code)
                    if p_val is not None:
                        by_criterion[crit_code].append((p_val, h_val))

    labeled_human_count = len(human_labeled_records)
    has_measured_pairs = len(overall_pairs) > 0 or any(len(v) > 0 for v in by_criterion.values())
    all_scored_are_fixture = examiner_is_fixture or (
        len(scored_records) > 0
        and all(_is_fixture_record(r, examiner_is_fixture=examiner_is_fixture) for r in scored_records)
    )
    accuracy_status = (
        "not_measured"
        if (all_scored_are_fixture or labeled_human_count == 0 or not has_measured_pairs)
        else "measured"
    )

    return {
        "dataset_id": dataset_id,
        "dry_run": dry_run,
        "accuracy_status": accuracy_status,
        "counts": {
            "total_items": total,
            "labeled_human_count": labeled_human_count,
            "non_human_excluded_from_accuracy_count": synthetic_or_non_human_count,
            "scored_count": len(scored_records),
            "skipped_count": len(skipped_records),
            "skip_reasons": skip_reasons,
            "cache_hit_count": cache_hits,
            "live_rerun_count": live_reruns,
            "fixture_simulation_count": fixture_simulations,
        },
        "operational": {
            "coverage_rate": coverage_rate,
            "abstention_rate": abstention_rate,
            "needs_human_review_rate": nhr_rate,
        },
        "overall_accuracy": overall_metrics,
        "stratified": {
            "by_task": {
                k: compute_paired_accuracy_block(v, denominator_human_labeled=by_task_denom.get(k, len(v)))
                for k, v in sorted(by_task.items())
            },
            "by_band_bucket": {
                k: compute_paired_accuracy_block(v, denominator_human_labeled=by_band_denom.get(k, len(v)))
                for k, v in sorted(by_band_bucket.items())
            },
            "by_criterion": {
                k: compute_paired_accuracy_block(v, denominator_human_labeled=by_criterion_denom.get(k, len(v)))
                for k, v in sorted(by_criterion.items())
            },
        },
    }


def render_benchmark_markdown(summary: dict[str, Any]) -> str:
    counts = summary["counts"]
    ov = summary["overall_accuracy"]
    op = summary["operational"]

    def _fmt(val: Any) -> str:
        return "not_measured" if val is None else str(val)

    lines = [
        f"# Benchmark Report — `{summary['dataset_id']}`",
        "",
        f"- **Dry Run**: `{summary['dry_run']}`",
        f"- **Accuracy Status**: **`{summary['accuracy_status']}`**",
        f"- **Total Items**: `{counts['total_items']}`",
        f"- **Labeled Human Count**: `{counts['labeled_human_count']}` (non-human/synthetic excluded from accuracy: `{counts['non_human_excluded_from_accuracy_count']}`)",
        f"- **Scored / Skipped**: `{counts['scored_count']}` / `{counts['skipped_count']}` (`{counts['skip_reasons']}`)",
        f"- **Cache Hits vs Live Reruns vs Fixture**: `cache_hit={counts['cache_hit_count']}` | `live_rerun={counts['live_rerun_count']}` | `fixture_simulation={counts.get('fixture_simulation_count', 0)}`",
        "",
        "## Operational Coverage",
        f"- Coverage Rate: `{_fmt(op['coverage_rate'])}`",
        f"- Abstention Rate: `{_fmt(op['abstention_rate'])}`",
        f"- `needs_human_review` Rate: `{_fmt(op['needs_human_review_rate'])}`",
        "",
        "## Primary & Secondary Agreement Metrics (Human-Scored Cohort Only)",
        f"- **Exact Agreement (Primary)**: `{_fmt(ov['exact_agreement'])}` (95% CI: `{_fmt(ov['exact_agreement_ci95'])}`)",
        f"- Within 0.5 Band: `{_fmt(ov['within_0_5'])}` (95% CI: `{_fmt(ov['within_0_5_ci95'])}`)",
        f"- MAE: `{_fmt(ov['mae'])}` (95% CI: `{_fmt(ov['mae_ci95'])}`)",
        f"- Signed Bias (`pred - human`): `{_fmt(ov['signed_bias'])}`",
        f"- RMSE: `{_fmt(ov['rmse'])}`",
        f"- QWK: `{_fmt(ov['qwk'])}`",
        f"- `|error| >= 1.0` Rate: `{_fmt(ov['large_error_rate_ge_1_0'])}`",
        "",
    ]
    return "\n".join(lines)
