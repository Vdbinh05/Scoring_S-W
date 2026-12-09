"""End-to-end blind Writing (`task2` & opt-in local `task1`) scoring & deterministic verification pipeline."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal

from services.providers.base import ExaminerPort, RawEvidenceItem, RawExaminerEvaluation
from services.scoring.adjudicator import adjudicate_blind_evaluations
from services.scoring.calibration import (
    CalibrationArtifactEntry,
    are_independent_model_families,
    evaluate_calibration_gate,
    has_verified_mock_calibration,
    is_fixture_model,
)
from services.scoring.invariants import (
    PROVISIONAL_UNCALIBRATED_LIMITATION,
    LimitationNotice,
    ScoringInvariantError,
    build_single_task_limitation,
    enforce_assessment_cross_field_invariants,
    normalize_band_or_none,
)
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import SafeBM25Retriever
from services.scoring.rubric import (
    PROTOCOL_VERSION,
    RUBRIC_VERSION,
    get_task_criteria_order,
)
from services.scoring.writing_composite import (
    MISSING_VISUAL_SOURCE_LIMITATION,
    TASK1_VISUAL_CONTEXT_MISSING_LIMITATION,
    analyze_task1_prompt,
)
from services.verifier.text_verifier import (
    MAX_EVIDENCE_ID_LENGTH,
    CandidateTextEvidence,
    TextVerificationResult,
    VerifiedTextEvidence,
    verify_text_evidence_batch,
)


@dataclass(slots=True, frozen=True)
class ValidatedCriterionResult:
    code: str
    band: Decimal | None
    rationale: str
    rationale_vi: str | None


@dataclass(slots=True, frozen=True)
class MaterializedAssessmentResult:
    quality: str
    overall_estimate: Decimal | None
    criteria: list[ValidatedCriterionResult]
    evidence: list[VerifiedTextEvidence]
    limitations: list[LimitationNotice]
    version_rubric: str
    version_protocol: str
    version_model: str | None
    version_calibration: str | None


def _sanitize_model_id(raw_model_id: object) -> str | None:
    if not isinstance(raw_model_id, str) or "\x00" in raw_model_id:
        return None
    cleaned = raw_model_id.strip()
    return cleaned if cleaned else None


def _sanitize_extra_limitations(
    raw_limitations: tuple[LimitationNotice, ...] | list[LimitationNotice],
) -> tuple[LimitationNotice, ...]:
    safe: list[LimitationNotice] = []
    seen_codes: set[str] = set()
    for item in raw_limitations:
        if (
            isinstance(item, LimitationNotice)
            and isinstance(item.code, str)
            and 1 <= len(item.code.strip()) <= 128
            and "\x00" not in item.code
            and isinstance(item.message, str)
            and bool(item.message.strip())
            and "\x00" not in item.message
            and (item.message_vi is None or (isinstance(item.message_vi, str) and "\x00" not in item.message_vi))
        ):
            code_clean = item.code.strip()
            if code_clean not in seen_codes:
                seen_codes.add(code_clean)
                safe.append(
                    LimitationNotice(
                        code=code_clean,
                        message=item.message.strip(),
                        message_vi=(
                            item.message_vi.strip()
                            if isinstance(item.message_vi, str) and item.message_vi.strip()
                            else None
                        ),
                    )
                )
    return tuple(safe)


def _examiner_is_fixture(examiner: ExaminerPort | None) -> bool:
    if examiner is None:
        return False
    if bool(getattr(examiner, "is_fixture", False)) or getattr(examiner, "model_family", None) == "fixture":
        return True
    static_model = getattr(examiner, "model_id", None) or getattr(examiner, "model", None)
    return is_fixture_model(
        static_model if isinstance(static_model, str) else None,
        provider_id=getattr(examiner, "provider_id", None),
    )


def _strip_ungrounded_ta_evidence(ev: RawExaminerEvaluation) -> RawExaminerEvaluation:
    filtered = [item for item in ev.evidence if getattr(item, "criterion", None) != "TA"]
    if len(filtered) == len(ev.evidence):
        return ev
    return replace(ev, evidence=filtered)


def _extract_validated_criteria(
    ev: RawExaminerEvaluation,
    *,
    locale: str,
    task: str = "task2",
    ungrounded_academic_task1: bool = False,
) -> tuple[dict[str, Decimal | None], list[ValidatedCriterionResult]]:
    """Validate criterion codes, exact half-band domain (`[1.0..9.0]` step `0.5`), and non-empty rationales (`BE-005`)."""
    criteria_order = get_task_criteria_order(task)
    if _sanitize_model_id(ev.model_id) is None:
        raise ScoringInvariantError("Examiner evaluation missing valid model_id.")
    if not isinstance(ev.criteria, list) or len(ev.criteria) != len(criteria_order):
        raise ScoringInvariantError(f"Missing or duplicate {task} criteria.")

    by_code: dict[str, object] = {}
    for item in ev.criteria:
        if not isinstance(item.code, str) or item.code in by_code or item.code not in criteria_order:
            raise ScoringInvariantError(f"Unexpected or duplicate {task} criterion: {item.code!r}")
        by_code[item.code] = item

    criteria_bands: dict[str, Decimal | None] = {}
    validated_criteria: list[ValidatedCriterionResult] = []
    for code in criteria_order:
        raw_c = ev.criteria[[c.code for c in ev.criteria].index(code)]
        if not isinstance(raw_c.rationale, str) or "\x00" in raw_c.rationale or not raw_c.rationale.strip():
            raise ScoringInvariantError(f"Criterion {code} missing valid rationale.")
        if raw_c.rationale_vi is not None and (
            not isinstance(raw_c.rationale_vi, str) or "\x00" in raw_c.rationale_vi
        ):
            raise ScoringInvariantError(f"Criterion {code} contains invalid rationale_vi.")

        b = normalize_band_or_none(raw_c.band)
        if ungrounded_academic_task1 and code == "TA":
            # Fail closed honestly: never retain or confirm TA band without grounded chart/visual source!
            criteria_bands["TA"] = None
            ungrounded_en = (
                "Task Achievement (TA) withheld as null because the Academic Task 1 prompt references an "
                "external visual without grounded source data in sw-api-v1; factual chart numbers are never fabricated."
            )
            ungrounded_vi = (
                "Điểm TA được giữ là null vì đề Academic Task 1 tham chiếu biểu đồ/hình ảnh bên ngoài nhưng "
                "thiếu dữ liệu nguồn trong sw-api-v1; hệ thống không bịa hay xác nhận số liệu biểu đồ."
                if locale == "vi"
                else None
            )
            validated_criteria.append(
                ValidatedCriterionResult(
                    code="TA",
                    band=None,
                    rationale=ungrounded_en if b is not None else raw_c.rationale.strip(),
                    rationale_vi=ungrounded_vi
                    if b is not None
                    else (
                        raw_c.rationale_vi.strip()
                        if isinstance(raw_c.rationale_vi, str) and raw_c.rationale_vi.strip()
                        else ungrounded_vi
                    ),
                )
            )
            continue

        if b is None:
            raise ScoringInvariantError(f"Criterion {code} missing valid band.")

        criteria_bands[code] = b
        r_vi = raw_c.rationale_vi.strip() if isinstance(raw_c.rationale_vi, str) and raw_c.rationale_vi.strip() else None
        if locale == "vi" and not r_vi:
            r_vi = f"[{code}] {raw_c.rationale.strip()}"
        validated_criteria.append(
            ValidatedCriterionResult(
                code=code,
                band=b,
                rationale=raw_c.rationale.strip(),
                rationale_vi=r_vi,
            )
        )
    return criteria_bands, validated_criteria


def _extract_locked_evidence_inventory(
    ev: RawExaminerEvaluation,
    *,
    raw_answer: str,
    allowed_criteria: tuple[str, ...],
) -> tuple[list[RawEvidenceItem], dict[str, RawEvidenceItem], dict[str, tuple[str, int, int]]] | None:
    """Extract ordered original evidence inventory and lock any spans already verified on pass 1 (`BE-RR-001`)."""
    if not isinstance(ev.evidence, list) or not ev.evidence:
        return None
    ordered: list[RawEvidenceItem] = []
    by_id: dict[str, RawEvidenceItem] = {}
    locked_spans: dict[str, tuple[str, int, int]] = {}

    for item in ev.evidence:
        if not isinstance(item.id, str) or "\x00" in item.id or not item.id.strip():
            return None
        ev_id = item.id.strip()
        if len(ev_id) > MAX_EVIDENCE_ID_LENGTH or ev_id in by_id:
            return None
        if not isinstance(item.criterion, str) or item.criterion not in allowed_criteria:
            return None
        if item.comment is not None and (not isinstance(item.comment, str) or "\x00" in item.comment):
            return None
        normalized_item = RawEvidenceItem(
            id=ev_id,
            criterion=item.criterion,
            quote=item.quote,
            start=item.start,
            end=item.end,
            comment=item.comment,
        )
        ordered.append(normalized_item)
        by_id[ev_id] = normalized_item

        single_ver = verify_text_evidence_batch(
            raw_answer,
            [
                CandidateTextEvidence(
                    id=ev_id,
                    criterion=item.criterion,
                    quote=item.quote,
                    start=item.start,
                    end=item.end,
                    comment=item.comment,
                )
            ],
            allowed_criteria=allowed_criteria,
        )
        if single_ver.ok and len(single_ver.verified) == 1:
            v0 = single_ver.verified[0]
            locked_spans[ev_id] = (v0.quote, v0.start, v0.end)

    return ordered, by_id, locked_spans


def _validate_and_reconstruct_span_only_repair(
    *,
    selected_eval: RawExaminerEvaluation,
    criteria_bands: dict[str, Decimal | None],
    repaired_eval: RawExaminerEvaluation,
    raw_answer: str,
    locale: str,
    task: str = "task2",
    ungrounded_academic_task1: bool = False,
    allowed_criteria: tuple[str, ...],
) -> tuple[str, TextVerificationResult | None]:
    """Enforce strict judgment & ID/criterion immutability on repair and reconstruct strictly from `selected_eval`."""
    criteria_order = get_task_criteria_order(task)
    if _sanitize_model_id(repaired_eval.model_id) != _sanitize_model_id(selected_eval.model_id):
        return ("drift", None)

    if len(repaired_eval.criteria) > 0:
        try:
            repaired_bands, _ = _extract_validated_criteria(
                repaired_eval,
                locale=locale,
                task=task,
                ungrounded_academic_task1=ungrounded_academic_task1,
            )
        except ScoringInvariantError:
            return ("drift", None)
        if repaired_bands != criteria_bands:
            return ("drift", None)

        orig_crit_by_code = {c.code: c for c in selected_eval.criteria}
        rep_crit_by_code = {c.code: c for c in repaired_eval.criteria}
        for code in criteria_order:
            orig_c = orig_crit_by_code.get(code)
            rep_c = rep_crit_by_code.get(code)
            if orig_c is None or rep_c is None:
                return ("drift", None)
            if rep_c.rationale.strip() != orig_c.rationale.strip():
                return ("drift", None)
            if rep_c.rationale_vi is not None:
                orig_vi = orig_c.rationale_vi.strip() if isinstance(orig_c.rationale_vi, str) else None
                if orig_vi is None or rep_c.rationale_vi.strip() != orig_vi:
                    return ("drift", None)

    inventory = _extract_locked_evidence_inventory(
        selected_eval,
        raw_answer=raw_answer,
        allowed_criteria=allowed_criteria,
    )
    if inventory is None:
        return ("verification_failed", None)
    orig_ordered, orig_by_id, locked_spans = inventory

    if not isinstance(repaired_eval.evidence, list) or not repaired_eval.evidence:
        return ("verification_failed", None)

    rep_by_id: dict[str, RawEvidenceItem] = {}
    rep_criteria_seen: set[str] = set()
    for rep_item in repaired_eval.evidence:
        if not isinstance(rep_item.id, str) or "\x00" in rep_item.id or not rep_item.id.strip():
            return ("verification_failed", None)
        rid = rep_item.id.strip()
        if len(rid) > MAX_EVIDENCE_ID_LENGTH or rid in rep_by_id:
            return ("drift", None)
        rep_by_id[rid] = rep_item
        if isinstance(rep_item.criterion, str):
            rep_criteria_seen.add(rep_item.criterion.strip())

    for ev_id, rep_item in rep_by_id.items():
        orig_item = orig_by_id.get(ev_id)
        if orig_item is None:
            continue
        if not isinstance(rep_item.criterion, str) or rep_item.criterion.strip() != orig_item.criterion:
            return ("drift", None)
        if rep_item.comment is not None:
            if not isinstance(rep_item.comment, str) or "\x00" in rep_item.comment:
                return ("drift", None)
            if orig_item.comment is None or rep_item.comment.strip() != orig_item.comment.strip():
                return ("drift", None)

    required_criteria = {item.criterion for item in orig_ordered}
    if not required_criteria.issubset(rep_criteria_seen):
        return ("verification_failed", None)
    if set(rep_by_id.keys()) != set(orig_by_id.keys()):
        return ("drift", None)

    reconstructed_candidates = [
        CandidateTextEvidence(
            id=orig_item.id,
            criterion=orig_item.criterion,
            quote=rep_by_id[orig_item.id].quote,
            start=rep_by_id[orig_item.id].start,
            end=rep_by_id[orig_item.id].end,
            comment=orig_item.comment,
        )
        for orig_item in orig_ordered
    ]
    ver_res_2 = verify_text_evidence_batch(
        raw_answer,
        reconstructed_candidates,
        allowed_criteria=allowed_criteria,
    )
    if not ver_res_2.ok or len(ver_res_2.verified) != len(orig_ordered):
        return ("verification_failed", None)

    for v_item in ver_res_2.verified:
        if v_item.id in locked_spans and (v_item.quote, v_item.start, v_item.end) != locked_spans[v_item.id]:
            return ("drift", None)

    return ("ok", ver_res_2)


def _to_candidates(ev: RawExaminerEvaluation) -> list[CandidateTextEvidence]:
    return [
        CandidateTextEvidence(
            id=item.id,
            criterion=item.criterion,
            quote=item.quote,
            start=item.start,
            end=item.end,
            comment=item.comment,
        )
        for item in ev.evidence
    ]


def _human_review_fallback(
    *,
    task: str = "task2",
    reason_code: str,
    message_en: str,
    message_vi: str,
    locale: str,
    model_id: str | None,
    calibration_version: str | None,
    extra_limitations: tuple[LimitationNotice, ...] = (),
) -> MaterializedAssessmentResult:
    criteria_order = get_task_criteria_order(task)
    criteria = [
        ValidatedCriterionResult(
            code=code,
            band=None,
            rationale=f"Withheld pending human review ({reason_code}); unassessed band is null, never 0.",
            rationale_vi=(
                f"Tạm giữ chờ người chấm kiểm tra ({reason_code}); band chưa chấm được giữ là null, không bao giờ gán 0."
                if locale == "vi"
                else None
            ),
        )
        for code in criteria_order
    ]
    lims = [
        build_single_task_limitation(task),
        LimitationNotice(
            code=reason_code,
            message=message_en,
            message_vi=message_vi if locale == "vi" else None,
        ),
    ]
    for extra in _sanitize_extra_limitations(extra_limitations):
        if all(existing.code != extra.code for existing in lims):
            lims.append(extra)
    return MaterializedAssessmentResult(
        quality="needs_human_review",
        overall_estimate=None,
        criteria=criteria,
        evidence=[],
        limitations=lims,
        version_rubric=RUBRIC_VERSION,
        version_protocol=PROTOCOL_VERSION,
        version_model=_sanitize_model_id(model_id),
        version_calibration=calibration_version,
    )


def _ensure_bilingual_comment(comment: str | None, criterion: str, locale: str) -> str | None:
    if locale != "vi":
        return comment
    if not comment:
        return f"Trích dẫn nguyên văn làm bằng chứng cho tiêu chí {criterion}."
    if all(ord(ch) < 128 for ch in comment):
        return f"[Tiêu chí {criterion}] {comment}"
    return comment


async def execute_blind_writing_scoring(
    *,
    task: str = "task2",
    prompt: str,
    answer: str,
    mode: str,
    locale: str,
    consent_cloud_text: bool,
    primary_examiner: ExaminerPort,
    secondary_examiner: ExaminerPort | None = None,
    tie_breaker_examiner: ExaminerPort | None = None,
    retriever: SafeBM25Retriever | None = None,
    calibration_version: str | None = None,
    max_repairs: int = 1,
    calibration_registry: Mapping[str, CalibrationArtifactEntry] | None = None,
    academic_visual_grounded: bool | None = None,
) -> MaterializedAssessmentResult:
    """Run blind Writing scoring (`task2` or opt-in local `task1`), dual-examiner family & 0.5-threshold adjudication,
    authoritative calibration gating, Academic Task 1 visual-source honesty guard, deterministic 0-based Unicode
    code-point verification, score-immutable bounded repair, and cross-field invariant enforcement.
    """
    criteria_order = get_task_criteria_order(task)
    task1_analysis = analyze_task1_prompt(prompt) if task == "task1" else None
    if task == "task1" and academic_visual_grounded is not None:
        ungrounded_academic_task1 = not academic_visual_grounded
    else:
        ungrounded_academic_task1 = bool(
            task1_analysis is not None
            and task1_analysis.subtype == "academic_report"
            and not task1_analysis.has_grounded_source_context
        )
    allowed_evidence_criteria: tuple[str, ...] = (
        ("CC", "LR", "GRA") if ungrounded_academic_task1 else criteria_order
    )

    primary_is_fixture = _examiner_is_fixture(primary_examiner)
    secondary_is_fixture = _examiner_is_fixture(secondary_examiner)
    primary_provider = getattr(primary_examiner, "provider_id", None)
    secondary_provider = getattr(secondary_examiner, "provider_id", None) if secondary_examiner is not None else None

    # BE-001 & BE-002: Fail-closed pre-dispatch gates for Mock mode and dual-examiner fixture usage
    if mode == "mock":
        if task == "task1" or not has_verified_mock_calibration(
            calibration_version,
            rubric_version=RUBRIC_VERSION,
            protocol_version=PROTOCOL_VERSION,
            is_fixture=primary_is_fixture,
            provider_id=primary_provider,
            secondary_is_fixture=secondary_is_fixture,
            secondary_provider_id=secondary_provider,
            registry=calibration_registry,
        ):
            return _human_review_fallback(
                task=task,
                reason_code="mock_calibration_unavailable",
                message_en="Mock mode requires a verified human-calibrated cohort artifact matching active model, rubric, and protocol; withheld without downgrading.",
                message_vi="Chế độ thi thử (Mock) yêu cầu artifact hiệu chuẩn trên tập chấm người thật đã xác minh khớp model, rubric và protocol; tạm giữ chờ kiểm tra thay vì hạ cấp.",
                locale=locale,
                model_id=None,
                calibration_version=None,
            )
        if secondary_examiner is None:
            return _human_review_fallback(
                task=task,
                reason_code="dual_examiner_family_unavailable",
                message_en="Mock mode requires dual-examiner cross-scoring across two distinct verified model families.",
                message_vi="Chế độ thi thử (Mock) bắt buộc chấm chéo hai giám khảo thuộc hai họ model độc lập đã xác minh.",
                locale=locale,
                model_id=None,
                calibration_version=None,
            )

    if mode == "advanced" and secondary_examiner is None:
        return _human_review_fallback(
            task=task,
            reason_code="dual_examiner_family_unavailable",
            message_en="Advanced mode requires dual-examiner cross-scoring across two distinct verified non-fixture model families.",
            message_vi="Chế độ nâng cao (Advanced) bắt buộc chấm chéo hai giám khảo thuộc hai họ model thực độc lập đã xác minh.",
            locale=locale,
            model_id=None,
            calibration_version=None,
        )

    if secondary_examiner is not None and (primary_is_fixture or secondary_is_fixture):
        return _human_review_fallback(
            task=task,
            reason_code="dual_examiner_family_unavailable",
            message_en="Dual-examiner cross-scoring requires two distinct verified non-fixture model families.",
            message_vi="Chấm chéo hai giám khảo yêu cầu hai họ model thực độc lập đã xác minh (không dùng fixture).",
            locale=locale,
            model_id=None,
            calibration_version=None,
        )

    hits = tuple(retriever.retrieve(prompt, top_k=2)) if (retriever is not None and task == "task2") else ()
    blind_input = BlindScoringInput(
        task=task,
        mode=mode,
        prompt=prompt,
        answer=answer,
        locale=locale,
        reference_hits=hits,
    )

    observed_limitations: list[LimitationNotice] = []
    if ungrounded_academic_task1:
        observed_limitations.extend(
            [TASK1_VISUAL_CONTEXT_MISSING_LIMITATION, MISSING_VISUAL_SOURCE_LIMITATION]
        )

    def _record_limitations(ev: RawExaminerEvaluation | None) -> None:
        if ev is not None:
            observed_limitations.extend(_sanitize_extra_limitations(ev.extra_limitations))

    repairs_remaining = max(0, int(max_repairs))

    try:
        raw_a = await primary_examiner.evaluate(
            blind_input, consent_cloud_text=consent_cloud_text, examiner_role="examiner_a"
        )
    except ValueError:
        raw_a = None
    _record_limitations(raw_a)

    if raw_a is None and repairs_remaining > 0:
        repairs_remaining -= 1
        try:
            raw_a = await primary_examiner.evaluate(
                blind_input,
                consent_cloud_text=consent_cloud_text,
                examiner_role="examiner_a",
                repair_feedback="Previous output was not valid structured rubric JSON.",
            )
        except ValueError:
            raw_a = None
        _record_limitations(raw_a)

    if raw_a is None:
        return _human_review_fallback(
            task=task,
            reason_code="malformed_examiner_output",
            message_en="Examiner output failed schema parsing after bounded repair; routed to needs_human_review.",
            message_vi="Kết quả chấm tự động lỗi định dạng sau bước sửa giới hạn; chuyển sang chờ người kiểm tra.",
            locale=locale,
            model_id=None,
            calibration_version=None,
            extra_limitations=tuple(observed_limitations),
        )

    if ungrounded_academic_task1:
        raw_a = _strip_ungrounded_ta_evidence(raw_a)

    model_a_id = _sanitize_model_id(raw_a.model_id)
    try:
        criteria_bands, validated_criteria = _extract_validated_criteria(
            raw_a,
            locale=locale,
            task=task,
            ungrounded_academic_task1=ungrounded_academic_task1,
        )
    except ScoringInvariantError:
        return _human_review_fallback(
            task=task,
            reason_code="rubric_invariant_violation",
            message_en="Examiner output violated exact half-band or rubric completeness invariants; routed to needs_human_review.",
            message_vi="Kết quả chấm vi phạm ràng buộc thang điểm 0.5 hoặc thiếu tiêu chí; chuyển sang needs_human_review.",
            locale=locale,
            model_id=model_a_id,
            calibration_version=None,
            extra_limitations=tuple(observed_limitations),
        )

    selected_eval: RawExaminerEvaluation = raw_a
    consensus_candidates: list[RawExaminerEvaluation] = [raw_a]
    eval_owner_map: dict[int, tuple[ExaminerPort, str]] = {
        id(raw_a): (primary_examiner, "examiner_a_repair"),
    }
    provenance_model_id: str | None = model_a_id
    model_b_id: str | None = None
    invoked_tie_breaker_eval: RawExaminerEvaluation | None = None

    # Dual-examiner blind cross-scoring & model-family independence check (`BE-002`, `BE-003`)
    if secondary_examiner is not None:
        raw_b: RawExaminerEvaluation | None = None
        try:
            raw_b = await secondary_examiner.evaluate(
                blind_input, consent_cloud_text=consent_cloud_text, examiner_role="examiner_b"
            )
            _record_limitations(raw_b)
            if ungrounded_academic_task1 and raw_b is not None:
                raw_b = _strip_ungrounded_ta_evidence(raw_b)
            assert raw_b is not None
            _extract_validated_criteria(
                raw_b,
                locale=locale,
                task=task,
                ungrounded_academic_task1=ungrounded_academic_task1,
            )
        except (ValueError, ScoringInvariantError, AssertionError):
            _record_limitations(raw_b)
            return _human_review_fallback(
                task=task,
                reason_code="rubric_invariant_violation",
                message_en="Secondary blind examiner output failed schema or exact half-band validation; routed to needs_human_review.",
                message_vi="Kết quả của giám khảo độc lập thứ hai lỗi định dạng hoặc thang điểm 0.5; chuyển sang needs_human_review.",
                locale=locale,
                model_id=provenance_model_id,
                calibration_version=None,
                extra_limitations=tuple(observed_limitations),
            )

        eval_owner_map[id(raw_b)] = (secondary_examiner, "examiner_b_repair")
        model_b_id = _sanitize_model_id(raw_b.model_id)
        provenance_model_id = f"examiner_a={model_a_id};examiner_b={model_b_id}"

        if not are_independent_model_families(
            model_a_id,
            model_b_id,
            provider_a=primary_provider,
            provider_b=secondary_provider,
            is_fixture_a=primary_is_fixture,
            is_fixture_b=secondary_is_fixture,
        ):
            return _human_review_fallback(
                task=task,
                reason_code="dual_examiner_family_unavailable",
                message_en="Blind examiners share a model family or reported unverified model provenance; consensus withheld.",
                message_vi="Hai giám khảo thuộc cùng một họ model hoặc chưa xác minh nguồn gốc model; từ chối hợp nhất điểm.",
                locale=locale,
                model_id=provenance_model_id,
                calibration_version=None,
                extra_limitations=tuple(observed_limitations),
            )

        captured_c: list[RawExaminerEvaluation] = []

        async def _run_tie_breaker() -> RawExaminerEvaluation:
            assert tie_breaker_examiner is not None
            ev_c = await tie_breaker_examiner.evaluate(
                blind_input,
                consent_cloud_text=consent_cloud_text,
                examiner_role="examiner_c",
            )
            if ungrounded_academic_task1:
                ev_c = _strip_ungrounded_ta_evidence(ev_c)
            captured_c.append(ev_c)
            _record_limitations(ev_c)
            return ev_c

        try:
            tie_fn = _run_tie_breaker if tie_breaker_examiner is not None else None
            adj = await adjudicate_blind_evaluations(raw_a, raw_b, tie_breaker=tie_fn, task=task)
        except (ValueError, ScoringInvariantError):
            adj = None

        invoked_tie_breaker_eval = adj.tie_breaker_eval if (adj is not None and adj.tie_breaker_eval is not None) else (
            captured_c[0] if captured_c else None
        )
        if invoked_tie_breaker_eval is not None:
            eval_c = invoked_tie_breaker_eval
            if tie_breaker_examiner is not None:
                eval_owner_map[id(eval_c)] = (tie_breaker_examiner, "examiner_c_repair")
            model_c_id = _sanitize_model_id(eval_c.model_id)
            if model_c_id is not None:
                provenance_model_id = f"{provenance_model_id};examiner_c={model_c_id}"
            tie_provider = getattr(tie_breaker_examiner, "provider_id", None)
            tie_is_fixture = _examiner_is_fixture(tie_breaker_examiner)
            try:
                _extract_validated_criteria(
                    eval_c,
                    locale=locale,
                    task=task,
                    ungrounded_academic_task1=ungrounded_academic_task1,
                )
                c_indep = are_independent_model_families(
                    model_a_id,
                    model_c_id,
                    provider_a=primary_provider,
                    provider_b=tie_provider,
                    is_fixture_a=primary_is_fixture,
                    is_fixture_b=tie_is_fixture,
                ) and are_independent_model_families(
                    model_b_id,
                    model_c_id,
                    provider_a=secondary_provider,
                    provider_b=tie_provider,
                    is_fixture_a=secondary_is_fixture,
                    is_fixture_b=tie_is_fixture,
                )
            except ScoringInvariantError:
                c_indep = False
            if not c_indep:
                return _human_review_fallback(
                    task=task,
                    reason_code="dual_examiner_family_unavailable",
                    message_en="Tie-breaker examiner lacked an independent verified model family or valid rubric bands; routed to needs_human_review.",
                    message_vi="Giám khảo phân xử thứ ba không thuộc họ model độc lập đã xác minh hoặc sai thang điểm; chuyển sang needs_human_review.",
                    locale=locale,
                    model_id=provenance_model_id,
                    calibration_version=None,
                    extra_limitations=tuple(observed_limitations),
                )

        if adj is None or adj.needs_human_review or adj.selected is None:
            return _human_review_fallback(
                task=task,
                reason_code=(adj.reason_code if adj and adj.reason_code else "examiner_disagreement_needs_human_review"),
                message_en="Blind examiners disagreed by >= 0.5 band without tie-breaker consensus; routed to needs_human_review rather than mechanically averaging.",
                message_vi="Hai giám khảo độc lập lệch nhau >= 0.5 band và không đạt đồng thuận; chuyển sang needs_human_review thay vì cộng trung bình cơ học.",
                locale=locale,
                model_id=provenance_model_id,
                calibration_version=None,
                extra_limitations=tuple(observed_limitations),
            )
        selected_eval = adj.selected
        consensus_candidates = list(adj.consensus_candidates) if adj.consensus_candidates else [selected_eval]
        criteria_bands, validated_criteria = _extract_validated_criteria(
            selected_eval,
            locale=locale,
            task=task,
            ungrounded_academic_task1=ungrounded_academic_task1,
        )

    # Authoritative post-evaluation calibration check against ALL participating runtime examiners (`BE-001`)
    cal_verified = False
    cal_effective_version: str | None = None
    if task == "task2" and not ungrounded_academic_task1:
        cal_decision = evaluate_calibration_gate(
            calibration_version=calibration_version,
            model_id=model_a_id,
            rubric_version=RUBRIC_VERSION,
            protocol_version=PROTOCOL_VERSION,
            is_fixture=primary_is_fixture,
            provider_id=primary_provider,
            secondary_model_id=model_b_id,
            secondary_provider_id=secondary_provider,
            secondary_is_fixture=secondary_is_fixture,
            require_model_match=True,
            registry=calibration_registry,
        )
        if cal_decision.verified and invoked_tie_breaker_eval is not None:
            cal_decision = evaluate_calibration_gate(
                calibration_version=calibration_version,
                model_id=_sanitize_model_id(invoked_tie_breaker_eval.model_id),
                rubric_version=RUBRIC_VERSION,
                protocol_version=PROTOCOL_VERSION,
                is_fixture=_examiner_is_fixture(tie_breaker_examiner),
                provider_id=getattr(tie_breaker_examiner, "provider_id", None) if tie_breaker_examiner is not None else None,
                require_model_match=True,
                registry=calibration_registry,
            )
        cal_verified = cal_decision.verified
        cal_effective_version = cal_decision.effective_calibration_version if cal_decision.verified else None

    if mode == "mock" and not cal_verified:
        return _human_review_fallback(
            task=task,
            reason_code="mock_calibration_unavailable",
            message_en="Reported runtime model provenance did not match a verified Mock calibration artifact; withheld for human review.",
            message_vi="Model thực tế trả về không khớp artifact hiệu chuẩn thi thử (Mock) đã xác minh; tạm giữ chờ kiểm tra.",
            locale=locale,
            model_id=provenance_model_id,
            calibration_version=None,
            extra_limitations=tuple(observed_limitations),
        )

    effective_calibration_version = cal_effective_version if cal_verified else None
    if ungrounded_academic_task1:
        quality = "incomplete"
    else:
        quality = "calibrated" if cal_verified else "provisional"

    # Deterministic 0-based Unicode code-point verification across consensus candidates (`LEARNER-DEFECT-01`)
    ver_res: TextVerificationResult | None = None
    first_ver_res: TextVerificationResult | None = None
    for idx, cand in enumerate(consensus_candidates):
        cand_ver = verify_text_evidence_batch(
            answer,
            _to_candidates(cand),
            allowed_criteria=allowed_evidence_criteria,
        )
        if idx == 0:
            first_ver_res = cand_ver
        if cand_ver.ok and len(cand_ver.verified) > 0:
            selected_eval = cand
            criteria_bands, validated_criteria = _extract_validated_criteria(
                selected_eval,
                locale=locale,
                task=task,
                ungrounded_academic_task1=ungrounded_academic_task1,
            )
            ver_res = cand_ver
            break

    if ver_res is None:
        ver_res = first_ver_res or verify_text_evidence_batch(
            answer,
            _to_candidates(selected_eval),
            allowed_criteria=allowed_evidence_criteria,
        )

    # Bounded span-only score- & judgment-immutable repair on the actual owner of `selected_eval` (`BE-004`, `BE-RR-001`, `BE-12-016`)
    repairable_inventory = (
        _extract_locked_evidence_inventory(
            selected_eval,
            raw_answer=answer,
            allowed_criteria=allowed_evidence_criteria,
        )
        if (not ver_res.ok or len(ver_res.verified) == 0)
        else None
    )
    while (
        (not ver_res.ok or len(ver_res.verified) == 0)
        and repairable_inventory is not None
        and repairs_remaining > 0
    ):
        repairs_remaining -= 1
        repair_examiner, repair_role = eval_owner_map.get(
            id(selected_eval),
            (primary_examiner, "examiner_a_repair"),
        )
        locked_ids_str = ", ".join(
            f"{item.id}:{item.criterion}"
            for item in selected_eval.evidence
            if isinstance(item.id, str) and isinstance(item.criterion, str)
        )
        issue_summary = (
            ("; ".join(f"{i.evidence_id}: {i.reason}" for i in ver_res.issues) or "empty_evidence")
            + f" | LOCKED_EVIDENCE_IDS: [{locked_ids_str}]"
        )
        try:
            repaired_eval = await repair_examiner.evaluate(
                blind_input,
                consent_cloud_text=consent_cloud_text,
                examiner_role=repair_role,
                repair_feedback=issue_summary,
            )
        except ValueError:
            repaired_eval = None
        _record_limitations(repaired_eval)

        if repaired_eval is None:
            break
        if ungrounded_academic_task1:
            repaired_eval = _strip_ungrounded_ta_evidence(repaired_eval)

        repair_status, reconstructed_ver = _validate_and_reconstruct_span_only_repair(
            selected_eval=selected_eval,
            criteria_bands=criteria_bands,
            repaired_eval=repaired_eval,
            raw_answer=answer,
            locale=locale,
            task=task,
            ungrounded_academic_task1=ungrounded_academic_task1,
            allowed_criteria=allowed_evidence_criteria,
        )
        if repair_status == "drift":
            return _human_review_fallback(
                task=task,
                reason_code="score_drift_on_repair",
                message_en="Evidence repair attempted to mutate adjudicated criterion bands, model provenance, evidence IDs/criteria, or assessment judgment; withheld for human review.",
                message_vi="Bước sửa trích dẫn bằng chứng làm lệch điểm tiêu chí, nguồn model, mã bằng chứng hoặc nhận định đã chấm; chuyển sang needs_human_review.",
                locale=locale,
                model_id=provenance_model_id,
                calibration_version=effective_calibration_version,
                extra_limitations=tuple(observed_limitations),
            )
        if repair_status == "ok" and reconstructed_ver is not None:
            ver_res = reconstructed_ver
            break

    if not ver_res.ok or len(ver_res.verified) == 0:
        return _human_review_fallback(
            task=task,
            reason_code="evidence_verification_failed",
            message_en="Automated evidence quotes failed deterministic 0-based Unicode code-point verification against raw essay after bounded repair.",
            message_vi="Trích dẫn bằng chứng tự động không khớp với bài viết gốc sau bước sửa giới hạn; chuyển sang needs_human_review.",
            locale=locale,
            model_id=provenance_model_id,
            calibration_version=effective_calibration_version,
            extra_limitations=tuple(observed_limitations),
        )

    try:
        overall = enforce_assessment_cross_field_invariants(
            task=task,
            quality=quality,
            criteria_bands=criteria_bands,
            calibration_version=effective_calibration_version,
        )
    except ScoringInvariantError:
        return _human_review_fallback(
            task=task,
            reason_code="rubric_invariant_violation",
            message_en="Examiner output violated half-band or rubric completeness invariants; routed to needs_human_review.",
            message_vi="Kết quả chấm vi phạm ràng buộc thang điểm 0.5 hoặc thiếu tiêu chí; chuyển sang needs_human_review.",
            locale=locale,
            model_id=provenance_model_id,
            calibration_version=None,
            extra_limitations=tuple(observed_limitations),
        )

    final_evidence = [
        VerifiedTextEvidence(
            id=ev.id,
            criterion=ev.criterion,
            quote=ev.quote,
            start=ev.start,
            end=ev.end,
            comment=_ensure_bilingual_comment(ev.comment, ev.criterion, locale),
            relocalized=ev.relocalized,
        )
        for ev in ver_res.verified
    ]

    limitations: list[LimitationNotice] = [build_single_task_limitation(task)]
    if quality in {"provisional", "incomplete"}:
        limitations.append(PROVISIONAL_UNCALIBRATED_LIMITATION)
    for extra in _sanitize_extra_limitations(observed_limitations):
        if all(existing.code != extra.code for existing in limitations):
            limitations.append(extra)

    return MaterializedAssessmentResult(
        quality=quality,
        overall_estimate=overall,
        criteria=validated_criteria,
        evidence=final_evidence,
        limitations=limitations,
        version_rubric=RUBRIC_VERSION,
        version_protocol=PROTOCOL_VERSION,
        version_model=provenance_model_id,
        version_calibration=effective_calibration_version,
    )


async def execute_blind_task2_scoring(
    *,
    prompt: str,
    answer: str,
    mode: str,
    locale: str,
    consent_cloud_text: bool,
    primary_examiner: ExaminerPort,
    secondary_examiner: ExaminerPort | None = None,
    tie_breaker_examiner: ExaminerPort | None = None,
    retriever: SafeBM25Retriever | None = None,
    calibration_version: str | None = None,
    max_repairs: int = 1,
    calibration_registry: Mapping[str, CalibrationArtifactEntry] | None = None,
) -> MaterializedAssessmentResult:
    return await execute_blind_writing_scoring(
        task="task2",
        prompt=prompt,
        answer=answer,
        mode=mode,
        locale=locale,
        consent_cloud_text=consent_cloud_text,
        primary_examiner=primary_examiner,
        secondary_examiner=secondary_examiner,
        tie_breaker_examiner=tie_breaker_examiner,
        retriever=retriever,
        calibration_version=calibration_version,
        max_repairs=max_repairs,
        calibration_registry=calibration_registry,
    )


async def execute_blind_task1_scoring(
    *,
    prompt: str,
    answer: str,
    mode: str,
    locale: str,
    consent_cloud_text: bool,
    primary_examiner: ExaminerPort,
    max_repairs: int = 1,
) -> MaterializedAssessmentResult:
    return await execute_blind_writing_scoring(
        task="task1",
        prompt=prompt,
        answer=answer,
        mode=mode,
        locale=locale,
        consent_cloud_text=consent_cloud_text,
        primary_examiner=primary_examiner,
        secondary_examiner=None,
        tie_breaker_examiner=None,
        retriever=None,
        calibration_version=None,
        max_repairs=max_repairs,
    )
