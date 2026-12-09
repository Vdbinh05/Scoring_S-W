"""`sw-api-v2` Speaking audio artifacts, Speaking Part 1-3 submissions, and Personal Azure F0 BYOK routes."""
from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api_profile import (
    ApiProfileDep,
    profile_request_payload,
    profile_response,
    require_custom_profile,
    validate_profile_body,
)
from app.config import Settings
from app.db.models import (
    ByokConnection,
    QuotaLedger,
    SpeakingAudioArtifact,
    Submission,
    UserQuestion,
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
    AssessmentScope,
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
    PromptSnapshotV2DTO,
    QuestionSource,
    RotateByokConnectionV2Request,
    SpeakingPart,
    SpeakingPromptSnapshotPartV2DTO,
    SpeakingQuestionItemV2,
    SpeakingSubmissionPartV2,
    UpsertByokConnectionV2Request,
    VerifyByokConnectionV2Request,
)
from app.schemas_v2_legacy import (
    LegacyAudioArtifactV2Response,
    LegacyCreateSpeakingSubmissionV2Request,
    LegacySpeakingSubmissionPartV2,
)
from app.security import sha256_hex
from app.services.idempotency import execute_idempotent
from app.services.modality_readiness import evaluate_byok_vault_readiness
from app.services.provider_policy import CLOUD_PROVIDER_IDS, KNOWN_PROVIDER_IDS
from app.services.speaking_binding import SingleQuestionAudioBinding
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
_CUSTOM_AUDIO_FIELDS = frozenset({"custom_question_id", "question_item_id", "question_text", "question_text_sha256"})
_ALLOWED_AUDIO_METADATA_KEYS = {"part", "question_id", "question_version", "source_recording"} | _CUSTOM_AUDIO_FIELDS
_CATALOG_SPEAKING_PROMPT_IDS: frozenset[str] = frozenset({"spk-p1-transit-v1"})
_HEX64_LOWER_RE = re.compile(r"^[0-9a-f]{64}$")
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
        custom_question_id=UUID(row.custom_question_id) if row.custom_question_id else None,
        question_item_id=row.question_item_id,
        question_text_sha256=row.question_text_sha256,
        retention_expires_at=row.retention_expires_at,
        created_at=row.created_at,
    )


def _parse_saved_speaking_context(raw_json: str | None) -> dict[str, Any]:
    if not raw_json:
        return {}
    try:
        parsed = json.loads(raw_json)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _find_saved_question_item_by_id(
    speaking_ctx: dict[str, Any],
    question_item_id: str,
) -> dict[str, Any] | None:
    raw_items = speaking_ctx.get("questions")
    if not isinstance(raw_items, list):
        return None
    matches = [
        item for item in raw_items if isinstance(item, dict) and item.get("question_item_id") == question_item_id
    ]
    return matches[0] if len(matches) == 1 else None


def _exact_question_text_sha256(text: str) -> str:
    try:
        return sha256_hex(text)
    except UnicodeEncodeError as exc:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Speaking question text must be encodable as UTF-8.",
            retryable=False,
        ) from exc


