"""Personal Azure Speech BYOK Vault (`AES-256-GCM` AEAD + SSRF-safe allowlist + rotate/disconnect).

Security & Governance Invariants (`#20 B4`):
1. `AES-256-GCM` AEAD using 32-byte `BYOK_MASTER_KEY_B64` stored strictly outside the database.
2. Canonical AAD binds `(user_id, connection_id, provider)` so cross-user or cross-connection ciphertext swap fails GCM authentication.
3. Write-only secret: owner and admin read views (`ByokConnectionSafeView`) return masked metadata ONLY (`****`).
   User A and even `admin` can NEVER read User B's (or anyone's) plaintext key via view/list APIs; `RedactedSecret` scrubs `__repr__`/`__str__`.
4. Queue carries `byok_connection_id` ONLY; `decrypt_for_owner_execution` verifies `conn.user_id == job_owner_user_id` (no key borrowing!).
5. Paid `S0` / paid prosody add-on is blocked (`tier == 'F0'` only); `guaranteed_pa` is always `False` (5h F0 is not guaranteed PA);
   `shared_f0_opt_in` is `False` by default and metered separately when opted in.
6. Strict Azure Speech endpoint/region allowlist blocks SSRF (IP literals, loopback/private/link-local CIDRs, non-HTTPS, custom ports, userinfo, redirects, unallowed hosts).
7. Rotating key on the same stable resource updates `ciphertext_b64`/`nonce_b64` and increments `key_version` WITHOUT changing `stable_resource_key` or resetting quota ledgers.
8. Disconnecting wipes ciphertext/nonce, blocks new jobs immediately, and cancels pending (`queued`/`deferred`) jobs referencing that `connection_id` for that owner only.
"""
from __future__ import annotations

import base64
import ipaddress
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from app.db.models import AssessmentJob, ByokConnection, OutboxEvent
from app.ids import utc_now, uuid7_str
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

ALLOWED_AZURE_REGIONS: frozenset[str] = frozenset(
    {
        "eastus",
        "eastus2",
        "westus",
        "westus2",
        "westus3",
        "centralus",
        "northcentralus",
        "southcentralus",
        "westeurope",
        "northeurope",
        "uksouth",
        "ukwest",
        "francecentral",
        "germanywestcentral",
        "switzerlandnorth",
        "southeastasia",
        "eastasia",
        "australiaeast",
        "japaneast",
        "japanwest",
        "koreacentral",
        "centralindia",
        "canadacentral",
        "brazilsouth",
    }
)

_RESOURCE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,62}$")


class ByokError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ByokSsrfBlockedError(ByokError):
    pass


class ByokPolicyError(ByokError):
    pass


class ByokOwnershipError(ByokError):
    pass


class ByokTamperError(ByokError):
    pass


class RedactedSecret:
    """Write-only / execution-scoped secret container that NEVER prints plaintext in repr, str, or logs."""

    __slots__ = ("_secret",)

    def __init__(self, secret: str) -> None:
        self._secret = secret

    def reveal_for_outbound_header_only(self) -> str:
        return self._secret

    def __repr__(self) -> str:
        return "RedactedSecret('[REDACTED]')"

    def __str__(self) -> str:
        return "[REDACTED]"


@dataclass(slots=True, frozen=True)
class ByokConnectionSafeView:
    """Sanitized owner/admin view: contains ZERO plaintext or raw ciphertext."""

    connection_id: str
    owner_user_id: str
    provider: str
    stable_resource_key: str
    region: str
    endpoint_host: str
    tier: str
    shared_f0_opt_in: bool
    guaranteed_pa: bool
    masked_key: str
    key_version: int
    status: str
    created_at: datetime
    rotated_at: datetime | None
    disconnected_at: datetime | None
    f0_tier_verified: bool = False
    f0_verification_source: Literal["none", "user_portal_attestation"] = "none"
    provider_entitlement_verified: Literal[False] = False


def decode_master_key_b64(master_key_b64: str | None) -> bytes:
    if not master_key_b64:
        raise ByokPolicyError("byok_master_key_missing", "BYOK_MASTER_KEY_B64 is not configured.")
    try:
        raw = base64.b64decode(master_key_b64.strip(), validate=True)
    except Exception as exc:
        raise ByokPolicyError("byok_master_key_invalid", "BYOK_MASTER_KEY_B64 is not valid base64.") from exc
    if len(raw) != 32:
        raise ByokPolicyError("byok_master_key_invalid", "BYOK_MASTER_KEY_B64 must decode to exactly 32 bytes (AES-256).")
    return raw


