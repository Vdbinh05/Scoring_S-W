"""Exact Decimal half-band arithmetic, nullability rules, and cross-field runtime invariants."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from services.scoring.rubric import (
    SPEAKING_CRITERIA_ORDER,
    TASK1_CRITERIA_ORDER,
    TASK2_CRITERIA_ORDER,
)

VALID_HALF_BANDS: frozenset[Decimal] = frozenset(
    Decimal(step) / Decimal(2) for step in range(2, 19)  # 1.0, 1.5, ..., 9.0 (never 0 / 0.0!)
)


class ScoringInvariantError(ValueError):
    pass


def normalize_band_or_none(value: Decimal | float | int | str | None) -> Decimal | None:
    """Validate and normalize a band score to exact `Decimal('X.Y')` in `[1.0, 9.0]` step `0.5`, or `None`.

    Explicitly rejects `0`, `0.0`, booleans, NaNs, infinities, and off-step decimals like `6.03`
    without rounding them into valid half-bands (`BE-005`, `nullable band != 0`).
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float, str)):
        raise ScoringInvariantError(f"Invalid band score type: {value!r}")
    if isinstance(value, str):
        raw_text = value.strip()
        if not raw_text:
            raise ScoringInvariantError("Empty string is not a valid band score.")
    else:
        raw_text = str(value)
    try:
        raw_dec = Decimal(raw_text)
        if not raw_dec.is_finite():
            raise ScoringInvariantError(f"Non-finite band score is forbidden: {value!r}")
        dec = raw_dec.quantize(Decimal("0.1"))
    except (InvalidOperation, ValueError) as exc:
        raise ScoringInvariantError(f"Invalid band score literal: {value!r}") from exc
    if dec != raw_dec or dec not in VALID_HALF_BANDS:
        raise ScoringInvariantError(
            f"Band score {raw_dec} outside valid exact half-band domain [1.0..9.0] step 0.5 (0 is forbidden; use None)."
        )
    return dec


def round_ielts_half_band(raw_mean: Decimal) -> Decimal:
    """Round exact arithmetic mean of positive bands to official half-band increment.

    Fractional `.25 -> .5`, `.75 -> +1.0`, `.125 -> .0`, `.625 -> .5`.
    Formula on positive Decimal: `int(mean * 2 + 0.5) / 2`.
    """
    if raw_mean < Decimal("1.0") or raw_mean > Decimal("9.0"):
        raise ScoringInvariantError(f"Mean {raw_mean} outside [1.0, 9.0].")
    half_steps = int((raw_mean * Decimal(2)) + Decimal("0.5"))
    result = (Decimal(half_steps) / Decimal(2)).quantize(Decimal("0.1"))
    if result not in VALID_HALF_BANDS:
        raise ScoringInvariantError(f"Rounded band {result} outside valid domain.")
    return result


def compute_task_overall_band(
    task: str,
    criteria_bands: dict[str, Decimal | None],
) -> Decimal | None:
    """Deterministically compute single-task `overall_estimate` from its 4 criteria.

    - Never synthesizes a 4-skill IELTS Overall Band Score.
    - If ANY required criterion is `None` or missing, returns `None` (never `0`).
    """
    expected_order = {
        "task2": TASK2_CRITERIA_ORDER,
        "task1": TASK1_CRITERIA_ORDER,
        "speaking_full": SPEAKING_CRITERIA_ORDER,
    }.get(task)
    if expected_order is None:
        raise ScoringInvariantError(f"Unsupported task for band calculation: {task!r}")

    if set(criteria_bands.keys()) != set(expected_order):
        raise ScoringInvariantError(
            f"Criteria mismatch for {task}: expected {expected_order}, got {tuple(criteria_bands.keys())}"
        )

    values: list[Decimal] = []
    for code in expected_order:
        band = normalize_band_or_none(criteria_bands[code])
        if band is None:
            return None
        values.append(band)

    mean = sum(values, start=Decimal("0")) / Decimal(len(values))
    return round_ielts_half_band(mean)


@dataclass(slots=True, frozen=True)
class LimitationNotice:
    code: str
    message: str
    message_vi: str | None


MANDATORY_SINGLE_TASK_LIMITATION = LimitationNotice(
    code="single_task_scope_only",
    message=(
        "overall_estimate reflects only this single Writing Task 2 submission and is NEVER "
        "an official 4-skill IELTS Overall Band Score."
    ),
    message_vi=(
        "overall_estimate chỉ ước lượng cho riêng bài Writing Task 2 này, tuyệt đối KHÔNG phải "
        "điểm IELTS Overall 4 kỹ năng."
    ),
)

MANDATORY_TASK1_SINGLE_TASK_LIMITATION = LimitationNotice(
    code="single_task_scope_only",
    message=(
        "overall_estimate reflects only this single Writing Task 1 submission and is NEVER "
        "an official 4-skill IELTS Overall Band Score or 1:2 combined Writing band."
    ),
    message_vi=(
        "overall_estimate chỉ ước lượng cho riêng bài Writing Task 1 này, tuyệt đối KHÔNG phải "
        "điểm IELTS Overall 4 kỹ năng hay điểm gộp Writing 1:2."
    ),
)


def build_single_task_limitation(task: str) -> LimitationNotice:
    if task == "task1":
        return MANDATORY_TASK1_SINGLE_TASK_LIMITATION
    if task == "speaking_full":
        return LimitationNotice(
            code="single_task_scope_only",
            message=(
                "overall_estimate reflects only this single Speaking assessment and is NEVER "
                "an official 4-skill IELTS Overall Band Score."
            ),
            message_vi=(
                "overall_estimate chỉ ước lượng cho riêng bài Speaking này, tuyệt đối KHÔNG phải "
                "điểm IELTS Overall 4 kỹ năng."
            ),
        )
    return MANDATORY_SINGLE_TASK_LIMITATION

PROVISIONAL_UNCALIBRATED_LIMITATION = LimitationNotice(
    code="uncalibrated_provisional_estimate",
    message="Provisional automated rubric estimate; not anchored to a human-calibrated cohort (versions.calibration is null).",
    message_vi="Điểm ước lượng tự động tạm thời (provisional), chưa hiệu chuẩn trên tập dữ liệu chấm chuẩn của giám khảo.",
)


def enforce_assessment_cross_field_invariants(
    *,
    task: str,
    quality: str,
    criteria_bands: dict[str, Decimal | None],
    calibration_version: str | None,
) -> Decimal | None:
    """Enforce cross-field runtime invariants (#10):
    1. `quality == 'calibrated'` is forbidden when `calibration_version is None`.
    2. If `quality in ('incomplete', 'needs_human_review')` or any criterion band is `None`, `overall_estimate` MUST be `None`.
    3. When all 4 criteria are present and `quality in ('provisional', 'calibrated')`, `overall_estimate` is computed deterministically.
    """
    if quality not in {"provisional", "calibrated", "incomplete", "needs_human_review"}:
        raise ScoringInvariantError(f"Invalid quality: {quality!r}")
    if quality == "calibrated" and not calibration_version:
        raise ScoringInvariantError("quality='calibrated' is forbidden when versions.calibration is null.")

    computed = compute_task_overall_band(task, criteria_bands)
    if quality in {"incomplete", "needs_human_review"}:
        return None
    if computed is None:
        raise ScoringInvariantError(
            f"quality={quality!r} requires all 4 criterion bands to be non-null; use 'incomplete' or 'needs_human_review'."
        )
    return computed
