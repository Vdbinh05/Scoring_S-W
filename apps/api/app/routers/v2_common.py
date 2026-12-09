"""Common `sw-api-v2` endpoints: auth, preferences, capabilities, history, assessments, jobs, disputes, learning, admin, privacy."""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import selectinload

from app.db.models import (
    Assessment,
    AssessmentJob,
    AuthSession,
    ByokConnection,
    Dispute,
    Invitation,
    OutboxEvent,
    PrivacyReceipt,
    QuotaReservation,
    SpeakingAudioArtifact,
    Submission,
    User,
    UserPreference,
    WritingVisualAsset,
)
from app.deps import (
    AuthDep,
    CsrfAuthDep,
    DbSessionDep,
    IdempotencyKeyDep,
    OptionalAuthDep,
    RateLimitDep,
    SettingsDep,
    require_csrf_for_login,
)
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.routers.v2_speaking_byok import _build_byok_response
from app.schemas import CriterionEvaluation, DisputeMetadataItem, LimitationItemDTO
from app.schemas_v2 import (
    AdminProviderHealthItemV2,
    AdminProvidersV2Response,
    AdminQueueSummaryDTO,
    AssessmentHistoryItemV2,
    AssessmentHistoryListV2Response,
    AssessmentV2Response,
    AssessmentVersionsV2,
    AudioEvidenceV2,
    AuthSessionV2Response,
    CapabilitiesV2Response,
    CreateAssessmentV2Request,
    CreateAssessmentV2Response,
    CreateDisputeRequest,
    CreateDisputeResponse,
    CsrfResponse,
    DisputeListV2Response,
    EndpointLimitsBytesDTO,
    FeatureCapabilityV2,
    JobStatusV2Response,
    LoginRequest,
    LogoutResponse,
    ModelRunProvenanceDTO,
    PracticeMode,
    PrivacyDeleteReceiptV2Response,
    PrivacyDeleteV2Request,
    PrivacyExportV2Response,
    ProviderCapabilityV2,
    QuestionBankItemV2,
    QuestionBankListV2Response,
    SpeakingSubmissionPartV2,
    SpeakingTranscriptBundleDTO,
    StructuredVisualContextDTO,
    SubmissionConsentSnapshotV2,
    SubmissionHistoryItemV2,
    SubmissionHistoryListV2Response,
    SubmissionSnapshotV2Response,
    TextEvidenceV2,
    UpdateUserPreferencesRequest,
    UserPreferencesDTO,
    UserSummaryV2,
    VisualGroundingSummaryDTO,
)
from app.security import (
    generate_csrf_token,
    generate_session_token,
    sha256_hex,
    verify_password,
)
from app.services.idempotency import execute_idempotent
from app.services.modality_readiness import (
    evaluate_byok_vault_readiness,
    evaluate_groq_whisper_asr_readiness,
)
from app.services.provider_policy import (
    first_cloud_policy_block_decision,
    has_ready_text_provider,
    is_task2_advanced_mode_ready,
    is_task2_mock_mode_ready,
    list_provider_policies,
    list_task2_ready_modes,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.scoring.calibration import VERIFIED_CALIBRATION_ARTIFACTS
from services.scoring.invariants import normalize_band_or_none
from services.scoring.rubric import (
    SPEAKING_CRITERIA_ORDER,
    TASK1_CRITERIA_ORDER,
    TASK2_CRITERIA_ORDER,
)
from services.storage.guards import resolve_safe_private_path

router = APIRouter(prefix="/api/v2")

_CLASSIFICATION_BY_REF_KIND: dict[str, str] = {
    "self_report": "unverified_dispute",
    "human_same_submission": "same_submission_delta",
    "observable_error": "observable_defect_triage",
}

_TASK_CRITERIA_MAP: dict[str, frozenset[str]] = {
    "task2": frozenset(TASK2_CRITERIA_ORDER),
    "task1": frozenset(TASK1_CRITERIA_ORDER),
    "part1": frozenset(SPEAKING_CRITERIA_ORDER),
    "part2": frozenset(SPEAKING_CRITERIA_ORDER),
    "part3": frozenset(SPEAKING_CRITERIA_ORDER),
    "speaking_full": frozenset(SPEAKING_CRITERIA_ORDER),
}

_CLEAN_ROOM_QUESTION_BANK: tuple[dict[str, Any], ...] = (
    {
        "question_id": "w-t2-urban-green-spaces-v1",
        "version": "v1",
        "skill": "writing",
        "task": "task2",
        "module": "academic",
        "stimulus_kind": None,
        "prompt": (
            "[synthetic_input; not an accuracy measurement] Some cities prioritize expanding public parks, "
            "while others allocate urban land primarily to housing. Discuss both views and give your opinion."
        ),
        "structured_visual_context": None,
        "provenance": "synthetic_input; not an accuracy measurement",
    },
    {
        "question_id": "w-t1-gt-community-hall-v1",
        "version": "v1",
        "skill": "writing",
        "task": "task1",
        "module": "general_training",
        "stimulus_kind": None,
        "prompt": (
            "[synthetic_input; not an accuracy measurement] Write a letter to your local council proposing "
            "repairs and updated evening hours for a neighbourhood community hall."
        ),
        "structured_visual_context": None,
        "provenance": "synthetic_input; not an accuracy measurement",
    },
    {
        "question_id": "acad-solar-bar-2018-2024-v1",
        "version": "v1",
        "skill": "writing",
        "task": "task1",
        "module": "academic",
        "stimulus_kind": "bar_chart",
        "prompt": (
            "[synthetic_input; not an accuracy measurement] The bar chart compares household solar adoption (%) "
            "across three regions in 2018, 2021, and 2024. Summarise the main features and make comparisons."
        ),
        "structured_visual_context": {
            "stimulus_kind": "bar_chart",
            "title": "Household Solar Adoption (%) 2018-2024",
            "unit": "percent",
            "time_points": ["2018", "2021", "2024"],
            "facts": [
                "North Coast: 12% (2018), 24% (2021), 39% (2024)",
                "Central Valley: 18% (2018), 29% (2021), 44% (2024)",
                "Highland Basin: 7% (2018), 9% (2021), 14% (2024)",
            ],
            "stages": [],
            "source_provenance": "synthetic_input; not an accuracy measurement",
        },
        "provenance": "synthetic_input; not an accuracy measurement",
    },
    {
        "question_id": "spk-p1-transit-v1",
        "version": "v1",
        "skill": "speaking",
        "task": "part1",
        "module": None,
        "stimulus_kind": None,
        "prompt": (
            "[synthetic_input; not an accuracy measurement] How do you usually commute on weekdays, "
            "and what would make public transport more convenient in your area?"
        ),
        "structured_visual_context": None,
        "provenance": "synthetic_input; not an accuracy measurement",
    },
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _encode_cursor(created_at: datetime, row_id: str) -> str:
    raw = json.dumps({"ts": _ensure_utc(created_at).isoformat(), "id": row_id}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("ts"), str) or not isinstance(obj.get("id"), str):
            raise ValueError("Invalid cursor fields")
        dt = datetime.fromisoformat(obj["ts"].replace("Z", "+00:00"))
        UUID(obj["id"])
        return _ensure_utc(dt), obj["id"]
    except Exception as exc:
        raise AppError(
            status_code=422,
            code="invalid_cursor",
            message="Pagination cursor is malformed.",
            retryable=False,
        ) from exc


async def _get_or_default_preferences(db: DbSessionDep, user: User) -> UserPreferencesDTO:
    pref = (
        await db.execute(select(UserPreference).where(UserPreference.user_id == user.id))
    ).scalar_one_or_none()
    fallback_loc = "vi" if user.locale == "vi" else "en"
    if pref is None:
        return UserPreferencesDTO(
            default_cloud_text_consent=False,
            default_cloud_image_consent=False,
            default_cloud_audio_consent=False,
            preferred_locale=fallback_loc,
            updated_at=None,
        )
    return UserPreferencesDTO(
        default_cloud_text_consent=pref.default_cloud_text_consent,
        default_cloud_image_consent=pref.default_cloud_image_consent,
        default_cloud_audio_consent=pref.default_cloud_audio_consent,
        preferred_locale="vi" if pref.preferred_locale == "vi" else "en",
        updated_at=_ensure_utc(pref.updated_at),
    )


def _user_summary_v2(user: User) -> UserSummaryV2:
    return UserSummaryV2(
        user_id=UUID(user.id),
        email=user.email,
        display_name=user.display_name,
        role="admin" if user.role == "admin" else "user",
        locale="vi" if user.locale == "vi" else "en",
    )


def _require_admin(ctx: AuthDep) -> None:
    if ctx.user.role != "admin":
        raise AppError(
            status_code=403,
            code="forbidden",
            message="Administrator role is required for this endpoint.",
            retryable=False,
        )


def _build_submission_snapshot(sub: Submission) -> SubmissionSnapshotV2Response:
    parts: list[SpeakingSubmissionPartV2] = []
    if sub.speaking_parts_json:
        try:
            raw_parts = json.loads(sub.speaking_parts_json)
            if isinstance(raw_parts, list):
                parts = [SpeakingSubmissionPartV2.model_validate(item) for item in raw_parts]
        except Exception:
            parts = []
    is_speaking = sub.skill == "speaking"
    ans = "" if is_speaking and sub.answer == "[speaking_audio_submission]" else sub.answer
    ans_cp = 0 if is_speaking and sub.answer == "[speaking_audio_submission]" else sub.answer_code_points
    mod = sub.module if sub.module in {"academic", "general_training"} else None
    return SubmissionSnapshotV2Response(
        submission_id=UUID(sub.id),
        skill="speaking" if is_speaking else "writing",
        task=sub.task,
        module=mod,  # type: ignore[arg-type]
        task_subtype=sub.task_subtype,
        mode=sub.mode,  # type: ignore[arg-type]
        prompt_id=sub.prompt_id,
        prompt_version=sub.prompt_version,
        prompt=sub.prompt,
        answer=ans,
        answer_code_points=ans_cp,
        visual_asset_id=UUID(sub.visual_asset_id) if sub.visual_asset_id else None,
        speaking_parts=parts,
        consent=SubmissionConsentSnapshotV2(
            cloud_text=bool(sub.consent_cloud_text),
            cloud_image=bool(sub.consent_cloud_image),
            cloud_audio=bool(sub.consent_cloud_audio),
        ),
        session_id=sub.session_id,
        created_at=_ensure_utc(sub.created_at),
    )


# --- 1. Auth & Account Preferences ---
@router.get("/auth/csrf", tags=["auth"], response_model=CsrfResponse)
async def get_csrf_v2(
    response: Response,
    ctx: OptionalAuthDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> CsrfResponse:
    if ctx is not None:
        return CsrfResponse(csrf_token=ctx.session.csrf_token)
    token = generate_csrf_token()
    response.set_cookie(
        key=settings.pre_csrf_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=3600,
        path="/",
    )
    return CsrfResponse(csrf_token=token)


@router.post("/auth/login", tags=["auth"], response_model=AuthSessionV2Response)
async def login_v2(
    payload: LoginRequest,
    response: Response,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
    _csrf: Annotated[None, Depends(require_csrf_for_login)],
) -> AuthSessionV2Response:
    normalized_email = payload.email.strip().lower()
    user = (await db.execute(select(User).where(User.email == normalized_email))).scalar_one_or_none()
    password_ok = verify_password(payload.password, user.password_hash if user else None)
    if user is None or not password_ok or not user.is_active:
        raise AppError(
            status_code=401,
            code="invalid_credentials",
            message="Invalid invitation email or password.",
            retryable=False,
        )

    now = utc_now()
    if payload.invitation_code is not None:
        inv_hash = sha256_hex(payload.invitation_code.strip())
        inv = (await db.execute(select(Invitation).where(Invitation.code_sha256 == inv_hash))).scalar_one_or_none()
        if inv is None:
            raise AppError(status_code=403, code="invitation_required", message="Invalid invitation code.", retryable=False)
        inv_exp = _ensure_utc(inv.expires_at)
        if inv_exp <= now or (inv.assigned_email and inv.assigned_email.lower() != normalized_email):
            raise AppError(
                status_code=403,
                code="invitation_required",
                message="Invitation code has expired or is assigned to another email.",
                retryable=False,
            )
        if inv.redeemed_by_user_id is None:
            inv.redeemed_by_user_id = user.id
            inv.redeemed_at = now
        elif inv.redeemed_by_user_id != user.id:
            raise AppError(
                status_code=403,
                code="invitation_required",
                message="Invitation code was already redeemed.",
                retryable=False,
            )

    raw_session_token = generate_session_token()
    csrf_token = generate_csrf_token()
    expires_at = now + timedelta(seconds=settings.session_ttl_seconds)

    auth_sess = AuthSession(
        id=uuid7_str(),
        user_id=user.id,
        token_sha256=sha256_hex(raw_session_token),
        csrf_token=csrf_token,
        expires_at=expires_at,
        revoked_at=None,
        created_at=now,
    )
    db.add(auth_sess)
    prefs = await _get_or_default_preferences(db, user)
    await db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    response.delete_cookie(key=settings.pre_csrf_cookie_name, path="/")

    return AuthSessionV2Response(
        user=_user_summary_v2(user),
        preferences=prefs,
        csrf_token=csrf_token,
        expires_at=expires_at,
    )


@router.post("/auth/logout", tags=["auth"], response_model=LogoutResponse)
async def logout_v2(
    response: Response,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> LogoutResponse:
    sess = (await db.execute(select(AuthSession).where(AuthSession.id == ctx.session.id))).scalar_one()
    sess.revoked_at = utc_now()
    await db.commit()
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return LogoutResponse(status="logged_out")


@router.get("/auth/me", tags=["auth"], response_model=AuthSessionV2Response)
async def get_me_v2(
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> AuthSessionV2Response:
    prefs = await _get_or_default_preferences(db, ctx.user)
    return AuthSessionV2Response(
        user=_user_summary_v2(ctx.user),
        preferences=prefs,
        csrf_token=ctx.session.csrf_token,
        expires_at=_ensure_utc(ctx.session.expires_at),
    )


@router.get("/users/me/preferences", tags=["auth"], response_model=UserPreferencesDTO)
async def get_preferences_v2(
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> UserPreferencesDTO:
    return await _get_or_default_preferences(db, ctx.user)


@router.patch("/users/me/preferences", tags=["auth"], response_model=UserPreferencesDTO)
async def update_preferences_v2(
    payload: UpdateUserPreferencesRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> UserPreferencesDTO:
    now = utc_now()
    pref = (
        await db.execute(select(UserPreference).where(UserPreference.user_id == ctx.user.id))
    ).scalar_one_or_none()
    if pref is None:
        pref = UserPreference(
            user_id=ctx.user.id,
            default_cloud_text_consent=False,
            default_cloud_image_consent=False,
            default_cloud_audio_consent=False,
            preferred_locale="vi" if ctx.user.locale == "vi" else "en",
            updated_at=now,
        )
        db.add(pref)

    if payload.default_cloud_text_consent is not None:
        pref.default_cloud_text_consent = payload.default_cloud_text_consent
    if payload.default_cloud_image_consent is not None:
        pref.default_cloud_image_consent = payload.default_cloud_image_consent
    if payload.default_cloud_audio_consent is not None:
        pref.default_cloud_audio_consent = payload.default_cloud_audio_consent
    if payload.preferred_locale is not None:
        pref.preferred_locale = payload.preferred_locale
        user_row = (await db.execute(select(User).where(User.id == ctx.user.id))).scalar_one()
        user_row.locale = payload.preferred_locale
    pref.updated_at = now
    await db.commit()

    return UserPreferencesDTO(
        default_cloud_text_consent=pref.default_cloud_text_consent,
        default_cloud_image_consent=pref.default_cloud_image_consent,
        default_cloud_audio_consent=pref.default_cloud_audio_consent,
        preferred_locale="vi" if pref.preferred_locale == "vi" else "en",
        updated_at=_ensure_utc(pref.updated_at),
    )


# --- 2. Capabilities V2 ---
def _list_v2_provider_capabilities(settings: SettingsDep) -> list[ProviderCapabilityV2]:
    out: list[ProviderCapabilityV2] = []
    for d in list_provider_policies(settings):
        scope = "none" if not d.requires_cloud_consent else (
            "cloud_audio" if d.modality in {"audio_asr", "pronunciation"} else "cloud_text"
        )
        # On sw-api-v2, Personal Azure Speech F0 BYOK vault routes are active ONLY when BYOK_MASTER_KEY_B64 decodes cleanly
        if d.provider_id in {"azure-speech", "azure_speech"}:
            byok_dec = evaluate_byok_vault_readiness(settings)
            out.append(
                ProviderCapabilityV2(
                    provider_id="azure_speech",
                    modality="pronunciation",
                    status="ready" if byok_dec.ready else "unavailable",
                    reason=byok_dec.reason,
                    requires_cloud_consent=True,
                    consent_scope="cloud_audio",
                    free_tier_only=not settings.allow_paid_providers,
                    supports_byok=True,
                )
            )
            continue
        out.append(
            ProviderCapabilityV2(
                provider_id=d.provider_id,
                modality=d.modality,
                status=d.status,
                reason=d.reason,
                requires_cloud_consent=d.requires_cloud_consent,
                consent_scope=scope,  # type: ignore[arg-type]
                free_tier_only=not settings.allow_paid_providers,
                supports_byok=d.supports_byok,
            )
        )

    # Vision modality entry (Groq qwen/qwen3.8-27b free multimodal)
    if (
        settings.groq_api_key is not None
        and settings.groq_free_tier_verified
        and settings.groq_vision_model in settings.groq_free_tier_model_allowlist
    ):
        vis_status = "ready"
        vis_reason = f"Groq multimodal vision model '{settings.groq_vision_model}' ready when cloud_image consent is granted."
    elif settings.enable_deterministic_fixture_examiner:
        vis_status = "experimental"
        vis_reason = "Deterministic local visual fixture active for development; live Groq vision requires GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true."
    else:
        vis_status = "unavailable"
        vis_reason = "missing_credentials: GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true required for cloud visual extraction."
    out.append(
        ProviderCapabilityV2(
            provider_id="groq_vision",
            modality="vision",
            status=vis_status,  # type: ignore[arg-type]
            reason=vis_reason,
            requires_cloud_consent=(vis_status == "ready"),
            consent_scope="cloud_image" if vis_status == "ready" else "none",
            free_tier_only=not settings.allow_paid_providers,
            supports_byok=False,
        )
    )

    # Groq Whisper ASR modality entry (shared policy with worker adapter & CLI preflight)
    asr_dec = evaluate_groq_whisper_asr_readiness(settings)
    if asr_dec.ready:
        asr_status = "ready"
        asr_reason = asr_dec.reason
    elif settings.enable_deterministic_fixture_examiner:
        asr_status = "experimental"
        asr_reason = "Local synthetic ASR fixture active for dev; live Whisper ASR requires GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true."
    else:
        asr_status = "unavailable"
        asr_reason = asr_dec.reason
    out.append(
        ProviderCapabilityV2(
            provider_id="groq_whisper",
            modality="audio_asr",
            status=asr_status,  # type: ignore[arg-type]
            reason=asr_reason,
            requires_cloud_consent=(asr_status == "ready"),
            consent_scope="cloud_audio" if asr_status == "ready" else "none",
            free_tier_only=not settings.allow_paid_providers,
            supports_byok=False,
        )
    )
    return out


@router.get("/capabilities", tags=["capabilities"], response_model=CapabilitiesV2Response)
async def get_capabilities_v2(
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> CapabilitiesV2Response:
    has_live_text = has_ready_text_provider(settings)
    adv_ready = is_task2_advanced_mode_ready(settings)
    mock_ready = is_task2_mock_mode_ready(settings)
    t2_modes: list[PracticeMode] = list_task2_ready_modes(settings)

    if has_live_text:
        t2_status = "ready"
        t2_reason = (
            "Writing Task 2 active with verified text provider "
            + ("(Daily/Advanced/Mock)." if mock_ready else ("(Daily/Advanced; Mock closed pending calibration)." if adv_ready else "(Daily; Advanced/Mock closed)."))
        )
    elif settings.enable_deterministic_fixture_examiner:
        t2_status = "experimental"
        t2_reason = "Local deterministic fixture examiner enabled for Daily development; cloud providers unset."
    else:
        t2_status = "unavailable"
        blk = first_cloud_policy_block_decision(settings)
        t2_reason = blk.reason if blk else "missing_credentials: no verified text scoring provider is configured."

    if has_live_text:
        t1_status = "ready"
        t1_modes: list[PracticeMode] = ["daily", "advanced"] if adv_ready else ["daily"]
        t1_reason = "Writing Task 1 (GT letter + grounded Academic visual) active; missing visual yields honest incomplete."
    elif settings.enable_deterministic_fixture_examiner:
        t1_status = "experimental"
        t1_modes = ["daily"]
        t1_reason = "GT letter and grounded Academic visual Task 1 active on v2 local fixture; missing visual yields incomplete."
    else:
        t1_status = "unavailable"
        t1_modes = []
        t1_reason = "missing_credentials: verified text/vision provider or dev fixture required for Task 1 scoring."

    asr_dec = evaluate_groq_whisper_asr_readiness(settings)
    has_live_asr = asr_dec.ready
    if has_live_asr and has_live_text:
        spk_status = "ready"
        spk_modes: list[PracticeMode] = ["daily"]
        spk_reason = "Speaking ASR + rubric scoring active for Daily practice (Pronunciation P requires verified Personal Azure F0 BYOK)."
    elif settings.enable_deterministic_fixture_examiner:
        spk_status = "experimental"
        spk_modes = ["daily"]
        spk_reason = "Local synthetic ASR/PA lifecycle active in dev fixture mode; Mock mode closed pending human calibration."
    else:
        spk_status = "unavailable"
        spk_modes = []
        spk_reason = (
            asr_dec.reason
            if not has_live_asr
            else "missing_credentials: verified Groq Whisper ASR + text examiner (or dev fixture) required."
        )

    privacy_ready = bool(settings.enable_privacy_self_service or settings.enable_deterministic_fixture_examiner)
    byok_dec = evaluate_byok_vault_readiness(settings)
    byok_ready = byok_dec.ready

    features = [
        FeatureCapabilityV2(
            id="auth.invitation_session",
            skill="platform",
            task=None,
            module_support=["academic", "general_training"],
            status="ready",
            reason="Role-bearing Argon2id cookie session, CSRF protection, and account preferences active.",
            modes=[],
            prerequisites=[],
        ),
        FeatureCapabilityV2(
            id="writing.task2.scoring",
            skill="writing",
            task="task2",
            module_support=["academic", "general_training"],
            status=t2_status,  # type: ignore[arg-type]
            reason=t2_reason,
            modes=t2_modes,
            prerequisites=["verified_free_text_provider_or_local_fixture"],
        ),
        FeatureCapabilityV2(
            id="writing.task1.scoring",
            skill="writing",
            task="task1",
            module_support=["academic", "general_training"],
            status=t1_status,  # type: ignore[arg-type]
            reason=t1_reason,
            modes=t1_modes,
            prerequisites=["grounded_visual_or_gt_letter_context"],
        ),
        FeatureCapabilityV2(
            id="writing.full_composite",
            skill="writing",
            task="full_writing",
            module_support=["academic", "general_training"],
            status="ready" if has_live_text else ("experimental" if settings.enable_deterministic_fixture_examiner else "unavailable"),
            reason="Full Writing 1:2 composite (sw-rounding-v1) active for compatible owned Task 1 + Task 2 assessments.",
            modes=t1_modes,
            prerequisites=["compatible_materialized_task1_and_task2_assessments"],
        ),
        FeatureCapabilityV2(
            id="speaking.assessment",
            skill="speaking",
            task="speaking_full",
            module_support=["academic", "general_training"],
            status=spk_status,  # type: ignore[arg-type]
            reason=spk_reason,
            modes=spk_modes,
            prerequisites=["verified_audio_artifact", "consent_cloud_audio_for_live_providers"],
        ),
        FeatureCapabilityV2(
            id="byok.azure_speech",
            skill="speaking",
            task=None,
            module_support=["academic", "general_training"],
            status="ready" if byok_ready else "unavailable",
            reason=byok_dec.reason,
            modes=[],
            prerequisites=["BYOK_MASTER_KEY_B64", "azure_portal_f0_verification"],
        ),
        FeatureCapabilityV2(
            id="privacy.self_service",
            skill="platform",
            task=None,
            module_support=["academic", "general_training"],
            status="ready" if privacy_ready else "unavailable",
            reason=(
                "Owner-scoped metadata-only data export (export_scope=metadata_only; excludes uploaded "
                "audio/visual binary media) and step-up account erasure with storage compensation active."
                if privacy_ready
                else "capability_disabled: set ENABLE_PRIVACY_SELF_SERVICE=true to activate self-service metadata-only export/delete."
            ),
            modes=[],
            prerequisites=["ENABLE_PRIVACY_SELF_SERVICE"],
        ),
        FeatureCapabilityV2(
            id="privacy.media_archive_export",
            skill="platform",
            task=None,
            module_support=["academic", "general_training"],
            status="unavailable",
            reason=(
                "full_media_archive_unsupported: export_scope=metadata_only "
                "(includes_uploaded_media=false; full_media_archive_supported=false). "
                "Uploaded audio and visual binary media archive export is not supported in sw-api-v2."
            ),
            modes=[],
            prerequisites=["media_archive_export_not_implemented"],
        ),
        FeatureCapabilityV2(
            id="learning.question_bank",
            skill="platform",
            task=None,
            module_support=["academic", "general_training"],
            status="ready",
            reason="Clean-room practice question catalog with explicit provenance active.",
            modes=["daily"],
            prerequisites=[],
        ),
        FeatureCapabilityV2(
            id="learning.vocab_export",
            skill="platform",
            task=None,
            module_support=["academic", "general_training"],
            status="ready" if settings.enable_learning_features else "unavailable",
            reason=(
                "Vocabulary export enabled."
                if settings.enable_learning_features
                else "capability_disabled: ENABLE_LEARNING_FEATURES=false."
            ),
            modes=[],
            prerequisites=["ENABLE_LEARNING_FEATURES"],
        ),
    ]

    return CapabilitiesV2Response(
        contract_version="sw-api-v2",
        endpoint_limits_bytes=EndpointLimitsBytesDTO(
            default_json_bytes=settings.max_body_size_bytes,
            visual_asset_upload_bytes=settings.max_visual_upload_bytes,
            audio_artifact_upload_bytes=settings.max_audio_upload_bytes,
        ),
        features=features,
        providers=_list_v2_provider_capabilities(settings),
    )


# --- 3. Owner-Scoped Submission & Assessment History + Assessment Trigger/Read ---
@router.get("/submissions", tags=["history"], response_model=SubmissionHistoryListV2Response)
async def list_submissions_v2(
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=20, ge=1, le=100),
    skill: str | None = Query(default=None),
    task: str | None = Query(default=None, max_length=32),
    mode: PracticeMode | None = Query(default=None),
) -> SubmissionHistoryListV2Response:
    if skill is not None and skill not in {"writing", "speaking"}:
        raise AppError(status_code=422, code="validation_error", message="Invalid skill filter.", retryable=False)
    stmt = select(Submission).where(Submission.user_id == ctx.user.id)
    if skill:
        stmt = stmt.where(Submission.skill == skill)
    if task:
        stmt = stmt.where(Submission.task == task)
    if mode:
        stmt = stmt.where(Submission.mode == mode)
    if cursor:
        cur_dt, cur_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Submission.created_at < cur_dt,
                and_(Submission.created_at == cur_dt, Submission.id < cur_id),
            )
        )
    stmt = stmt.order_by(Submission.created_at.desc(), Submission.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    page = rows[:limit]

    items: list[SubmissionHistoryItemV2] = []
    for sub in page:
        latest_ass = (
            await db.execute(
                select(Assessment)
                .where(Assessment.submission_id == sub.id, Assessment.user_id == ctx.user.id)
                .order_by(Assessment.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_job = None
        if latest_ass is not None:
            latest_job = (
                await db.execute(
                    select(AssessmentJob)
                    .where(AssessmentJob.assessment_id == latest_ass.id)
                    .order_by(AssessmentJob.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        is_spk = sub.skill == "speaking"
        ans_cp = 0 if is_spk and sub.answer == "[speaking_audio_submission]" else sub.answer_code_points
        mod = sub.module if sub.module in {"academic", "general_training"} else None
        items.append(
            SubmissionHistoryItemV2(
                submission_id=UUID(sub.id),
                skill="speaking" if is_spk else "writing",
                task=sub.task,
                module=mod,  # type: ignore[arg-type]
                mode=sub.mode,  # type: ignore[arg-type]
                prompt_preview=sub.prompt[:200],
                answer_code_points=ans_cp,
                latest_assessment_id=UUID(latest_ass.id) if latest_ass else None,
                latest_job_state=latest_job.state if latest_job else None,  # type: ignore[arg-type]
                latest_quality=latest_ass.quality if latest_ass else None,  # type: ignore[arg-type]
                latest_overall_estimate=latest_ass.overall_estimate if latest_ass else None,
                created_at=_ensure_utc(sub.created_at),
            )
        )

    next_cur = _encode_cursor(page[-1].created_at, page[-1].id) if (has_more and page) else None
    return SubmissionHistoryListV2Response(items=items, next_cursor=next_cur, has_more=has_more)


@router.get("/submissions/{submission_id}", tags=["history"], response_model=SubmissionSnapshotV2Response)
async def get_submission_snapshot_v2(
    submission_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> SubmissionSnapshotV2Response:
    sub = (
        await db.execute(
            select(Submission).where(
                Submission.id == str(submission_id),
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
    return _build_submission_snapshot(sub)


@router.get("/assessments", tags=["history"], response_model=AssessmentHistoryListV2Response)
async def list_assessments_v2(
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=20, ge=1, le=100),
    skill: str | None = Query(default=None),
    task: str | None = Query(default=None, max_length=32),
    mode: PracticeMode | None = Query(default=None),
) -> AssessmentHistoryListV2Response:
    if skill is not None and skill not in {"writing", "speaking"}:
        raise AppError(status_code=422, code="validation_error", message="Invalid skill filter.", retryable=False)
    stmt = (
        select(Assessment, Submission)
        .join(Submission, Submission.id == Assessment.submission_id)
        .where(Assessment.user_id == ctx.user.id)
    )
    if skill:
        stmt = stmt.where(Submission.skill == skill)
    if task:
        stmt = stmt.where(Submission.task == task)
    if mode:
        stmt = stmt.where(Submission.mode == mode)
    if cursor:
        cur_dt, cur_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Assessment.created_at < cur_dt,
                and_(Assessment.created_at == cur_dt, Assessment.id < cur_id),
            )
        )
    stmt = stmt.order_by(Assessment.created_at.desc(), Assessment.id.desc()).limit(limit + 1)
    pairs = list((await db.execute(stmt)).all())
    has_more = len(pairs) > limit
    page = pairs[:limit]

    items: list[AssessmentHistoryItemV2] = []
    for ass, sub in page:
        job = (
            await db.execute(
                select(AssessmentJob)
                .where(AssessmentJob.assessment_id == ass.id)
                .order_by(AssessmentJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        mod = sub.module if sub.module in {"academic", "general_training"} else None
        items.append(
            AssessmentHistoryItemV2(
                assessment_id=UUID(ass.id),
                submission_id=UUID(sub.id),
                skill="speaking" if sub.skill == "speaking" else "writing",
                task=sub.task,
                module=mod,  # type: ignore[arg-type]
                mode=sub.mode,  # type: ignore[arg-type]
                protocol_version=ass.version_protocol,
                job_state=(job.state if job else "queued"),  # type: ignore[arg-type]
                quality=ass.quality,  # type: ignore[arg-type]
                overall_estimate=ass.overall_estimate,
                created_at=_ensure_utc(ass.created_at),
                materialized_at=_ensure_utc(ass.materialized_at) if ass.materialized_at else None,
            )
        )

    next_cur = _encode_cursor(page[-1][0].created_at, page[-1][0].id) if (has_more and page) else None
    return AssessmentHistoryListV2Response(items=items, next_cursor=next_cur, has_more=has_more)


@router.post(
    "/assessments",
    tags=["assessments"],
    response_model=CreateAssessmentV2Response,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_assessment_v2(
    payload: CreateAssessmentV2Request,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateAssessmentV2Response:
    req_dict = payload.model_dump(mode="json")
    sub_id_str = str(payload.submission_id)

    async def _enqueue() -> dict[str, str]:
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
        if sub.byok_connection_id:
            conn = (
                await db.execute(
                    select(ByokConnection).where(
                        ByokConnection.id == sub.byok_connection_id,
                        ByokConnection.user_id == ctx.user.id,
                    )
                )
            ).scalar_one_or_none()
            if conn is None or conn.status != "active":
                raise AppError(
                    status_code=409,
                    code="byok_disconnected",
                    message="Referenced BYOK connection is disconnected or unavailable; reconnect before assessing.",
                    retryable=False,
                )

        now = utc_now()
        ass_id = uuid7_str()
        job_id = uuid7_str()
        is_spk = sub.skill == "speaking"
        init_asr = "pending" if is_spk else "not_applicable"
        init_pa = ("pending" if sub.byok_connection_id else "skipped_no_byok") if is_spk else "not_applicable"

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
            speaking_transcript_json=None,
            visual_grounding_json=None,
            model_runs_json=None,
            created_at=now,
            materialized_at=None,
        )
        job = AssessmentJob(
            id=job_id,
            user_id=ctx.user.id,
            assessment_id=ass_id,
            byok_connection_id=sub.byok_connection_id,
            state="queued",
            pipeline_stage="queued",
            asr_status=init_asr,
            pa_status=init_pa,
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
            event_type="assessment.requested.v2",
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
        return {
            "assessment_id": ass_id,
            "job_id": job_id,
            "submission_id": sub.id,
            "state": "queued",
        }

    try:
        result = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/assessments",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=202,
            action=_enqueue,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateAssessmentV2Response(
        assessment_id=UUID(result["assessment_id"]),
        job_id=UUID(result["job_id"]),
        submission_id=UUID(result["submission_id"]),
        state="queued",
    )


@router.get("/assessments/{assessment_id}", tags=["assessments"], response_model=AssessmentV2Response)
async def get_assessment_v2(
    assessment_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> AssessmentV2Response:
    ass_id_str = str(assessment_id)
    row = (
        await db.execute(
            select(Assessment, Submission)
            .join(Submission, Submission.id == Assessment.submission_id)
            .options(
                selectinload(Assessment.criteria_rows),
                selectinload(Assessment.evidence_rows),
            )
            .where(
                Assessment.id == ass_id_str,
                Assessment.user_id == ctx.user.id,
            )
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested assessment does not exist or does not belong to the current user.",
            retryable=False,
        )
    assessment, sub = row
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
            message=f"Assessment result is not yet materialized{detail_suffix}; poll GET /api/v2/jobs/{{job_id}}.",
            retryable=is_retryable,
        )

    criteria_dtos = [
        CriterionEvaluation(
            code=c.code,  # type: ignore[arg-type]
            band=c.band,
            rationale=c.rationale,
            rationale_vi=c.rationale_vi,
        )
        for c in assessment.criteria_rows
    ]

    evidence_dtos: list[TextEvidenceV2 | AudioEvidenceV2] = []
    for ev in assessment.evidence_rows:
        if ev.kind == "text":
            evidence_dtos.append(
                TextEvidenceV2(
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
                AudioEvidenceV2(
                    id=ev.evidence_key,
                    kind="audio",
                    criterion=ev.criterion,  # type: ignore[arg-type]
                    audio_artifact_id=UUID(ev.audio_artifact_id)
                    if ev.audio_artifact_id
                    else UUID("00000000-0000-0000-0000-000000000000"),
                    part=(ev.part if ev.part in {"part1", "part2", "part3"} else "part1"),  # type: ignore[arg-type]
                    start_ms=ev.start_ms or 0,
                    end_ms=ev.end_ms or 1,
                    transcript_quote=ev.transcript_quote,
                    evidence_source=(
                        ev.evidence_source
                        if ev.evidence_source in {"asr_transcript", "azure_pa_unscripted"}
                        else "asr_transcript"
                    ),  # type: ignore[arg-type]
                    source_model_version=ev.source_model_version or (assessment.version_model or "unknown"),
                    comment=ev.comment,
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
    spk_bundle = (
        SpeakingTranscriptBundleDTO.model_validate(json.loads(assessment.speaking_transcript_json))
        if assessment.speaking_transcript_json
        else None
    )
    vis_grounding = (
        VisualGroundingSummaryDTO.model_validate(json.loads(assessment.visual_grounding_json))
        if assessment.visual_grounding_json
        else None
    )
    model_runs: list[ModelRunProvenanceDTO] = []
    if assessment.model_runs_json:
        model_runs = [
            ModelRunProvenanceDTO.model_validate(item) for item in json.loads(assessment.model_runs_json)
        ]
    elif assessment.version_model:
        model_runs = [
            ModelRunProvenanceDTO(
                role="primary",
                provider_id=sub.provider_id or "deterministic-synthetic-stub",
                model_version=assessment.version_model,
            )
        ]

    mod = sub.module if sub.module in {"academic", "general_training"} else None
    mat_at = _ensure_utc(assessment.materialized_at or assessment.created_at)

    return AssessmentV2Response(
        assessment_id=UUID(assessment.id),
        submission_id=UUID(assessment.submission_id),
        skill="speaking" if sub.skill == "speaking" else "writing",
        task=sub.task,
        module=mod,  # type: ignore[arg-type]
        mode=sub.mode,  # type: ignore[arg-type]
        quality=assessment.quality,  # type: ignore[arg-type]
        overall_estimate=assessment.overall_estimate,
        is_four_skill_ielts_overall=False,
        criteria=criteria_dtos,
        evidence=evidence_dtos,
        speaking_transcript=spk_bundle,
        visual_grounding=vis_grounding,
        limitations=limitation_dtos,
        versions=AssessmentVersionsV2(
            rubric=assessment.version_rubric,
            protocol=assessment.version_protocol,
            model=assessment.version_model,
            calibration=assessment.version_calibration,
        ),
        model_runs=model_runs,
        created_at=_ensure_utc(assessment.created_at),
        materialized_at=mat_at,
    )


# --- 4. Disputes V2 (Original Assessment Immutable) ---
@router.get("/assessments/{assessment_id}/disputes", tags=["disputes"], response_model=DisputeListV2Response)
async def list_disputes_v2(
    assessment_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> DisputeListV2Response:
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
            select(Dispute).where(Dispute.assessment_id == ass_id_str).order_by(Dispute.created_at.asc())
        )
    ).scalars().all()
    return DisputeListV2Response(
        items=[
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
                created_at=_ensure_utc(r.created_at),
            )
            for r in rows
        ]
    )


@router.post(
    "/assessments/{assessment_id}/disputes",
    tags=["disputes"],
    response_model=CreateDisputeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dispute_v2(
    assessment_id: UUID,
    payload: CreateDisputeRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> CreateDisputeResponse:
    ass_id_str = str(assessment_id)
    req_dict = {"assessment_id": ass_id_str, **payload.model_dump(mode="json")}

    async def _record() -> dict[str, str | None]:
        assessment = (
            await db.execute(
                select(Assessment)
                .options(selectinload(Assessment.criteria_rows), selectinload(Assessment.evidence_rows))
                .where(Assessment.id == ass_id_str, Assessment.user_id == ctx.user.id)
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
            raise AppError(
                status_code=409,
                code="result_not_ready",
                message="Cannot file a dispute before the assessment result has materialized.",
                retryable=True,
            )

        target_ev = None
        if payload.evidence_id is not None:
            ev_by_key = {ev.evidence_key: ev for ev in assessment.evidence_rows}
            target_ev = ev_by_key.get(payload.evidence_id)
            if target_ev is None:
                raise AppError(
                    status_code=422,
                    code="unknown_evidence_id",
                    message=f"evidence_id '{payload.evidence_id}' does not belong to assessment '{ass_id_str}'.",
                    retryable=False,
                )

        if payload.criterion is not None:
            if assessment.criteria_rows:
                allowed = {c.code for c in assessment.criteria_rows}
            else:
                sub_task = (
                    await db.execute(select(Submission.task).where(Submission.id == assessment.submission_id))
                ).scalar_one_or_none()
                allowed = set(_TASK_CRITERIA_MAP.get(str(sub_task or "task2"), frozenset(TASK2_CRITERIA_ORDER)))
            if payload.criterion not in allowed:
                raise AppError(
                    status_code=422,
                    code="invalid_dispute_criterion",
                    message=f"Criterion '{payload.criterion}' is not valid for assessment '{ass_id_str}'.",
                    retryable=False,
                )
            if target_ev is not None and payload.criterion != target_ev.criterion:
                raise AppError(
                    status_code=422,
                    code="invalid_dispute_criterion",
                    message=f"Criterion '{payload.criterion}' does not match evidence criterion '{target_ev.criterion}'.",
                    retryable=False,
                )

        reported_dec: Decimal | None = normalize_band_or_none(payload.reported_band)
        if payload.criterion is not None:
            crit_map = {c.code: c.band for c in assessment.criteria_rows}
            model_snap = crit_map.get(payload.criterion)
        else:
            model_snap = assessment.overall_estimate

        delta_dec: Decimal | None = None
        if payload.reference_kind == "human_same_submission" and reported_dec is not None and model_snap is not None:
            delta_dec = (reported_dec - model_snap).quantize(Decimal("0.1"))

        classification = _CLASSIFICATION_BY_REF_KIND[payload.reference_kind]
        dispute_id = uuid7_str()
        db.add(
            Dispute(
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
        )
        return {"dispute_id": dispute_id, "status": "new", "classification": classification}

    try:
        res = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/assessments/{ass_id_str}/disputes",
            idempotency_key=idempotency_key,
            request_payload=req_dict,
            expected_status=201,
            action=_record,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return CreateDisputeResponse(
        dispute_id=UUID(str(res["dispute_id"])),
        status="new",
        classification=res["classification"],  # type: ignore[arg-type]
    )


# --- 5. Jobs V2: Poll, Atomic Cancel & Safe Pre-Dispatch Retry ---
async def _load_owned_job_bundle(
    db: DbSessionDep, job_id_str: str, user_id: str
) -> tuple[AssessmentJob, Assessment, Submission]:
    row = (
        await db.execute(
            select(AssessmentJob, Assessment, Submission)
            .join(Assessment, Assessment.id == AssessmentJob.assessment_id)
            .join(Submission, Submission.id == Assessment.submission_id)
            .where(AssessmentJob.id == job_id_str, AssessmentJob.user_id == user_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise AppError(
            status_code=404,
            code="not_found",
            message="Requested job does not exist or does not belong to the current user.",
            retryable=False,
        )
    return row[0], row[1], row[2]


def _job_v2_dto(job: AssessmentJob, sub: Submission) -> JobStatusV2Response:
    retry_sec = job.retry_after_seconds if job.state in {"queued", "processing", "deferred"} else None
    # C20-A-01: Normalize legacy/existing terminal and deferred rows so terminal states never expose
    # active progress stages or pending/running substages.
    if job.state in {"succeeded", "failed", "cancelled"}:
        stage = "terminal"
    elif job.state == "deferred" and job.pipeline_stage not in {"queued", "deferred"}:
        stage = "queued"
    else:
        stage = job.pipeline_stage or "queued"

    raw_asr = job.asr_status or "not_applicable"
    raw_pa = job.pa_status or "not_applicable"
    if job.state == "cancelled":
        if raw_asr in {"pending", "running"}:
            raw_asr = "withheld"
        if raw_pa in {"pending", "running"}:
            raw_pa = "withheld"
    elif job.state == "failed":
        if raw_asr in {"pending", "running"}:
            raw_asr = "failed"
        if raw_pa in {"pending", "running"}:
            raw_pa = "failed" if raw_asr == "succeeded" else "withheld"
    elif job.state == "deferred":
        if raw_asr in {"pending", "running"}:
            raw_asr = "deferred"
        if raw_pa in {"pending", "running"}:
            raw_pa = "deferred"

    return JobStatusV2Response(
        job_id=UUID(job.id),
        assessment_id=UUID(job.assessment_id),
        submission_id=UUID(sub.id),
        skill="speaking" if sub.skill == "speaking" else "writing",
        task=sub.task,
        state=job.state,  # type: ignore[arg-type]
        pipeline_stage=stage,  # type: ignore[arg-type]
        asr_status=raw_asr,  # type: ignore[arg-type]
        pa_status=raw_pa,  # type: ignore[arg-type]
        reason_code=job.reason_code,
        retry_after_seconds=retry_sec,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        created_at=_ensure_utc(job.created_at),
        updated_at=_ensure_utc(job.updated_at),
    )


@router.get("/jobs/{job_id}", tags=["jobs"], response_model=JobStatusV2Response)
async def get_job_v2(
    job_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    _rl: RateLimitDep,
) -> JobStatusV2Response:
    job, _ass, sub = await _load_owned_job_bundle(db, str(job_id), ctx.user.id)
    return _job_v2_dto(job, sub)


@router.post("/jobs/{job_id}/cancel", tags=["jobs"], response_model=JobStatusV2Response)
async def cancel_job_v2(
    job_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> JobStatusV2Response:
    job_id_str = str(job_id)

    async def _cancel() -> dict[str, Any]:
        job, _ass, sub = await _load_owned_job_bundle(db, job_id_str, ctx.user.id)
        if job.state == "cancelled":
            return _job_v2_dto(job, sub).model_dump(mode="json")
        now = utc_now()
        upd = await db.execute(
            update(AssessmentJob)
            .where(
                AssessmentJob.id == job_id_str,
                AssessmentJob.user_id == ctx.user.id,
                AssessmentJob.state.in_(("queued", "deferred")),
            )
            .values(
                state="cancelled",
                pipeline_stage="terminal",
                asr_status=case(
                    (AssessmentJob.asr_status.in_(("pending", "running")), "withheld"),
                    else_=AssessmentJob.asr_status,
                ),
                pa_status=case(
                    (AssessmentJob.pa_status.in_(("pending", "running")), "withheld"),
                    else_=AssessmentJob.pa_status,
                ),
                reason_code="cancelled_by_user",
                retry_after_seconds=None,
                next_attempt_at=None,
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if (upd.rowcount or 0) == 0:
            fresh_job, _, _ = await _load_owned_job_bundle(db, job_id_str, ctx.user.id)
            raise AppError(
                status_code=409,
                code="job_not_cancellable",
                message=f"Job cannot be cancelled from state '{fresh_job.state}'.",
                retryable=(fresh_job.state == "processing"),
            )
        await db.execute(
            update(OutboxEvent)
            .where(OutboxEvent.job_id == job_id_str, OutboxEvent.dispatched_at.is_(None))
            .values(dispatched_at=now)
            .execution_options(synchronize_session=False)
        )
        fresh_job, _, fresh_sub = await _load_owned_job_bundle(db, job_id_str, ctx.user.id)
        return _job_v2_dto(fresh_job, fresh_sub).model_dump(mode="json")

    try:
        res = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/jobs/{job_id_str}/cancel",
            idempotency_key=idempotency_key,
            request_payload={"job_id": job_id_str},
            expected_status=200,
            action=_cancel,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return JobStatusV2Response.model_validate(res)


@router.post("/jobs/{job_id}/retry", tags=["jobs"], response_model=JobStatusV2Response)
async def retry_job_v2(
    job_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> JobStatusV2Response:
    job_id_str = str(job_id)

    async def _retry() -> dict[str, Any]:
        job, ass, _sub = await _load_owned_job_bundle(db, job_id_str, ctx.user.id)
        if ass.is_materialized or job.state in {"succeeded", "queued", "processing", "cancelled"}:
            raise AppError(
                status_code=409,
                code="job_not_retryable",
                message=f"Job in state '{job.state}' (materialized={ass.is_materialized}) is not eligible for retry.",
                retryable=False,
            )

        # Hard post-dispatch safety gate: NEVER blind-retry when unknown post-dispatch usage exists!
        ambiguous_count = (
            await db.execute(
                select(func.count(QuotaReservation.id)).where(
                    QuotaReservation.job_id == job_id_str,
                    QuotaReservation.state == "reconcile_pending_unknown_usage",
                )
            )
        ).scalar_one()
        if ambiguous_count > 0 or job.reason_code in {
            "unknown_post_dispatch_ambiguity",
            "reconcile_pending_unknown_usage",
            "stale_lease_unknown_post_dispatch",
            "post_dispatch_lease_expired_ambiguous",
        }:
            raise AppError(
                status_code=409,
                code="post_dispatch_retry_forbidden",
                message="Blind retry is forbidden after post-dispatch ambiguity; create a new assessment after verifying usage.",
                retryable=False,
            )

        now = utc_now()
        new_attempts = 0 if job.attempt_count >= job.max_attempts else job.attempt_count
        upd = await db.execute(
            update(AssessmentJob)
            .where(
                AssessmentJob.id == job_id_str,
                AssessmentJob.user_id == ctx.user.id,
                AssessmentJob.state.in_(("deferred", "failed")),
            )
            .values(
                state="queued",
                pipeline_stage="queued",
                reason_code=None,
                retry_after_seconds=2,
                attempt_count=new_attempts,
                next_attempt_at=now,
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if (upd.rowcount or 0) == 0:
            raise AppError(
                status_code=409,
                code="job_not_retryable",
                message="Job state changed concurrently and could not be re-queued.",
                retryable=True,
            )
        db.add(
            OutboxEvent(
                event_type="assessment.retried.v2",
                job_id=job_id_str,
                payload_json=json.dumps({"job_id": job_id_str, "assessment_id": ass.id}, ensure_ascii=False),
                created_at=now,
                dispatched_at=None,
            )
        )
        fresh_job, _, fresh_sub = await _load_owned_job_bundle(db, job_id_str, ctx.user.id)
        return _job_v2_dto(fresh_job, fresh_sub).model_dump(mode="json")

    try:
        res = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key=f"POST:/api/v2/jobs/{job_id_str}/retry",
            idempotency_key=idempotency_key,
            request_payload={"job_id": job_id_str},
            expected_status=200,
            action=_retry,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return JobStatusV2Response.model_validate(res)


# --- 6. Learning & Admin V2 ---
@router.get("/questions", tags=["learning"], response_model=QuestionBankListV2Response)
async def list_questions_v2(
    _ctx: AuthDep,
    _rl: RateLimitDep,
) -> QuestionBankListV2Response:
    items = [
        QuestionBankItemV2(
            question_id=q["question_id"],
            version=q["version"],
            skill=q["skill"],
            task=q["task"],
            module=q["module"],
            stimulus_kind=q["stimulus_kind"],
            prompt=q["prompt"],
            structured_visual_context=(
                StructuredVisualContextDTO.model_validate(q["structured_visual_context"])
                if q["structured_visual_context"]
                else None
            ),
            provenance=q["provenance"],
        )
        for q in _CLEAN_ROOM_QUESTION_BANK
    ]
    return QuestionBankListV2Response(items=items)


@router.get("/vocabulary", tags=["learning"], response_model=QuestionBankListV2Response)
async def list_vocabulary_v2(
    _ctx: AuthDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> QuestionBankListV2Response:
    if not settings.enable_learning_features:
        raise AppError(
            status_code=503,
            code="capability_disabled",
            message="Feature 'learning.vocab_export' is currently disabled by policy (ENABLE_LEARNING_FEATURES=false).",
            retryable=False,
        )
    return QuestionBankListV2Response(items=[])


@router.get("/admin/providers", tags=["admin"], response_model=AdminProvidersV2Response)
async def get_admin_providers_v2(
    request: Request,
    ctx: AuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> AdminProvidersV2Response:
    _require_admin(ctx)
    breakers: CircuitBreakerRegistry | None = getattr(request.app.state, "breakers", None)
    providers_out: list[AdminProviderHealthItemV2] = []
    for cap in _list_v2_provider_capabilities(settings):
        cb_state = "closed"
        if breakers is not None and hasattr(breakers, "state_for"):
            raw_st = str(breakers.state_for(cap.provider_id)).lower()
            if raw_st in {"closed", "open", "half_open"}:
                cb_state = raw_st
        providers_out.append(
            AdminProviderHealthItemV2(
                provider_id=cap.provider_id,
                modality=cap.modality,
                status=cap.status,
                reason=cap.reason,
                circuit_breaker_state=cb_state,  # type: ignore[arg-type]
                free_tier_only=cap.free_tier_only,
                supports_byok=cap.supports_byok,
            )
        )

    counts_raw = dict(
        (
            await db.execute(
                select(AssessmentJob.state, func.count(AssessmentJob.id)).group_by(AssessmentJob.state)
            )
        ).all()
    )
    return AdminProvidersV2Response(
        providers=providers_out,
        queue_summary=AdminQueueSummaryDTO(
            queued=int(counts_raw.get("queued", 0)),
            processing=int(counts_raw.get("processing", 0)),
            deferred=int(counts_raw.get("deferred", 0)),
            failed=int(counts_raw.get("failed", 0)),
        ),
        calibration_registry_count=len(VERIFIED_CALIBRATION_ARTIFACTS),
        accuracy_status="measured" if len(VERIFIED_CALIBRATION_ARTIFACTS) > 0 else "not_measured",
    )


@router.post("/admin/invitations", tags=["admin"], response_model=LogoutResponse, status_code=201)
async def create_admin_invitation_v2(
    ctx: CsrfAuthDep,
    _idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> LogoutResponse:
    _require_admin(ctx)
    raise AppError(
        status_code=503,
        code="capability_disabled",
        message="Feature 'admin.invitation_management' is currently disabled by policy.",
        retryable=False,
    )


# --- 7. Privacy Self-Service Export & Step-Up Erasure ---
def _require_privacy_enabled(settings: SettingsDep) -> None:
    if not (settings.enable_privacy_self_service or settings.enable_deterministic_fixture_examiner):
        raise AppError(
            status_code=503,
            code="capability_disabled",
            message="Feature 'privacy.self_service' is disabled; set ENABLE_PRIVACY_SELF_SERVICE=true.",
            retryable=False,
        )


@router.post("/privacy/export", tags=["privacy"], response_model=PrivacyExportV2Response)
async def export_privacy_data_v2(
    request: Request,
    response: Response,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
    include_media: Annotated[bool, Query()] = False,
) -> PrivacyExportV2Response:
    _require_privacy_enabled(settings)

    wants_full_media = bool(include_media)
    raw_body = await request.body()
    if raw_body.strip():
        try:
            body_obj = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise AppError(
                status_code=422,
                code="validation_error",
                message="Invalid JSON request body for privacy export.",
                retryable=False,
            ) from exc
        if isinstance(body_obj, dict):
            if body_obj.get("include_media") is True:
                wants_full_media = True
            scope_req = str(body_obj.get("export_scope") or "").strip().lower()
            if scope_req in {"full", "full_media", "media", "media_archive", "with_media"}:
                wants_full_media = True

    if wants_full_media:
        raise AppError(
            status_code=422,
            code="media_archive_export_unsupported",
            message=(
                "Full media archive export is not supported in sw-api-v2 "
                "(export_scope=metadata_only; includes_uploaded_media=false; "
                "full_media_archive_supported=false). Uploaded audio and visual binaries are excluded."
            ),
            retryable=False,
        )

    async def _export() -> dict[str, Any]:
        now = utc_now()
        prefs = await _get_or_default_preferences(db, ctx.user)
        subs = (
            await db.execute(
                select(Submission).where(Submission.user_id == ctx.user.id).order_by(Submission.created_at.desc())
            )
        ).scalars().all()
        sub_dtos = [_build_submission_snapshot(s) for s in subs]

        ass_pairs = (
            await db.execute(
                select(Assessment, Submission)
                .join(Submission, Submission.id == Assessment.submission_id)
                .where(Assessment.user_id == ctx.user.id)
                .order_by(Assessment.created_at.desc())
            )
        ).all()
        ass_dtos: list[AssessmentHistoryItemV2] = []
        for ass, sub in ass_pairs:
            job = (
                await db.execute(
                    select(AssessmentJob)
                    .where(AssessmentJob.assessment_id == ass.id)
                    .order_by(AssessmentJob.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            mod = sub.module if sub.module in {"academic", "general_training"} else None
            ass_dtos.append(
                AssessmentHistoryItemV2(
                    assessment_id=UUID(ass.id),
                    submission_id=UUID(sub.id),
                    skill="speaking" if sub.skill == "speaking" else "writing",
                    task=sub.task,
                    module=mod,  # type: ignore[arg-type]
                    mode=sub.mode,  # type: ignore[arg-type]
                    protocol_version=ass.version_protocol,
                    job_state=(job.state if job else "queued"),  # type: ignore[arg-type]
                    quality=ass.quality,  # type: ignore[arg-type]
                    overall_estimate=ass.overall_estimate,
                    created_at=_ensure_utc(ass.created_at),
                    materialized_at=_ensure_utc(ass.materialized_at) if ass.materialized_at else None,
                )
            )

        disps = (
            await db.execute(
                select(Dispute).where(Dispute.user_id == ctx.user.id).order_by(Dispute.created_at.desc())
            )
        ).scalars().all()
        disp_dtos = [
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
                created_at=_ensure_utc(r.created_at),
            )
            for r in disps
        ]

        byok_rows = (
            await db.execute(
                select(ByokConnection)
                .where(ByokConnection.user_id == ctx.user.id)
                .order_by(ByokConnection.created_at.desc())
            )
        ).scalars().all()
        byok_dtos = [await _build_byok_response(db, b) for b in byok_rows]

        excluded_visual_assets_count = int(
            (
                await db.execute(
                    select(func.count(WritingVisualAsset.id)).where(WritingVisualAsset.user_id == ctx.user.id)
                )
            ).scalar_one()
        )
        excluded_audio_artifacts_count = int(
            (
                await db.execute(
                    select(func.count(SpeakingAudioArtifact.id)).where(SpeakingAudioArtifact.user_id == ctx.user.id)
                )
            ).scalar_one()
        )

        receipt_id = uuid7_str()
        db.add(
            PrivacyReceipt(
                id=receipt_id,
                user_id_sha256=sha256_hex(ctx.user.id),
                receipt_kind="export",
                status="exported",
                details_json=json.dumps(
                    {
                        "export_scope": "metadata_only",
                        "includes_uploaded_media": False,
                        "full_media_archive_supported": False,
                        "submissions_count": len(sub_dtos),
                        "assessments_count": len(ass_dtos),
                        "disputes_count": len(disp_dtos),
                        "byok_connections_count": len(byok_dtos),
                        "excluded_visual_assets_count": excluded_visual_assets_count,
                        "excluded_audio_artifacts_count": excluded_audio_artifacts_count,
                    }
                ),
                created_at=now,
            )
        )
        resp = PrivacyExportV2Response(
            export_receipt_id=UUID(receipt_id),
            exported_at=now,
            user=_user_summary_v2(ctx.user),
            preferences=prefs,
            submissions_count=len(sub_dtos),
            assessments_count=len(ass_dtos),
            disputes_count=len(disp_dtos),
            byok_connections_masked=byok_dtos,
            submissions=sub_dtos,
            assessments=ass_dtos,
            disputes=disp_dtos,
        )
        return resp.model_dump(mode="json")

    try:
        res = await execute_idempotent(
            session=db,
            user_id=ctx.user.id,
            route_key="POST:/api/v2/privacy/export",
            idempotency_key=idempotency_key,
            request_payload={"action": "privacy_export", "export_scope": "metadata_only"},
            expected_status=200,
            action=_export,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    response.headers["X-Privacy-Export-Scope"] = "metadata_only"
    response.headers["X-Privacy-Includes-Media"] = "false"
    response.headers["X-Privacy-Full-Media-Archive-Supported"] = "false"
    return PrivacyExportV2Response.model_validate(res)


@router.post("/privacy/delete", tags=["privacy"], response_model=PrivacyDeleteReceiptV2Response)
async def delete_privacy_account_v2(
    payload: PrivacyDeleteV2Request,
    response: Response,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _idempotency_key: IdempotencyKeyDep,
    _rl: RateLimitDep,
) -> PrivacyDeleteReceiptV2Response:
    _require_privacy_enabled(settings)

    user_row = (await db.execute(select(User).where(User.id == ctx.user.id))).scalar_one_or_none()
    if user_row is None or not verify_password(payload.current_password, user_row.password_hash):
        raise AppError(
            status_code=401,
            code="invalid_credentials",
            message="Step-up password verification failed for account erasure.",
            retryable=False,
        )

    now = utc_now()
    uid = user_row.id
    uid_sha = sha256_hex(uid)

    # 1. Collect private visual & audio file paths BEFORE cascade deleting DB rows
    vis_rows = (
        await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == uid))
    ).scalars().all()
    aud_rows = (
        await db.execute(select(SpeakingAudioArtifact).where(SpeakingAudioArtifact.user_id == uid))
    ).scalars().all()

    file_targets: list[tuple[str, str, str, str, Path | None, str | None]] = []
    for vr in vis_rows:
        try:
            resolved_v = resolve_safe_private_path(settings.private_storage_dir / "visual", vr.object_key)
            file_targets.append(("visual_asset", vr.id, vr.object_key, "visual", resolved_v, None))
        except Exception as exc:
            file_targets.append(("visual_asset", vr.id, vr.object_key, "visual", None, f"{type(exc).__name__}: {exc}"))
    for ar in aud_rows:
        try:
            resolved_a = resolve_safe_private_path(settings.private_storage_dir / "audio", ar.object_key)
            file_targets.append(("audio_artifact", ar.id, ar.object_key, "audio", resolved_a, None))
        except Exception as exc:
            file_targets.append(("audio_artifact", ar.id, ar.object_key, "audio", None, f"{type(exc).__name__}: {exc}"))

    # 2. Count & cancel pending jobs before cascade delete
    cancelled_res = await db.execute(
        update(AssessmentJob)
        .where(
            AssessmentJob.user_id == uid,
            AssessmentJob.state.in_(("queued", "deferred")),
        )
        .values(
            state="cancelled",
            pipeline_stage="terminal",
            asr_status=case(
                (AssessmentJob.asr_status.in_(("pending", "running")), "withheld"),
                else_=AssessmentJob.asr_status,
            ),
            pa_status=case(
                (AssessmentJob.pa_status.in_(("pending", "running")), "withheld"),
                else_=AssessmentJob.pa_status,
            ),
            reason_code="account_erased",
            next_attempt_at=None,
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    cancelled_jobs = int(cancelled_res.rowcount or 0)

    # 3. Delete User (cascades sessions, preferences, submissions, assessments, disputes, BYOK, quota ledgers, idempotency)
    await db.delete(user_row)
    await db.flush()

    # 4. Unlink outside-DB private media files with durable pending cleanup receipts on failure (`C20-PRIV-01`)
    erasure_id = uuid7_str()
    purged_count = 0
    pending_comp = 0
    pending_targets: list[dict[str, Any]] = []
    comp_receipt_ids: list[str] = []
    last_unlink_error: str | None = None

    for asset_kind, asset_id, obj_key, storage_subdir, fpath, resolve_err in file_targets:
        err_msg: str | None = resolve_err
        err_type = "PathResolveError" if resolve_err is not None else ""
        if fpath is not None and err_msg is None:
            try:
                fpath.unlink(missing_ok=True)
                purged_count += 1
                continue
            except OSError as exc:
                err_type = type(exc).__name__
                err_msg = f"{err_type}: {exc}"

        pending_comp += 1
        last_unlink_error = err_msg or "unlink_failed"
        comp_id = uuid7_str()
        comp_receipt_ids.append(comp_id)
        rel_path = f"{storage_subdir}/{obj_key}"
        pending_targets.append(
            {
                "kind": asset_kind,
                "storage_subdir": storage_subdir,
                "asset_id": asset_id,
                "object_key": obj_key,
                "path": rel_path,
                "owner_id_sha256": uid_sha,
                "compensation_receipt_id": comp_id,
                "attempts": 1,
                "last_error": last_unlink_error,
                "resolved": False,
            }
        )
        db.add(
            PrivacyReceipt(
                id=comp_id,
                user_id_sha256=uid_sha,
                receipt_kind="media_delete_compensation",
                status="pending_compensation_retry",
                details_json=json.dumps(
                    {
                        "erasure_receipt_id": erasure_id,
                        "asset_kind": asset_kind,
                        "storage_subdir": storage_subdir,
                        "asset_id": asset_id,
                        "object_key": obj_key,
                        "path": rel_path,
                        "owner_id_sha256": uid_sha,
                        "attempts": 1,
                        "last_error": last_unlink_error,
                        "error_type": err_type or "OSError",
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                created_at=now,
            )
        )

    erasure_api_status: Literal["erased", "pending_cleanup"] = (
        "pending_cleanup" if pending_comp > 0 else "erased"
    )
    receipt_status = "pending" if pending_comp > 0 else "completed"
    delete_details: dict[str, Any] = {
        "erasure_status": erasure_api_status,
        "purged_private_artifacts": purged_count,
        "pending_storage_compensations": pending_comp,
        "cancelled_jobs": cancelled_jobs,
        "owner_id_sha256": uid_sha,
        "attempts": 1,
        "last_error": last_unlink_error,
        "compensation_receipt_ids": comp_receipt_ids,
        "pending_targets": pending_targets,
    }
    if pending_comp == 0:
        delete_details["completed_at"] = now.isoformat()

    db.add(
        PrivacyReceipt(
            id=erasure_id,
            user_id_sha256=uid_sha,
            receipt_kind="delete",
            status=receipt_status,
            details_json=json.dumps(delete_details, separators=(",", ":"), sort_keys=True),
            created_at=now,
        )
    )
    await db.commit()

    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return PrivacyDeleteReceiptV2Response(
        erasure_receipt_id=UUID(erasure_id),
        status=erasure_api_status,
        purged_private_artifacts=purged_count,
        pending_storage_compensations=pending_comp,
        cancelled_jobs=cancelled_jobs,
        session_revoked=True,
        completed_at=now,
    )
