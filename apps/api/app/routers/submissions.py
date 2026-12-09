"""Raw unmodified Writing submission intake (`POST /api/v1/submissions`)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.db.models import Submission
from app.deps import (
    CsrfAuthDep,
    DbSessionDep,
    IdempotencyKeyDep,
    RateLimitDep,
    SettingsDep,
)
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.schemas import CreateSubmissionRequest, CreateSubmissionResponse
from app.security import sha256_hex
from app.services.idempotency import execute_idempotent
from app.services.provider_policy import (
    CLOUD_PROVIDER_IDS,
    KNOWN_PROVIDER_IDS,
    has_configured_cloud_provider,
    has_enabled_non_cloud_provider,
)

router = APIRouter(prefix="/api/v1", tags=["submissions"])


@router.post(
    "/submissions",
    response_model=CreateSubmissionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_submission(
    payload: CreateSubmissionRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateSubmissionResponse:
    if payload.task == "task1":
        if not settings.enable_writing_task1_local_vertical:
            raise AppError(
                status_code=403,
                code="feature_unavailable",
                message="Writing Task 1 is currently feature-gated; only task='task2' is active.",
                retryable=False,
            )
        if not settings.enable_deterministic_fixture_examiner:
            raise AppError(
                status_code=403,
                code="feature_unavailable",
                message=(
                    "Writing Task 1 local vertical requires ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true; "
                    "live/cloud Task 1 remains closed."
                ),
                retryable=False,
            )
        if payload.mode != "daily":
            raise AppError(
                status_code=403,
                code="feature_unavailable",
                message=(
                    f"Writing Task 1 local vertical supports only mode='daily'; mode='{payload.mode}' "
                    "remains closed until multimodal chart contract and Task 1 calibration exist."
                ),
                retryable=False,
            )
        if payload.provider_id is not None and payload.provider_id != "deterministic-synthetic-stub":
            raise AppError(
                status_code=403,
                code="provider_not_allowed",
                message=(
                    "Writing Task 1 local vertical executes strictly on 'deterministic-synthetic-stub' "
                    f"(0 cloud calls); provider '{payload.provider_id}' is not permitted for task='task1'."
                ),
                retryable=False,
            )
    elif payload.task != "task2":
        raise AppError(
            status_code=403,
            code="feature_unavailable",
            message="Writing Task 1 is currently feature-gated; only task='task2' is active.",
            retryable=False,
        )

    if payload.provider_id is not None and (
        payload.provider_id not in KNOWN_PROVIDER_IDS
        or (
            payload.provider_id == "deterministic-synthetic-stub"
            and not settings.enable_deterministic_fixture_examiner
        )
    ):
        raise AppError(
            status_code=403,
            code="provider_not_allowed",
            message=f"Provider '{payload.provider_id}' is not enabled in the server allowlist.",
            retryable=False,
        )

    if not payload.consent.cloud_text:
        if payload.provider_id in CLOUD_PROVIDER_IDS:
            raise AppError(
                status_code=403,
                code="consent_required",
                message="consent.cloud_text must be true when selecting an external cloud LLM provider.",
                retryable=False,
            )
        # BE-TKT-003: Upfront 403 when provider_id is omitted, cloud providers are configured,
        # and zero non-cloud providers are enabled.
        if (
            payload.provider_id is None
            and has_configured_cloud_provider(settings)
            and not has_enabled_non_cloud_provider(settings)
        ):
            raise AppError(
                status_code=403,
                code="consent_required",
                message="consent.cloud_text must be true because only external cloud LLM providers are enabled on this server.",
                retryable=False,
            )

    req_dict = payload.model_dump(mode="json")

    async def _create() -> dict[str, str]:
        sub_id = uuid7_str()
        effective_locale = payload.locale or ctx.user.locale
        # Store prompt and answer byte-for-byte / code-point-for-code-point without normalization!
        sub = Submission(
            id=sub_id,
            user_id=ctx.user.id,
            skill=payload.skill,
            task=payload.task,
            mode=payload.mode,
            prompt=payload.prompt,
            answer=payload.answer,
            answer_sha256=sha256_hex(payload.answer),
            answer_code_points=len(payload.answer),
            consent_cloud_text=payload.consent.cloud_text,
            provider_id=payload.provider_id,
            locale=effective_locale,
            created_at=utc_now(),
        )
        db.add(sub)
        return {"submission_id": sub_id}

    try:
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v1/submissions",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return CreateSubmissionResponse(submission_id=UUID(result["submission_id"]))