def _validate_audio_upload_metadata(
    raw_meta: dict[str, Any],
) -> tuple[
    SpeakingPart,
    str | None,
    str,
    Literal["microphone_live", "file_upload", "synthetic_fixture"],
    str | None,
    str | None,
    str | None,
    str | None,
]:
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

    custom_qid_raw = raw_meta.get("custom_question_id")
    custom_question_id: str | None = None
    if custom_qid_raw is not None:
        if not isinstance(custom_qid_raw, str) or "\x00" in custom_qid_raw or not custom_qid_raw.strip():
            raise AppError(
                status_code=422,
                code="validation_error",
                message="custom_question_id must be a non-empty clean identifier.",
                retryable=False,
            )
        cleaned_cqid = custom_qid_raw.strip()
        if len(cleaned_cqid) > 36:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="custom_question_id exceeds 36 characters.",
                retryable=False,
            )
        custom_question_id = cleaned_cqid

    qitem_raw = raw_meta.get("question_item_id")
    question_item_id: str | None = None
    if qitem_raw is not None:
        if not isinstance(qitem_raw, str) or "\x00" in qitem_raw or not qitem_raw.strip():
            raise AppError(
                status_code=422,
                code="validation_error",
                message="question_item_id must be a non-empty clean string.",
                retryable=False,
            )
        cleaned_item = qitem_raw.strip()
        if len(cleaned_item) > 64:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="question_item_id exceeds 64 characters.",
                retryable=False,
            )
        question_item_id = cleaned_item

    qtext_raw = raw_meta.get("question_text")
    question_text: str | None = None
    if qtext_raw is not None:
        if not isinstance(qtext_raw, str) or "\x00" in qtext_raw or not qtext_raw.strip():
            raise AppError(
                status_code=422,
                code="validation_error",
                message="question_text must contain non-whitespace characters and no NUL bytes.",
                retryable=False,
            )
        if len(qtext_raw) > 2000:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="question_text exceeds 2000 characters.",
                retryable=False,
            )
        question_text = qtext_raw

    qsha_raw = raw_meta.get("question_text_sha256")
    question_text_sha256: str | None = None
    if qsha_raw is not None:
        if not isinstance(qsha_raw, str) or not _HEX64_LOWER_RE.fullmatch(qsha_raw):
            raise AppError(
                status_code=422,
                code="validation_error",
                message="question_text_sha256 must be a 64-character lowercase hexadecimal SHA-256 digest.",
                retryable=False,
            )
        question_text_sha256 = qsha_raw

    if question_text is not None and question_text_sha256 is not None:
        computed_sha = _exact_question_text_sha256(question_text)
        if computed_sha != question_text_sha256:
            raise AppError(
                status_code=422,
                code="stale_question_audio_mismatch",
                message="Supplied question_text does not match question_text_sha256.",
                retryable=False,
            )

    return (
        part_val,
        question_id,
        question_version,
        source_recording,
        custom_question_id,
        question_item_id,
        question_text,
        question_text_sha256,
    )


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
    response_model=AudioArtifactV2Response | LegacyAudioArtifactV2Response,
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
    profile: ApiProfileDep,
) -> AudioArtifactV2Response | LegacyAudioArtifactV2Response:
    eff_max_bytes = min(int(settings.max_audio_upload_bytes), GROQ_FREE_MAX_AUDIO_BYTES)
    raw_body = await request.body()
    content_type_header = request.headers.get("content-type", "")
    parsed = parse_multipart_upload(
        raw_body=raw_body,
        content_type_header=content_type_header,
        max_file_bytes=eff_max_bytes,
    )
    require_custom_profile(profile, _CUSTOM_AUDIO_FIELDS.intersection(parsed.metadata))
    (
        part_val,
        question_id,
        question_version,
        source_recording,
        custom_question_id,
        question_item_id,
        question_text,
        question_text_sha256,
    ) = _validate_audio_upload_metadata(parsed.metadata)

    requested_question_version = question_version
    requested_question_text_sha256 = _exact_question_text_sha256(question_text) if question_text is not None else None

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
        "question_version": requested_question_version,
        "source_recording": source_recording,
    }
    if profile is not None:
        idem_payload.update(
            custom_question_id=custom_question_id,
            question_item_id=question_item_id,
            question_text_sha256=question_text_sha256 or requested_question_text_sha256,
            # Supplying a version changes whether saved-question resolution may infer the current one.
            question_version_supplied=parsed.metadata.get("question_version") is not None,
        )
    audio_dir = settings.private_storage_dir / "audio"
    written_path: Path | None = None

    async def _create() -> dict[str, Any]:
        nonlocal written_path
        question_version = requested_question_version
        bound_question_text_sha256 = requested_question_text_sha256
        saved_binding_version: int | None = None
        bind_single_question = part_val in {"part1", "part3"} and question_item_id is not None

        if custom_question_id is not None:
            saved_query = select(UserQuestion).where(
                UserQuestion.id == custom_question_id,
                UserQuestion.user_id == ctx.user.id,
                UserQuestion.skill == "speaking",
            )
            if bind_single_question:
                saved_query = saved_query.with_for_update(read=True)
            saved_q = (await db.execute(saved_query)).scalar_one_or_none()
            if saved_q is None:
                raise AppError(
                    status_code=404,
                    code="not_found",
                    message="Referenced custom_question_id does not exist or does not belong to the current user.",
                    retryable=False,
                )
            if saved_q.task in _VALID_SPEAKING_PARTS and saved_q.task != part_val:
                raise AppError(
                    status_code=422,
                    code="artifact_part_mismatch",
                    message=f"Saved question task ({saved_q.task!r}) does not match audio upload part ({part_val!r}).",
                    retryable=False,
                )
            saved_ctx = _parse_saved_speaking_context(saved_q.speaking_context_json)
            if question_item_id is not None:
                saved_item = _find_saved_question_item_by_id(saved_ctx, question_item_id)
                if saved_item is None or not isinstance(saved_item.get("text"), str) or not saved_item["text"].strip():
                    raise AppError(
                        status_code=422,
                        code="audio_question_not_found",
                        message=f"Question item '{question_item_id}' was not found in saved question '{custom_question_id}'.",
                        retryable=False,
                    )
                saved_item_sha = _exact_question_text_sha256(saved_item["text"])
                if question_text is not None and question_text != saved_item["text"]:
                    raise AppError(
                        status_code=422,
                        code="stale_question_audio_mismatch",
                        message="Uploaded question_text does not match the saved question item's exact text.",
                        retryable=False,
                    )
                if question_text_sha256 is not None and question_text_sha256 != saved_item_sha:
                    raise AppError(
                        status_code=422,
                        code="stale_question_audio_mismatch",
                        message="Uploaded question_text_sha256 does not match the saved question item's exact text.",
                        retryable=False,
                    )
                bound_question_text_sha256 = saved_item_sha
                if bind_single_question and saved_q.task == part_val:
                    saved_binding_version = saved_q.version_num
                    saved_version = f"v{saved_binding_version}"
                    if parsed.metadata.get("question_version") is not None and question_version != saved_version:
                        raise AppError(
                            status_code=422,
                            code="stale_question_audio_mismatch",
                            message="Uploaded question_version does not match the current saved question version.",
                            retryable=False,
                        )
                    question_version = saved_version

        binding_json = None
        if (
            bind_single_question
            and question_item_id is not None
            and bound_question_text_sha256 is not None
            and (custom_question_id is None or saved_binding_version is not None)
        ):
            binding_json = SingleQuestionAudioBinding(
                part=part_val,
                question_id=question_id,
                question_version=question_version,
                question_item_id=question_item_id,
                question_text_sha256=bound_question_text_sha256,
                custom_question_id=custom_question_id,
                custom_question_version=saved_binding_version,
            ).model_dump_json()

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
            custom_question_id=custom_question_id,
            question_item_id=question_item_id,
            question_text_sha256=bound_question_text_sha256,
            single_question_binding_json=binding_json,
            retention_expires_at=retention_exp,
            created_at=now,
        )
        db.add(row)
        await db.flush()
        return profile_response(profile, LegacyAudioArtifactV2Response, _artifact_row_to_response(row)).model_dump(mode="json")

    try:
        res_dict = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/speaking/audio-artifacts",
            idempotency_key=idempotency_key,
            request_payload=profile_request_payload(profile, idem_payload),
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

    return profile_response(profile, LegacyAudioArtifactV2Response, AudioArtifactV2Response.model_validate(res_dict))


