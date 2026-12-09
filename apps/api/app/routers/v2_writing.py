"""Writing v2 endpoints (`/api/v2/writing/*`): private visual stimulus assets, GT/Academic Writing submissions,
and Full Writing `1:2` (`sw-writing-1to2-v1`, `sw-rounding-v1`) single-skill composites.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, status
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.db.models import Assessment, Submission, WritingComposite, WritingVisualAsset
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
    MediaDeleteReceiptV2Response,
    StimulusKind,
    VisualAssetV2Response,
    WritingCompositeV2Response,
    WritingModule,
)
from app.security import sha256_hex
from app.services.idempotency import execute_idempotent
from app.services.provider_policy import (
    CLOUD_PROVIDER_IDS,
    KNOWN_PROVIDER_IDS,
    evaluate_provider_policy,
    has_configured_cloud_provider,
    has_enabled_non_cloud_provider,
)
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
    store_private_visual_bytes,
    unlink_private_visual_compensated,
)

router = APIRouter(prefix="/api/v2/writing", tags=["writing"])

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

    asset_id_str = row.id
    object_key = row.object_key

    try:
        await db.execute(
            update(Submission)
            .where(Submission.visual_asset_id == asset_id_str)
            .values(visual_asset_id=None)
        )
        await db.delete(row)
        await db.flush()
        cleanup_state = await unlink_private_visual_compensated(
            db,
            storage_root=settings.private_storage_dir,
            object_key=object_key,
            user_id_sha256=sha256_hex(ctx.user.id),
            asset_id=asset_id_str,
        )
        deleted_at = utc_now()
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return MediaDeleteReceiptV2Response(
        asset_id=UUID(asset_id_str),
        asset_kind="visual_asset",
        db_deleted=True,
        storage_cleanup_state=cleanup_state,
        deleted_at=deleted_at,
    )


def _validate_writing_submission_cross_fields(payload: CreateWritingSubmissionV2Request) -> None:
    if payload.task == "task1" and payload.module == "general_training":
        if payload.task_subtype != "gt_letter":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires task_subtype='gt_letter'.",
                retryable=False,
            )
        if payload.gt_letter_context is None:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires non-null gt_letter_context.",
                retryable=False,
            )
        if payload.stimulus_source != "none":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 requires stimulus_source='none'.",
                retryable=False,
            )
        if (
            payload.visual_asset_id is not None
            or payload.approved_stimulus_id is not None
            or payload.structured_visual_context is not None
        ):
            raise AppError(
                status_code=422,
                code="validation_error",
                message="General Training Task 1 forbids visual_asset_id, approved_stimulus_id, and structured_visual_context.",
                retryable=False,
            )
        return

    if payload.task == "task1" and payload.module == "academic":
        if payload.task_subtype != "academic_visual_report":
            raise AppError(
                status_code=422,
                code="validation_error",
                message="Academic Task 1 requires task_subtype='academic_visual_report'.",
                retryable=False,
            )
        if payload.gt_letter_context is not None:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="Academic Task 1 forbids gt_letter_context.",
                retryable=False,
            )
        if payload.stimulus_source == "approved_dataset":
            if payload.approved_stimulus_id is None or payload.approved_stimulus_id not in APPROVED_VISUAL_STIMULI:
                raise AppError(
                    status_code=422,
                    code="unknown_approved_stimulus",
                    message=f"Unknown or missing approved_stimulus_id {payload.approved_stimulus_id!r}.",
                    retryable=False,
                )
            if payload.visual_asset_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='approved_dataset' cannot also specify visual_asset_id.",
                    retryable=False,
                )
        elif payload.stimulus_source == "private_upload":
            if payload.visual_asset_id is None:
                raise AppError(
                    status_code=422,
                    code="missing_visual_asset_id",
                    message="stimulus_source='private_upload' requires visual_asset_id.",
                    retryable=False,
                )
            if payload.approved_stimulus_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='private_upload' cannot specify approved_stimulus_id.",
                    retryable=False,
                )
        elif payload.stimulus_source == "structured_inline":
            if payload.structured_visual_context is None:
                raise AppError(
                    status_code=422,
                    code="missing_structured_visual_context",
                    message="stimulus_source='structured_inline' requires structured_visual_context.",
                    retryable=False,
                )
            if payload.visual_asset_id is not None or payload.approved_stimulus_id is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='structured_inline' forbids visual_asset_id and approved_stimulus_id.",
                    retryable=False,
                )
        elif payload.stimulus_source == "none":
            if (
                payload.visual_asset_id is not None
                or payload.approved_stimulus_id is not None
                or payload.structured_visual_context is not None
            ):
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="stimulus_source='none' forbids visual_asset_id, approved_stimulus_id, and structured_visual_context.",
                    retryable=False,
                )
        return

    # payload.task == "task2"
    expected_t2_subtype = "academic_essay" if payload.module == "academic" else "gt_essay"
    if payload.task_subtype != expected_t2_subtype:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Writing Task 2 with module={payload.module!r} requires task_subtype={expected_t2_subtype!r}.",
            retryable=False,
        )
    if (
        payload.gt_letter_context is not None
        or payload.visual_asset_id is not None
        or payload.stimulus_source != "none"
        or payload.approved_stimulus_id is not None
        or payload.structured_visual_context is not None
    ):
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Writing Task 2 forbids gt_letter_context and visual stimulus fields (stimulus_source must be 'none').",
            retryable=False,
        )


@router.post(
    "/submissions",
    response_model=CreateSubmissionV2Response,
    status_code=status.HTTP_201_CREATED,
)
async def create_writing_submission_v2(
    payload: CreateWritingSubmissionV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateSubmissionV2Response:
    _validate_writing_submission_cross_fields(payload)

    # Anti-BOLA owner check for referenced private visual asset
    if payload.visual_asset_id is not None:
        owned_asset = (
            await db.execute(
                select(WritingVisualAsset.id).where(
                    WritingVisualAsset.id == str(payload.visual_asset_id),
                    WritingVisualAsset.user_id == ctx.user.id,
                )
            )
        ).scalar_one_or_none()
        if owned_asset is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="Referenced visual_asset_id does not exist or does not belong to the current user.",
                retryable=False,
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
                payload.stimulus_source == "private_upload"
                and payload.structured_visual_context is None
                and not payload.consent.cloud_image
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
            payload.stimulus_source == "private_upload"
            and payload.structured_visual_context is None
            and not payload.consent.cloud_image
            and not settings.enable_deterministic_fixture_examiner
            and has_configured_cloud_provider(settings)
        ):
            raise AppError(
                status_code=422,
                code="image_consent_required",
                message="consent.cloud_image must be true when cloud multimodal extraction is required for private uploads.",
                retryable=False,
            )

    req_dict = payload.model_dump(mode="json")

    async def _create() -> dict[str, Any]:
        now = utc_now()
        sub_id = uuid7_str()
        effective_locale = payload.locale or ctx.user.locale
        gt_json = (
            json.dumps(payload.gt_letter_context.model_dump(mode="json"), ensure_ascii=False)
            if payload.gt_letter_context is not None
            else None
        )
        vis_ctx_json = (
            json.dumps(payload.structured_visual_context.model_dump(mode="json"), ensure_ascii=False)
            if payload.structured_visual_context is not None
            else None
        )
        # Preserve raw prompt and answer byte-for-byte / code-point-for-code-point (CRLF, NFD, emoji)!
        sub = Submission(
            id=sub_id,
            user_id=ctx.user.id,
            skill="writing",
            task=payload.task,
            mode=payload.mode,
            prompt=payload.prompt,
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
            prompt_id=payload.prompt_id,
            prompt_version=payload.prompt_version,
            gt_letter_context_json=gt_json,
            stimulus_source=payload.stimulus_source,
            approved_stimulus_id=payload.approved_stimulus_id,
            visual_asset_id=str(payload.visual_asset_id) if payload.visual_asset_id is not None else None,
            structured_visual_context_json=vis_ctx_json,
            session_id=payload.session_id,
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
