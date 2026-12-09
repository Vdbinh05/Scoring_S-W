"""TDD remediation & regression suite for Scoring Integrity findings `BE-001` through `BE-005`.

All data in this file is synthetic (`synthetic_input; not an accuracy measurement`),
makes zero network calls, and never mutates global `DATABASE_URL`.
"""
from __future__ import annotations

import hashlib
import unicodedata
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from tests.conftest import authenticate_client

from services.providers.base import (
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.adjudicator import adjudicate_blind_evaluations
from services.scoring.engine import execute_blind_task2_scoring
from services.scoring.invariants import ScoringInvariantError, normalize_band_or_none
from services.scoring.prompts import BlindScoringInput
from services.scoring.rubric import (
    PROTOCOL_VERSION,
    RUBRIC_VERSION,
    TASK2_CRITERIA_ORDER,
)
from services.verifier.text_verifier import (
    CandidateTextEvidence,
    verify_text_evidence_batch,
)
from services.worker.runner import AssessmentWorker

DISCLAIMER = "synthetic_input; not an accuracy measurement"
SYNTHETIC_PROMPT = f"[{DISCLAIMER}] Discuss whether public transit funding outweighs highway expansion."
SYNTHETIC_ANSWER = (
    f"Note: {DISCLAIMER}.\r\n"
    + unicodedata.normalize(
        "NFD",
        "Đầu tư giao thông công cộng tạo đồng thuận xã hội 🌍 và giảm ùn tắc bền vững. ",
    )
    + "Public transit connects commuters reliably across growing metropolitan corridors."
)


class ScriptedNonFixtureExaminer:
    """In-memory test double implementing `ExaminerPort` for non-fixture model provenance tests."""

    def __init__(
        self,
        *,
        provider_id: str,
        responses: list[RawExaminerEvaluation],
        model: str | None = None,
        is_fixture: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self._responses = list(responses)
        if model is not None:
            self.model = model
        self.is_fixture = is_fixture
        self.seen_inputs: list[tuple[BlindScoringInput, str, str | None]] = []

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        self.seen_inputs.append((inp, examiner_role, repair_feedback))
        if not self._responses:
            raise AssertionError("ScriptedNonFixtureExaminer exhausted scripted responses.")
        return self._responses.pop(0)


def _valid_quote_evidence(
    answer: str = SYNTHETIC_ANSWER,
    *,
    ev_id: str = "ev-tr-1",
    criterion: str = "TR",
    needle: str = "Public transit connects commuters",
) -> RawEvidenceItem:
    start = answer.index(needle)
    return RawEvidenceItem(
        id=ev_id,
        criterion=criterion,
        quote=needle,
        start=start,
        end=start + len(needle),
        comment="Verbatim synthetic evidence span.",
    )


def _make_eval(
    model_id: str,
    bands: tuple[Decimal | float | int | str, ...] = (6.0, 6.0, 6.0, 6.0),
    *,
    evidence: list[RawEvidenceItem] | None = None,
    rationale: str = "Consistent rubric-aligned synthetic rationale.",
) -> RawExaminerEvaluation:
    ev_list = [_valid_quote_evidence()] if evidence is None else evidence
    return RawExaminerEvaluation(
        model_id=model_id,
        criteria=[
            RawCriterionScore(code=code, band=band, rationale=f"{rationale} ({code})")
            for code, band in zip(TASK2_CRITERIA_ORDER, bands, strict=True)
        ],
        evidence=ev_list,
    )


# ==============================================================================
# BE-001 (H1) — Authoritative Calibration Gate & Mock Withholding
# ==============================================================================
@pytest.mark.unit
def test_be001_calibration_gate_closed_by_default_and_blocks_fixtures() -> None:
    from services.scoring import (
        VERIFIED_CALIBRATION_ARTIFACTS,
        CalibrationArtifactEntry,
        evaluate_calibration_gate,
        has_verified_mock_calibration,
        is_fixture_model,
        verify_calibration_gate,
    )

    # Repo currently has 0 verified human calibration artifacts -> gate MUST be closed
    assert len(VERIFIED_CALIBRATION_ARTIFACTS) == 0
    assert has_verified_mock_calibration(None) is False
    assert has_verified_mock_calibration("") is False
    assert has_verified_mock_calibration("synthetic-unverified-version") is False
    assert (
        verify_calibration_gate(
            "synthetic-unverified-version",
            "groq:llama-3.3-70b-versatile",
            RUBRIC_VERSION,
            PROTOCOL_VERSION,
        )
        is False
    )

    # Fixture models are ALWAYS detected and barred from calibration
    assert is_fixture_model("deterministic-synthetic-stub-v1") is True
    assert is_fixture_model("any-model", provider_id="deterministic-synthetic-stub") is True
    assert is_fixture_model("groq:llama-3.3-70b-versatile", is_fixture=True) is True
    assert is_fixture_model("groq:llama-3.3-70b-versatile") is False

    sha = hashlib.sha256(b"verified-cohort-manifest").hexdigest()
    valid_entry = CalibrationArtifactEntry(
        calibration_version="cal-task2-2026-v1",
        allowed_model_ids=frozenset({"groq:llama-3.3-70b-versatile", "gemini:gemini-3.8-flash"}),
        rubric_version=RUBRIC_VERSION,
        protocol_version=PROTOCOL_VERSION,
        cohort_id="human-paired-task2-cohort-2026q4",
        min_human_paired_samples=200,
        artifact_sha256=sha,
    )
    custom_registry = {"cal-task2-2026-v1": valid_entry}

    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "groq:llama-3.3-70b-versatile",
            RUBRIC_VERSION,
            PROTOCOL_VERSION,
            registry=custom_registry,
        )
        is True
    )
    assert (
        has_verified_mock_calibration(
            "cal-task2-2026-v1",
            model_id="groq:llama-3.3-70b-versatile",
            secondary_model_id="gemini:gemini-3.8-flash",
            registry=custom_registry,
        )
        is True
    )

    # Wrong model, wrong rubric, wrong protocol, unverified config model, or fixture -> CLOSED
    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "openrouter:openrouter/free",
            RUBRIC_VERSION,
            PROTOCOL_VERSION,
            registry=custom_registry,
        )
        is False
    )
    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "groq:unverified-config:llama-3.3-70b-versatile",
            RUBRIC_VERSION,
            PROTOCOL_VERSION,
            registry=custom_registry,
        )
        is False
    )
    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "groq:llama-3.3-70b-versatile",
            "sw-rubric-v0-stale",
            PROTOCOL_VERSION,
            registry=custom_registry,
        )
        is False
    )
    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "groq:llama-3.3-70b-versatile",
            RUBRIC_VERSION,
            "sw-blind-protocol-v0",
            registry=custom_registry,
        )
        is False
    )
    assert (
        verify_calibration_gate(
            "cal-task2-2026-v1",
            "groq:llama-3.3-70b-versatile",
            RUBRIC_VERSION,
            PROTOCOL_VERSION,
            is_fixture=True,
            registry=custom_registry,
        )
        is False
    )

    # Even if an entry mistakenly listed a fixture model ID, gate stays CLOSED
    forged_fixture_entry = CalibrationArtifactEntry(
        calibration_version="forged-fixture-cal",
        allowed_model_ids=frozenset({"deterministic-synthetic-stub-v1"}),
        rubric_version=RUBRIC_VERSION,
        protocol_version=PROTOCOL_VERSION,
        cohort_id="cohort-1",
        min_human_paired_samples=100,
        artifact_sha256=sha,
    )
    decision = evaluate_calibration_gate(
        "forged-fixture-cal",
        "deterministic-synthetic-stub-v1",
        RUBRIC_VERSION,
        PROTOCOL_VERSION,
        registry={"forged-fixture-cal": forged_fixture_entry},
    )
    assert decision.verified is False
    assert bool(decision) is False


