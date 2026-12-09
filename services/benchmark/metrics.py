"""Benchmark evaluation metrics with strict zero-human-label, anti-pseudo-label, and fixture honesty (`not_measured`).

Rules (`#20 B3`, `BE-012`, `BE-013`, `BE-12-025`):
- Primary metric: Exact Agreement on IELTS half-band scale.
- Secondary metrics: Within 0.5 (`within_0_5` / `within_half_band_agreement`), MAE, Signed Bias (`mean(pred - human)`),
  RMSE, QWK (over 17 half-band steps 1.0..9.0), `|error| >= 1.0` rate, Wilson/SE 95% CI sample uncertainty,
  and explicit `abstention_and_coverage` (`total_items`, `scored_items`, `abstained_items` where `quality` is
  `incomplete`/`needs_human_review` or band is `None`, `coverage_rate`, never coercing `None` to `0`!).
- Stratification by `split`, `task`, `band_bucket`, all 7 `criterion` codes (`TR, TA, CC, LR, GRA, FC, P` — NEVER
  deriving criterion labels from `overall`!), and subgroup/bias slices (`by_length_bucket`, `by_prompt_group`,
  `by_metadata_slice`).
- Strict Honesty (`BE-012`): `--dry-run`, `synthetic_input`, `self_report`, `format_example`, synthetic-contaminated
  records, AND any fixture simulation (`is_fixture=True` / `cache_mode="fixture_simulation"`) NEVER produce measured
  model accuracy (`accuracy_status="not_measured"`, `harness_status="ready"`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

ALL_SEVEN_CRITERIA_ORDER: tuple[str, ...] = ("TR", "TA", "CC", "LR", "GRA", "FC", "P")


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
    has_synthetic_marker: bool = False
    word_count: int | None = None
    prompt_group: str | None = None
    slice_tag: str | None = None


def _band_to_step_index(band: float) -> int:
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
    Never coerces `None` predictions into `0`.
    """
    n = len(pairs)
    denom = denominator_human_labeled if denominator_human_labeled is not None else n
    abstained_labeled = max(0, denom - n)
    pair_cov = round(n / denom, 4) if denom > 0 else None
    pair_abs = round(abstained_labeled / denom, 4) if denom > 0 else None

    if n == 0:
        return {
            "status": "not_measured",
            "paired_count": 0,
            "denominator_human_labeled": denom,
            "abstained_human_labeled_count": abstained_labeled,
            "coverage_rate": pair_cov,
            "abstention_rate": pair_abs,
            "exact_agreement": None,
            "exact_agreement_ci95": None,
            "within_0_5": None,
            "within_half_band_agreement": None,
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
    within_half_rate = round(within_half_hits / n, 4)

    return {
        "status": "measured",
        "paired_count": n,
        "denominator_human_labeled": denom,
        "abstained_human_labeled_count": abstained_labeled,
        "coverage_rate": pair_cov,
        "abstention_rate": pair_abs,
        "exact_agreement": round(exact_hits / n, 4),
        "exact_agreement_ci95": wilson_interval_95(exact_hits, n),
        "within_0_5": within_half_rate,
        "within_half_band_agreement": within_half_rate,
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


def _length_bucket(word_count: int) -> str:
    if word_count < 150:
        return "short_lt_150w"
    if word_count < 250:
        return "medium_150_to_249w"
    return "long_ge_250w"


def _is_fixture_record(record: BenchmarkItemRecord, *, examiner_is_fixture: bool) -> bool:
    return bool(examiner_is_fixture or record.is_fixture or record.cache_mode == "fixture_simulation")


def _is_abstained_scored_record(record: BenchmarkItemRecord) -> bool:
    return bool(
        record.quality in {"incomplete", "needs_human_review"}
        or record.predicted_overall is None
    )


def _has_any_human_label(record: BenchmarkItemRecord) -> bool:
    return (
        record.source_kind == "human_scored_sample"
        and not record.has_synthetic_marker
        and (record.human_overall is not None or any(v is not None for v in record.human_criteria.values()))
    )


def _compute_slice_diagnostic(
    slice_records: list[BenchmarkItemRecord],
    *,
    examiner_is_fixture: bool,
) -> dict[str, Any]:
    attempted = [r for r in slice_records if r.execution_status == "scored"]
    abstained = sum(1 for r in attempted if _is_abstained_scored_record(r))
    substantive = len(attempted) - abstained
    abs_rate = round(abstained / len(attempted), 4) if attempted else None

    eligible = [
        r
        for r in slice_records
        if _has_any_human_label(r) and not _is_fixture_record(r, examiner_is_fixture=examiner_is_fixture)
    ]
    denom = sum(1 for r in eligible if r.human_overall is not None)
    pairs = [
        (r.predicted_overall, r.human_overall)
        for r in eligible
        if r.execution_status == "scored"
        and not _is_abstained_scored_record(r)
        and r.predicted_overall is not None
        and r.human_overall is not None
    ]
    acc = compute_paired_accuracy_block(pairs, denominator_human_labeled=denom)
    return {
        "total_items": len(slice_records),
        "attempted_items": len(attempted),
        "scored_items": substantive,
        "abstained_items": abstained,
        "operational_abstention_rate": abs_rate,
        **acc,
    }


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

    # Abstention & coverage over attempted (`scored`) items; never coerce None / incomplete / needs_human_review to 0!
    attempted_count = len(scored_records)
    abstained_count = sum(1 for r in scored_records if _is_abstained_scored_record(r))
    substantive_scored_count = attempted_count - abstained_count
    incomplete_count = sum(1 for r in scored_records if r.quality == "incomplete")
    nhr_count = sum(1 for r in scored_records if r.quality == "needs_human_review")

    if attempted_count > 0:
        coverage_rate: float | None = round(substantive_scored_count / attempted_count, 4)
        abstention_rate: float | None = round(abstained_count / attempted_count, 4)
        incomplete_rate: float | None = round(incomplete_count / attempted_count, 4)
        nhr_rate: float | None = round(nhr_count / attempted_count, 4)
    else:
        coverage_rate = None
        abstention_rate = None
        incomplete_rate = None
        nhr_rate = None

    human_labeled_records = [r for r in records if _has_any_human_label(r)]
    synthetic_or_non_human_count = total - len(human_labeled_records)

    eligible_human_records = [
        r for r in human_labeled_records if not _is_fixture_record(r, examiner_is_fixture=examiner_is_fixture)
    ]

    overall_denom = sum(1 for r in eligible_human_records if r.human_overall is not None)
    overall_pairs: list[tuple[float, float]] = [
        (r.predicted_overall, r.human_overall)
        for r in eligible_human_records
        if r.execution_status == "scored"
        and not _is_abstained_scored_record(r)
        and r.predicted_overall is not None
        and r.human_overall is not None
    ]
    overall_metrics = compute_paired_accuracy_block(
        overall_pairs,
        denominator_human_labeled=overall_denom,
    )

    locked_eligible = [r for r in eligible_human_records if r.split in {"locked_test", "test"}]
    locked_denom = sum(1 for r in locked_eligible if r.human_overall is not None)
    locked_pairs: list[tuple[float, float]] = [
        (r.predicted_overall, r.human_overall)
        for r in locked_eligible
        if r.execution_status == "scored"
        and not _is_abstained_scored_record(r)
        and r.predicted_overall is not None
        and r.human_overall is not None
    ]
    locked_test_metrics = compute_paired_accuracy_block(
        locked_pairs,
        denominator_human_labeled=locked_denom,
    )

    # Stratification: split, task, human band bucket, and explicit criterion labels (`BE-013`, `BE-12-025`)
    by_split_records: dict[str, list[BenchmarkItemRecord]] = {}
    for r in records:
        by_split_records.setdefault(r.split, []).append(r)

    by_task: dict[str, list[tuple[float, float]]] = {}
    by_task_denom: dict[str, int] = {}
    by_band_bucket: dict[str, list[tuple[float, float]]] = {}
    by_band_denom: dict[str, int] = {}
    by_criterion: dict[str, list[tuple[float, float]]] = {}
    by_criterion_denom: dict[str, int] = {}

    for r in eligible_human_records:
        if r.human_overall is not None:
            # Pre-initialize task and band-bucket keys BEFORE checking predicted_overall so 100% abstention runs
            # report denominator & abstention_rate=1.0 rather than collapsing to `{}`!
            by_task.setdefault(r.task, [])
            by_task_denom[r.task] = by_task_denom.get(r.task, 0) + 1
            bucket = _band_stratum(r.human_overall)
            by_band_bucket.setdefault(bucket, [])
            by_band_denom[bucket] = by_band_denom.get(bucket, 0) + 1
            if (
                r.execution_status == "scored"
                and not _is_abstained_scored_record(r)
                and r.predicted_overall is not None
            ):
                by_task[r.task].append((r.predicted_overall, r.human_overall))
                by_band_bucket[bucket].append((r.predicted_overall, r.human_overall))

        for crit_code, h_val in r.human_criteria.items():
            if h_val is not None:
                by_criterion_denom[crit_code] = by_criterion_denom.get(crit_code, 0) + 1
                by_criterion.setdefault(crit_code, [])
                if r.execution_status == "scored":
                    p_val = r.predicted_criteria.get(crit_code)
                    if p_val is not None:
                        by_criterion[crit_code].append((p_val, h_val))

    # Deterministic subgroup / bias slice diagnostics
    by_length_records: dict[str, list[BenchmarkItemRecord]] = {}
    by_prompt_records: dict[str, list[BenchmarkItemRecord]] = {}
    by_meta_slice_records: dict[str, list[BenchmarkItemRecord]] = {}
    for r in records:
        if r.word_count is not None:
            by_length_records.setdefault(_length_bucket(r.word_count), []).append(r)
        if r.prompt_group:
            by_prompt_records.setdefault(r.prompt_group, []).append(r)
        if r.slice_tag:
            by_meta_slice_records.setdefault(r.slice_tag, []).append(r)

    labeled_human_count = len(human_labeled_records)
    has_measured_pairs = len(overall_pairs) > 0 or any(len(v) > 0 for v in by_criterion.values())
    all_scored_are_fixture = examiner_is_fixture or (
        len(scored_records) > 0
        and all(_is_fixture_record(r, examiner_is_fixture=examiner_is_fixture) for r in scored_records)
    )
    accuracy_status = (
        "not_measured"
        if (dry_run or all_scored_are_fixture or labeled_human_count == 0 or not has_measured_pairs)
        else "measured"
    )

    ordered_crit_keys = [c for c in ALL_SEVEN_CRITERIA_ORDER if c in by_criterion] + sorted(
        c for c in by_criterion if c not in ALL_SEVEN_CRITERIA_ORDER
    )

    return {
        "harness_status": "ready",
        "dataset_id": dataset_id,
        "dry_run": dry_run,
        "accuracy_status": accuracy_status,
        "counts": {
            "total_items": total,
            "labeled_human_count": labeled_human_count,
            "non_human_excluded_from_accuracy_count": synthetic_or_non_human_count,
            "scored_count": attempted_count,
            "skipped_count": len(skipped_records),
            "skip_reasons": skip_reasons,
            "cache_hit_count": cache_hits,
            "live_rerun_count": live_reruns,
            "fixture_simulation_count": fixture_simulations,
        },
        "abstention_and_coverage": {
            "total_items": total,
            "attempted_items": attempted_count,
            "scored_items": substantive_scored_count,
            "abstained_items": abstained_count,
            "incomplete_items": incomplete_count,
            "needs_human_review_items": nhr_count,
            "coverage_rate": coverage_rate,
            "abstention_rate": abstention_rate,
        },
        "operational": {
            "coverage_rate": coverage_rate,
            "abstention_rate": abstention_rate,
            "incomplete_rate": incomplete_rate,
            "needs_human_review_rate": nhr_rate,
        },
        "overall_accuracy": overall_metrics,
        "locked_test_accuracy": locked_test_metrics,
        "stratified": {
            "by_split": {
                k: _compute_slice_diagnostic(v, examiner_is_fixture=examiner_is_fixture)
                for k, v in sorted(by_split_records.items())
            },
            "by_task": {
                k: compute_paired_accuracy_block(v, denominator_human_labeled=by_task_denom.get(k, len(v)))
                for k, v in sorted(by_task.items())
            },
            "by_band_bucket": {
                k: compute_paired_accuracy_block(v, denominator_human_labeled=by_band_denom.get(k, len(v)))
                for k, v in sorted(by_band_bucket.items())
            },
            "by_criterion": {
                k: compute_paired_accuracy_block(
                    by_criterion[k],
                    denominator_human_labeled=by_criterion_denom.get(k, len(by_criterion[k])),
                )
                for k in ordered_crit_keys
            },
            "slices": {
                "by_length_bucket": {
                    k: _compute_slice_diagnostic(v, examiner_is_fixture=examiner_is_fixture)
                    for k, v in sorted(by_length_records.items())
                },
                "by_prompt_group": {
                    k: _compute_slice_diagnostic(v, examiner_is_fixture=examiner_is_fixture)
                    for k, v in sorted(by_prompt_records.items())
                },
                "by_metadata_slice": {
                    k: _compute_slice_diagnostic(v, examiner_is_fixture=examiner_is_fixture)
                    for k, v in sorted(by_meta_slice_records.items())
                },
            },
        },
    }


def render_benchmark_markdown(summary: dict[str, Any]) -> str:
    counts = summary["counts"]
    ov = summary["overall_accuracy"]
    op = summary["operational"]
    ac = summary.get("abstention_and_coverage", {})
    strat = summary.get("stratified", {})

    def _fmt(val: Any) -> str:
        return "not_measured" if val is None else str(val)

    def _append_block_table(lines_out: list[str], title: str, blocks: dict[str, dict[str, Any]]) -> None:
        if not blocks:
            return
        lines_out.extend(
            [
                f"### {title}",
                "",
                "| Stratum | Status | Paired / Labeled | Coverage | Exact | Within 0.5 | MAE | Signed Bias | QWK |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for key, blk in blocks.items():
            lines_out.append(
                f"| `{key}` | `{blk.get('status', 'not_measured')}` | "
                f"`{blk.get('paired_count', 0)}/{blk.get('denominator_human_labeled', 0)}` | "
                f"`{_fmt(blk.get('coverage_rate'))}` | "
                f"`{_fmt(blk.get('exact_agreement'))}` | "
                f"`{_fmt(blk.get('within_half_band_agreement', blk.get('within_0_5')))}` | "
                f"`{_fmt(blk.get('mae'))}` | "
                f"`{_fmt(blk.get('signed_bias'))}` | "
                f"`{_fmt(blk.get('qwk'))}` |"
            )
        lines_out.append("")

    lines = [
        f"# Benchmark Report — `{summary['dataset_id']}`",
        "",
        f"- **Harness Status**: `{summary.get('harness_status', 'ready')}`",
        f"- **Dry Run**: `{summary['dry_run']}`",
        f"- **Accuracy Status**: **`{summary['accuracy_status']}`**",
        f"- **Total Items**: `{counts['total_items']}`",
        f"- **Labeled Human Count**: `{counts['labeled_human_count']}` (non-human/synthetic excluded from accuracy: `{counts['non_human_excluded_from_accuracy_count']}`)",
        f"- **Attempted / Substantively Scored / Abstained / Skipped**: `{counts['scored_count']}` / `{ac.get('scored_items', counts['scored_count'])}` / `{ac.get('abstained_items', 0)}` / `{counts['skipped_count']}` (`{counts['skip_reasons']}`)",
        f"- **Cache Hits vs Live Reruns vs Fixture**: `cache_hit={counts['cache_hit_count']}` | `live_rerun={counts['live_rerun_count']}` | `fixture_simulation={counts.get('fixture_simulation_count', 0)}`",
        "",
        "## Operational Abstention & Coverage",
        f"- Coverage Rate: `{_fmt(op['coverage_rate'])}`",
        f"- Abstention Rate: `{_fmt(op['abstention_rate'])}`",
        f"- `incomplete` Rate: `{_fmt(op.get('incomplete_rate'))}`",
        f"- `needs_human_review` Rate: `{_fmt(op['needs_human_review_rate'])}`",
        "",
        "## Primary & Secondary Agreement Metrics (Human-Scored Cohort Only)",
        f"- **Exact Agreement (Primary)**: `{_fmt(ov['exact_agreement'])}` (95% CI: `{_fmt(ov['exact_agreement_ci95'])}`)",
        f"- Within 0.5 Band (`within_half_band_agreement`): `{_fmt(ov.get('within_half_band_agreement', ov['within_0_5']))}` (95% CI: `{_fmt(ov['within_0_5_ci95'])}`)",
        f"- MAE: `{_fmt(ov['mae'])}` (95% CI: `{_fmt(ov['mae_ci95'])}`)",
        f"- Signed Bias (`pred - human`): `{_fmt(ov['signed_bias'])}`",
        f"- RMSE: `{_fmt(ov['rmse'])}`",
        f"- QWK: `{_fmt(ov['qwk'])}`",
        f"- `|error| >= 1.0` Rate: `{_fmt(ov['large_error_rate_ge_1_0'])}`",
        "",
    ]

    _append_block_table(lines, "Stratified by Split (`locked_test` Isolation)", strat.get("by_split", {}))
    _append_block_table(lines, "Stratified by Task", strat.get("by_task", {}))
    _append_block_table(lines, "Stratified by Criterion", strat.get("by_criterion", {}))
    _append_block_table(lines, "Stratified by Human Band Bucket", strat.get("by_band_bucket", {}))

    slices = strat.get("slices", {})
    if isinstance(slices, dict):
        _append_block_table(lines, "Bias Slice — Length Bucket", slices.get("by_length_bucket", {}))
        _append_block_table(lines, "Bias Slice — Prompt Group", slices.get("by_prompt_group", {}))
        _append_block_table(lines, "Bias Slice — Metadata Cohort", slices.get("by_metadata_slice", {}))

    return "\n".join(lines)
