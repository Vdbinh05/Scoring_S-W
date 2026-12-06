"""Milestone B4 Learning, Privacy, BYOK Metadata, and Admin Deny-by-Default Routes (`include_in_schema=False`).

Enforces (`#20 B4`):
- Unauthenticated requests -> `401 unauthenticated`.
- Non-admin (`role != 'admin'`) accessing `/api/v1/admin/*` -> `403 forbidden`.
- Disabled feature modules (`question_bank`, `vocab`, `analytics`, `privacy_export_delete`) -> `503 capability_disabled`
  (never serving fake dashboard metrics or mock question banks).
- BYOK metadata read (`/api/v1/byok/connections/{connection_id}`) enforces owner/admin scoping AND returns masked metadata ONLY
  (neither User A nor Admin can ever read plaintext keys).
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr

from app.deps import (
    AuthDep,
    CsrfAuthDep,
    DbSessionDep,
    RateLimitDep,
    SettingsDep,
)
from app.errors import AppError
from services.byok.vault import (
    ByokError,
    ByokOwnershipError,
    ByokVaultService,
    decode_master_key_b64,
)

router = APIRouter(prefix="/api/v1", include_in_schema=False)


def _require_admin(ctx: AuthDep) -> None:
    if ctx.user.role != "admin":
        raise AppError(
            status_code=403,
            code="forbidden",
            message="Administrator role is required for this endpoint.",
            retryable=False,
        )


def _raise_capability_disabled(feature_id: str) -> None:
    raise AppError(
        status_code=503,
        code="capability_disabled",
        message=f"Feature '{feature_id}' is currently disabled by policy; no synthetic dashboard data is fabricated.",
        retryable=False,
    )


# --- Learning & Analytics (Deny-by-Default when feature flag off) ---
@router.get("/learning/questions")
async def get_question_bank(_ctx: AuthDep, settings: SettingsDep, _rl: RateLimitDep) -> dict[str, object]:
    if not settings.enable_learning_features:
        _raise_capability_disabled("learning.question_bank")
    return {"items": []}


@router.get("/learning/vocab")
async def get_vocab_bank(_ctx: AuthDep, settings: SettingsDep, _rl: RateLimitDep) -> dict[str, object]:
    if not settings.enable_learning_features:
        _raise_capability_disabled("learning.vocab_export")
    return {"items": []}


@router.get("/learning/analytics")
async def get_learner_analytics(_ctx: AuthDep, settings: SettingsDep, _rl: RateLimitDep) -> dict[str, object]:
    if not settings.enable_learning_features:
        _raise_capability_disabled("learning.analytics")
    return {"metrics": None}


# --- Privacy Self-Service (Deny-by-Default when feature flag off; strict owner/CSRF) ---
@router.post("/privacy/export")
async def request_privacy_export(_ctx: CsrfAuthDep, settings: SettingsDep, _rl: RateLimitDep) -> dict[str, object]:
    if not settings.enable_privacy_self_service:
        _raise_capability_disabled("privacy.self_service_export")
    return {"status": "queued"}


@router.post("/privacy/delete")
async def request_privacy_delete(_ctx: CsrfAuthDep, settings: SettingsDep, _rl: RateLimitDep) -> dict[str, object]:
    if not settings.enable_privacy_self_service:
        _raise_capability_disabled("privacy.self_service_delete")
    return {"status": "queued"}


# --- Admin Registry / Invites / Audit (Strict Admin Role + Deny-by-Default) ---
@router.get("/admin/providers")
async def admin_provider_registry(ctx: AuthDep, _rl: RateLimitDep) -> dict[str, object]:
    _require_admin(ctx)
    _raise_capability_disabled("admin.provider_registry")
    return {}


@router.post("/admin/invitations")
async def admin_create_invitation(ctx: CsrfAuthDep, _rl: RateLimitDep) -> dict[str, object]:
    _require_admin(ctx)
    _raise_capability_disabled("admin.invitation_management")
    return {}


@router.get("/admin/audit")
async def admin_audit_ledger(ctx: AuthDep, _rl: RateLimitDep) -> dict[str, object]:
    _require_admin(ctx)
    _raise_capability_disabled("admin.audit_ledger")
    return {}


# --- Personal Azure BYOK Vault Endpoints (Write-Only Secret; Masked Metadata Views Only) ---
class UpsertAzureByokRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    region: StrictStr
    resource_slug: StrictStr
    endpoint_url: StrictStr
    api_key: StrictStr
    tier: StrictStr = "F0"
    enable_paid_prosody: StrictBool = False
    shared_f0_opt_in: StrictBool = False


def _vault_from_settings(settings: SettingsDep) -> ByokVaultService:
    raw_b64 = settings.byok_master_key_b64.get_secret_value() if settings.byok_master_key_b64 else None
    try:
        key_bytes = decode_master_key_b64(raw_b64)
    except ByokError as exc:
        raise AppError(status_code=503, code=exc.code, message=exc.message, retryable=False) from exc
    return ByokVaultService(master_key_bytes=key_bytes)


@router.post("/byok/connections", status_code=201)
async def create_or_rotate_byok_connection(
    payload: UpsertAzureByokRequest,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> dict[str, object]:
    vault = _vault_from_settings(settings)
    try:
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
        await db.commit()
    except ByokError as exc:
        await db.rollback()
        raise AppError(status_code=422, code=exc.code, message=exc.message, retryable=False) from exc

    return {
        "connection_id": view.connection_id,
        "provider": view.provider,
        "stable_resource_key": view.stable_resource_key,
        "region": view.region,
        "endpoint_host": view.endpoint_host,
        "tier": view.tier,
        "masked_key": view.masked_key,
        "key_version": view.key_version,
        "status": view.status,
        "guaranteed_pa": view.guaranteed_pa,
    }


@router.get("/byok/connections/{connection_id}")
async def get_byok_connection_metadata(
    connection_id: UUID,
    ctx: AuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> dict[str, object]:
    vault = _vault_from_settings(settings)
    try:
        view = await vault.get_safe_metadata_view(
            db,
            connection_id=str(connection_id),
            viewer_user_id=ctx.user.id,
            viewer_role=ctx.user.role,
        )
    except ByokOwnershipError as exc:
        raise AppError(status_code=404, code="not_found", message=exc.message, retryable=False) from exc

    return {
        "connection_id": view.connection_id,
        "owner_user_id": view.owner_user_id,
        "provider": view.provider,
        "stable_resource_key": view.stable_resource_key,
        "region": view.region,
        "endpoint_host": view.endpoint_host,
        "tier": view.tier,
        "masked_key": view.masked_key,
        "key_version": view.key_version,
        "status": view.status,
        "guaranteed_pa": view.guaranteed_pa,
    }


@router.post("/byok/connections/{connection_id}/disconnect")
async def disconnect_byok_connection(
    connection_id: UUID,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> dict[str, object]:
    vault = _vault_from_settings(settings)
    try:
        view, cancelled_jobs = await vault.disconnect_connection(
            db,
            connection_id=str(connection_id),
            acting_user_id=ctx.user.id,
        )
        await db.commit()
    except ByokOwnershipError as exc:
        await db.rollback()
        raise AppError(status_code=404, code="not_found", message=exc.message, retryable=False) from exc

    return {
        "connection_id": view.connection_id,
        "status": view.status,
        "cancelled_pending_jobs": cancelled_jobs,
    }