@pytest.mark.unit
async def test_be001_engine_refuses_calibrated_without_verified_artifact_and_withholds_mock() -> None:
    # 1. Daily / Advanced with arbitrary calibration_version -> emits provisional + version_calibration=None
    ex_daily = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[_make_eval("groq:llama-3.3-70b-versatile", (6.5, 6.5, 6.5, 6.5))],
    )
    daily_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_daily,
        calibration_version="synthetic-unverified-version",
    )
    assert daily_res.quality == "provisional"
    assert daily_res.version_calibration is None
    assert daily_res.overall_estimate == Decimal("6.5")

    # 2. Mock mode with arbitrary calibration_version + fixture -> withheld (`mock_calibration_unavailable`)
    fixture_mock = DeterministicFixtureExaminer(
        scripted_responses=[_make_eval("deterministic-synthetic-stub-v1", (6.0, 6.0, 6.0, 6.0))]
    )
    mock_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="mock",
        locale="vi",
        consent_cloud_text=False,
        primary_examiner=fixture_mock,
        calibration_version="synthetic-unverified-version",
    )
    assert mock_res.quality == "needs_human_review"
    assert mock_res.overall_estimate is None
    assert all(c.band is None for c in mock_res.criteria)
    assert mock_res.version_calibration is None
    assert any(lim.code == "mock_calibration_unavailable" for lim in mock_res.limitations)

    # 3. With explicit verified registry: Mock still withholds if secondary missing, or if selected tie-breaker model is uncalibrated
    from services.scoring import CalibrationArtifactEntry

    sha = hashlib.sha256(b"verified-mock-cohort").hexdigest()
    reg = {
        "cal-mock-v1": CalibrationArtifactEntry(
            calibration_version="cal-mock-v1",
            allowed_model_ids=frozenset({"groq:llama-3.3-70b-versatile", "gemini:gemini-3.8-flash"}),
            rubric_version=RUBRIC_VERSION,
            protocol_version=PROTOCOL_VERSION,
            cohort_id="cohort-mock-2026",
            min_human_paired_samples=250,
            artifact_sha256=sha,
        )
    }
    mock_no_secondary = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="mock",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[_make_eval("groq:llama-3.3-70b-versatile", (6.5, 6.5, 6.5, 6.5))],
        ),
        secondary_examiner=None,
        calibration_version="cal-mock-v1",
        calibration_registry=reg,
    )
    assert mock_no_secondary.quality == "needs_human_review"
    assert mock_no_secondary.overall_estimate is None
    assert any(lim.code == "dual_examiner_family_unavailable" for lim in mock_no_secondary.limitations)

    # Tie-breaker model NOT in `allowed_model_ids` MUST NOT receive `calibrated` in Mock!
    mock_uncal_tiebreaker = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="mock",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[_make_eval("groq:llama-3.3-70b-versatile", (6.0, 6.0, 6.0, 6.0))],
        ),
        secondary_examiner=ScriptedNonFixtureExaminer(
            provider_id="gemini",
            responses=[_make_eval("gemini:gemini-3.8-flash", (6.5, 6.0, 6.0, 6.0))],
        ),
        tie_breaker_examiner=ScriptedNonFixtureExaminer(
            provider_id="openrouter",
            responses=[_make_eval("openrouter:nvidia/nemotron-3-ultra-550b-a55b:free", (6.5, 6.0, 6.0, 6.0))],
        ),
        calibration_version="cal-mock-v1",
        calibration_registry=reg,
    )
    assert mock_uncal_tiebreaker.quality == "needs_human_review"
    assert mock_uncal_tiebreaker.overall_estimate is None
    assert any(lim.code == "mock_calibration_unavailable" for lim in mock_uncal_tiebreaker.limitations)


# ==============================================================================
# BE-002 (H2) — Canonical Model-Family Independence & Blind Provenance
# ==============================================================================
@pytest.mark.unit
def test_be002_resolve_model_family_aliases_cross_provider_and_unverified() -> None:
    from services.scoring import are_independent_model_families, resolve_model_family

    # Cross-provider & alias equivalence: Groq Llama vs OpenRouter Meta-Llama -> same family
    assert resolve_model_family("groq:llama-3.3-70b-versatile", provider_id="groq") == "meta-llama"
    assert (
        resolve_model_family("openrouter:meta-llama/llama-3.3-70b-instruct:free", provider_id="openrouter")
        == "meta-llama"
    )
    assert (
        are_independent_model_families(
            "groq:llama-3.3-70b-versatile",
            "openrouter:meta-llama/llama-3.3-70b-instruct:free",
        )
        is False
    )

    # Cross-provider Google equivalence: Gemini vs OpenRouter Gemma -> same family
    assert resolve_model_family("gemini:gemini-3.8-flash", provider_id="gemini") == "google"
    assert resolve_model_family("openrouter:google/gemma-4-31b-it:free", provider_id="openrouter") == "google"
    assert (
        are_independent_model_families(
            "gemini:gemini-3.8-flash",
            "openrouter:google/gemma-4-31b-it:free",
        )
        is False
    )

    # Unverified routers, fixtures, unknown strings, and unverified-config tags -> None / non-independent
    for non_indep in (
        None,
        "",
        "openrouter/free",
        "openrouter:openrouter/free",
        "deterministic-synthetic-stub-v1",
        "synthetic-a",
        "groq:unverified-config:llama-3.3-70b-versatile",
        "unverified-config:google/gemma-4-31b-it:free",
        "unknown-custom-model-v9",
    ):
        assert resolve_model_family(non_indep) in (None, "unknown")
        assert are_independent_model_families("groq:llama-3.3-70b-versatile", non_indep) is False

    assert resolve_model_family("groq:llama-3.3-70b-versatile", is_fixture=True) in (None, "unknown")

    # Distinct verified families -> independent
    assert (
        are_independent_model_families(
            "groq:llama-3.3-70b-versatile",
            "gemini:gemini-3.8-flash",
        )
        is True
    )
    assert (
        are_independent_model_families(
            "groq:openai/gpt-oss-120b",
            "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
        )
        is True
    )


