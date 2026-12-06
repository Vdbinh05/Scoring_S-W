"""Dual-examiner blind adjudication without mechanical averaging.

Rule (`#12`):
- Compare independent blind evaluations `eval_a` and `eval_b`.
- If `|overall_a - overall_b| >= 0.5` or any criterion `|band_a - band_b| >= 1.0` (or conflicting evidence):
  - NEVER take a mechanical average of `eval_a` and `eval_b`.
  - Invoke optional 3rd blind examiner (`tie_breaker_fn`) if configured; adopt consensus only if the 3rd examiner
    aligns within `0.0` overall delta and `<= 0.5` max criterion delta with one of the initial examiners.
  - Otherwise transition cleanly to `needs_human_review` (`consensus=None`).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal

from services.providers.base import RawExaminerEvaluation
from services.scoring.invariants import (
    compute_task_overall_band,
    normalize_band_or_none,
)
from services.scoring.rubric import TASK2_CRITERIA_ORDER


@dataclass(slots=True, frozen=True)
class AdjudicationResult:
    selected: RawExaminerEvaluation | None
    needs_human_review: bool
    reason_code: str | None = None


def _extract_bands(ev: RawExaminerEvaluation) -> dict[str, Decimal | None]:
    by_code = {c.code: normalize_band_or_none(c.band) for c in ev.criteria}
    return {code: by_code.get(code) for code in TASK2_CRITERIA_ORDER}


def _deltas(
    b1: dict[str, Decimal | None],
    b2: dict[str, Decimal | None],
) -> tuple[Decimal, Decimal] | None:
    o1 = compute_task_overall_band("task2", b1)
    o2 = compute_task_overall_band("task2", b2)
    if o1 is None or o2 is None:
        return None
    crit_deltas = [
        abs((b1[c] or Decimal("0")) - (b2[c] or Decimal("0")))
        for c in TASK2_CRITERIA_ORDER
    ]
    return abs(o1 - o2), max(crit_deltas)


async def adjudicate_blind_evaluations(
    eval_a: RawExaminerEvaluation,
    eval_b: RawExaminerEvaluation,
    *,
    tie_breaker: Callable[[], Awaitable[RawExaminerEvaluation]] | None = None,
) -> AdjudicationResult:
    bands_a = _extract_bands(eval_a)
    bands_b = _extract_bands(eval_b)
    pair = _deltas(bands_a, bands_b)
    if pair is None:
        return AdjudicationResult(
            selected=None,
            needs_human_review=True,
            reason_code="incomplete_examiner_bands",
        )

    overall_delta, max_crit_delta = pair
    # Agreement within half-band tolerance and identical rounded task overall
    if overall_delta < Decimal("0.5") and max_crit_delta <= Decimal("0.5"):
        return AdjudicationResult(selected=eval_a, needs_human_review=False)

    # Disagreement detected: NEVER mechanically average A and B!
    if tie_breaker is not None:
        eval_c = await tie_breaker()
        bands_c = _extract_bands(eval_c)
        ca = _deltas(bands_c, bands_a)
        cb = _deltas(bands_c, bands_b)
        c_matches_a = ca is not None and ca[0] == Decimal("0.0") and ca[1] <= Decimal("0.5")
        c_matches_b = cb is not None and cb[0] == Decimal("0.0") and cb[1] <= Decimal("0.5")
        if c_matches_a and not c_matches_b:
            return AdjudicationResult(selected=eval_c, needs_human_review=False)
        if c_matches_b and not c_matches_a:
            return AdjudicationResult(selected=eval_c, needs_human_review=False)

    return AdjudicationResult(
        selected=None,
        needs_human_review=True,
        reason_code="examiner_disagreement_needs_human_review",
    )
