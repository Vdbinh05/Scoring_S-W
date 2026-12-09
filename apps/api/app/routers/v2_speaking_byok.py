"""`sw-api-v2` Speaking audio artifacts, Speaking Part 1-3 submissions, and Personal Azure F0 BYOK routes."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import (
    ByokConnection,
    QuotaLedger,
    SpeakingAudioArtifact,
    Submission,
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
from app.schemas_v2 import (
    AudioArtifactV2Response,
    ByokConnectionListV2Response,
    ByokConnectionV2Response,
    ByokDisconnectV2Response,
    ByokOutboundGateStatus,
    ByokQuotaSummaryDTO,
    ByokVerifyV2Response,
    CreateSpeakingSubmissionV2Request,
    CreateSubmissionV2Response,
    MediaDeleteReceiptV2Response,
    RotateByokConnectionV2Request,
    SpeakingPart,
    UpsertByokConnectionV2Request,
    VerifyByokConnectionV2Request,
)
from app.security import sha256_hex
from app.services.idempotency import execute_idempotent
from app.services.modality_readiness import evaluate_byok_vault_readiness
from app.services.provider_policy import CLOUD_PROVIDER_IDS, KNOWN_PROVIDER_IDS
from services.byok.vault import (
    ALLOWED_AZURE_REGIONS,
    CIPHERTEXT_V2_PREFIX,
    ByokError,
    ByokOwnershipError,
    ByokPolicyError,
    ByokSsrfBlockedError,
    ByokTamperError,
    ByokVaultService,
    decode_master_key_b64,
    validate_azure_speech_endpoint,
)
from services.storage.audio_probe import (
    classify_audio_for_artifact,
    store_private_audio_bytes,
    unlink_private_audio_compensated,
)
from services.storage.guards import GROQ_FREE_MAX_AUDIO_BYTES, StorageGuardError

router = APIRouter(prefix="/api/v2", tags=["speaking", "byok"])

_VALID_SPEAKING_PARTS: frozenset[str] = frozenset({"part1", "part2", "part3"})
_VALID_SOURCE_RECORDINGS: frozenset[str] = frozenset(
    {"microphone_live", "file_upload", "synthetic_fixture"}
)
_ALLOWED_AUDIO_METADATA_KEYS: frozenset[str] = frozenset(
    {"part", "question_id", "question_version", "source_recording"}
)
_AZURE_F0_REFERENCE_MONTHLY_CAP_SECONDS: int = 18_000
_PORTAL_F0_VERIFICATION_HINT: str = (
    "User self-attestation only (not provider-verified Azure entitlement): confirm Pricing tier is 'Free F0' "
    "in Azure Portal -> Speech resource -> Pricing tier before setting f0_portal_verified_ack=true; "
    "raw Speech subscription keys do not self-certify SKU."
)


def _artifact_row_to_response(row: SpeakingAudioArtifact) -> AudioArtifactV2Response:
    return AudioArtifactV2Response(
        audio_artifact_id=UUID(row.id),
        owner_user_id=UUID(row.user_id),
        part=row.part,  # type: ignore[arg-type]
        question_id=row.question_id,
        question_version=row.question_version,
        source_recording=row.source_recording,  # type: ignore[arg-type]
        media_type=row.media_type,  # type: ignore[arg-type]
        codec_hint=row.codec_hint,
        byte_length=row.byte_length,
        sha256=row.sha256,
        duration_ms=row.duration_ms,
        duration_verified=row.duration_verified,
        sample_rate_hz=row.sample_rate_hz,
        channels=row.channels,
        pa_short_audio_eligible=row.pa_short_audio_eligible,
        pa_mode_supported=row.pa_mode_supported,  # type: ignore[arg-type]
        pa_ineligible_reason=row.pa_ineligible_reason,
        retention_expires_at=row.retention_expires_at,
        created_at=row.created_at,
    )


def _validate_audio_upload_metadata(
    raw_meta: dict[str, Any],
) -> tuple[SpeakingPart, str | None, str, Literal["microphone_live", "file_upload", "synthetic_fixture"]]:
    extra_keys = set(raw_meta.keys()) - _ALLOWED_AUDIO_METADATA_KEYS
    if extra_keys:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Unsupported audio upload metadata fields: {sorted(extra_keys)}.",
            retryable=False,
        )

    part_raw = raw_meta.get("part")
    if not isinstance(part_raw, str) or part_raw not in _VALID_SPEAKING_PARTS:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Audio upload metadata must include 'part' in ('part1', 'part2', 'part3').",
            retryable=False,
        )
    part_val: SpeakingPart = part_raw  # type: ignore[assignment]

    qid_raw = raw_meta.get("question_id")
    question_id: str | None = None
    if qid_raw is not None:
        if not isinstance(qid_raw, str) or "\x00" in qid_raw:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="metadata.question_id must be a clean string or null.",
                retryable=False,
            )
        cleaned_qid = qid_raw.strip()
        if len(cleaned_qid) > 128:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="metadata.question_id exceeds 128 characters.",
                retryable=False,
            )
        question_id = cleaned_qid or None

    qver_raw = raw_meta.get("question_version")
    if qver_raw is None or (isinstance(qver_raw, str) and not qver_raw.strip()):
        question_version = "v1"
    elif isinstance(qver_raw, str) and "\x00" not in qver_raw and 1 <= len(qver_raw.strip()) <= 64:
        question_version = qver_raw.strip()
    else:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="metadata.question_version must be 1..64 clean characters.",
            retryable=False,
        )

    src_raw = raw_meta.get("source_recording")
    if src_raw is None or (isinstance(src_raw, str) and not src_raw.strip()):
        source_recording: Literal["microphone_live", "file_upload", "synthetic_fixture"] = "file_upload"
    elif isinstance(src_raw, str) and src_raw in _VALID_SOURCE_RECORDINGS:
        source_recording = src_raw  # type: ignore[assignment]
    else:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="metadata.source_recording must be one of ('microphone_live', 'file_upload', 'synthetic_fixture').",
            retryable=False,
        )

    return part_val, question_id, question_version, source_recording


def _require_byok_vault(settings: Settings) -> ByokVaultService:
    dec = evaluate_byok_vault_readiness(settings)
    if not dec.ready or settings.byok_master_key_b64 is None:
        raise AppError(
            status_code=503,
            code=dec.reason_code,
            message=dec.reason,
            retryable=False,
        )
    key_bytes = decode_master_key_b64(settings.byok_master_key_b64.get_secret_value())
    return ByokVaultService(master_key_bytes=key_bytes)


def _determine_byok_envelope_and_gate(
    row: ByokConnection,
) -> tuple[Literal["sw-byok-v1", "sw-byok-v2"], ByokOutboundGateStatus]:
    raw_ct = row.ciphertext_b64 or ""
    aad_envelope_version: Literal["sw-byok-v1", "sw-byok-v2"] = (
        "sw-byok-v2" if raw_ct.startswith(CIPHERTEXT_V2_PREFIX) else "sw-byok-v1"
    )

    if row.status != "active" or not row.ciphertext_b64 or not row.nonce_b64:
        return aad_envelope_version, "disconnected"

    norm_region = (row.region or "").strip().lower()
    if not norm_region or norm_region not in ALLOWED_AZURE_REGIONS:
        return aad_envelope_version, "blocked_reconnect_required"

    try:
        validate_azure_speech_endpoint(endpoint_url=f"https://{row.endpoint_host}", region=norm_region)
    except ByokError:
        return aad_envelope_version, "blocked_reconnect_required"

    if not raw_ct.startswith(CIPHERTEXT_V2_PREFIX):
        if ":" in raw_ct:
            return aad_envelope_version, "blocked_reconnect_required"
        expected_prefix = f"{row.provider}:{norm_region}:"
        if not (row.stable_resource_key or "").startswith(expected_prefix):
            return aad_envelope_version, "blocked_reconnect_required"

    if not bool(row.f0_tier_verified):
        return aad_envelope_version, "blocked_unverified_f0_tier"

    return aad_envelope_version, "ready_when_consented"


async def _build_byok_response(db: AsyncSession, row: ByokConnection) -> ByokConnectionV2Response:
    now_month = utc_now().strftime("%Y-%m")
    ledgers = list(
        (
            await db.execute(
                select(QuotaLedger)
                .where(
                    QuotaLedger.stable_resource_key == row.stable_resource_key,
                    QuotaLedger.modality_meter == "speech_pa_audio",
                    QuotaLedger.user_id == row.user_id,
                )
                .order_by(QuotaLedger.updated_at.desc(), QuotaLedger.id.desc())
            )
        )
        .scalars()
        .all()
    )

    if ledgers:
        active_buckets = [lg for lg in ledgers if lg.period_bucket in {now_month, "default"}]
        selected = active_buckets if active_buckets else [ledgers[0]]
        observed_seconds = sum(int(lg.app_observed_usage) for lg in selected)
        reserved_seconds = sum(int(lg.reserved_usage) for lg in selected)
        unknown_reconcile_seconds = sum(int(lg.unknown_reconcile_usage) for lg in selected)
        reported_vals = [int(lg.provider_reported_usage) for lg in selected if lg.provider_reported_usage is not None]
        provider_reported_seconds = sum(reported_vals) if reported_vals else None
        cap_seconds = (
            int(selected[0].budget_limit)
            if int(selected[0].budget_limit) > 0
            else _AZURE_F0_REFERENCE_MONTHLY_CAP_SECONDS
        )
    else:
        observed_seconds = 0
        reserved_seconds = 0
        unknown_reconcile_seconds = 0
        provider_reported_seconds = None
        cap_seconds = _AZURE_F0_REFERENCE_MONTHLY_CAP_SECONDS

    aad_envelope_version, gate_status = _determine_byok_envelope_and_gate(row)
    status_lit: Literal["active", "disconnected"] = "active" if row.status == "active" else "disconnected"

    return ByokConnectionV2Response(
        connection_id=UUID(row.id),
        owner_user_id=UUID(row.user_id),
        provider="azure_speech",
        region=row.region,
        endpoint_host=row.endpoint_host,
        stable_resource_key=row.stable_resource_key,
        tier="F0",
        f0_tier_verified=bool(row.f0_tier_verified),
        outbound_gate_status=gate_status,
        shared_f0_opt_in=bool(row.shared_f0_opt_in),
        guaranteed_pa=False,
        masked_key="****",
        key_version=row.key_version,
        aad_envelope_version=aad_envelope_version,
        status=status_lit,
        quota=ByokQuotaSummaryDTO(
            modality_meter="speech_pa_audio",
            observed_seconds=observed_seconds,
            reserved_seconds=reserved_seconds,
            unknown_reconcile_seconds=unknown_reconcile_seconds,
            provider_reported_seconds=provider_reported_seconds,
            reference_monthly_cap_seconds=cap_seconds,
            max_concurrent=1,
        ),
        created_at=row.created_at,
        rotated_at=row.rotated_at,
        disconnected_at=row.disconnected_at,
    )


def _translate_byok_error(exc: ByokError) -> AppError:
    if isinstance(exc, ByokOwnershipError):
        return AppError(
            status_code=404,
            code="not_found",
            message="BYOK connection not found.",
            retryable=False,
        )
    if isinstance(exc, ByokSsrfBlockedError):
        return AppError(
            status_code=422,
            code=exc.code,
            message=exc.message,
            retryable=False,
        )
    if isinstance(exc, ByokTamperError):
        return AppError(
            status_code=409,
            code="byok_reconnect_required",
            message="Stored BYOK secret failed AEAD verification; rotate or reconnect key.",
            retryable=False,
        )
    if exc.code in {"byok_master_key_missing", "byok_master_key_invalid"}:
        return AppError(status_code=503, code=exc.code, message=exc.message, retryable=False)
    if exc.code == "byok_connection_disconnected":
        return AppError(status_code=409, code="byok_disconnected", message=exc.message, retryable=False)
    return AppError(status_code=422, code=exc.code, message=exc.message, retryable=False)


# ==============================================================================
# Speaking Audio Artifacts (`/api/v2/speaking/audio-artifacts*`)
# ==============================================================================


@router.post(
    "/speaking/audio-artifacts",
    response_model=AudioArtifactV2Response,
    status_code=status.HTTP_201_CREATED,
    tags=["speaking"],
)
async def upload_speaking_audio_artifact_v2(
    request: Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> AudioArtifactV2Response:
    eff_max_bytes = min(int(settings.max_audio_upload_bytes), GROQ_FREE_MAX_AUDIO_BYTES)
    raw_body = await request.body()
    content_type_header = request.headers.get("content-type", "")
    parsed = parse_multipart_upload(
        raw_body=raw_body,
        content_type_header=content_type_header,
        max_file_bytes=eff_max_bytes,
    )
    part_val, question_id, question_version, source_recording = _validate_audio_upload_metadata(
        parsed.metadata
    )

    try:
        inspection = classify_audio_for_artifact(
            parsed.file_bytes,
            parsed.content_type,
            max_bytes=eff_max_bytes,
            allow_ffprobe=True,
        )
    except StorageGuardError as exc:
        err_code = "payload_too_large" if exc.code == "audio_payload_too_large" else exc.code
        raise AppError(
            status_code=422,
            code=err_code,
            message=exc.message,
            retryable=False,
        ) from exc

    if not inspection.duration_verified or inspection.duration_ms is None:
        raise AppError(
            status_code=422,
            code="audio_duration_unverifiable",
            message="Audio container duration could not be verified server-side; refusing unverified audio upload.",
            retryable=False,
        )

    idem_payload: dict[str, Any] = {
        "file_sha256": inspection.sha256,
        "byte_length": inspection.byte_length,
        "media_type": inspection.media_type,
        "part": part_val,
        "question_id": question_id,
        "question_version": question_version,
        "source_recording": source_recording,
    }
    audio_dir = settings.private_storage_dir / "audio"
    written_path: Path | None = None

    async def _create() -> dict[str, Any]:
        nonlocal written_path
        artifact_id = uuid7_str()
        now = utc_now()
        retention_exp = now + timedelta(days=settings.media_retention_days)
        object_key, target_path = store_private_audio_bytes(
            audio_dir,
            artifact_id=artifact_id,
            media_type=inspection.media_type,
            data=parsed.file_bytes,
        )
        written_path = target_path

        row = SpeakingAudioArtifact(
            id=artifact_id,
            user_id=ctx.user.id,
            object_key=object_key,
            part=part_val,
            question_id=question_id,
            question_version=question_version,
            source_recording=source_recording,
            media_type=inspection.media_type,
            codec_hint=inspection.codec_hint,
            byte_length=inspection.byte_length,
            sha256=inspection.sha256,
            duration_ms=inspection.duration_ms,
            duration_verified=inspection.duration_verified,
            sample_rate_hz=inspection.sample_rate_hz,
            channels=inspection.channels,
            pa_short_audio_eligible=inspection.pa_short_audio_eligible,
            pa_mode_supported=inspection.pa_mode_supported,
            pa_ineligible_reason=inspection.pa_ineligible_reason,
            retention_expires_at=retention_exp,
            created_at=now,
        )
        db.add(row)
        await db.flush()
        return _artifact_row_to_response(row).model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/speaking/audio-artifacts",
            idempotency_key=idempotency_key,
            request_payload=idem_payload,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        if written_path is not None:
            try:
                written_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    return AudioArtifactV2Response.model_validate(res_dict)


@router.get(
    "/speaking/audio-artifacts/{audio_artifact_id}",
    response_model=AudioArtifactV2Response,
    tags=["speaking"],
)
async def get_speaking_audio_artifact_v2(
    audio_artifact_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> AudioArtifactV2Response:
    row = (
        await db.execute(
            select(SpeakingAudioArtifact).where(
                SpeakingAudioArtifact.id == str(audio_artifact_id),
                SpeakingAudioArtifact.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Audio artifact not found.",
            retryable=False,
        )
    return _artifact_row_to_response(row)


@router.delete(
    "/speaking/audio-artifacts/{audio_artifact_id}",
    response_model=MediaDeleteReceiptV2Response,
    tags=["speaking"],
)
async def delete_speaking_audio_artifact_v2(
    audio_artifact_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> MediaDeleteReceiptV2Response:
    row = (
        await db.execute(
            select(SpeakingAudioArtifact).where(
                SpeakingAudioArtifact.id == str(audio_artifact_id),
                SpeakingAudioArtifact.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Audio artifact not found.",
            retryable=False,
        )

    art_id_str = row.id
    object_key = row.object_key
    audio_dir = settings.private_storage_dir / "audio"
    try:
        await db.delete(row)
        await db.flush()
        cleanup_state = await unlink_private_audio_compensated(
            db,
            storage_root=audio_dir,
            object_key=object_key,
            user_id=ctx.user.id,
            artifact_id=art_id_str,
        )
        deleted_at = utc_now()
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return MediaDeleteReceiptV2Response(
        asset_id=UUID(art_id_str),
        asset_kind="audio_artifact",
        db_deleted=True,
        storage_cleanup_state=cleanup_state,
        deleted_at=deleted_at,
    )


# ==============================================================================
# Speaking Submissions (`/api/v2/speaking/submissions`)
# ==============================================================================


@router.post(
    "/speaking/submissions",
    response_model=CreateSubmissionV2Response,
    status_code=status.HTTP_201_CREATED,
    tags=["speaking"],
)
async def create_speaking_submission_v2(
    payload: CreateSpeakingSubmissionV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateSubmissionV2Response:
    part_labels = [p.part for p in payload.parts]
    if len(part_labels) != len(set(part_labels)):
        raise AppError(
            status_code=422,
            code="duplicate_speaking_part",
            message="Duplicate Speaking part labels are not permitted in a single submission.",
            retryable=False,
        )
    if payload.task in _VALID_SPEAKING_PARTS and (
        len(payload.parts) != 1 or payload.parts[0].part != payload.task
    ):
        raise AppError(
            status_code=422,
            code="speaking_task_part_mismatch",
            message=f"Single-part Speaking task '{payload.task}' requires exactly one part matching '{payload.task}'.",
            retryable=False,
        )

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
        if payload.provider_id in CLOUD_PROVIDER_IDS and not payload.consent.cloud_text:
            raise AppError(
                status_code=403,
                code="consent_required",
                message="consent.cloud_text must be true when selecting an external cloud LLM provider.",
                retryable=False,
            )

    for part_item in payload.parts:
        artifact = (
            await db.execute(
                select(SpeakingAudioArtifact).where(
                    SpeakingAudioArtifact.id == str(part_item.audio_artifact_id),
                    SpeakingAudioArtifact.user_id == ctx.user.id,
                )
            )
        ).scalar_one_or_none()
        if artifact is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="Referenced audio artifact was not found.",
                retryable=False,
            )
        if artifact.part != part_item.part:
            raise AppError(
                status_code=422,
                code="artifact_part_mismatch",
                message=(
                    f"Audio artifact '{part_item.audio_artifact_id}' was uploaded for '{artifact.part}', "
                    f"not '{part_item.part}'."
                ),
                retryable=False,
            )

    if payload.byok_connection_id is not None:
        byok_row = (
            await db.execute(
                select(ByokConnection).where(
                    ByokConnection.id == str(payload.byok_connection_id),
                    ByokConnection.user_id == ctx.user.id,
                )
            )
        ).scalar_one_or_none()
        if byok_row is None:
            raise AppError(
                status_code=404,
                code="not_found",
                message="Referenced BYOK connection was not found.",
                retryable=False,
            )
        if byok_row.status != "active":
            raise AppError(
                status_code=409,
                code="byok_disconnected",
                message="Referenced BYOK connection is disconnected.",
                retryable=False,
            )

    req_dict = payload.model_dump(mode="json")

    async def _create() -> dict[str, Any]:
        sub_id = uuid7_str()
        now = utc_now()
        effective_locale = payload.locale or ctx.user.locale
        combined_prompt = "\n\n".join(f"[{p.part}] {p.prompt}" for p in payload.parts)[:4000]
        answer_marker = "[speaking_audio_submission]"
        parts_json = json.dumps(
            [p.model_dump(mode="json") for p in payload.parts],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        sub = Submission(
            id=sub_id,
            user_id=ctx.user.id,
            skill="speaking",
            task=payload.task,
            mode=payload.mode,
            prompt=combined_prompt,
            answer=answer_marker,
            answer_sha256=sha256_hex(answer_marker),
            answer_code_points=len(answer_marker),
            speaking_parts_json=parts_json,
            consent_cloud_text=payload.consent.cloud_text,
            consent_cloud_image=False,
            consent_cloud_audio=payload.consent.cloud_audio,
            byok_connection_id=str(payload.byok_connection_id) if payload.byok_connection_id is not None else None,
            provider_id=payload.provider_id,
            locale=effective_locale,
            created_at=now,
        )
        db.add(sub)
        await db.flush()
        return CreateSubmissionV2Response(
            submission_id=UUID(sub_id),
            skill="speaking",
            task=payload.task,
            created_at=now,
        ).model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/speaking/submissions",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_create,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateSubmissionV2Response.model_validate(res_dict)


# ==============================================================================
# Personal Azure Speech F0 BYOK Vault (`/api/v2/byok/connections*`)
# ==============================================================================


@router.get(
    "/byok/connections",
    response_model=ByokConnectionListV2Response,
    tags=["byok"],
)
async def list_byok_connections_v2(
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> ByokConnectionListV2Response:
    rows = list(
        (
            await db.execute(
                select(ByokConnection)
                .where(ByokConnection.user_id == ctx.user.id)
                .order_by(ByokConnection.created_at.desc(), ByokConnection.id.desc())
            )
        )
        .scalars()
        .all()
    )
    items = [await _build_byok_response(db, row) for row in rows]
    return ByokConnectionListV2Response(items=items)


@router.post(
    "/byok/connections",
    response_model=ByokConnectionV2Response,
    status_code=status.HTTP_201_CREATED,
    tags=["byok"],
)
async def upsert_byok_connection_v2(
    payload: UpsertByokConnectionV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> ByokConnectionV2Response:
    vault = _require_byok_vault(settings)
    if payload.enable_paid_prosody:
        raise AppError(
            status_code=422,
            code="paid_s0_prosody_blocked",
            message="Paid S0 tier and paid Prosody add-ons are blocked by personal BYOK vault policy (F0 free tier only).",
            retryable=False,
        )
    if not payload.consent_cloud_audio:
        raise AppError(
            status_code=422,
            code="audio_consent_required",
            message="Explicit cloud audio consent (consent_cloud_audio=true) is required to store an Azure Speech BYOK key.",
            retryable=False,
        )

    scrubbed_idem_payload = payload.model_dump(mode="json")
    scrubbed_idem_payload.pop("api_key", None)
    scrubbed_idem_payload["api_key_sha256"] = sha256_hex(payload.api_key)

    async def _upsert() -> dict[str, Any]:
        view = await vault.store_azure_connection(
            db,
            user_id=ctx.user.id,
            region=payload.region,
            resource_slug=payload.resource_slug,
            endpoint_url=payload.endpoint_url,
            plaintext_api_key=payload.api_key,
            tier=payload.tier,
            enable_paid_prosody=payload.enable_paid_prosody,
            shared_f0_opt_in=payload.shared_f0_opt_in,
        )
        row = (
            await db.execute(
                select(ByokConnection).where(
                    ByokConnection.id == view.connection_id,
                    ByokConnection.user_id == ctx.user.id,
                )
            )
        ).scalar_one()
        row.f0_tier_verified = bool(payload.f0_portal_verified_ack)
        await db.flush()
        resp = await _build_byok_response(db, row)
        return resp.model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/byok/connections",
            idempotency_key=idempotency_key,
            request_payload=scrubbed_idem_payload,
            expected_status=201,
            action=_upsert,
        )
        await db.commit()
    except ByokError as exc:
        await db.rollback()
        raise _translate_byok_error(exc) from exc
    except Exception:
        await db.rollback()
        raise

    return ByokConnectionV2Response.model_validate(res_dict)


@router.get(
    "/byok/connections/{connection_id}",
    response_model=ByokConnectionV2Response,
    tags=["byok"],
)
async def get_byok_connection_v2(
    connection_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> ByokConnectionV2Response:
    row = (
        await db.execute(
            select(ByokConnection).where(
                ByokConnection.id == str(connection_id),
                ByokConnection.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="BYOK connection not found.",
            retryable=False,
        )
    return await _build_byok_response(db, row)


@router.post(
    "/byok/connections/{connection_id}/verify",
    response_model=ByokVerifyV2Response,
    tags=["byok"],
)
async def verify_byok_connection_v2(
    connection_id: UUID,
    payload: VerifyByokConnectionV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> ByokVerifyV2Response:
    vault = _require_byok_vault(settings)
    conn_id_str = str(connection_id)

    owned = (
        await db.execute(
            select(ByokConnection).where(
                ByokConnection.id == conn_id_str,
                ByokConnection.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if owned is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="BYOK connection not found.",
            retryable=False,
        )

    if not payload.consent_cloud_audio:
        raise AppError(
            status_code=422,
            code="audio_consent_required",
            message="Explicit cloud audio consent (consent_cloud_audio=true) is required to verify a BYOK connection.",
            retryable=False,
        )

    req_dict = payload.model_dump(mode="json")

    async def _verify() -> dict[str, Any]:
        row = (
            await db.execute(
                select(ByokConnection).where(
                    ByokConnection.id == conn_id_str,
                    ByokConnection.user_id == ctx.user.id,
                )
            )
        ).scalar_one()

        if row.status != "active" or not row.ciphertext_b64 or not row.nonce_b64:
            gate_status: ByokOutboundGateStatus = "disconnected"
        else:
            try:
                redacted = await vault.decrypt_for_owner_execution(
                    db,
                    connection_id=row.id,
                    job_owner_user_id=ctx.user.id,
                )
                del redacted
                if not (row.ciphertext_b64 or "").startswith(CIPHERTEXT_V2_PREFIX):
                    await vault.upgrade_legacy_connection_to_v2(
                        db,
                        connection_id=row.id,
                        acting_user_id=ctx.user.id,
                    )
                if payload.f0_portal_verified_ack:
                    row.f0_tier_verified = True
                    await db.flush()
                _, gate_status = _determine_byok_envelope_and_gate(row)
            except (ByokPolicyError, ByokTamperError, ByokSsrfBlockedError) as exc:
                if isinstance(exc, ByokPolicyError) and exc.code == "byok_connection_disconnected":
                    gate_status = "disconnected"
                else:
                    # Preserve row and quota ledgers; report reconnect required honestly (C13-BE-04)
                    if payload.f0_portal_verified_ack:
                        row.f0_tier_verified = True
                        await db.flush()
                    gate_status = "blocked_reconnect_required"

        return ByokVerifyV2Response(
            connection_id=UUID(row.id),
            dry_run=bool(payload.dry_run),
            outbound_performed=False,
            f0_tier_verified=bool(row.f0_tier_verified),
            outbound_gate_status=gate_status,
            portal_verification_hint=_PORTAL_F0_VERIFICATION_HINT,
        ).model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/byok/connections/{conn_id_str}/verify",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=200,
            action=_verify,
        )
        await db.commit()
    except ByokError as exc:
        await db.rollback()
        raise _translate_byok_error(exc) from exc
    except Exception:
        await db.rollback()
        raise

    return ByokVerifyV2Response.model_validate(res_dict)


@router.post(
    "/byok/connections/{connection_id}/rotate",
    response_model=ByokConnectionV2Response,
    tags=["byok"],
)
async def rotate_byok_connection_v2(
    connection_id: UUID,
    payload: RotateByokConnectionV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> ByokConnectionV2Response:
    vault = _require_byok_vault(settings)
    conn_id_str = str(connection_id)

    owned = (
        await db.execute(
            select(ByokConnection).where(
                ByokConnection.id == conn_id_str,
                ByokConnection.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if owned is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="BYOK connection not found.",
            retryable=False,
        )

    scrubbed_idem_payload = payload.model_dump(mode="json")
    scrubbed_idem_payload.pop("api_key", None)
    scrubbed_idem_payload["api_key_sha256"] = sha256_hex(payload.api_key)

    async def _rotate() -> dict[str, Any]:
        await vault.rotate_key(
            db,
            connection_id=conn_id_str,
            acting_user_id=ctx.user.id,
            new_plaintext_api_key=payload.api_key,
            endpoint_url=payload.endpoint_url,
            shared_f0_opt_in=payload.shared_f0_opt_in,
            f0_portal_verified_ack=bool(payload.f0_portal_verified_ack),
        )
        row = (
            await db.execute(
                select(ByokConnection).where(
                    ByokConnection.id == conn_id_str,
                    ByokConnection.user_id == ctx.user.id,
                )
            )
        ).scalar_one()
        resp = await _build_byok_response(db, row)
        return resp.model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/byok/connections/{conn_id_str}/rotate",
            idempotency_key=idempotency_key,
            request_payload=scrubbed_idem_payload,
            expected_status=200,
            action=_rotate,
        )
        await db.commit()
    except ByokError as exc:
        await db.rollback()
        raise _translate_byok_error(exc) from exc
    except Exception:
        await db.rollback()
        raise

    return ByokConnectionV2Response.model_validate(res_dict)


@router.post(
    "/byok/connections/{connection_id}/disconnect",
    response_model=ByokDisconnectV2Response,
    tags=["byok"],
)
async def disconnect_byok_connection_v2(
    connection_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> ByokDisconnectV2Response:
    vault = _require_byok_vault(settings)
    conn_id_str = str(connection_id)

    owned = (
        await db.execute(
            select(ByokConnection).where(
                ByokConnection.id == conn_id_str,
                ByokConnection.user_id == ctx.user.id,
            )
        )
    ).scalar_one_or_none()
    if owned is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="BYOK connection not found.",
            retryable=False,
        )

    async def _disconnect() -> dict[str, Any]:
        view, cancelled_jobs = await vault.disconnect_connection(
            db,
            connection_id=conn_id_str,
            acting_user_id=ctx.user.id,
        )
        return ByokDisconnectV2Response(
            connection_id=UUID(view.connection_id),
            status="disconnected",
            cancelled_pending_jobs=cancelled_jobs,
            disconnected_at=view.disconnected_at or utc_now(),
        ).model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/byok/connections/{conn_id_str}/disconnect",
            idempotency_key=idempotency_key,
            request_payload={"connection_id": conn_id_str},
            expected_status=200,
            action=_disconnect,
        )
        await db.commit()
    except ByokError as exc:
        await db.rollback()
        raise _translate_byok_error(exc) from exc
    except Exception:
        await db.rollback()
        raise

    return ByokDisconnectV2Response.model_validate(res_dict)