@router.get(
    "/speaking/audio-artifacts/{audio_artifact_id}",
    response_model=AudioArtifactV2Response | LegacyAudioArtifactV2Response,
    tags=["speaking"],
)
async def get_speaking_audio_artifact_v2(
    audio_artifact_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
    profile: ApiProfileDep,
) -> AudioArtifactV2Response | LegacyAudioArtifactV2Response:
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
    return profile_response(profile, LegacyAudioArtifactV2Response, _artifact_row_to_response(row))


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


def _resolve_single_question_binding(
    part: SpeakingSubmissionPartV2,
    artifact: SpeakingAudioArtifact,
    *,
    saved_question: UserQuestion | None,
    saved_item: dict[str, Any] | None,
    prompt: str,
    prompt_sha256: str,
) -> tuple[str, list[SpeakingQuestionItemV2] | None]:
    mismatch = AppError(
        status_code=422,
        code="audio_question_mismatch",
        message="Single-question practice requires audio uploaded for this exact question item.",
        retryable=False,
    )
    if part.question_item_id is None or artifact.single_question_binding_json is None:
        raise mismatch
    try:
        binding = SingleQuestionAudioBinding.model_validate_json(artifact.single_question_binding_json)
    except ValidationError as exc:
        raise mismatch from exc

    if (
        binding.part != part.part
        or binding.question_id != part.question_id
        or binding.question_item_id != part.question_item_id
        or binding.custom_question_id != (saved_question.id if saved_question is not None else None)
    ):
        raise mismatch

    submitted_item = None
    if part.questions is not None:
        submitted_item = next((q for q in part.questions if q.question_item_id == part.question_item_id), None)
        if submitted_item is None or submitted_item.text != prompt:
            raise mismatch
    if part.prompt is not None and part.prompt != prompt:
        raise mismatch

    saved_version = saved_question.version_num if saved_question is not None else None
    effective_version = f"v{saved_version}" if saved_version is not None else part.question_version
    if (
        binding.question_text_sha256 != prompt_sha256
        or binding.custom_question_version != saved_version
        or binding.question_version != effective_version
        or artifact.question_version != effective_version
        or ("question_version" in part.model_fields_set and part.question_version != effective_version)
    ):
        raise AppError(
            status_code=422,
            code="stale_question_audio_mismatch",
            message="Audio artifact was uploaded for a different Speaking question text or version.",
            retryable=False,
        )

    try:
        canonical_item = SpeakingQuestionItemV2.model_validate(saved_item) if saved_item is not None else submitted_item
    except ValidationError as exc:
        raise mismatch from exc
    return effective_version, [canonical_item] if canonical_item is not None else None