@pytest.mark.unit
async def test_be002_dual_examiner_enforces_family_independence_blind_isolation_and_provenance() -> None:
    # 1. Cross-provider same family (Groq llama vs OpenRouter meta-llama) MUST be rejected even on agreement
    ex_groq_llama = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[_make_eval("groq:llama-3.3-70b-versatile", (6.5, 6.5, 6.5, 6.5))],
    )
    ex_or_llama = ScriptedNonFixtureExaminer(
        provider_id="openrouter",
        responses=[_make_eval("openrouter:meta-llama/llama-3.3-70b-instruct:free", (6.5, 6.5, 6.5, 6.5))],
    )
    same_family_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_groq_llama,
        secondary_examiner=ex_or_llama,
    )
    assert same_family_res.quality == "needs_human_review"
    assert same_family_res.overall_estimate is None
    assert any(lim.code == "dual_examiner_family_unavailable" for lim in same_family_res.limitations)

    # 2. Unverified random router (`openrouter/free`) or unverified config tag rejected & provenance preserved
    ex_gem = ScriptedNonFixtureExaminer(
        provider_id="gemini",
        responses=[_make_eval("gemini:gemini-3.8-flash", (6.5, 6.5, 6.5, 6.5))],
    )
    ex_unverified = ScriptedNonFixtureExaminer(
        provider_id="openrouter",
        responses=[_make_eval("openrouter:unverified-config:openrouter/free", (6.5, 6.5, 6.5, 6.5))],
    )
    unver_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_gem,
        secondary_examiner=ex_unverified,
    )
    assert unver_res.quality == "needs_human_review"
    assert unver_res.overall_estimate is None
    assert any(lim.code == "dual_examiner_family_unavailable" for lim in unver_res.limitations)
    assert unver_res.version_model is not None
    assert "unverified-config:openrouter/free" in unver_res.version_model

    # 3. Distinct verified families succeed blindly (Examiner B never sees Examiner A rationale/scores)
    secret_marker_a = "UNIQUE_EXAMINER_A_SECRET_RATIONALE_TOKEN_991"
    ex_a = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[
            _make_eval(
                "groq:llama-3.3-70b-versatile",
                (6.5, 6.5, 6.5, 6.5),
                rationale=f"Independent primary rationale {secret_marker_a}.",
            )
        ],
    )
    ex_b = ScriptedNonFixtureExaminer(
        provider_id="gemini",
        responses=[
            _make_eval(
                "gemini:gemini-3.8-flash",
                (6.5, 6.5, 6.5, 6.5),
                rationale="Independent secondary rationale.",
            )
        ],
    )
    indep_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_a,
        secondary_examiner=ex_b,
    )
    assert indep_res.quality == "provisional"
    assert indep_res.overall_estimate == Decimal("6.5")
    assert indep_res.version_model is not None
    assert "groq:llama-3.3-70b-versatile" in indep_res.version_model
    assert "gemini:gemini-3.8-flash" in indep_res.version_model

    # Confirm Examiner B input contained zero output from Examiner A
    assert len(ex_b.seen_inputs) == 1
    b_inp, b_role, b_repair = ex_b.seen_inputs[0]
    assert b_role == "examiner_b"
    assert b_repair is None
    assert secret_marker_a not in b_inp.prompt
    assert secret_marker_a not in b_inp.answer


# ==============================================================================
# BE-003 (H3) — Exact 0.5 Disagreement Threshold Across All Criteria
# ==============================================================================
@pytest.mark.unit
@pytest.mark.parametrize("crit_idx", [0, 1, 2, 3])
@pytest.mark.parametrize("reversed_order", [False, True])
async def test_be003_exact_half_band_criterion_disagreement_triggers_adjudication(
    crit_idx: int,
    reversed_order: bool,
) -> None:
    base_bands = [Decimal("6.0"), Decimal("6.0"), Decimal("6.0"), Decimal("6.0")]
    bumped_bands = list(base_bands)
    bumped_bands[crit_idx] = Decimal("6.5")  # Mean 6.125 -> rounded overall is STILL 6.0!

    bands_a = tuple(bumped_bands if reversed_order else base_bands)
    bands_b = tuple(base_bands if reversed_order else bumped_bands)

    eval_a = _make_eval("groq:llama-3.3-70b-versatile", bands_a)
    eval_b = _make_eval("gemini:gemini-3.8-flash", bands_b)

    # Direct unit check on adjudicator without tie-breaker -> MUST trigger needs_human_review
    adj = await adjudicate_blind_evaluations(eval_a, eval_b, tie_breaker=None)
    assert adj.needs_human_review is True
    assert adj.selected is None

    # End-to-end engine check -> needs_human_review, overall_estimate=None (NEVER 6.0!)
    res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b]),
    )
    assert res.quality == "needs_human_review"
    assert res.overall_estimate is None
    assert all(c.band is None for c in res.criteria)


@pytest.mark.unit
async def test_be003_tie_breaker_resolves_only_on_independent_exact_consensus_never_averages() -> None:
    eval_a = _make_eval("groq:llama-3.3-70b-versatile", (6.0, 6.0, 6.0, 6.0))
    eval_b = _make_eval("gemini:gemini-3.8-flash", (6.5, 6.0, 6.0, 6.0))

    # 1. Independent 3rd family aligning identically with B resolves cleanly
    eval_c_match_b = _make_eval("openrouter:nvidia/nemotron-3-ultra-550b-a55b:free", (6.5, 6.0, 6.0, 6.0))
    res_resolved = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b]),
        tie_breaker_examiner=ScriptedNonFixtureExaminer(provider_id="openrouter", responses=[eval_c_match_b]),
    )
    assert res_resolved.quality == "provisional"
    assert res_resolved.overall_estimate == Decimal("6.0")
    tr_band = next(c.band for c in res_resolved.criteria if c.code == "TR")
    assert tr_band == Decimal("6.5")
    assert res_resolved.version_model is not None
    assert "nvidia/nemotron-3-ultra-550b-a55b:free" in res_resolved.version_model

    # 2. Tie-breaker disagreeing >= 0.5 with both A and B -> needs_human_review, null band
    eval_c_split = _make_eval("openrouter:nvidia/nemotron-3-ultra-550b-a55b:free", (7.0, 6.0, 6.0, 6.0))
    res_no_consensus = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b]),
        tie_breaker_examiner=ScriptedNonFixtureExaminer(provider_id="openrouter", responses=[eval_c_split]),
    )
    assert res_no_consensus.quality == "needs_human_review"
    assert res_no_consensus.overall_estimate is None

    # 3. Tie-breaker sharing model family with Examiner A (`meta-llama`) -> rejected!
    eval_c_same_family = _make_eval("openrouter:meta-llama/llama-3.3-70b-instruct:free", (6.0, 6.0, 6.0, 6.0))
    res_bad_family_c = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b]),
        tie_breaker_examiner=ScriptedNonFixtureExaminer(provider_id="openrouter", responses=[eval_c_same_family]),
    )
    assert res_bad_family_c.quality == "needs_human_review"
    assert res_bad_family_c.overall_estimate is None


