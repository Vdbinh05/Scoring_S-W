"""Learner dispute intake (`POST /api/v1/assessments/{assessment_id}/disputes`) and owner/admin metadata read."""
from __future__ import annotations

from datetime import UTC
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.models import Assessment, Dispute, Submission
from app.deps import AuthDep, CsrfAuthDep, DbSessionDep, IdempotencyKeyDep, RateLimitDep
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.schemas import (
    CreateDisputeRequest,
    CreateDisputeResponse,
    DisputeListResponse,
    DisputeMetadataItem,
)
from app.services.idempotency import execute_idempotent
from services.scoring.invariants import normalize_band_or_none
from services.scoring.rubric import (
    SPEAKING_CRITERIA_ORDER,
    TASK1_CRITERIA_ORDER,
    TASK2_CRITERIA_ORDER,
)

router = APIRouter(prefix="/api/v1", tags=["disputes"])

_CLASSIFICATION_BY_REF_KIND: dict[str, str] = {
    "self_report": "unverified_dispute",
    "human_same_submission": "same_submission_delta",
    "observable_error": "observable_defect_triage",
}

_TASK_CRITERIA_MAP: dict[str, frozenset[str]] = {
    "task2": frozenset(TASK2_CRITERIA_ORDER),
    "task1": frozenset(TASK1_CRITERIA_ORDER),
    "speaking_full": frozenset(SPEAKING_CRITERIA_ORDER),
}


@router.post(
    "/assessments/{assessment_id}/disputes",
    response_model=CreateDisputeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dispute(
    assessment_id: UUID,
    payload: CreateDisputeRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateDisputeResponse:
    ass_id_str = str(assessment_id)
    req_dict = {"assessment_id": ass_id_str, **payload.model_dump(mode="json")}

    async def _record_dispute() -> dict[str, str | None]:
        # 1. Anti-BOLA: owner check
        assessment = (
            await db.execute(
                select(Assessment)
                .options(
                    selectinload(Assessment.criteria_rows),
                    selectinload(Assessment.evidence_rows),
                )
                .where(
                    Assessment.id == ass_id_str,
                    Assessment.user_id == ctx.user.id,
                )
            )
        ).scalar_one_or_none()
        if assessment is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="Requested assessment does not exist or does not belong to the current user.",
                retryable=False,
            )

        # 2. Unmaterialized guard (#10): cannot dispute an assessment that is not ready
        if not assessment.is_materialized or assessment.quality is None:
            raise AppError(
                status_code=409,
                code="result_not_ready",
                message="Cannot file a dispute before the assessment result has materialized.",
                retryable=True,
            )

        # 3. Unknown evidence_id guard (#10): verify evidence_id exists on this assessment
        target_evidence = None
        if payload.evidence_id is not None:
            ev_by_key = {ev.evidence_key: ev for ev in assessment.evidence_rows}
            target_evidence = ev_by_key.get(payload.evidence_id)
            if target_evidence is None:
                raise AppError(
                    status_code=422,
                    code="unknown_evidence_id",
                    message=f"evidence_id '{payload.evidence_id}' does not belong to assessment '{ass_id_str}'.",
                    retryable=False,
                )

        # 3b. Task/materialized criterion membership & evidence-criterion consistency guard (`BE-12-017`)
        if payload.criterion is not None:
            if assessment.criteria_rows:
                allowed_criteria: set[str] | frozenset[str] = {c.code for c in assessment.criteria_rows}
            else:
                sub_task = (
                    await db.execute(
                        select(Submission.task).where(Submission.id == assessment.submission_id)
                    )
                ).scalar_one_or_none()
                allowed_criteria = _TASK_CRITERIA_MAP.get(
                    sub_task if isinstance(sub_task, str) else "task2",
                    frozenset(TASK2_CRITERIA_ORDER),
                )
            if payload.criterion not in allowed_criteria:
                raise AppError(
                    status_code=422,
                    code="invalid_dispute_criterion",
                    message=(
                        f"Criterion '{payload.criterion}' is not valid for assessment '{ass_id_str}' "
                        f"(allowed: {sorted(allowed_criteria)})."
                    ),
                    retryable=False,
                )
            if target_evidence is not None and payload.criterion != target_evidence.criterion:
                raise AppError(
                    status_code=422,
                    code="invalid_dispute_criterion",
                    message=(
                        f"Criterion '{payload.criterion}' does not match evidence_id '{payload.evidence_id}' "
                        f"criterion '{target_evidence.criterion}'."
                    ),
                    retryable=False,
                )

        # 4. Snapshot historical model band WITHOUT mutating assessment or criterion bands!
        reported_dec: Decimal | None = normalize_band_or_none(payload.reported_band)
        if payload.criterion is not None:
            crit_map = {c.code: c.band for c in assessment.criteria_rows}
            model_snap = crit_map.get(payload.criterion)
        else:
            model_snap = assessment.overall_estimate

        delta_dec: Decimal | None = None
        if (
            payload.reference_kind == "human_same_submission"
            and reported_dec is not None
            and model_snap is not None
        ):
            delta_dec = (reported_dec - model_snap).quantize(Decimal("0.1"))

        classification = _CLASSIFICATION_BY_REF_KIND[payload.reference_kind]
        dispute_id = uuid7_str()

        dispute = Dispute(
            id=dispute_id,
            user_id=ctx.user.id,
            assessment_id=ass_id_str,
            criterion=payload.criterion,
            reason=payload.reason,
            description=payload.description,
            evidence_id=payload.evidence_id,
            reference_kind=payload.reference_kind,
            reported_band=reported_dec,
            model_band_snapshot=model_snap,
            delta_vs_model=delta_dec,
            status="new",
            classification=classification,
            created_at=utc_now(),
        )
        db.add(dispute)
        return {
            "dispute_id": dispute_id,
            "status": "new",
            "classification": classification,
        }

    try:
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v1/assessments/{ass_id_str}/disputes",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_record_dispute,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateDisputeResponse(
        dispute_id=UUID(str(result["dispute_id"])),
        status="new",
        classification=result["classification"],  # type: ignore[arg-type]
    )


@router.get(
    "/assessments/{assessment_id}/disputes",
    response_model=DisputeListResponse,
    include_in_schema=False,
)
async def list_assessment_disputes(
    assessment_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> DisputeListResponse:
    """Owner or admin dispute metadata inspection (sanitized: omits raw essay/description PII for audit safety)."""
    ass_id_str = str(assessment_id)
    stmt = select(Assessment).where(Assessment.id == ass_id_str)
    if ctx.user.role != "admin":
        stmt = stmt.where(Assessment.user_id == ctx.user.id)
    assessment = (await db.execute(stmt)).scalar_one_or_none()
    if assessment is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested assessment does not exist or does not belong to the current user.",
            retryable=False,
        )

    rows = (
        await db.execute(
            select(Dispute)
            .where(Dispute.assessment_id == ass_id_str)
            .order_by(Dispute.created_at.asc())
        )
    ).scalars().all()

    items = [
        DisputeMetadataItem(
            dispute_id=UUID(r.id),
            assessment_id=UUID(r.assessment_id),
            criterion=r.criterion,  # type: ignore[arg-type]
            reason=r.reason,
            evidence_id=r.evidence_id,
            reference_kind=r.reference_kind,  # type: ignore[arg-type]
            reported_band=r.reported_band,
            model_band_snapshot=r.model_band_snapshot,
            delta_vs_model=float(r.delta_vs_model) if r.delta_vs_model is not None else None,
            status=r.status,
            classification=r.classification,
            created_at=r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC),
        )
        for r in rows
    ]
    return DisputeListResponse(items=items)
