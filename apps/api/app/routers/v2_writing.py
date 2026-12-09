"""Writing v2 endpoints (`/api/v2/writing/*`): private visual stimulus assets, GT/Academic Writing submissions,
and Full Writing `1:2` (`sw-writing-1to2-v1`, `sw-rounding-v1`) single-skill composites.
"""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.api_profile import (
    ApiProfileDep,
    profile_request_payload,
    require_custom_profile,
    validate_profile_body,
)
from app.db.models import (
    Assessment,
    AssessmentJob,
    PrivacyReceipt,
    Submission,
    User,
    UserQuestion,
    WritingComposite,
    WritingVisualAsset,
)
from app.deps import (
    AuthDep,
    CsrfAuthDep,
    DbSessionDep,
    IdempotencyKeyDep,
    RateLimitDep,
    SettingsDep,
)
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.multipart_v2 import parse_multipart_upload
from app.schemas import LimitationItemDTO
from app.schemas_v2 import (
    CreateSubmissionV2Response,
    CreateWritingCompositeV2Request,
    CreateWritingSubmissionV2Request,
    GtLetterContextDTO,
    MediaDeleteReceiptV2Response,
    PromptSnapshotV2DTO,
    QuestionSource,
    StimulusKind,
    StimulusSource,
    StructuredVisualContextDTO,
    VisualAssetV2Response,
    WritingCompositeV2Response,
    WritingModule,
)
from app.schemas_v2_legacy import LegacyCreateWritingSubmissionV2Request
from app.security import sha256_hex
from app.services.idempotency import execute_idempotent
from app.services.provider_policy import (
    CLOUD_PROVIDER_IDS,
    KNOWN_PROVIDER_IDS,
    evaluate_provider_policy,
    has_configured_cloud_provider,
    has_enabled_non_cloud_provider,
)
from services.scoring.chart_ocr_runtime import ready_chart_ocr
from services.scoring.visual_grounding import (
    ALLOWED_STIMULUS_KINDS,
    APPROVED_VISUAL_STIMULI,
)
from services.scoring.writing_composite import (
    WritingCompositeEligibilityError,
    compute_full_writing_composite_from_assessments,
)
from services.storage.guards import StorageGuardError
from services.storage.image_guards import (
    VISUAL_ASSET_MAX_BYTES,
    inspect_and_validate_image_bytes,
    stage_private_visual_cleanup,
    store_private_visual_bytes,
    unlink_private_visual_compensated,
)

router = APIRouter(prefix="/api/v2/writing", tags=["writing"])
logger = logging.getLogger(__name__)


async def lock_private_visual_owner(db: DbSessionDep, user_id: str) -> None:
    """Serialize mutations of a learner's visual references before taking child or idempotency locks."""
    stmt = select(User.id).where(User.id == user_id)
    if db.get_bind().dialect.name == "postgresql":
        # FOR NO KEY UPDATE is exclusive to visual writers and compatible with FK KEY SHARE.
        stmt = stmt.with_for_update(key_share=True)
    if await db.scalar(stmt) is None:
        raise AppError(
            status_code=401,
            code="unauthenticated",
            message="Valid invitation session cookie is required.",
            retryable=False,
        )

WRITING_COMPOSITE_ONLY_LIMITATION = LimitationItemDTO(
    code="writing_skill_composite_only",
    message=(
        "writing_band_estimate combines Task 1 and Task 2 (1:2 weight) for Writing only and is "
        "NEVER a 4-skill IELTS Overall Band Score."
    ),
    message_vi=(
        "writing_band_estimate chỉ gộp Task 1 và Task 2 theo tỷ lệ 1:2 cho riêng kỹ năng Writing, "
        "tuyệt đối KHÔNG phải điểm IELTS Overall 4 kỹ năng."
    ),
)


_CATALOG_WRITING_PROMPT_IDS: frozenset[str] = frozenset(
    {
        "w-t2-urban-green-spaces-v1",
        "w-t1-gt-community-hall-v1",
        "acad-solar-bar-2018-2024-v1",
    }
)