CIPHERTEXT_V2_PREFIX = "v2:"


def _build_aad(*, user_id: str, connection_id: str, provider: str, region: str) -> bytes:
    norm_region = region.strip().lower()
    return f"sw-byok-v2|{user_id}|{connection_id}|{provider}|{norm_region}".encode()


def _build_legacy_v1_aad(*, user_id: str, connection_id: str, provider: str) -> bytes:
    return f"sw-byok-v1|{user_id}|{connection_id}|{provider}".encode()


def build_azure_stt_endpoint(*, region: str) -> str:
    """Construct official regional Azure Speech STT/PA base URL without arbitrary URL injection."""
    norm_region = region.strip().lower()
    if norm_region not in ALLOWED_AZURE_REGIONS:
        raise ByokPolicyError("azure_region_not_allowed", f"Azure region '{region}' is not in the allowlist.")
    return f"https://{norm_region}.stt.speech.microsoft.com"


def validate_azure_speech_endpoint(*, endpoint_url: str, region: str) -> str:
    """Strict SSRF-blocking Azure Speech endpoint validator returning canonical allowed hostname."""
    norm_region = region.strip().lower()
    if norm_region not in ALLOWED_AZURE_REGIONS:
        raise ByokPolicyError("azure_region_not_allowed", f"Azure region '{region}' is not in the allowlist.")

    parsed = urlparse(endpoint_url.strip())
    if parsed.scheme.lower() != "https":
        raise ByokSsrfBlockedError("ssrf_non_https_blocked", "BYOK endpoint must use https:// scheme.")
    if parsed.username or parsed.password:
        raise ByokSsrfBlockedError("ssrf_userinfo_blocked", "URL userinfo credentials are forbidden.")
    if parsed.port not in (None, 443):
        raise ByokSsrfBlockedError("ssrf_custom_port_blocked", "Custom ports are forbidden on BYOK endpoints.")
    if parsed.query or parsed.fragment or ".." in (parsed.path or ""):
        raise ByokSsrfBlockedError("ssrf_unsafe_url_parts", "Query strings, fragments, and path traversal are forbidden.")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ByokSsrfBlockedError("ssrf_empty_host", "Endpoint hostname is missing.")

    # Explicitly block IPv4 / IPv6 literals (loopback 127.0.0.1, IMDS 169.254.169.254, RFC1918, ::1, etc.)
    try:
        ip_obj = ipaddress.ip_address(host)
        raise ByokSsrfBlockedError(
            "ssrf_ip_literal_blocked",
            f"IP literal endpoints ({ip_obj}) are strictly forbidden.",
        )
    except ValueError:
        pass

    allowed_hosts = {
        f"{norm_region}.stt.speech.microsoft.com",
        f"{norm_region}.api.cognitive.microsoft.com",
    }
    if host not in allowed_hosts:
        raise ByokSsrfBlockedError(
            "ssrf_host_not_allowlisted",
            f"Host '{host}' does not match official Azure Speech hosts for region '{norm_region}'.",
        )
    return host


def build_stable_azure_resource_key(*, region: str, resource_slug: str) -> str:
    """Build deterministic resource identifier WITHOUT ever hashing the secret API key (`#20 B4`)."""
    norm_region = region.strip().lower()
    slug = resource_slug.strip().lower()
    if norm_region not in ALLOWED_AZURE_REGIONS:
        raise ByokPolicyError("azure_region_not_allowed", f"Azure region '{region}' is not allowlisted.")
    if not _RESOURCE_SLUG_RE.match(slug):
        raise ByokPolicyError("invalid_resource_slug", "Resource identifier must be 2..63 lowercase alphanumeric/hyphen chars.")
    return f"azure_speech:{norm_region}:{slug}"