# ==============================================================================
# BE-004 (H4) — Evidence Repair Cannot Mutate Adjudicated Bands or Rationales
# ==============================================================================
@pytest.mark.unit
async def test_be004_evidence_repair_score_drift_6_to_8_rejected_to_needs_human_review() -> None:
    missing_quote = RawEvidenceItem(
        id="ev-missing-1",
        criterion="TR",
        quote="nonexistent fabricated span absent from raw essay",
        start=0,
        end=49,
    )
    initial_a = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[missing_quote],
        rationale="Adjudicated band 6 rationale.",
    )
    drifting_repair_a = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (8.0, 8.0, 8.0, 8.0),
        evidence=[_valid_quote_evidence()],
        rationale="Mutated band 8 rationale during repair.",
    )
    consensus_b = _make_eval(
        "gemini:gemini-3.8-flash",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[missing_quote],
        rationale="Secondary band 6 rationale.",
    )

    res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_a, drifting_repair_a],
        ),
        secondary_examiner=ScriptedNonFixtureExaminer(
            provider_id="gemini",
            responses=[consensus_b],
        ),
    )

    # MUST NOT accept 8.0 AND MUST NOT blindly stamp 6.0 onto contradicting 8.0 repair output!
    assert res.quality == "needs_human_review"
    assert res.overall_estimate is None
    assert all(c.band is None for c in res.criteria)
    assert res.evidence == []
    assert any(lim.code == "score_drift_on_repair" for lim in res.limitations)
    # Never leak raw essay text into limitation messages
    for lim in res.limitations:
        assert "Public transit connects commuters" not in lim.message

    # Wrong quote persisting after bounded repair -> needs_human_review (`evidence_verification_failed`)
    still_wrong_repair = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[missing_quote],
        rationale="Adjudicated band 6 rationale.",
    )
    wrong_quote_res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_a, still_wrong_repair],
        ),
    )
    assert wrong_quote_res.quality == "needs_human_review"
    assert wrong_quote_res.overall_estimate is None
    assert wrong_quote_res.evidence == []
    assert any(lim.code == "evidence_verification_failed" for lim in wrong_quote_res.limitations)


@pytest.mark.unit
async def test_be004_meaning_preserving_unicode_crlf_nfd_repair_keeps_bands_and_rationales_immutable() -> None:
    nfd_phrase = unicodedata.normalize("NFD", "đồng thuận xã hội 🌍")
    nfd_start = SYNTHETIC_ANSWER.index(nfd_phrase)
    crlf_phrase = f"Note: {DISCLAIMER}.\r\n"
    crlf_start = SYNTHETIC_ANSWER.index(crlf_phrase)

    initial_broken_evidence = [
        RawEvidenceItem(
            id="ev-tr-crlf",
            criterion="TR",
            quote="hallucinated crlf span not in candidate answer",
            start=5,
            end=51,
            comment="CRLF boundary preserved.",
        ),
        RawEvidenceItem(
            id="ev-cc-nfd",
            criterion="CC",
            quote="hallucinated nfd span not in candidate answer",
            start=5,
            end=50,
            comment="Vietnamese NFD + non-BMP emoji preserved.",
        ),
    ]
    repaired_evidence = [
        RawEvidenceItem(
            id="ev-tr-crlf",
            criterion="TR",
            quote=crlf_phrase,
            start=crlf_start,
            end=crlf_start + len(crlf_phrase),
            comment=None,
        ),
        RawEvidenceItem(
            id="ev-cc-nfd",
            criterion="CC",
            quote=nfd_phrase,
            start=nfd_start,
            end=nfd_start + len(nfd_phrase),
            comment=None,
        ),
    ]

    orig_rationale = "Immutable adjudicated consensus rationale"
    initial_a = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.5, 6.0, 6.5, 6.0),
        evidence=initial_broken_evidence,
        rationale=orig_rationale,
    )
    # Span-only / judgment-intact repair preserves original bands, rationales, and comments
    valid_repair_a = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.5, 6.0, 6.5, 6.0),
        evidence=repaired_evidence,
        rationale=orig_rationale,
    )
    consensus_b = _make_eval(
        "gemini:gemini-3.8-flash",
        (6.5, 6.0, 6.5, 6.0),
        evidence=initial_broken_evidence,
        rationale="Secondary rationale",
    )

    res = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="vi",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_a, valid_repair_a],
        ),
        secondary_examiner=ScriptedNonFixtureExaminer(
            provider_id="gemini",
            responses=[consensus_b],
        ),
    )

    assert res.quality == "provisional"
    assert res.overall_estimate == Decimal("6.5")
    # Adjudicated bands & rationales MUST stay 100% immutable!
    assert [c.band for c in res.criteria] == [Decimal("6.5"), Decimal("6.0"), Decimal("6.5"), Decimal("6.0")]
    for crit in res.criteria:
        assert crit.rationale == f"{orig_rationale} ({crit.code})"
    # Only verified Unicode/CRLF/NFD evidence spans accepted, with original comments reconstructed
    assert len(res.evidence) == 2
    for ev in res.evidence:
        assert SYNTHETIC_ANSWER[ev.start : ev.end] == ev.quote

    # Conversely, if repair attempts to rewrite rationale prose, transition cleanly to needs_human_review (`BE-RR-001`)
    rewritten_rationale_repair = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.5, 6.0, 6.5, 6.0),
        evidence=repaired_evidence,
        rationale="Repair attempted to rewrite rationale text",
    )
    res_rewritten = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="vi",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_a, rewritten_rationale_repair],
        ),
        secondary_examiner=ScriptedNonFixtureExaminer(
            provider_id="gemini",
            responses=[consensus_b],
        ),
    )
    assert res_rewritten.quality == "needs_human_review"
    assert res_rewritten.overall_estimate is None


# ==============================================================================
# BE-005 — Invalid Model Output Validation Boundary (Off-Step Bands, Criteria, IDs)
# ==============================================================================
@pytest.mark.unit
def test_be005_normalize_band_or_none_rejects_off_step_decimals_and_non_finite() -> None:
    for invalid_band in (
        6.03,
        Decimal("6.03"),
        "6.03",
        6.01,
        6.25,
        6.49,
        6.51,
        8.99,
        0,
        0.0,
        0.5,
        9.5,
        True,
        False,
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        "",
        "   ",
    ):
        with pytest.raises(ScoringInvariantError):
            normalize_band_or_none(invalid_band)  # type: ignore[arg-type]

    assert normalize_band_or_none(None) is None
    assert normalize_band_or_none(6) == Decimal("6.0")
    assert normalize_band_or_none(6.5) == Decimal("6.5")
    assert normalize_band_or_none(Decimal("6.50")) == Decimal("6.5")
    assert normalize_band_or_none("7.0") == Decimal("7.0")