_CUSTOM_SPEAKING_FIELDS = frozenset({"assessment_scope", "prompt_title", "custom_question_id"})
_CUSTOM_SPEAKING_PART_FIELDS = frozenset({
    "question_item_id", "questions", "topic_context", "cue_card_topic", "cue_card_bullets", "preparation_seconds",
})


def _speaking_request(
    profile: ApiProfileDep,
    body: Annotated[Any, Body()],
) -> tuple[CreateSpeakingSubmissionV2Request, dict[str, Any]]:
    if profile is not None:
        payload = validate_profile_body(CreateSpeakingSubmissionV2Request, body)
        return payload, profile_request_payload(profile, payload.model_dump(mode="json", exclude_unset=True))

    custom_fields = set()
    if isinstance(body, dict):
        custom_fields.update(_CUSTOM_SPEAKING_FIELDS.intersection(body))
        parts = body.get("parts")
        if isinstance(parts, list):
            for index, part in enumerate(parts):
                if isinstance(part, dict):
                    custom_fields.update(f"parts.{index}.{key}" for key in _CUSTOM_SPEAKING_PART_FIELDS.intersection(part))
    require_custom_profile(profile, custom_fields)
    legacy = validate_profile_body(LegacyCreateSpeakingSubmissionV2Request, body)
    parts = [
        SpeakingSubmissionPartV2.model_construct(_fields_set=part.model_fields_set, **dict(part))
        for part in legacy.parts
    ]
    legacy_fields = dict(legacy)
    legacy_fields["parts"] = parts
    payload = CreateSpeakingSubmissionV2Request.model_construct(_fields_set=legacy.model_fields_set, **legacy_fields)
    return payload, legacy.model_dump(mode="json")