def _as_aware_utc(dt: datetime) -> datetime:
    if not isinstance(dt, datetime):
        raise TypeError(f"Expected datetime instance, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _visual_asset_to_response(row: WritingVisualAsset) -> VisualAssetV2Response:
    return VisualAssetV2Response(
        visual_asset_id=UUID(row.id),
        owner_user_id=UUID(row.user_id),
        media_type=row.media_type,  # type: ignore[arg-type]
        byte_length=row.byte_length,
        sha256=row.sha256,
        width_px=row.width_px,
        height_px=row.height_px,
        stimulus_kind=row.stimulus_kind,  # type: ignore[arg-type]
        retention_expires_at=_as_aware_utc(row.retention_expires_at),
        created_at=_as_aware_utc(row.created_at),
    )


def _composite_to_response(row: WritingComposite) -> WritingCompositeV2Response:
    raw_lims = json.loads(row.limitations_json or "[]")
    lim_dtos = [
        LimitationItemDTO(
            code=item["code"],
            message=item["message"],
            message_vi=item.get("message_vi"),
        )
        for item in raw_lims
        if isinstance(item, dict) and "code" in item and "message" in item
    ]
    if not any(item.code == "writing_skill_composite_only" for item in lim_dtos):
        lim_dtos.insert(0, WRITING_COMPOSITE_ONLY_LIMITATION)
    return WritingCompositeV2Response(
        composite_id=UUID(row.id),
        skill="writing",
        module=row.module,  # type: ignore[arg-type]
        session_id=row.session_id,
        rounding_version="sw-rounding-v1",
        weight_policy="sw-writing-1to2-v1",
        task1_assessment_id=UUID(row.task1_assessment_id),
        task2_assessment_id=UUID(row.task2_assessment_id),
        task1_band=float(row.task1_band),
        task2_band=float(row.task2_band),
        writing_band_estimate=float(row.writing_band_estimate),
        quality=row.quality,  # type: ignore[arg-type]
        is_four_skill_ielts_overall=False,
        limitations=lim_dtos,
        created_at=_as_aware_utc(row.created_at),
    )


@router.post(
    "/visual-assets",
    response_model=VisualAssetV2Response,
    status_code=status.HTTP_201_CREATED,
)
async def upload_writing_visual_asset_v2(
    request: Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> VisualAssetV2Response:
    raw_body = await request.body()
    max_cap = min(VISUAL_ASSET_MAX_BYTES, settings.max_visual_upload_bytes)
    parsed = parse_multipart_upload(
        raw_body=raw_body,
        content_type_header=request.headers.get("content-type", ""),
        max_file_bytes=max_cap,
    )

    raw_kind = parsed.metadata.get("stimulus_kind", "bar_chart")
    if not isinstance(raw_kind, str) or raw_kind not in ALLOWED_STIMULUS_KINDS:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Invalid stimulus_kind {raw_kind!r}; expected one of {sorted(ALLOWED_STIMULUS_KINDS)}.",
            retryable=False,
        )
    stimulus_kind: StimulusKind = raw_kind  # type: ignore[assignment]

    try:
        img_meta = inspect_and_validate_image_bytes(
            parsed.file_bytes,
            parsed.content_type,
            max_bytes=max_cap,
        )
    except StorageGuardError as exc:
        raise AppError(
            status_code=422,
            code=exc.code,
            message=exc.message,
            retryable=False,
        ) from exc

    idemp_payload: dict[str, Any] = {
        "sha256": img_meta.sha256,
        "media_type": img_meta.media_type,
        "stimulus_kind": stimulus_kind,
    }
    newly_written_path: Path | None = None

    async def _create() -> dict[str, Any]:
        nonlocal newly_written_path
        now = utc_now()
        asset_id = uuid7_str()
        retention_exp = now + timedelta(days=settings.media_retention_days)
        try:
            object_key, target_path = store_private_visual_bytes(
                settings.private_storage_dir,
                asset_id,
                img_meta.media_type,
                parsed.file_bytes,
            )
        except StorageGuardError as exc:
            raise AppError(
                status_code=422,
                code=exc.code,
                message=exc.message,
                retryable=False,
            ) from exc
        newly_written_path = target_path

        row = WritingVisualAsset(
            id=asset_id,
            user_id=ctx.user.id,
            object_key=object_key,
            media_type=img_meta.media_type,
            byte_length=img_meta.byte_length,
            sha256=img_meta.sha256,
            width_px=img_meta.width_px,
            height_px=img_meta.height_px,
            stimulus_kind=stimulus_kind,
            retention_expires_at=retention_exp,
            created_at=now,
        )
        db.add(row)
        await db.flush()
        return _visual_asset_to_response(row).model_dump(mode="json")

    try:
        await lock_private_visual_owner(db, ctx.user.id)
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/writing/visual-assets",
            idempotency_key=idempotency_key,
            request_payload=idemp_payload,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        if newly_written_path is not None:
            try:
                newly_written_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    return VisualAssetV2Response.model_validate(result)


@router.get(
    "/visual-assets/{visual_asset_id}",
    response_model=VisualAssetV2Response,
)
async def get_writing_visual_asset_v2(
    visual_asset_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> VisualAssetV2Response:
    row = (
        await db.execute(
            select(WritingVisualAsset).where(
                WritingVisualAsset.id == str(visual_asset_id),
                WritingVisualAsset.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested visual asset does not exist or does not belong to the current user.",
            retryable=False,
        )
    return _visual_asset_to_response(row)


@router.delete(
    "/visual-assets/{visual_asset_id}",
    response_model=MediaDeleteReceiptV2Response,
)
async def delete_writing_visual_asset_v2(
    visual_asset_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> MediaDeleteReceiptV2Response:
    user_id = ctx.user.id
    await lock_private_visual_owner(db, user_id)
    row = (
        await db.execute(
            select(WritingVisualAsset).where(
                WritingVisualAsset.id == str(visual_asset_id),
                WritingVisualAsset.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested visual asset does not exist or does not belong to the current user.",
            retryable=False,
        )

    asset_id_str = row.id
    object_key = row.object_key
    owner_sha = sha256_hex(user_id)
    is_postgres = db.get_bind().dialect.name == "postgresql"
    linked_submissions = (
        Submission.user_id == user_id,
        Submission.visual_asset_id == asset_id_str,
    )
    if is_postgres:
        # Assessment inserts in both API versions acquire FK KEY SHARE on their submission.
        # Wait for in-flight inserts before checking for active jobs.
        await db.execute(
            select(Submission.id).where(*linked_submissions).order_by(Submission.id).with_for_update()
        )

    job_states = (
        select(AssessmentJob.state)
        .join(Assessment, Assessment.id == AssessmentJob.assessment_id)
        .join(Submission, Submission.id == Assessment.submission_id)
        .where(
            *linked_submissions,
            AssessmentJob.user_id == user_id,
            AssessmentJob.state.in_(("queued", "processing", "deferred", "failed")),
        )
        .order_by(AssessmentJob.id)
    )
    if is_postgres:
        # Deferred and failed jobs can be reactivated. The worker and retry endpoint update these same rows.
        job_states = job_states.with_for_update(of=AssessmentJob)
    if any(state in {"queued", "processing"} for state in (await db.scalars(job_states)).all()):
        raise AppError(
            status_code=409,
            code="visual_asset_in_use",
            message="Visual asset is referenced by an active queued or processing assessment job and cannot be deleted yet.",
            retryable=True,
        )

    deleted_at = utc_now()
    try:
        await db.execute(update(Submission).where(*linked_submissions).values(visual_asset_id=None))
        await db.execute(
            update(UserQuestion)
            .where(
                UserQuestion.user_id == user_id,
                UserQuestion.visual_asset_id == asset_id_str,
            )
            .values(
                stimulus_source="none",
                visual_asset_id=None,
                approved_stimulus_id=None,
                structured_visual_context_json=None,
                version_num=UserQuestion.version_num + 1,
                updated_at=deleted_at,
            )
        )
        await db.delete(row)
        receipt = stage_private_visual_cleanup(
            db,
            user_id_sha256=owner_sha,
            object_key=object_key,
            asset_id=asset_id_str,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # The worker can complete the durable receipt if this request dies after the commit.
    cleanup_state: Literal["deleted", "pending_compensation_retry"] = "pending_compensation_retry"
    try:
        async with db.begin():
            receipt = await db.get(
                PrivacyReceipt, receipt.id, with_for_update=is_postgres, populate_existing=True,
            )
            if receipt is not None:
                if receipt.status == "completed":
                    cleanup_state = "deleted"
                else:
                    cleanup_state = await unlink_private_visual_compensated(
                        db,
                        storage_root=settings.private_storage_dir,
                        object_key=object_key,
                        user_id_sha256=owner_sha,
                        asset_id=asset_id_str,
                        receipt=receipt,
                    )
    except SQLAlchemyError:
        # The original pending receipt survives errors in the immediate cleanup transaction.
        logger.warning("Could not finalize visual cleanup receipt for asset %s", asset_id_str)
        cleanup_state = "pending_compensation_retry"

    return MediaDeleteReceiptV2Response(
        asset_id=UUID(asset_id_str),
        asset_kind="visual_asset",
        db_deleted=True,
        storage_cleanup_state=cleanup_state,
        deleted_at=deleted_at,
    )


def _validate_writing_submission_cross_fields(
    *,
    task: Literal["task1", "task2"],
    module: WritingModule,
    task_subtype: Literal["gt_letter", "academic_visual_report", "academic_essay", "gt_essay"],
    gt_letter_context: GtLetterContextDTO | None,
    stimulus_source: StimulusSource,
    approved_stimulus_id: str | None,
    visual_asset_id: UUID | None,
    structured_visual_context: StructuredVisualContextDTO | None,
) -> None:
    if task == "task1" and module == "general_training":
        if task_subtype != "gt_letter":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires task_subtype='gt_letter'.",
                retryable=False,
            )
        if gt_letter_context is None:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires non-null gt_letter_context.",
                retryable=False,
            )
        if stimulus_source != "none":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires stimulus_source='none'.",
                retryable=False,
            )
        if (
            visual_asset_id is not None
            or approved_stimulus_id is not None
            or structured_visual_context is not None
        ):
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 forbids visual_asset_id, approved_stimulus_id, and structured_visual_context.",
                retryable=False,
            )
        return

    if task == "task1" and module == "academic":
        if task_subtype != "academic_visual_report":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="Academic Task 1 requires task_subtype='academic_visual_report'.",
                retryable=False,
            )
        if gt_letter_context is not None:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="Academic Task 1 forbids gt_letter_context.",
                retryable=False,
            )
        if stimulus_source == "approved_dataset":
            if approved_stimulus_id is None or approved_stimulus_id not in APPROVED_VISUAL_STIMULI:
                raise AppError(
                    status_code=422,
                    code="unknown_approved_stimulus",
                    message=f"Unknown or missing approved_stimulus_id {approved_stimulus_id!r}.",
                    retryable=False,
                )
            if visual_asset_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='approved_dataset' cannot also specify visual_asset_id.",
                    retryable=False,
                )
        elif stimulus_source == "private_upload":
            if visual_asset_id is None:
                raise AppError(
                    status_code=422,
                    code="missing_visual_asset_id",
                    message="stimulus_source='private_upload' requires visual_asset_id.",
                    retryable=False,
                )
            if approved_stimulus_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='private_upload' cannot specify approved_stimulus_id.",
                    retryable=False,
                )
        elif stimulus_source == "structured_inline":
            if structured_visual_context is None:
                raise AppError(
                    status_code=422,
                    code="missing_structured_visual_context",
                    message="stimulus_source='structured_inline' requires structured_visual_context.",
                    retryable=False,
                )
            if visual_asset_id is not None or approved_stimulus_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='structured_inline' forbids visual_asset_id and approved_stimulus_id.",
                    retryable=False,
                )
        elif stimulus_source == "none":
            if (
                visual_asset_id is not None
                or approved_stimulus_id is not None
                or structured_visual_context is not None
            ):
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='none' forbids visual_asset_id, approved_stimulus_id, and structured_visual_context.",
                    retryable=False,
                )
        return

    # task == "task2"
    expected_t2_subtype = "academic_essay" if module == "academic" else "gt_essay"
    if task_subtype != expected_t2_subtype:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Writing Task 2 with module={module!r} requires task_subtype={expected_t2_subtype!r}.",
            retryable=False,
        )
    if (
        gt_letter_context is not None
        or visual_asset_id is not None
        or stimulus_source != "none"
        or approved_stimulus_id is not None
        or structured_visual_context is not None
    ):
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Writing Task 2 forbids gt_letter_context and visual stimulus fields (stimulus_source must be 'none').",
            retryable=False,
        )