@pytest.mark.integration
async def test_be005_verifier_and_engine_reject_invalid_criteria_ids_and_persist_cleanly(
    tmp_path: Path,
) -> None:
    # 1. Direct verifier boundary checks: Speaking "P"/"FC", Task 1 "TA", unknown code, empty ID, >128-char ID
    needle = "Public transit connects commuters"
    s = SYNTHETIC_ANSWER.index(needle)
    e = s + len(needle)

    for bad_crit in ("P", "FC", "TA", "UNKNOWN_CRIT", ""):
        v_crit = verify_text_evidence_batch(
            SYNTHETIC_ANSWER,
            [CandidateTextEvidence(id="ev-1", criterion=bad_crit, quote=needle, start=s, end=e)],
            allowed_criteria=TASK2_CRITERIA_ORDER,
        )
        assert v_crit.ok is False

    for bad_id in ("", "   ", "ev-" + ("x" * 126)):  # 129 chars > 128 max
        v_id = verify_text_evidence_batch(
            SYNTHETIC_ANSWER,
            [CandidateTextEvidence(id=bad_id, criterion="TR", quote=needle, start=s, end=e)],
            allowed_criteria=TASK2_CRITERIA_ORDER,
        )
        assert v_id.ok is False

    # 2. Full DB persistence + GET /api/v1/assessments/{id} DTO safety across invalid model outputs
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be005_boundary.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    u1 = accounts["learner1@example.invalid"]

    bad_cases = [
        # Case A: Off-step band 6.03
        _make_eval("groq:llama-3.3-70b-versatile", (6.03, 6.0, 6.0, 6.0)),
        # Case B: Speaking Pronunciation "P" cited in Task 2 evidence
        _make_eval(
            "groq:llama-3.3-70b-versatile",
            (6.0, 6.0, 6.0, 6.0),
            evidence=[_valid_quote_evidence(criterion="P")],
        ),
        # Case C: Unknown criterion enum that would otherwise violate SQL CHECK constraint
        _make_eval(
            "groq:llama-3.3-70b-versatile",
            (6.0, 6.0, 6.0, 6.0),
            evidence=[_valid_quote_evidence(criterion="OUT_OF_ENUM_XYZ")],
        ),
        # Case D: Evidence ID > 128 chars that would otherwise crash GET /assessments/{id} DTO validation
        _make_eval(
            "groq:llama-3.3-70b-versatile",
            (6.0, 6.0, 6.0, 6.0),
            evidence=[_valid_quote_evidence(ev_id="ev-" + ("z" * 140))],
        ),
        # Case E: Empty evidence ID
        _make_eval(
            "groq:llama-3.3-70b-versatile",
            (6.0, 6.0, 6.0, 6.0),
            evidence=[_valid_quote_evidence(ev_id="   ")],
        ),
    ]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        csrf = await authenticate_client(client, u1["email"], u1["password"])

        for idx, bad_eval in enumerate(bad_cases):
            # Script bad output on both initial and repair attempts so boundary fallback is exercised
            examiner = ScriptedNonFixtureExaminer(
                provider_id="groq",
                responses=[bad_eval, bad_eval],
            )
            worker = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda _pid, _ex=examiner, **_kw: _ex,
                retriever=app.state.retriever,
            )

            sub = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"be005-sub-{idx}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_ANSWER,
                    "consent": {"cloud_text": True},
                },
            )
            assert sub.status_code == 201
            ass = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"be005-ass-{idx}"},
                json={"submission_id": sub.json()["submission_id"]},
            )
            assert ass.status_code == 202

            outcome = await worker.process_one(target_job_id=ass.json()["job_id"])
            assert outcome.processed is True
            assert outcome.final_state == "succeeded"

            get_res = await client.get(f"/api/v1/assessments/{ass.json()['assessment_id']}")
            assert get_res.status_code == 200
            body = get_res.json()
            assert body["quality"] == "needs_human_review"
            assert body["overall_estimate"] is None
            assert body["evidence"] == []

        # Subsequent valid job continues working cleanly
        good_examiner = ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[_make_eval("groq:llama-3.3-70b-versatile", (6.5, 6.5, 6.5, 6.5))],
        )
        good_worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=lambda _pid, **_kw: good_examiner,
            retriever=app.state.retriever,
        )
        sub_ok = await client.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "be005-sub-valid"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": SYNTHETIC_PROMPT,
                "answer": SYNTHETIC_ANSWER,
                "consent": {"cloud_text": True},
            },
        )
        ass_ok = await client.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": "be005-ass-valid"},
            json={"submission_id": sub_ok.json()["submission_id"]},
        )
        step_ok = await good_worker.process_one(target_job_id=ass_ok.json()["job_id"])
        assert step_ok.final_state == "succeeded"
        res_ok = await client.get(f"/api/v1/assessments/{ass_ok.json()['assessment_id']}")
        assert res_ok.status_code == 200
        assert res_ok.json()["quality"] == "provisional"
        assert res_ok.json()["overall_estimate"] == 6.5

    await app.state.engine.dispose()


# ==============================================================================
# LEARNER ADVERSARIAL CRITIQUE REGRESSIONS (`LEARNER-DEFECT-01` .. `04`)
# ==============================================================================
@pytest.mark.unit
async def test_learner_defect_01_consensus_peer_verified_quotes_adopted_and_tiebreaker_repair_targets_owner() -> None:
    missing_quote = RawEvidenceItem(
        id="ev-broken-1",
        criterion="TR",
        quote="fabricated span absent from raw essay",
        start=0,
        end=37,
    )

    # 1. Examiner A broken quotes + agreeing Examiner B valid quotes -> adopts Examiner B with 0 repair calls!
    ex_a_broken = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[
            _make_eval(
                "groq:llama-3.3-70b-versatile",
                (6.0, 6.0, 6.0, 6.0),
                evidence=[missing_quote],
                rationale="Primary rationale with broken quote",
            )
        ],
    )
    ex_b_valid = ScriptedNonFixtureExaminer(
        provider_id="gemini",
        responses=[
            _make_eval(
                "gemini:gemini-3.8-flash",
                (6.0, 6.0, 6.0, 6.0),
                evidence=[_valid_quote_evidence()],
                rationale="Coherent secondary consensus rationale",
            )
        ],
    )
    adopted_b = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_a_broken,
        secondary_examiner=ex_b_valid,
    )
    assert adopted_b.quality == "provisional"
    assert adopted_b.overall_estimate == Decimal("6.0")
    assert len(ex_a_broken.seen_inputs) == 1  # Zero wasted repair calls on Examiner A!
    assert adopted_b.criteria[0].rationale == "Coherent secondary consensus rationale (TR)"
    assert len(adopted_b.evidence) == 1

    # 2. Tie-Breaker C wins ([6.5,6,6,6]) over losing Examiner A ([6.0,6,6,6]); both C and agreeing B have broken
    #    initial quotes -> bounded repair MUST dispatch to `tie_breaker_examiner` ("examiner_c_repair"), NEVER A!
    ex_a_loser = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[
            _make_eval(
                "groq:llama-3.3-70b-versatile",
                (6.0, 6.0, 6.0, 6.0),
                evidence=[missing_quote],
                rationale="Losing Examiner A 6.0 rationale",
            )
        ],
    )
    ex_b_broken_peer = ScriptedNonFixtureExaminer(
        provider_id="gemini",
        responses=[
            _make_eval(
                "gemini:gemini-3.8-flash",
                (6.5, 6.0, 6.0, 6.0),
                evidence=[missing_quote],
                rationale="Agreeing Examiner B 6.5 rationale",
            )
        ],
    )
    ex_c_winner = ScriptedNonFixtureExaminer(
        provider_id="openrouter",
        responses=[
            _make_eval(
                "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
                (6.5, 6.0, 6.0, 6.0),
                evidence=[missing_quote],
                rationale="Winning Tie-Breaker C 6.5 rationale",
            ),
            _make_eval(
                "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
                (6.5, 6.0, 6.0, 6.0),
                evidence=[
                    RawEvidenceItem(
                        id="ev-broken-1",
                        criterion="TR",
                        quote="Public transit connects commuters",
                        start=SYNTHETIC_ANSWER.index("Public transit connects commuters"),
                        end=SYNTHETIC_ANSWER.index("Public transit connects commuters")
                        + len("Public transit connects commuters"),
                        comment=None,
                    )
                ],
                rationale="Winning Tie-Breaker C 6.5 rationale",
            ),
        ],
    )
    tie_repaired = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_a_loser,
        secondary_examiner=ex_b_broken_peer,
        tie_breaker_examiner=ex_c_winner,
    )
    assert tie_repaired.quality == "provisional"
    assert tie_repaired.overall_estimate == Decimal("6.0")
    assert next(c.band for c in tie_repaired.criteria if c.code == "TR") == Decimal("6.5")
    assert len(ex_a_loser.seen_inputs) == 1  # Losing Examiner A NEVER called for repair!
    assert len(ex_c_winner.seen_inputs) == 2
    assert ex_c_winner.seen_inputs[1][1] == "examiner_c_repair"