@router.post(
    "/speaking/submissions",
    response_model=CreateSubmissionV2Response,
    status_code=status.HTTP_201_CREATED,
    tags=["speaking"],
)
async def create_speaking_submission_v2(
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
    profile: ApiProfileDep,
    intent: Annotated[tuple[CreateSpeakingSubmissionV2Request, dict[str, Any]], Depends(_speaking_request)],
) -> CreateSubmissionV2Response:
    payload, req_dict = intent
    # Resolve orthogonal assessment_scope (legacy clients omitting it infer from task)
    effective_scope: AssessmentScope = (
        payload.assessment_scope
        if payload.assessment_scope is not None
        else ("full_speaking" if payload.task == "speaking_full" else "single_part")
    )
    if payload.task == "part2" and effective_scope == "single_question":
        raise AppError(
            status_code=422,
            code="part2_cue_card_must_be_single_part",
            message="Speaking Part 2 is a complete cue-card long turn and must use assessment_scope='single_part'.",
            retryable=False,
        )
    if effective_scope == "single_question" and payload.task not in {"part1", "part3"}:
        raise AppError(
            status_code=422,
            code="speaking_scope_task_mismatch",
            message="assessment_scope='single_question' is only supported for Speaking 'part1' and 'part3'.",
            retryable=False,
        )
    if payload.task == "speaking_full" and effective_scope != "full_speaking":
        raise AppError(
            status_code=422,
            code="speaking_scope_task_mismatch",
            message="Speaking task 'speaking_full' requires assessment_scope='full_speaking'.",
            retryable=False,
        )
    if payload.task in _VALID_SPEAKING_PARTS and effective_scope == "full_speaking":
        raise AppError(
            status_code=422,
            code="speaking_scope_task_mismatch",
            message=f"Speaking task '{payload.task}' cannot use assessment_scope='full_speaking'.",
            retryable=False,
        )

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

    async def _create() -> dict[str, Any]:
        # Resolve mutable references and policy only when accepting a new request.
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

        # Resolve owned saved UserQuestion when custom_question_id is supplied (anti-BOLA 404)
        saved_question: UserQuestion | None = None
        saved_ctx: dict[str, Any] = {}
        if payload.custom_question_id is not None:
            saved_query = select(UserQuestion).where(
                UserQuestion.id == payload.custom_question_id,
                UserQuestion.user_id == ctx.user.id,
                UserQuestion.skill == "speaking",
            )
            if effective_scope == "single_question":
                saved_query = saved_query.with_for_update(read=True)
            saved_question = (await db.execute(saved_query)).scalar_one_or_none()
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
            saved_ctx = _parse_saved_speaking_context(saved_question.speaking_context_json)

        resolved_parts: list[SpeakingSubmissionPartV2] = []
        snapshot_parts: list[SpeakingPromptSnapshotPartV2DTO] = []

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

            # Resolve exact part prompt & structured context (NEVER resolve saved questions by array position!)
            part_fields_set = part_item.model_fields_set
            resolved_prompt: str | None = None
            saved_item = None
            if saved_question is not None and part_item.question_item_id is not None:
                saved_item = _find_saved_question_item_by_id(saved_ctx, part_item.question_item_id)
                if saved_item is None or not isinstance(saved_item.get("text"), str) or not saved_item["text"].strip():
                    raise AppError(
                        status_code=422,
                        code="audio_question_not_found",
                        message=f"Question item '{part_item.question_item_id}' was not found in saved question '{saved_question.id}'.",
                        retryable=False,
                    )
                resolved_prompt = saved_item["text"]
            elif part_item.prompt is not None:
                resolved_prompt = part_item.prompt
            elif part_item.question_item_id is not None and part_item.questions:
                matched_inline = next(
                    (q for q in part_item.questions if q.question_item_id == part_item.question_item_id),
                    None,
                )
                if matched_inline is None:
                    raise AppError(
                        status_code=422,
                        code="audio_question_not_found",
                        message=f"Question item '{part_item.question_item_id}' was not found in part questions.",
                        retryable=False,
                    )
                resolved_prompt = matched_inline.text
            elif saved_question is not None:
                resolved_prompt = saved_question.prompt

            if resolved_prompt is None or (profile is not None and (not resolved_prompt.strip() or "\x00" in resolved_prompt)):
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="Each Speaking part requires a non-whitespace prompt (or a valid custom_question_id reference).",
                    retryable=False,
                )

            # Strict audio-to-question binding checks
            if artifact.custom_question_id is not None and artifact.custom_question_id != payload.custom_question_id:
                raise AppError(
                    status_code=422,
                    code="audio_question_mismatch",
                    message="Audio artifact is bound to a different custom_question_id than this submission.",
                    retryable=False,
                )
            if artifact.question_item_id is not None and artifact.question_item_id != part_item.question_item_id:
                raise AppError(
                    status_code=422,
                    code="audio_question_mismatch",
                    message="Audio artifact is bound to a different question_item_id than this submission part.",
                    retryable=False,
                )
            resolved_prompt_sha = _exact_question_text_sha256(resolved_prompt)
            if artifact.question_text_sha256 is not None and artifact.question_text_sha256 != resolved_prompt_sha:
                raise AppError(
                    status_code=422,
                    code="stale_question_audio_mismatch",
                    message="Audio artifact question_text_sha256 does not match the submitted question text.",
                    retryable=False,
                )

            # Inherit optional structured fields from saved_ctx when omitted by caller
            eff_questions = part_item.questions
            eff_question_version = part_item.question_version
            if effective_scope == "single_question":
                eff_question_version, eff_questions = _resolve_single_question_binding(
                    part_item,
                    artifact,
                    saved_question=saved_question,
                    saved_item=saved_item,
                    prompt=resolved_prompt,
                    prompt_sha256=resolved_prompt_sha,
                )
            elif (
                eff_questions is None
                and "questions" not in part_fields_set
                and part_item.part in {"part1", "part3"}
                and isinstance(saved_ctx.get("questions"), list)
                and saved_ctx["questions"]
            ):
                eff_questions = [SpeakingQuestionItemV2.model_validate(q) for q in saved_ctx["questions"]]

            eff_topic_context = part_item.topic_context
            if (
                eff_topic_context is None
                and "topic_context" not in part_fields_set
                and part_item.part == "part3"
                and isinstance(saved_ctx.get("topic_context"), str)
                and saved_ctx["topic_context"].strip()
            ):
                eff_topic_context = saved_ctx["topic_context"]

            eff_cue_topic = part_item.cue_card_topic
            eff_cue_bullets = part_item.cue_card_bullets
            eff_prep_sec = part_item.preparation_seconds
            if part_item.part == "part2" and saved_question is not None:
                if (
                    eff_cue_topic is None
                    and "cue_card_topic" not in part_fields_set
                    and isinstance(saved_ctx.get("cue_card_topic"), str)
                    and saved_ctx["cue_card_topic"].strip()
                ):
                    eff_cue_topic = saved_ctx["cue_card_topic"]
                if (
                    eff_cue_bullets is None
                    and "cue_card_bullets" not in part_fields_set
                    and isinstance(saved_ctx.get("cue_card_bullets"), list)
                    and saved_ctx["cue_card_bullets"]
                ):
                    eff_cue_bullets = [str(b) for b in saved_ctx["cue_card_bullets"]]
                if (
                    eff_prep_sec is None
                    and "preparation_seconds" not in part_fields_set
                    and isinstance(saved_ctx.get("preparation_seconds"), int)
                    and not isinstance(saved_ctx.get("preparation_seconds"), bool)
                ):
                    eff_prep_sec = saved_ctx["preparation_seconds"]

            # The default profile has already been validated by the C21 part schema.
            if profile is None:
                resolved_part = part_item
            else:
                resolved_part = SpeakingSubmissionPartV2(
                    part=part_item.part,
                    prompt=resolved_prompt,
                    question_id=part_item.question_id,
                    question_version=eff_question_version,
                    question_item_id=part_item.question_item_id,
                    questions=eff_questions,
                    topic_context=eff_topic_context,
                    cue_card_topic=eff_cue_topic,
                    cue_card_bullets=eff_cue_bullets,
                    preparation_seconds=eff_prep_sec,
                    audio_artifact_id=part_item.audio_artifact_id,
                )
            resolved_parts.append(resolved_part)
            snapshot_parts.append(
                SpeakingPromptSnapshotPartV2DTO(
                    part=resolved_part.part,
                    prompt=resolved_prompt,
                    question_id=resolved_part.question_id,
                    question_version=resolved_part.question_version,
                    question_item_id=resolved_part.question_item_id,
                    questions=resolved_part.questions,
                    topic_context=resolved_part.topic_context,
                    cue_card_topic=resolved_part.cue_card_topic,
                    cue_card_bullets=resolved_part.cue_card_bullets,
                    preparation_seconds=resolved_part.preparation_seconds,
                    audio_artifact_id=resolved_part.audio_artifact_id,
                    audio_artifact_sha256=artifact.sha256,
                    question_text_sha256=resolved_prompt_sha,
                )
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

        if saved_question is not None:
            question_source: QuestionSource = "custom_saved"
        elif any(p.question_id in _CATALOG_SPEAKING_PROMPT_IDS for p in resolved_parts if p.question_id):
            question_source = "catalog"
        else:
            question_source = "custom_inline"

        sub_id = uuid7_str()
        now = utc_now()
        effective_locale = payload.locale or ctx.user.locale
        combined_prompt = "\n\n".join(f"[{p.part}] {p.prompt or ''}" for p in resolved_parts)[:4000]
        answer_marker = "[speaking_audio_submission]"
        stored_parts = (
            [LegacySpeakingSubmissionPartV2.model_validate(part, from_attributes=True) for part in resolved_parts]
            if profile is None
            else resolved_parts
        )
        parts_json = json.dumps(
            [part.model_dump(mode="json") for part in stored_parts],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        single_part = resolved_parts[0] if len(resolved_parts) == 1 else None
        effective_title = (
            payload.prompt_title
            if payload.prompt_title is not None
            else (saved_question.title if saved_question is not None else None)
        )
        eff_prompt_id = (
            single_part.question_id
            if (single_part is not None and single_part.question_id is not None)
            else (saved_question.id if saved_question is not None else None)
        )
        eff_prompt_version = (
            f"v{saved_question.version_num}"
            if saved_question is not None
            else (single_part.question_version if single_part is not None else "v1")
        )
        snap_prompt = (
            single_part.prompt
            if (single_part is not None and single_part.prompt is not None)
            else combined_prompt
        )
        snapshot_dto = PromptSnapshotV2DTO(
            question_source=question_source,
            custom_question_id=UUID(saved_question.id) if saved_question is not None else None,
            custom_question_version=saved_question.version_num if saved_question is not None else None,
            title=effective_title,
            skill="speaking",
            task=payload.task,
            assessment_scope=effective_scope,
            prompt=snap_prompt,
            prompt_id=eff_prompt_id,
            prompt_version=eff_prompt_version,
            question_item_id=single_part.question_item_id if single_part is not None else None,
            questions=single_part.questions if single_part is not None else None,
            topic_context=single_part.topic_context if single_part is not None else None,
            cue_card_topic=single_part.cue_card_topic if single_part is not None else None,
            cue_card_bullets=single_part.cue_card_bullets if single_part is not None else None,
            preparation_seconds=single_part.preparation_seconds if single_part is not None else None,
            speaking_parts=snapshot_parts,
        )
        snapshot_json = json.dumps(snapshot_dto.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
        sub = Submission(
            id=sub_id,
            user_id=ctx.user.id,
            skill="speaking",
            task=payload.task,
            mode=payload.mode,
            prompt=combined_prompt,
            prompt_id=eff_prompt_id if profile is not None else None,
            prompt_version=eff_prompt_version if profile is not None else None,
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
            assessment_scope=effective_scope,
            question_source=question_source,
            custom_question_id=saved_question.id if saved_question is not None else None,
            question_item_id=single_part.question_item_id if single_part is not None else None,
            prompt_snapshot_json=snapshot_json,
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
