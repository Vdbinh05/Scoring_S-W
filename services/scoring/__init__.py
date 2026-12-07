"""Scoring package exports (PEP 562 lazy imports to guarantee zero circular import order sensitivity)."""
from __future__ import annotations

from typing import Any

__all__ = [
    "ADJUDICATION_DISAGREEMENT_THRESHOLD",
    "PROTOCOL_VERSION",
    "RUBRIC_SOURCE_IDS",
    "RUBRIC_VERSION",
    "SOURCES_VERIFIED_DATE",
    "TASK2_CLEAN_ROOM_RUBRIC",
    "TASK2_CRITERIA_ORDER",
    "VALID_HALF_BANDS",
    "VERIFIED_CALIBRATION_ARTIFACTS",
    "AdjudicationResult",
    "BlindScoringInput",
    "CalibrationArtifactEntry",
    "CalibrationGateDecision",
    "LimitationNotice",
    "LockedDatasetSplitError",
    "MaterializedAssessmentResult",
    "ReferenceGuidanceHit",
    "SafeBM25Retriever",
    "ScoringInvariantError",
    "ValidatedCriterionResult",
    "adjudicate_blind_evaluations",
    "are_independent_model_families",
    "build_isolated_examiner_messages",
    "compute_task_overall_band",
    "enforce_assessment_cross_field_invariants",
    "evaluate_calibration_gate",
    "execute_blind_task2_scoring",
    "has_verified_mock_calibration",
    "is_fixture_model",
    "is_verified_reported_model_id",
    "normalize_band_or_none",
    "resolve_model_family",
    "round_ielts_half_band",
    "verify_calibration_gate",
]

_MODULE_MAP: dict[str, str] = {
    "ADJUDICATION_DISAGREEMENT_THRESHOLD": "services.scoring.adjudicator",
    "AdjudicationResult": "services.scoring.adjudicator",
    "adjudicate_blind_evaluations": "services.scoring.adjudicator",
    "VERIFIED_CALIBRATION_ARTIFACTS": "services.scoring.calibration",
    "CalibrationArtifactEntry": "services.scoring.calibration",
    "CalibrationGateDecision": "services.scoring.calibration",
    "are_independent_model_families": "services.scoring.calibration",
    "evaluate_calibration_gate": "services.scoring.calibration",
    "has_verified_mock_calibration": "services.scoring.calibration",
    "is_fixture_model": "services.scoring.calibration",
    "is_verified_reported_model_id": "services.scoring.calibration",
    "resolve_model_family": "services.scoring.calibration",
    "verify_calibration_gate": "services.scoring.calibration",
    "MaterializedAssessmentResult": "services.scoring.engine",
    "ValidatedCriterionResult": "services.scoring.engine",
    "execute_blind_task2_scoring": "services.scoring.engine",
    "LimitationNotice": "services.scoring.invariants",
    "ScoringInvariantError": "services.scoring.invariants",
    "VALID_HALF_BANDS": "services.scoring.invariants",
    "compute_task_overall_band": "services.scoring.invariants",
    "enforce_assessment_cross_field_invariants": "services.scoring.invariants",
    "normalize_band_or_none": "services.scoring.invariants",
    "round_ielts_half_band": "services.scoring.invariants",
    "BlindScoringInput": "services.scoring.prompts",
    "build_isolated_examiner_messages": "services.scoring.prompts",
    "LockedDatasetSplitError": "services.scoring.retrieval",
    "ReferenceGuidanceHit": "services.scoring.retrieval",
    "SafeBM25Retriever": "services.scoring.retrieval",
    "PROTOCOL_VERSION": "services.scoring.rubric",
    "RUBRIC_SOURCE_IDS": "services.scoring.rubric",
    "RUBRIC_VERSION": "services.scoring.rubric",
    "SOURCES_VERIFIED_DATE": "services.scoring.rubric",
    "TASK2_CLEAN_ROOM_RUBRIC": "services.scoring.rubric",
    "TASK2_CRITERIA_ORDER": "services.scoring.rubric",
}


def __getattr__(name: str) -> Any:
    mod_name = _MODULE_MAP.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(mod_name)
    return getattr(mod, name)