_CUSTOM_WRITING_FIELDS = frozenset({
    "prompt_title",
    "custom_question_id",
    "visual_prompt_transcription_confirmed",
})


def _writing_request(
    profile: ApiProfileDep,
    body: Annotated[Any, Body()],
) -> tuple[CreateWritingSubmissionV2Request, dict[str, Any]]:
    if profile is not None:
        payload = validate_profile_body(CreateWritingSubmissionV2Request, body)
        return payload, profile_request_payload(profile, payload.model_dump(mode="json", exclude_unset=True))

    require_custom_profile(profile, _CUSTOM_WRITING_FIELDS.intersection(body) if isinstance(body, dict) else ())
    legacy = validate_profile_body(LegacyCreateWritingSubmissionV2Request, body)
    payload = CreateWritingSubmissionV2Request.model_construct(_fields_set=legacy.model_fields_set, **dict(legacy))
    return payload, legacy.model_dump(mode="json")


@router.post(
    "/submissions",
    response_model=CreateSubmissionV2Response,
    status_code=status.HTTP_201_CREATED,
)
async def create_writing_submission_v2(
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
    profile: ApiProfileDep,
    intent: Annotated[tuple[CreateWritingSubmissionV2Request, dict[str, Any]], Depends(_writing_request)],
) -> CreateSubmissionV2Response:
    payload, req_dict = intent

    async def _create() -> dict[str, Any]:
        # Resolve mutable references and policy only when accepting a new request.
        # Resolve owned saved UserQuestion when custom_question_id is supplied (anti-BOLA 404)
        saved_question: UserQuestion | None = None
        if payload.custom_question_id is not None:
            saved_question = (
                await db.execute(
                    select(UserQuestion).where(
                        UserQuestion.id == payload.custom_question_id,
                        UserQuestion.user_id == ctx.user.id,
                        UserQuestion.skill == "writing",
                    )
                )
            ).scalar_one_or_none()
            if saved_question is None:
                raise AppError(
                    status_code=404,
                    code="not_found",
                    message="Referenced custom_question_id does not exist or does not belong to the current user.",
                    retryable=False,
                )
            if saved_question.task != payload.task:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message=f"Saved question task ({saved_question.task!r}) does not match submission task ({payload.task!r}).",
                    retryable=False,
                )
            if saved_question.module is not None and saved_question.module != payload.module:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message=f"Saved question module ({saved_question.module!r}) does not match submission module ({payload.module!r}).",
                    retryable=False,
                )
            if saved_question.task_subtype is not None and saved_question.task_subtype != payload.task_subtype:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message=(
                        f"Saved question task_subtype ({saved_question.task_subtype!r}) does not match "
                        f"submission task_subtype ({payload.task_subtype!r})."
                    ),
                    retryable=False,
                )

        # Resolve effective prompt, title, GT context, and visual stimulus (explicit caller overrides win)
        fields_set = payload.model_fields_set
        effective_prompt = payload.prompt if payload.prompt is not None else (saved_question.prompt if saved_question else "")
        if profile is not None and (not effective_prompt or not effective_prompt.strip()):
            raise AppError(
                status_code=422,
                code="validation_error",
                message="prompt must contain non-whitespace characters.",
                retryable=False,
            )
        effective_title = (
            payload.prompt_title
            if "prompt_title" in fields_set and payload.prompt_title is not None
            else (saved_question.title if saved_question else None)
        )
        effective_gt_ctx = payload.gt_letter_context
        if (
            effective_gt_ctx is None
            and "gt_letter_context" not in fields_set
            and saved_question is not None
            and saved_question.gt_letter_context_json
        ):
            effective_gt_ctx = GtLetterContextDTO.model_validate(json.loads(saved_question.gt_letter_context_json))

        effective_stimulus_source: StimulusSource = payload.stimulus_source
        effective_approved_id = payload.approved_stimulus_id
        effective_visual_asset_id = payload.visual_asset_id
        effective_structured_ctx = payload.structured_visual_context

        if saved_question is not None and "stimulus_source" not in fields_set:
            if saved_question.stimulus_source in {"none", "approved_dataset", "private_upload", "structured_inline"}:
                effective_stimulus_source = saved_question.stimulus_source  # type: ignore[assignment]
            if effective_approved_id is None and "approved_stimulus_id" not in fields_set:
                effective_approved_id = saved_question.approved_stimulus_id
            if effective_visual_asset_id is None and "visual_asset_id" not in fields_set and saved_question.visual_asset_id:
                effective_visual_asset_id = UUID(saved_question.visual_asset_id)
            if (
                effective_structured_ctx is None
                and "structured_visual_context" not in fields_set
                and saved_question.structured_visual_context_json
            ):
                effective_structured_ctx = StructuredVisualContextDTO.model_validate(
                    json.loads(saved_question.structured_visual_context_json)
                )

        _validate_writing_submission_cross_fields(
            task=payload.task,
            module=payload.module,
            task_subtype=payload.task_subtype,
            gt_letter_context=effective_gt_ctx,
            stimulus_source=effective_stimulus_source,
            approved_stimulus_id=effective_approved_id,
            visual_asset_id=effective_visual_asset_id,
            structured_visual_context=effective_structured_ctx,
        )

        # Anti-BOLA owner check for referenced private visual asset & capture immutable visual metadata
        owned_asset_row: WritingVisualAsset | None = None
        if effective_visual_asset_id is not None:
            owned_asset_row = (
                await db.execute(
                    select(WritingVisualAsset).where(
                        WritingVisualAsset.id == str(effective_visual_asset_id),
                        WritingVisualAsset.user_id == ctx.user.id,
                    )
                )
            ).scalar_one_or_none()
            if owned_asset_row is None:
                raise AppError(
                    status_code=404,
                    code="not_found",
                    message="Referenced visual_asset_id does not exist or does not belong to the current user.",
                    retryable=False,
                )

        # Local verification sends no image to the text provider.
        local_visual_verification = (
            effective_stimulus_source == "private_upload"
            and ready_chart_ocr(settings.chart_tesseract_path, settings.chart_tessdata_dir) is not None
        )
        # Provider, mode, and consent policy verification
        if payload.provider_id is not None:
            if payload.provider_id not in KNOWN_PROVIDER_IDS or (
                payload.provider_id == "deterministic-synthetic-stub"
                and not settings.enable_deterministic_fixture_examiner
            ):
                raise AppError(
                    status_code=403,
                    code="provider_not_allowed",
                    message=f"Provider '{payload.provider_id}' is not enabled in the server allowlist.",
                    retryable=False,
                )
            if payload.provider_id in CLOUD_PROVIDER_IDS:
                if not payload.consent.cloud_text:
                    raise AppError(
                        status_code=422,
                        code="consent_required",
                        message="consent.cloud_text must be true when selecting an external cloud LLM provider.",
                        retryable=False,
                    )
                if (
                    effective_stimulus_source == "private_upload"
                    and effective_structured_ctx is None
                    and not payload.consent.cloud_image
                    and not local_visual_verification
                    and not settings.enable_deterministic_fixture_examiner
                ):
                    raise AppError(
                        status_code=422,
                        code="image_consent_required",
                        message="consent.cloud_image must be true when requesting cloud vision extraction on a private upload.",
                        retryable=False,
                    )
            decision = evaluate_provider_policy(payload.provider_id, settings)
            if decision.status == "unavailable":
                raise AppError(
                    status_code=403,
                    code=decision.reason_code,
                    message=decision.reason,
                    retryable=False,
                )
        else:
            if not payload.consent.cloud_text and (
                payload.mode in {"advanced", "mock"}
                or (has_configured_cloud_provider(settings) and not has_enabled_non_cloud_provider(settings))
            ):
                raise AppError(
                    status_code=422,
                    code="consent_required",
                    message="consent.cloud_text must be true when cloud LLM execution is required.",
                    retryable=False,
                )
            if (
                effective_stimulus_source == "private_upload"
                and effective_structured_ctx is None
                and not payload.consent.cloud_image
                and not local_visual_verification
                and not settings.enable_deterministic_fixture_examiner
                and has_configured_cloud_provider(settings)
            ):
                raise AppError(
                    status_code=422,
                    code="image_consent_required",
                    message="consent.cloud_image must be true when cloud multimodal extraction is required for private uploads.",
                    retryable=False,
                )

        if saved_question is not None:
            question_source: QuestionSource = "custom_saved"
        elif (
            effective_stimulus_source == "approved_dataset"
            or (payload.prompt_id is not None and payload.prompt_id in _CATALOG_WRITING_PROMPT_IDS)
        ):
            question_source = "catalog"
        else:
            question_source = "custom_inline"

        now = utc_now()
        sub_id = uuid7_str()
        effective_locale = payload.locale or ctx.user.locale
        gt_json = (
            json.dumps(effective_gt_ctx.model_dump(mode="json"), ensure_ascii=False)
            if effective_gt_ctx is not None
            else None
        )
        vis_ctx_json = (
            json.dumps(effective_structured_ctx.model_dump(mode="json"), ensure_ascii=False)
            if effective_structured_ctx is not None
            else None
        )
        eff_prompt_id = payload.prompt_id if payload.prompt_id is not None else (saved_question.id if saved_question else None)
        eff_prompt_version = (
            f"v{saved_question.version_num}"
            if (saved_question is not None and "prompt_version" not in fields_set)
            else payload.prompt_version
        )
        snapshot_dto = PromptSnapshotV2DTO(
            question_source=question_source,
            custom_question_id=UUID(saved_question.id) if saved_question is not None else None,
            custom_question_version=saved_question.version_num if saved_question is not None else None,
            title=effective_title,
            skill="writing",
            task=payload.task,
            module=payload.module,
            task_subtype=payload.task_subtype,
            assessment_scope="full_task",
            prompt=effective_prompt,
            prompt_id=eff_prompt_id,
            prompt_version=eff_prompt_version,
            stimulus_source=effective_stimulus_source,
            approved_stimulus_id=effective_approved_id,
            visual_asset_id=effective_visual_asset_id,
            visual_asset_sha256=owned_asset_row.sha256 if owned_asset_row is not None else None,
            visual_asset_mime=owned_asset_row.media_type if owned_asset_row is not None else None,  # type: ignore[arg-type]
            visual_asset_stimulus_kind=owned_asset_row.stimulus_kind if owned_asset_row is not None else None,  # type: ignore[arg-type]
            gt_letter_context=effective_gt_ctx,
            visual_prompt_transcription_confirmed=payload.visual_prompt_transcription_confirmed,
        )
        snapshot_json = json.dumps(snapshot_dto.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
        # Preserve raw prompt and answer byte-for-byte / code-point-for-code-point (CRLF, NFD, emoji)!
        sub = Submission(
            id=sub_id,
            user_id=ctx.user.id,
            skill="writing",
            task=payload.task,
            mode=payload.mode,
            prompt=effective_prompt,
            answer=payload.answer,
            answer_sha256=sha256_hex(payload.answer),
            answer_code_points=len(payload.answer),
            consent_cloud_text=payload.consent.cloud_text,
            consent_cloud_image=payload.consent.cloud_image,
            consent_cloud_audio=False,
            provider_id=payload.provider_id,
            locale=effective_locale,
            module=payload.module,
            task_subtype=payload.task_subtype,
            prompt_id=eff_prompt_id,
            prompt_version=eff_prompt_version,
            gt_letter_context_json=gt_json,
            stimulus_source=effective_stimulus_source,
            approved_stimulus_id=effective_approved_id,
            visual_asset_id=str(effective_visual_asset_id) if effective_visual_asset_id is not None else None,
            structured_visual_context_json=vis_ctx_json,
            session_id=payload.session_id,
            assessment_scope="full_task",
            question_source=question_source,
            custom_question_id=saved_question.id if saved_question is not None else None,
            question_item_id=None,
            prompt_snapshot_json=snapshot_json,
            created_at=now,
        )
        db.add(sub)
        await db.flush()
        return CreateSubmissionV2Response(
            submission_id=UUID(sub_id),
            skill="writing",
            task=payload.task,
            created_at=now,
        ).model_dump(mode="json")

    try:
        if (
            payload.task == "task1"
            and payload.module == "academic"
            and (payload.visual_asset_id is not None or payload.custom_question_id is not None)
        ):
            await lock_private_visual_owner(db, ctx.user.id)
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/writing/submissions",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateSubmissionV2Response.model_validate(result)


async def _load_owned_assessment_with_submission(
    db: DbSessionDep,
    *,
    assessment_id: str,
    user_id: str,
) -> tuple[Assessment, Submission] | None:
    row = (
        await db.execute(
            select(Assessment, Submission)
            .join(Submission, Submission.id == Assessment.submission_id)
            .options(selectinload(Assessment.criteria_rows))
            .where(
                Assessment.id == assessment_id,
                Assessment.user_id == user_id,
                Submission.user_id == user_id,
            )
        )
    ).first()
    if row is None:
        return None
    ass, sub = row
    return ass, sub


@router.post(
    "/composites",
    response_model=WritingCompositeV2Response,
    status_code=status.HTTP_201_CREATED,
)
async def create_writing_composite_v2(
    payload: CreateWritingCompositeV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> WritingCompositeV2Response:
    req_dict = payload.model_dump(mode="json")
    t1_id_str = str(payload.task1_assessment_id)
    t2_id_str = str(payload.task2_assessment_id)

    async def _create() -> dict[str, Any]:
        pair1 = await _load_owned_assessment_with_submission(
            db,
            assessment_id=t1_id_str,
            user_id=ctx.user.id,
        )
        pair2 = await _load_owned_assessment_with_submission(
            db,
            assessment_id=t2_id_str,
            user_id=ctx.user.id,
        )
        if pair1 is None or pair2 is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="One or more assessments do not exist or do not belong to the current user.",
                retryable=False,
            )

        ass1, sub1 = pair1
        ass2, sub2 = pair2

        if not (
            ass1.id != ass2.id
            and sub1.skill == "writing"
            and sub1.task == "task1"
            and sub2.skill == "writing"
            and sub2.task == "task2"
        ):
            raise AppError(
                status_code=422,
                code="invalid_composite_tasks",
                message="Full Writing composite requires one Writing Task 1 assessment and one Writing Task 2 assessment.",
                retryable=False,
            )

        if sub1.module is None and sub2.module is None:
            effective_module: WritingModule = "academic"
        elif sub1.module != sub2.module or sub1.module not in {"academic", "general_training"}:
            raise AppError(
                status_code=422,
                code="module_mismatch",
                message=f"Writing Task 1 module ({sub1.module!r}) and Task 2 module ({sub2.module!r}) must match.",
                retryable=False,
            )
        else:
            effective_module = sub1.module  # type: ignore[assignment]

        if sub1.session_id is not None and sub2.session_id is not None and sub1.session_id != sub2.session_id:
            raise AppError(
                status_code=422,
                code="session_mismatch",
                message="Task 1 and Task 2 submissions carry conflicting session_id values.",
                retryable=False,
            )
        if payload.session_id is not None:
            if (sub1.session_id is not None and sub1.session_id != payload.session_id) or (
                sub2.session_id is not None and sub2.session_id != payload.session_id
            ):
                raise AppError(
                    status_code=422,
                    code="session_mismatch",
                    message="Requested session_id does not match submission session_id.",
                    retryable=False,
                )
            effective_session_id: str | None = payload.session_id
        else:
            effective_session_id = sub1.session_id if sub1.session_id is not None else sub2.session_id

        if not ass1.is_materialized or not ass2.is_materialized:
            raise AppError(
                status_code=409,
                code="result_not_ready",
                message="Both Task 1 and Task 2 assessments must be materialized before creating a Writing composite.",
                retryable=True,
            )

        t1_view = {
            "quality": ass1.quality,
            "version_rubric": ass1.version_rubric,
            "version_protocol": ass1.version_protocol,
            "overall_estimate": ass1.overall_estimate,
            "criteria": [{"code": r.code, "band": r.band} for r in ass1.criteria_rows],
        }
        t2_view = {
            "quality": ass2.quality,
            "version_rubric": ass2.version_rubric,
            "version_protocol": ass2.version_protocol,
            "overall_estimate": ass2.overall_estimate,
            "criteria": [{"code": r.code, "band": r.band} for r in ass2.criteria_rows],
        }
        try:
            comp_res = compute_full_writing_composite_from_assessments(
                task1_assessment=t1_view,
                task2_assessment=t2_view,
                strict=True,
            )
        except WritingCompositeEligibilityError as exc:
            raise AppError(
                status_code=422,
                code=exc.reason_code,
                message=str(exc),
                retryable=False,
            ) from exc

        assert comp_res.task1_band is not None
        assert comp_res.task2_band is not None
        assert comp_res.writing_band_estimate is not None

        existing_comp = (
            await db.execute(
                select(WritingComposite).where(
                    WritingComposite.user_id == ctx.user.id,
                    WritingComposite.task1_assessment_id == ass1.id,
                    WritingComposite.task2_assessment_id == ass2.id,
                )
            )
        ).scalar_one_or_none()
        if existing_comp is not None:
            if (
                payload.session_id is not None
                and existing_comp.session_id is not None
                and existing_comp.session_id != payload.session_id
            ):
                raise AppError(
                    status_code=422,
                    code="session_mismatch",
                    message="Requested session_id conflicts with existing composite session_id.",
                    retryable=False,
                )
            return _composite_to_response(existing_comp).model_dump(mode="json")

        comp_quality: Literal["calibrated", "provisional"] = (
            "calibrated"
            if (ass1.quality == "calibrated" and ass2.quality == "calibrated")
            else "provisional"
        )
        lims = [WRITING_COMPOSITE_ONLY_LIMITATION]
        now = utc_now()
        comp_row = WritingComposite(
            id=uuid7_str(),
            user_id=ctx.user.id,
            module=effective_module,
            session_id=effective_session_id,
            rounding_version="sw-rounding-v1",
            weight_policy="sw-writing-1to2-v1",
            task1_assessment_id=ass1.id,
            task2_assessment_id=ass2.id,
            task1_band=comp_res.task1_band,
            task2_band=comp_res.task2_band,
            writing_band_estimate=comp_res.writing_band_estimate,
            quality=comp_quality,
            limitations_json=json.dumps([lim.model_dump(mode="json") for lim in lims], ensure_ascii=False),
            created_at=now,
        )
        db.add(comp_row)
        await db.flush()
        return _composite_to_response(comp_row).model_dump(mode="json")

    try:
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/writing/composites",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return WritingCompositeV2Response.model_validate(result)


@router.get(
    "/composites/{composite_id}",
    response_model=WritingCompositeV2Response,
)
async def get_writing_composite_v2(
    composite_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> WritingCompositeV2Response:
    row = (
        await db.execute(
            select(WritingComposite).where(
                WritingComposite.id == str(composite_id),
                WritingComposite.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested Writing composite does not exist or does not belong to the current user.",
            retryable=False,
        )
    return _composite_to_response(row)
