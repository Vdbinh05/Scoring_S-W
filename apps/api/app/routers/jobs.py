"""Background assessment job status polling (`GET /api/v1/jobs/{job_id}`)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select

from app.db.models import AssessmentJob
from app.deps import AuthDep, DbSessionDep, RateLimitDep
from app.errors import AppError
from app.schemas import JobStatusResponse

router = APIRouter(prefix="/api/v1", tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> JobStatusResponse:
    job = (
        await db.execute(
            select(AssessmentJob).where(
                AssessmentJob.id == str(job_id),
                AssessmentJob.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()

    if job is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested job does not exist or does not belong to the current user.",
            retryable=False,
        )

    retry_sec = (
        job.retry_after_seconds
        if job.state in {"queued", "processing", "deferred"}
        else None
    )
    return JobStatusResponse(
        job_id=UUID(job.id),
        assessment_id=UUID(job.assessment_id),
        state=job.state,  # type: ignore[arg-type]
        reason_code=job.reason_code,
        retry_after_seconds=retry_sec,
    )