@pytest.mark.unit
async def test_learner_defect_02_repair_blocks_contradicting_claims_dropped_criteria_and_model_id_drift() -> None:
    missing_tr = RawEvidenceItem(
        id="ev-tr-miss",
        criterion="TR",
        quote="missing tr quote not in answer",
        start=0,
        end=30,
    )
    missing_cc = RawEvidenceItem(
        id="ev-cc-miss",
        criterion="CC",
        quote="missing cc quote not in answer",
        start=0,
        end=30,
    )
    initial_6 = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[missing_tr],
        rationale="Frequent grammatical and lexical limitations restrict performance to Band 6.0",
    )

    # 1. Explicit contradicting band claim in repaired evidence comment ("Band 8.0") while keeping [6,6,6,6] numbers
    contradicting_comment_ev = RawEvidenceItem(
        id="ev-tr-ok",
        criterion="TR",
        quote="Public transit connects commuters",
        start=SYNTHETIC_ANSWER.index("Public transit connects commuters"),
        end=SYNTHETIC_ANSWER.index("Public transit connects commuters") + len("Public transit connects commuters"),
        comment="Demonstrates Band 8.0 argumentation with sophisticated precision.",
    )
    contradicting_comment_repair = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[contradicting_comment_ev],
        rationale="Frequent grammatical and lexical limitations restrict performance to Band 6.0",
    )
    res_band_claim = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_6, contradicting_comment_repair],
        ),
    )
    assert res_band_claim.quality == "needs_human_review"
    assert res_band_claim.overall_estimate is None
    assert any(lim.code == "score_drift_on_repair" for lim in res_band_claim.limitations)

    # 2. Sharp polarity flip ("Flawless error-free C2 mastery") on a 6.0 evaluation without literal band digits
    polarity_flip_repair = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[_valid_quote_evidence()],
        rationale="Flawless error-free C2 mastery throughout every paragraph",
    )
    res_polarity = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_6, polarity_flip_repair],
        ),
    )
    assert res_polarity.quality == "needs_human_review"
    assert res_polarity.overall_estimate is None
    assert any(lim.code == "score_drift_on_repair" for lim in res_polarity.limitations)

    # 3. Dropped criterion coverage: initial cited TR + CC, repair drops TR/CC and only returns GRA
    initial_tr_cc = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[missing_tr, missing_cc],
        rationale="Adequate progression with occasional lapses",
    )
    dropped_crit_repair = _make_eval(
        "groq:llama-3.3-70b-versatile",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[_valid_quote_evidence(ev_id="ev-gra-only", criterion="GRA")],
        rationale="Adequate progression with occasional lapses",
    )
    res_dropped = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_tr_cc, dropped_crit_repair],
        ),
    )
    assert res_dropped.quality == "needs_human_review"
    assert res_dropped.overall_estimate is None
    assert any(lim.code == "evidence_verification_failed" for lim in res_dropped.limitations)

    # 4. Model ID drift on repair (`llama-3.3-70b-versatile` -> `openai/gpt-oss-120b`) -> rejected
    drifted_model_repair = _make_eval(
        "groq:openai/gpt-oss-120b",
        (6.0, 6.0, 6.0, 6.0),
        evidence=[_valid_quote_evidence()],
        rationale="Frequent grammatical and lexical limitations restrict performance to Band 6.0",
    )
    res_model_drift = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(
            provider_id="groq",
            responses=[initial_6, drifted_model_repair],
        ),
    )
    assert res_model_drift.quality == "needs_human_review"
    assert res_model_drift.overall_estimate is None
    assert any(lim.code == "score_drift_on_repair" for lim in res_model_drift.limitations)


@pytest.mark.unit
async def test_learner_defect_03_merges_privacy_training_extra_limitations_across_all_invoked_examiners() -> None:
    from services.scoring.invariants import LimitationNotice

    training_notice = LimitationNotice(
        code="unpaid_provider_tier_may_train_on_input",
        message="Processed via unpaid Gemini API tier where prompts may be reviewed.",
        message_vi="Được xử lý qua gói Gemini miễn phí.",
    )
    eval_a_groq = _make_eval("groq:llama-3.3-70b-versatile", (6.5, 6.5, 6.5, 6.5))
    eval_b_gemini_free = RawExaminerEvaluation(
        model_id="gemini:gemini-3.8-flash",
        criteria=list(eval_a_groq.criteria),
        evidence=list(eval_a_groq.evidence),
        extra_limitations=(training_notice,),
    )

    # Even though Examiner A is primary selected, Examiner B WAS called with learner essay -> must disclose training notice!
    res_consensus = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a_groq]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b_gemini_free]),
    )
    assert res_consensus.quality == "provisional"
    assert any(lim.code == "unpaid_provider_tier_may_train_on_input" for lim in res_consensus.limitations)

    # Also preserved when A and B disagree -> needs_human_review
    eval_b_disagree_free = RawExaminerEvaluation(
        model_id="gemini:gemini-3.8-flash",
        criteria=_make_eval("gemini:gemini-3.8-flash", (7.5, 7.5, 7.5, 7.5)).criteria,
        evidence=list(eval_a_groq.evidence),
        extra_limitations=(training_notice,),
    )
    res_disagree = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="advanced",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ScriptedNonFixtureExaminer(provider_id="groq", responses=[eval_a_groq]),
        secondary_examiner=ScriptedNonFixtureExaminer(provider_id="gemini", responses=[eval_b_disagree_free]),
    )
    assert res_disagree.quality == "needs_human_review"
    assert any(lim.code == "unpaid_provider_tier_may_train_on_input" for lim in res_disagree.limitations)


@pytest.mark.unit
def test_learner_defect_04_has_verified_mock_calibration_requires_at_least_two_distinct_families() -> None:
    from services.scoring import CalibrationArtifactEntry, has_verified_mock_calibration

    sha = hashlib.sha256(b"single-family-cohort").hexdigest()
    single_model_entry = CalibrationArtifactEntry(
        calibration_version="cal-single-model",
        allowed_model_ids=frozenset({"groq:llama-3.3-70b-versatile"}),
        rubric_version=RUBRIC_VERSION,
        protocol_version=PROTOCOL_VERSION,
        cohort_id="cohort-single",
        min_human_paired_samples=200,
        artifact_sha256=sha,
    )
    same_family_two_models_entry = CalibrationArtifactEntry(
        calibration_version="cal-same-family",
        allowed_model_ids=frozenset(
            {
                "groq:llama-3.3-70b-versatile",
                "openrouter:meta-llama/llama-3.3-70b-instruct:free",
            }
        ),
        rubric_version=RUBRIC_VERSION,
        protocol_version=PROTOCOL_VERSION,
        cohort_id="cohort-same-family",
        min_human_paired_samples=200,
        artifact_sha256=sha,
    )
    dual_family_entry = CalibrationArtifactEntry(
        calibration_version="cal-dual-family",
        allowed_model_ids=frozenset(
            {
                "groq:llama-3.3-70b-versatile",
                "gemini:gemini-3.8-flash",
            }
        ),
        rubric_version=RUBRIC_VERSION,
        protocol_version=PROTOCOL_VERSION,
        cohort_id="cohort-dual-family",
        min_human_paired_samples=200,
        artifact_sha256=sha,
    )
    reg = {
        "cal-single-model": single_model_entry,
        "cal-same-family": same_family_two_models_entry,
        "cal-dual-family": dual_family_entry,
    }

    assert has_verified_mock_calibration("cal-single-model", registry=reg) is False
    assert has_verified_mock_calibration("cal-same-family", registry=reg) is False
    assert has_verified_mock_calibration("cal-dual-family", registry=reg) is True


