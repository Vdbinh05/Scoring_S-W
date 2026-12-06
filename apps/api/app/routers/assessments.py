"""Assessment trigger (`POST /api/v1/assessments`) and materialized retrieval (`GET /api/v1/assessments/{assessment_id}`)."""
from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.models import Assessment, AssessmentJob, OutboxEvent, Submission
from app.deps import AuthDep, CsrfAuthDep, DbSessionDep, IdempotencyKeyDep, RateLimitDep
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.schemas import (
    AssessmentResponse,
    AssessmentVersionsDTO,
    AudioEvidenceDTO,
    CreateAssessmentRequest,
    CreateAssessmentResponse,
    CriterionEvaluation,
    LimitationItemDTO,
    TextEvidenceDTO,
)
from app.services.idempotency import execute_idempotent

router = APIRouter(prefix="/api/v1", tags=["assessments"])


@router.post(
    "/assessments",
    response_model=CreateAssessmentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_assessment(
    payload: CreateAssessmentRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateAssessmentResponse:
    req_dict = payload.model_dump(mode="json")
    sub_id_str = str(payload.submission_id)

    async def _enqueue() -> dict[str, str]:
        # Anti-BOLA: verify submission exists AND belongs to current authenticated user
        sub = (
            await db.execute(
                select(Submission).where(
                    Submission.id == sub_id_str,
                    Submission.user_id == ctx.user.id,
                )
            )
        ).scalar_one_or_none()
        if sub is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="Requested submission does not exist or does not belong to the current user.",
                retryable=False,
            )

        now = utc_now()
        ass_id = uuid7_str()
        job_id = uuid7_str()

        assessment = Assessment(
            id=ass_id,
            user_id=ctx.user.id,
            submission_id=sub.id,
            is_materialized=False,
            quality=None,
            overall_estimate=None,
            limitations_json="[]",
            version_rubric=None,
            version_protocol=None,
            version_model=None,
            version_calibration=None,
            created_at=now,
            materialized_at=None,
        )
        job = AssessmentJob(
            id=job_id,
            user_id=ctx.user.id,
            assessment_id=ass_id,
            state="queued",
            reason_code=None,
            retry_after_seconds=2,
            attempt_count=0,
            max_attempts=3,
            next_attempt_at=now,
            lease_owner=None,
            lease_expires_at=None,
            reconciled_count=0,
            created_at=now,
            updated_at=now,
        )
        outbox = OutboxEvent(
            event_type="assessment.requested.v1",
            job_id=job_id,
            payload_json=json.dumps(
                {"job_id": job_id, "assessment_id": ass_id, "submission_id": sub.id},
                ensure_ascii=False,
            ),
            created_at=now,
            dispatched_at=None,
        )
        db.add(assessment)
        await db.flush()
        db.add(job)
        await db.flush()
        db.add(outbox)
        return {"assessment_id": ass_id, "job_id": job_id}

    try:
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v1/assessments",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=202,
            action=_enqueue,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateAssessmentResponse(
        assessment_id=UUID(result["assessment_id"]),
        job_id=UUID(result["job_id"]),
    )


@router.get("/assessments/{assessment_id}", response_model=AssessmentResponse)
async def get_assessment(
    assessment_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> AssessmentResponse:
    ass_id_str = str(assessment_id)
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

    if not assessment.is_materialized or assessment.quality is None:
        job = (
            await db.execute(
                select(AssessmentJob)
                .where(AssessmentJob.assessment_id == ass_id_str)
                .order_by(AssessmentJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        job_state = job.state if job else "queued"
        reason = job.reason_code if job else None
        is_retryable = job_state in {"queued", "processing", "deferred"}
        detail_suffix = f" (state={job_state}, reason={reason})" if reason else f" (state={job_state})"
        raise AppError(
            status_code=409,
            code="result_not_ready",
            message=f"Assessment result is not yet materialized{detail_suffix}; poll GET /api/v1/jobs/{{job_id}}.",
            retryable=is_retryable,
        )

    criteria_dtos = [
        CriterionEvaluation(
            code=row.code,  # type: ignore[arg-type]
            band=row.band,
            rationale=row.rationale,
            rationale_vi=row.rationale_vi,
        )
        for row in assessment.criteria_rows
    ]

    evidence_dtos: list[TextEvidenceDTO | AudioEvidenceDTO] = []
    for ev in assessment.evidence_rows:
        if ev.kind == "text":
            evidence_dtos.append(
                TextEvidenceDTO(
                    id=ev.evidence_key,
                    kind="text",
                    criterion=ev.criterion,  # type: ignore[arg-type]
                    quote=ev.quote or "",
                    start=ev.start_offset or 0,
                    end=ev.end_offset or 1,
                    comment=ev.comment,
                )
            )
        else:
            evidence_dtos.append(
                AudioEvidenceDTO(
                    id=ev.evidence_key,
                    kind="audio",
                    criterion=ev.criterion,  # type: ignore[arg-type]
                    start_ms=ev.start_ms or 0,
                    end_ms=ev.end_ms or 1,
                    transcript_quote=ev.transcript_quote,
                )
            )

    raw_lims = json.loads(assessment.limitations_json or "[]")
    limitation_dtos = [
        LimitationItemDTO(
            code=item["code"],
            message=item["message"],
            message_vi=item.get("message_vi"),
        )
        for item in raw_lims
    ]

    return AssessmentResponse(
        assessment_id=UUID(assessment.id),
        submission_id=UUID(assessment.submission_id),
        quality=assessment.quality,  # type: ignore[arg-type]
        overall_estimate=assessment.overall_estimate,
        criteria=criteria_dtos,
        evidence=evidence_dtos,
        limitations=limitation_dtos,
        versions=AssessmentVersionsDTO(
            rubric=assessment.version_rubric,
            protocol=assessment.version_protocol,
            model=assessment.version_model,
            calibration=assessment.version_calibration,
        ),
    )