def _to_safe_view(row: ByokConnection) -> ByokConnectionSafeView:
    return ByokConnectionSafeView(
        connection_id=row.id,
        owner_user_id=row.user_id,
        provider=row.provider,
        stable_resource_key=row.stable_resource_key,
        region=row.region,
        endpoint_host=row.endpoint_host,
        tier=row.tier,
        shared_f0_opt_in=row.shared_f0_opt_in,
        guaranteed_pa=row.guaranteed_pa,
        masked_key="****",
        key_version=row.key_version,
        status=row.status,
        created_at=row.created_at,
        rotated_at=row.rotated_at,
        disconnected_at=row.disconnected_at,
        f0_tier_verified=bool(row.f0_tier_verified),
        f0_verification_source="user_portal_attestation" if row.f0_tier_verified else "none",
        provider_entitlement_verified=False,
    )


class ByokVaultService:
    def __init__(self, *, master_key_bytes: bytes) -> None:
        if len(master_key_bytes) != 32:
            raise ByokPolicyError("byok_master_key_invalid", "Master key must be 32 bytes.")
        self._aesgcm = AESGCM(master_key_bytes)

    def _encrypt(
        self,
        *,
        plaintext_key: str,
        user_id: str,
        connection_id: str,
        provider: str,
        region: str,
    ) -> tuple[str, str]:
        clean = plaintext_key.strip()
        if len(clean) < 16 or len(clean) > 256:
            raise ByokPolicyError("invalid_api_key_length", "BYOK API key length is invalid.")
        nonce = os.urandom(12)
        aad = _build_aad(
            user_id=user_id,
            connection_id=connection_id,
            provider=provider,
            region=region,
        )
        ct = self._aesgcm.encrypt(nonce, clean.encode("utf-8"), aad)
        return (
            f"{CIPHERTEXT_V2_PREFIX}{base64.b64encode(ct).decode('ascii')}",
            base64.b64encode(nonce).decode("ascii"),
        )

    async def store_azure_connection(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        region: str,
        resource_slug: str,
        endpoint_url: str,
        plaintext_api_key: str,
        tier: str = "F0",
        enable_paid_prosody: bool = False,
        shared_f0_opt_in: bool = False,
    ) -> ByokConnectionSafeView:
        if tier.upper() != "F0" or enable_paid_prosody:
            raise ByokPolicyError(
                "paid_s0_prosody_blocked",
                "Paid S0 tier and paid Prosody add-ons are blocked by personal BYOK vault policy (F0 free tier only).",
            )
        norm_region = region.strip().lower()
        host = validate_azure_speech_endpoint(endpoint_url=endpoint_url, region=norm_region)
        stable_key = build_stable_azure_resource_key(region=norm_region, resource_slug=resource_slug)

        existing = (
            await session.execute(
                select(ByokConnection).where(
                    ByokConnection.user_id == user_id,
                    ByokConnection.stable_resource_key == stable_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return await self.rotate_key(
                session,
                connection_id=existing.id,
                acting_user_id=user_id,
                new_plaintext_api_key=plaintext_api_key,
                endpoint_url=endpoint_url,
                shared_f0_opt_in=shared_f0_opt_in,
            )

        conn_id = uuid7_str()
        ct_b64, nonce_b64 = self._encrypt(
            plaintext_key=plaintext_api_key,
            user_id=user_id,
            connection_id=conn_id,
            provider="azure_speech",
            region=norm_region,
        )
        now = utc_now()
        row = ByokConnection(
            id=conn_id,
            user_id=user_id,
            provider="azure_speech",
            stable_resource_key=stable_key,
            region=norm_region,
            endpoint_host=host,
            tier="F0",
            shared_f0_opt_in=shared_f0_opt_in,
            guaranteed_pa=False,  # 5h F0 is NEVER treated as guaranteed Pronunciation Assessment
            ciphertext_b64=ct_b64,
            nonce_b64=nonce_b64,
            key_version=1,
            status="active",
            created_at=now,
            rotated_at=None,
            disconnected_at=None,
        )
        session.add(row)
        await session.flush()
        return _to_safe_view(row)

    async def rotate_key(
        self,
        session: AsyncSession,
        *,
        connection_id: str,
        acting_user_id: str,
        new_plaintext_api_key: str,
        endpoint_url: str | None = None,
        shared_f0_opt_in: bool | None = None,
        f0_portal_verified_ack: bool | None = None,
    ) -> ByokConnectionSafeView:
        """Rotate ciphertext (and optionally update host / revoke `shared_f0_opt_in`) on the same `stable_resource_key` WITHOUT resetting any quota ledger!

        Resets `f0_tier_verified` to `False` whenever key material changes unless `f0_portal_verified_ack=True`
        is explicitly supplied as a renewed user F0 portal attestation (`C20-BYOK-01`).
        """
        row = (
            await session.execute(
                select(ByokConnection).where(
                    ByokConnection.id == connection_id,
                    ByokConnection.user_id == acting_user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ByokOwnershipError("not_found", "BYOK connection not found for current user.")

        if endpoint_url is not None:
            row.endpoint_host = validate_azure_speech_endpoint(endpoint_url=endpoint_url, region=row.region)
        if shared_f0_opt_in is not None:
            row.shared_f0_opt_in = bool(shared_f0_opt_in)

        ct_b64, nonce_b64 = self._encrypt(
            plaintext_key=new_plaintext_api_key,
            user_id=acting_user_id,
            connection_id=row.id,
            provider=row.provider,
            region=row.region,
        )
        now = utc_now()
        row.ciphertext_b64 = ct_b64
        row.nonce_b64 = nonce_b64
        row.key_version += 1
        row.status = "active"
        row.f0_tier_verified = bool(f0_portal_verified_ack)
        row.rotated_at = now
        row.disconnected_at = None
        await session.flush()
        return _to_safe_view(row)

    async def disconnect_connection(
        self,
        session: AsyncSession,
        *,
        connection_id: str,
        acting_user_id: str,
    ) -> tuple[ByokConnectionSafeView, int]:
        """Wipe stored ciphertext, mark disconnected, and cleanly cancel pending owner jobs using `connection_id`."""
        row = (
            await session.execute(
                select(ByokConnection).where(
                    ByokConnection.id == connection_id,
                    ByokConnection.user_id == acting_user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ByokOwnershipError("not_found", "BYOK connection not found for current user.")

        now = utc_now()
        row.ciphertext_b64 = None
        row.nonce_b64 = None
        row.status = "disconnected"
        row.disconnected_at = now

        # Atomically cancel ONLY jobs currently in ('queued', 'deferred') and stamp OutboxEvent ONLY for
        # those exact jobs returned by RETURNING id (never stamping concurrently claimed 'processing' jobs — C13-BE-04).
        # C20-A-01: Keep pipeline_stage & speaking substages coherently terminal on cancellation.
        upd = (
            update(AssessmentJob)
            .where(
                AssessmentJob.user_id == acting_user_id,
                AssessmentJob.byok_connection_id == connection_id,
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
                reason_code="byok_disconnected",
                retry_after_seconds=None,
                next_attempt_at=None,
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
            )
            .returning(AssessmentJob.id)
            .execution_options(synchronize_session=False)
        )
        actually_cancelled_ids = [str(jid) for jid in (await session.execute(upd)).scalars().all()]
        cancelled_jobs = len(actually_cancelled_ids)
        if actually_cancelled_ids:
            await session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.job_id.in_(actually_cancelled_ids),
                    OutboxEvent.dispatched_at.is_(None),
                )
                .values(dispatched_at=now)
                .execution_options(synchronize_session=False)
            )
        await session.flush()
        return _to_safe_view(row), cancelled_jobs

    async def upgrade_legacy_connection_to_v2(
        self,
        session: AsyncSession,
        *,
        connection_id: str,
        acting_user_id: str,
    ) -> ByokConnectionSafeView:
        """Deterministically upgrade a verified legacy `sw-byok-v1` connection ciphertext to `v2:` region-bound AAD
        in place without changing `stable_resource_key`, `key_version`, or quota ledgers (`C13-BE-04`).
        """
        row = (
            await session.execute(
                select(ByokConnection).where(
                    ByokConnection.id == connection_id,
                    ByokConnection.user_id == acting_user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ByokOwnershipError("not_found", "BYOK connection not found for current user.")
        if row.ciphertext_b64 and row.ciphertext_b64.startswith(CIPHERTEXT_V2_PREFIX):
            return _to_safe_view(row)
        secret = await self.decrypt_for_owner_execution(
            session,
            connection_id=connection_id,
            job_owner_user_id=acting_user_id,
        )
        ct_b64, nonce_b64 = self._encrypt(
            plaintext_key=secret.reveal_for_outbound_header_only(),
            user_id=acting_user_id,
            connection_id=row.id,
            provider=row.provider,
            region=row.region,
        )
        row.ciphertext_b64 = ct_b64
        row.nonce_b64 = nonce_b64
        await session.flush()
        return _to_safe_view(row)

    async def get_safe_metadata_view(
        self,
        session: AsyncSession,
        *,
        connection_id: str,
        viewer_user_id: str,
        viewer_role: str = "user",
    ) -> ByokConnectionSafeView:
        """Return sanitized metadata ONLY (never plaintext/ciphertext, even for `admin`!)."""
        stmt = select(ByokConnection).where(ByokConnection.id == connection_id)
        if viewer_role != "admin":
            stmt = stmt.where(ByokConnection.user_id == viewer_user_id)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise ByokOwnershipError("not_found", "BYOK connection not found.")
        return _to_safe_view(row)

    async def decrypt_for_owner_execution(
        self,
        session: AsyncSession,
        *,
        connection_id: str,
        job_owner_user_id: str,
    ) -> RedactedSecret:
        """Decrypt BYOK key ONLY when executing a job owned by the exact connection owner (`no key borrowing`)."""
        row = (
            await session.execute(select(ByokConnection).where(ByokConnection.id == connection_id))
        ).scalar_one_or_none()
        if row is None:
            raise ByokOwnershipError("not_found", "Referenced BYOK connection does not exist.")
        if row.user_id != job_owner_user_id:
            raise ByokOwnershipError(
                "cross_user_key_borrowing_forbidden",
                "Personal BYOK key may only score its owner's submissions (key borrowing forbidden).",
            )
        if row.status != "active" or not row.ciphertext_b64 or not row.nonce_b64:
            raise ByokPolicyError("byok_connection_disconnected", "BYOK connection is disconnected.")

        # Re-validate region + endpoint_host against allowlist and verify versioned AEAD tag (`C13-BE-04`)
        norm_region = (row.region or "").strip().lower()
        if not norm_region or norm_region not in ALLOWED_AZURE_REGIONS:
            raise ByokPolicyError(
                "byok_reconnect_required",
                "BYOK connection lacks an allowlisted region; rotate/reconnect key (row and quota preserved).",
            )
        validate_azure_speech_endpoint(
            endpoint_url=f"https://{row.endpoint_host}",
            region=norm_region,
        )

        raw_ct_field = row.ciphertext_b64
        if raw_ct_field.startswith(CIPHERTEXT_V2_PREFIX):
            ct_b64_payload = raw_ct_field[len(CIPHERTEXT_V2_PREFIX) :]
            aad = _build_aad(
                user_id=job_owner_user_id,
                connection_id=row.id,
                provider=row.provider,
                region=norm_region,
            )
        elif ":" in raw_ct_field:
            # Unknown ciphertext envelope version: preserve row & quota and demand explicit reconnect
            raise ByokPolicyError(
                "byok_reconnect_required",
                "Unsupported BYOK ciphertext envelope version; rotate/reconnect key (row and quota preserved).",
            )
        else:
            # Legacy unprefixed base-5612d57 (`sw-byok-v1`) record: verify region matches stable_resource_key
            # (never brute-forcing multiple AADs; requiring reconnect if metadata is unverifiable/mismatched).
            expected_prefix = f"{row.provider}:{norm_region}:"
            if not (row.stable_resource_key or "").startswith(expected_prefix):
                raise ByokPolicyError(
                    "byok_reconnect_required",
                    "Legacy v1 BYOK connection region does not match stable_resource_key; rotate/reconnect key to bind v2 AAD (row and quota preserved).",
                )
            ct_b64_payload = raw_ct_field
            aad = _build_legacy_v1_aad(
                user_id=job_owner_user_id,
                connection_id=row.id,
                provider=row.provider,
            )

        try:
            ct = base64.b64decode(ct_b64_payload, validate=True)
            nonce = base64.b64decode(row.nonce_b64, validate=True)
            pt_bytes = self._aesgcm.decrypt(nonce, ct, aad)
        except (InvalidTag, ValueError) as exc:
            raise ByokTamperError("byok_aead_verification_failed", "AEAD authentication tag check failed.") from exc

        return RedactedSecret(pt_bytes.decode("utf-8"))