# ==============================================================================
# CAMPAIGN 12 C1 — Verifier Grapheme/Offset Hardening, Repair Pre-Check, & Dispute Criterion Guard
# ==============================================================================
@pytest.mark.unit
def test_be12_015_verifier_rejects_ccc0_grapheme_splits_and_zero_or_corrupt_repeated_quote_offsets() -> None:
    # 1. Variation Selector-16 (U+FE0F, category Mn, combining == 0)
    heart_text = f"[{DISCLAIMER}] Community transit ❤️ reduces emissions."
    heart_idx = heart_text.index("\u2764")
    res_vs_split = verify_text_evidence_batch(
        heart_text,
        [
            CandidateTextEvidence(
                id="ev-vs-end",
                criterion="TR",
                quote=heart_text[: heart_idx + 1],
                start=0,
                end=heart_idx + 1,
            ),
            CandidateTextEvidence(
                id="ev-vs-start",
                criterion="CC",
                quote=heart_text[heart_idx + 1 :],
                start=heart_idx + 1,
                end=len(heart_text),
            ),
        ],
    )
    assert res_vs_split.ok is False
    assert len(res_vs_split.issues) == 2

    # 2. Emoji Fitzpatrick skin-tone modifier (U+1F3FD, combining == 0)
    skin_text = f"[{DISCLAIMER}] Reliable rail 👍🏽 improves mobility."
    thumb_idx = skin_text.index("\U0001f44d")
    res_skin_split = verify_text_evidence_batch(
        skin_text,
        [
            CandidateTextEvidence(
                id="ev-skin-end",
                criterion="TR",
                quote=skin_text[: thumb_idx + 1],
                start=0,
                end=thumb_idx + 1,
            ),
            CandidateTextEvidence(
                id="ev-skin-start",
                criterion="CC",
                quote=skin_text[thumb_idx + 1 :],
                start=thumb_idx + 1,
                end=len(skin_text),
            ),
        ],
    )
    assert res_skin_split.ok is False
    assert len(res_skin_split.issues) == 2

    # 3. ZWJ emoji sequence (👩 + U+200D + 🔬)
    zwj_seq = "\U0001f469\u200d\U0001f52c"
    zwj_text = f"[{DISCLAIMER}] Urban planners {zwj_seq} design transit."
    w_idx = zwj_text.index("\U0001f469")
    res_zwj_split = verify_text_evidence_batch(
        zwj_text,
        [
            CandidateTextEvidence("ev-zwj-before", "TR", zwj_text[: w_idx + 1], 0, w_idx + 1),
            CandidateTextEvidence("ev-zwj-on", "CC", zwj_text[w_idx + 1 :], w_idx + 1, len(zwj_text)),
            CandidateTextEvidence("ev-zwj-after", "LR", zwj_text[w_idx + 2 :], w_idx + 2, len(zwj_text)),
        ],
    )
    assert res_zwj_split.ok is False
    assert len(res_zwj_split.issues) == 3

    # 4. NFD Hangul Conjoining Jamo ('한글' -> L + V + T + L + V + T, all ccc == 0)
    hangul_nfd = unicodedata.normalize("NFD", "한글")
    assert len(hangul_nfd) == 6
    hangul_text = f"[{DISCLAIMER}] Example {hangul_nfd} script."
    h_idx = hangul_text.index(hangul_nfd)
    res_hangul_split = verify_text_evidence_batch(
        hangul_text,
        [
            CandidateTextEvidence("ev-jamo-lv", "TR", hangul_text[: h_idx + 1], 0, h_idx + 1),
            CandidateTextEvidence("ev-jamo-vt", "CC", hangul_text[h_idx + 1 : h_idx + 3], h_idx + 1, h_idx + 3),
        ],
    )
    assert res_hangul_split.ok is False
    assert len(res_hangul_split.issues) == 2
    # Intact Hangul syllable boundary ('한' = first 3 Jamo) succeeds
    res_hangul_intact = verify_text_evidence_batch(
        hangul_text,
        [CandidateTextEvidence("ev-jamo-ok", "TR", hangul_text[h_idx : h_idx + 3], h_idx, h_idx + 3)],
    )
    assert res_hangul_intact.ok is True

    # 5. Regional Indicator flag pairs ('🇻🇳🇫🇷' = 4 RIs)
    flags = "\U0001f1fb\U0001f1f3\U0001f1eb\U0001f1f7"
    flag_text = f"[{DISCLAIMER}] Corridors {flags} connect."
    f_idx = flag_text.index("\U0001f1fb")
    res_flag_torn = verify_text_evidence_batch(
        flag_text,
        [
            CandidateTextEvidence("ev-flag-half", "TR", flag_text[f_idx : f_idx + 1], f_idx, f_idx + 1),
            CandidateTextEvidence("ev-flag-cross", "CC", flag_text[f_idx + 1 : f_idx + 3], f_idx + 1, f_idx + 3),
        ],
    )
    assert res_flag_torn.ok is False
    assert len(res_flag_torn.issues) == 2
    res_flag_intact = verify_text_evidence_batch(
        flag_text,
        [CandidateTextEvidence("ev-flag-vn", "TR", flag_text[f_idx : f_idx + 2], f_idx, f_idx + 2)],
    )
    assert res_flag_intact.ok is True

    # 6. Step-4 repeated-quote disambiguation rejects placeholder start=0,end=0 and corrupt end
    repeated_text = "However, cities grow. However, costs rise."
    res_rep_zero = verify_text_evidence_batch(
        repeated_text,
        [
            CandidateTextEvidence("ev-rep-00", "TR", "However", 0, 0),
            CandidateTextEvidence("ev-rep-bad-end", "CC", "However", 0, 3),
        ],
    )
    assert res_rep_zero.ok is False
    assert [iss.reason for iss in res_rep_zero.issues] == [
        "ambiguous_repeated_quote_offset",
        "ambiguous_repeated_quote_offset",
    ]

    # Valid UTF-16 offset for 2nd occurrence after surrogate-pair emoji + CRLF disambiguates uniquely
    utf16_text = "🌍\r\nHowever, cities grow. However, costs rise."
    second_cp_start = utf16_text.rindex("However")
    utf16_start = len(utf16_text[:second_cp_start].encode("utf-16-le")) // 2
    utf16_end = len((utf16_text[:second_cp_start] + "However").encode("utf-16-le")) // 2
    res_rep_utf16 = verify_text_evidence_batch(
        utf16_text,
        [CandidateTextEvidence("ev-rep-utf16", "TR", "However", utf16_start, utf16_end)],
    )
    assert res_rep_utf16.ok is True
    assert res_rep_utf16.verified[0].start == second_cp_start
    assert res_rep_utf16.verified[0].end == second_cp_start + len("However")
    assert res_rep_utf16.verified[0].relocalized is True


