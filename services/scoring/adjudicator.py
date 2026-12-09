"""Dual-examiner blind adjudication without mechanical averaging (`BE-003`).

Rule (`#12` & `BE-003`):
- Compare independent blind evaluations `eval_a` and `eval_b`.
- Trigger adjudication whenever `|overall_a - overall_b| >= 0.5` OR ANY individual criterion
  (`TR`, `CC`, `LR`, `GRA`) differs by `|band_a - band_b| >= 0.5` (even when rounded overall matches).
- NEVER take a mechanical average of `eval_a` and `eval_b`.
- Invoke optional 3rd blind examiner (`tie_breaker`) if configured; adopt consensus ONLY when the 3rd
  examiner aligns within `< 0.5` on overall AND all 4 criteria with exactly one of the initial examiners.
- Otherwise transition cleanly to `needs_human_review` (`selected=None`, `overall_estimate=None`).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal

from services.providers.base import RawExaminerEvaluation
from services.scoring.invariants import (
    ScoringInvariantError,
    compute_task_overall_band,
    normalize_band_or_none,
)
from services.scoring.rubric import get_task_criteria_order

ADJUDICATION_DISAGREEMENT_THRESHOLD = Decimal("0.5")


@dataclass(slots=True, frozen=True)
class AdjudicationResult:
    selected: RawExaminerEvaluation | None
    needs_human_review: bool
    reason_code: str | None = None
    tie_breaker_eval: RawExaminerEvaluation | None = None
    consensus_candidates: tuple[RawExaminerEvaluation, ...] = ()


def _extract_bands(ev: RawExaminerEvaluation, *, task: str = "task2") -> dict[str, Decimal | None]:
    criteria_order = get_task_criteria_order(task)
    if len(ev.criteria) != len(criteria_order):
        raise ScoringInvariantError(f"Examiner evaluation criteria count does not match {task} rubric.")
    by_code: dict[str, Decimal | None] = {}
    for crit in ev.criteria:
        if crit.code in by_code or crit.code not in criteria_order:
            raise ScoringInvariantError(f"Unexpected or duplicate {task} criterion code: {crit.code!r}")
        by_code[crit.code] = normalize_band_or_none(crit.band)
    return {code: by_code.get(code) for code in criteria_order}


def _deltas(
    b1: dict[str, Decimal | None],
    b2: dict[str, Decimal | None],
    *,
    task: str = "task2",
) -> tuple[Decimal, Decimal] | None:
    criteria_order = get_task_criteria_order(task)
    o1 = compute_task_overall_band(task, b1)
    o2 = compute_task_overall_band(task, b2)
    if o1 is None or o2 is None:
        return None
    crit_deltas = [
        abs((b1[c] or Decimal("0")) - (b2[c] or Decimal("0")))
        for c in criteria_order
    ]
    return abs(o1 - o2), max(crit_deltas)


async def adjudicate_blind_evaluations(
    eval_a: RawExaminerEvaluation,
    eval_b: RawExaminerEvaluation,
    *,
    tie_breaker: Callable[[], Awaitable[RawExaminerEvaluation]] | None = None,
    task: str = "task2",
) -> AdjudicationResult:
    bands_a = _extract_bands(eval_a, task=task)
    bands_b = _extract_bands(eval_b, task=task)
    pair = _deltas(bands_a, bands_b, task=task)
    if pair is None:
        return AdjudicationResult(
            selected=None,
            needs_human_review=True,
            reason_code="incomplete_examiner_bands",
        )

    overall_delta, max_crit_delta = pair
    # Exact agreement required (< 0.5 delta on overall AND every individual criterion)
    if (
        overall_delta < ADJUDICATION_DISAGREEMENT_THRESHOLD
        and max_crit_delta < ADJUDICATION_DISAGREEMENT_THRESHOLD
    ):
        return AdjudicationResult(
            selected=eval_a,
            needs_human_review=False,
            consensus_candidates=(eval_a, eval_b),
        )

    # Disagreement (>= 0.5 on overall or any criterion): NEVER mechanically average A and B!
    if tie_breaker is not None:
        eval_c = await tie_breaker()
        bands_c = _extract_bands(eval_c, task=task)
        ca = _deltas(bands_c, bands_a, task=task)
        cb = _deltas(bands_c, bands_b, task=task)
        c_matches_a = (
            ca is not None
            and ca[0] < ADJUDICATION_DISAGREEMENT_THRESHOLD
            and ca[1] < ADJUDICATION_DISAGREEMENT_THRESHOLD
        )
        c_matches_b = (
            cb is not None
            and cb[0] < ADJUDICATION_DISAGREEMENT_THRESHOLD
            and cb[1] < ADJUDICATION_DISAGREEMENT_THRESHOLD
        )
        if c_matches_a and not c_matches_b:
            return AdjudicationResult(
                selected=eval_c,
                needs_human_review=False,
                tie_breaker_eval=eval_c,
                consensus_candidates=(eval_c, eval_a),
            )
        if c_matches_b and not c_matches_a:
            return AdjudicationResult(
                selected=eval_c,
                needs_human_review=False,
                tie_breaker_eval=eval_c,
                consensus_candidates=(eval_c, eval_b),
            )
        return AdjudicationResult(
            selected=None,
            needs_human_review=True,
            reason_code="examiner_disagreement_needs_human_review",
            tie_breaker_eval=eval_c,
        )

    return AdjudicationResult(
        selected=None,
        needs_human_review=True,
        reason_code="examiner_disagreement_needs_human_review",
    )