@pytest.mark.unit
async def test_be12_016_unrepairable_pass1_evidence_skips_wasted_metered_repair_call() -> None:
    # 1. Empty pass-1 evidence=[] cannot be span-only repaired under BE-RR-001 -> must make 0 repair calls
    empty_ev_eval = _make_eval("groq:openai/gpt-oss-120b", (6.5, 6.5, 6.5, 6.5), evidence=[])
    would_be_repair = _make_eval("groq:openai/gpt-oss-120b", (6.5, 6.5, 6.5, 6.5))
    ex_empty = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[empty_ev_eval, would_be_repair],
    )
    res_empty = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_empty,
        max_repairs=1,
    )
    assert len(ex_empty.seen_inputs) == 1
    assert res_empty.quality == "needs_human_review"
    assert res_empty.overall_estimate is None
    assert all(c.band is None for c in res_empty.criteria)
    assert res_empty.evidence == []
    assert any(lim.code == "evidence_verification_failed" for lim in res_empty.limitations)

    # 2. Pass-1 evidence with wrong-task criterion ('P') is structurally unrepairable -> 0 repair calls
    wrong_crit_ev = RawEvidenceItem(
        id="ev-wrong-crit",
        criterion="P",
        quote="missing quote",
        start=0,
        end=5,
        comment="Wrong task criterion.",
    )
    ex_wrong_crit = ScriptedNonFixtureExaminer(
        provider_id="groq",
        responses=[
            _make_eval("groq:openai/gpt-oss-120b", (6.5, 6.5, 6.5, 6.5), evidence=[wrong_crit_ev]),
            would_be_repair,
        ],
    )
    res_wrong = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=True,
        primary_examiner=ex_wrong_crit,
        max_repairs=1,
    )
    assert len(ex_wrong_crit.seen_inputs) == 1
    assert res_wrong.quality == "needs_human_review"
    assert res_wrong.overall_estimate is None


@pytest.mark.integration
async def test_be12_017_disputes_reject_cross_skill_and_evidence_mismatched_criterion(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be12_017_disputes.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        PRIVATE_STORAGE_DIR=tmp_path / "priv_disputes",
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        learner = next(a for a in accounts if a["email"] == "learner1@example.invalid")
        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=app.state.examiner_resolver,
            retriever=app.state.retriever,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, learner["email"], learner["password"])
            sub = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "sub-be12-017"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_ANSWER,
                    "consent": {"cloud_text": False},
                },
            )
            assert sub.status_code == 201
            ass = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "ass-be12-017"},
                json={"submission_id": sub.json()["submission_id"]},
            )
            assert ass.status_code == 202
            ass_id = ass.json()["assessment_id"]
            await worker.process_one(target_job_id=ass.json()["job_id"])

            dto = (await client.get(f"/api/v1/assessments/{ass_id}")).json()
            tr_ev = next(ev for ev in dto["evidence"] if ev["criterion"] == "TR")

            # 1. Cross-skill criterion ('P' Speaking and 'TA' Task 1) on Task 2 assessment -> 422 invalid_dispute_criterion
            for bad_crit in ("P", "FC", "TA"):
                resp_cross = await client.post(
                    f"/api/v1/assessments/{ass_id}/disputes",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"disp-cross-{bad_crit}"},
                    json={
                        "criterion": bad_crit,
                        "reason": "band_too_low",
                        "description": f"[{DISCLAIMER}] Cross-skill criterion check.",
                        "reference_kind": "human_same_submission",
                        "reported_band": 7.0,
                    },
                )
                assert resp_cross.status_code == 422, resp_cross.text
                assert resp_cross.json()["error"]["code"] == "invalid_dispute_criterion"

            # 2. Valid Task 2 criterion ('GRA') mismatched against 'TR' evidence_id -> 422 invalid_dispute_criterion
            resp_mismatch = await client.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "disp-ev-mismatch"},
                json={
                    "criterion": "GRA",
                    "evidence_id": tr_ev["id"],
                    "reason": "quote_context_mismatch",
                    "description": f"[{DISCLAIMER}] Criterion does not match evidence criterion.",
                    "reference_kind": "observable_error",
                },
            )
            assert resp_mismatch.status_code == 422, resp_mismatch.text
            assert resp_mismatch.json()["error"]["code"] == "invalid_dispute_criterion"

            # 3. Matching criterion ('TR') + matching TR evidence_id -> 201 Created
            resp_ok = await client.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "disp-ev-ok"},
                json={
                    "criterion": "TR",
                    "evidence_id": tr_ev["id"],
                    "reason": "band_delta_review",
                    "description": f"[{DISCLAIMER}] Valid TR dispute.",
                    "reference_kind": "human_same_submission",
                    "reported_band": 7.0,
                },
            )
            assert resp_ok.status_code == 201, resp_ok.text
    finally:
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_chal_12_c1_01_fixture_examiner_skips_leading_combining_marks_and_zwj_boundaries() -> None:
    """CHAL-12-C1-01: `DeterministicFixtureExaminer._extract_verbatim_quotes()` must advance past
    leading combining marks, Variation Selectors, and ZWJ continuations (`quote_starts_on_combining_mark`)
    rather than checking dead reason strings and degrading to `needs_human_review`.
    """
    from services.providers.fixture_examiner import _extract_verbatim_quotes
    from services.verifier.text_verifier import has_combining_boundary_split

    for prefix in ("\u0301", "\u0301\u0302", "\ufe0f", "\u200d"):
        ans = (
            f"{prefix}Public transit reduces urban congestion across metropolitan corridors "
            "and lowers commuter carbon emissions."
        )
        res = await execute_blind_task2_scoring(
            prompt=SYNTHETIC_PROMPT,
            answer=ans,
            mode="daily",
            locale="en",
            consent_cloud_text=False,
            primary_examiner=DeterministicFixtureExaminer(),
        )
        assert res.quality == "provisional", f"prefix={prefix!r} degraded to {res.quality}: {res.limitations}"
        assert res.overall_estimate is not None
        assert len(res.evidence) == 4
        for ev in res.evidence:
            assert ans[ev.start : ev.end] == ev.quote
            assert has_combining_boundary_split(ans, ev.start, ev.end) is None

    # Also verify fallback extraction when line 1 is the synthetic disclaimer header and line 2 starts with combining mark
    fallback_ans = "[synthetic_input; not an accuracy measurement]\n\u0301   "
    fallback_ans_with_text = "[synthetic_input; not an accuracy measurement]\n\u0301Transit helps."
    raw_quotes = _extract_verbatim_quotes(fallback_ans_with_text, "en")
    assert all(
        has_combining_boundary_split(fallback_ans_with_text, q.start, q.end) is None for q in raw_quotes
    )
    # Pure whitespace + disclaimer fallback path with leading combining mark before non-stripped text
    ws_comb_ans = "\u0301\n[synthetic_input; not an accuracy measurement]"
    ws_quotes = _extract_verbatim_quotes(ws_comb_ans, "en")
    assert all(has_combining_boundary_split(ws_comb_ans, q.start, q.end) is None for q in ws_quotes)
    _ = fallback_ans
