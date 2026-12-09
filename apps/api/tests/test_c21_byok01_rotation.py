"""Campaign 21-LQ T10 (`C20-BYOK-01` P1) tests for Azure Speech BYOK key rotation F0 attestation safety.

Verifies:
1. Rotating key material when `f0_portal_verified_ack` is omitted MUST reset `f0_tier_verified=False`
   and clear stale `ready_when_consented` readiness (`blocked_unverified_f0_tier`), both via HTTP
   `POST /api/v2/byok/connections/{id}/rotate` and direct `ByokVaultService.rotate_key(...)`.
2. Rotating WITH explicit renewed `f0_portal_verified_ack=True` re-enables user-attested readiness
   while explicitly distinguishing user F0 portal attestation (`f0_verification_source="user_portal_attestation"`,
   `provider_entitlement_verified=False`, `guaranteed_pa=False`, `outbound_performed=False`) from
   provider-verified entitlement.
3. Same-resource `stable_resource_key`, prior consumed `speech_pa_audio` quota (e.g. 3s), owner, and
   region binding stay preserved across rotations; cross-owner (BOLA) and SSRF/region-mismatch
   rotations are rejected without mutating the connection.
"""
from __future__ import annotations

import base64
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import ByokConnection, QuotaLedger
from app.ids import utc_now
from app.main import create_app
from sqlalchemy import select

from services.byok.vault import ByokVaultService

SYNTH_MASTER_KEY_B64 = base64.b64encode(b"c21-t10-byok-master-key-32bytes!").decode("ascii")


@pytest.fixture(autouse=True)
def _block_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_connect = socket.socket.connect
    orig_socketpair = socket.socketpair
    allow_self_pipe = False

    def _safe_socketpair(*args: Any, **kwargs: Any) -> Any:
        nonlocal allow_self_pipe
        allow_self_pipe = True
        try:
            return orig_socketpair(*args, **kwargs)
        finally:
            allow_self_pipe = False

    def _deny_connect(self: socket.socket, address: Any) -> Any:
        if allow_self_pipe:
            return orig_connect(self, address)
        raise AssertionError(f"External sockets are forbidden in T10 tests (attempted {address!r}).")

    def _deny_create_connection(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"External sockets are forbidden in T10 tests (attempted {args!r}).")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


async def _setup_byok_app(tmp_path: Path, name: str) -> tuple[Any, dict[str, dict[str, Any]]]:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        BYOK_MASTER_KEY_B64=SYNTH_MASTER_KEY_B64,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app = create_app(cfg)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    return app, accounts


async def _connect_and_verify_with_quota(
    app: Any,
    client: httpx.AsyncClient,
    *,
    csrf: str,
    user_id: str,
    initial_key: str,
    consumed_seconds: int = 3,
) -> dict[str, Any]:
    r_conn = await client.post(
        "/api/v2/byok/connections",
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": "t10-connect-1"},
        json={
            "region": "southeastasia",
            "resource_slug": "sw-synth-f0-res",
            "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
            "api_key": initial_key,
            "tier": "F0",
            "enable_paid_prosody": False,
            "shared_f0_opt_in": False,
            "f0_portal_verified_ack": False,
            "consent_cloud_audio": True,
        },
    )
    assert r_conn.status_code == 201, r_conn.text
    conn = r_conn.json()
    assert conn["f0_tier_verified"] is False
    assert conn["outbound_gate_status"] == "blocked_unverified_f0_tier"

    r_ver = await client.post(
        f"/api/v2/byok/connections/{conn['connection_id']}/verify",
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": "t10-verify-1"},
        json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
    )
    assert r_ver.status_code == 200, r_ver.text
    ver = r_ver.json()
    assert ver["outbound_performed"] is False
    assert ver["f0_tier_verified"] is True
    assert ver["outbound_gate_status"] == "ready_when_consented"

    now = utc_now()
    async with app.state.session_factory() as db, db.begin():
        db.add(
            QuotaLedger(
                user_id=user_id,
                modality_meter="speech_pa_audio",
                stable_resource_key=conn["stable_resource_key"],
                period_bucket=now.strftime("%Y-%m"),
                budget_limit=18_000,
                app_observed_usage=consumed_seconds,
                reserved_usage=0,
                unknown_reconcile_usage=0,
                provider_reported_usage=2,
                active_in_flight=0,
                max_concurrent=1,
                updated_at=now,
            )
        )

    before = (await client.get(f"/api/v2/byok/connections/{conn['connection_id']}")).json()
    assert before["f0_tier_verified"] is True
    assert before["outbound_gate_status"] == "ready_when_consented"
    assert before["quota"]["observed_seconds"] == consumed_seconds
    return before


@pytest.mark.integration
async def test_c21_byok01_rotate_without_f0_ack_resets_readiness_and_preserves_quota_and_binding(
    tmp_path: Path,
) -> None:
    app, accounts = await _setup_byok_app(tmp_path, "c21_byok01_reset.db")
    u1 = accounts["learner1@example.invalid"]
    key_1 = "synthetic-azure-key-v1-00000001"
    key_2 = "synthetic-azure-key-v2-00000002"
    key_3 = "synthetic-azure-key-v3-00000003"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf = await _login_v2(client, u1["email"], u1["password"])
            before = await _connect_and_verify_with_quota(
                app,
                client,
                csrf=csrf,
                user_id=u1["user_id"],
                initial_key=key_1,
                consumed_seconds=3,
            )
            conn_id = before["connection_id"]

            # Rotate key material WITHOUT f0_portal_verified_ack -> MUST clear stale F0 readiness
            r_rot = await client.post(
                f"/api/v2/byok/connections/{conn_id}/rotate",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "t10-rotate-no-ack"},
                json={"api_key": key_2},
            )
            assert r_rot.status_code == 200, r_rot.text
            assert key_2 not in r_rot.text
            rotated = r_rot.json()

            assert rotated["connection_id"] == conn_id
            assert rotated["owner_user_id"] == before["owner_user_id"]
            assert rotated["region"] == before["region"] == "southeastasia"
            assert rotated["stable_resource_key"] == before["stable_resource_key"]
            assert rotated["key_version"] == 2
            assert rotated["masked_key"] == "****"
            assert rotated["quota"]["observed_seconds"] == 3
            assert rotated["f0_tier_verified"] is False
            assert rotated["outbound_gate_status"] == "blocked_unverified_f0_tier"

            # Subsequent GET reflects persisted reset state
            after_get = (await client.get(f"/api/v2/byok/connections/{conn_id}")).json()
            assert after_get["f0_tier_verified"] is False
            assert after_get["outbound_gate_status"] == "blocked_unverified_f0_tier"
            assert after_get["quota"]["observed_seconds"] == 3

            # Direct vault.rotate_key(...) after re-verifying ALSO resets f0_tier_verified when ack omitted
            vault = ByokVaultService(master_key_bytes=base64.b64decode(SYNTH_MASTER_KEY_B64))
            async with app.state.session_factory() as db, db.begin():
                row = (
                    await db.execute(select(ByokConnection).where(ByokConnection.id == conn_id))
                ).scalar_one()
                row.f0_tier_verified = True
                await db.flush()

                view = await vault.rotate_key(
                    db,
                    connection_id=conn_id,
                    acting_user_id=u1["user_id"],
                    new_plaintext_api_key=key_3,
                )
                assert view.key_version == 3
                assert view.stable_resource_key == before["stable_resource_key"]
                assert view.f0_tier_verified is False
                assert view.f0_verification_source == "none"
                assert view.provider_entitlement_verified is False

                reloaded = (
                    await db.execute(select(ByokConnection).where(ByokConnection.id == conn_id))
                ).scalar_one()
                assert reloaded.f0_tier_verified is False
                decrypted = await vault.decrypt_for_owner_execution(
                    db,
                    connection_id=conn_id,
                    job_owner_user_id=u1["user_id"],
                )
                assert decrypted.reveal_for_outbound_header_only() == key_3
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_byok01_rotate_with_renewed_f0_ack_distinguishes_user_attestation_from_provider_entitlement(
    tmp_path: Path,
) -> None:
    app, accounts = await _setup_byok_app(tmp_path, "c21_byok01_reack.db")
    u1 = accounts["learner1@example.invalid"]
    key_1 = "synthetic-azure-key-reack-v1-0001"
    key_2 = "synthetic-azure-key-reack-v2-0002"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf = await _login_v2(client, u1["email"], u1["password"])
            before = await _connect_and_verify_with_quota(
                app,
                client,
                csrf=csrf,
                user_id=u1["user_id"],
                initial_key=key_1,
                consumed_seconds=3,
            )
            conn_id = before["connection_id"]

            r_rot = await client.post(
                f"/api/v2/byok/connections/{conn_id}/rotate",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "t10-rotate-with-reack"},
                json={"api_key": key_2, "f0_portal_verified_ack": True},
            )
            assert r_rot.status_code == 200, r_rot.text
            rotated = r_rot.json()
            assert rotated["key_version"] == 2
            assert rotated["f0_tier_verified"] is True
            assert rotated["outbound_gate_status"] == "ready_when_consented"
            assert rotated["guaranteed_pa"] is False
            assert rotated["stable_resource_key"] == before["stable_resource_key"]
            assert rotated["quota"]["observed_seconds"] == 3

            # Safe domain view distinguishes user portal attestation from provider-verified entitlement
            vault = ByokVaultService(master_key_bytes=base64.b64decode(SYNTH_MASTER_KEY_B64))
            async with app.state.session_factory() as db:
                safe_view = await vault.get_safe_metadata_view(
                    db,
                    connection_id=conn_id,
                    viewer_user_id=u1["user_id"],
                )
                assert safe_view.f0_tier_verified is True
                assert safe_view.f0_verification_source == "user_portal_attestation"
                assert safe_view.provider_entitlement_verified is False

            # Dry-run verify confirms 0 outbound calls and explicit user-attestation vs provider-SKU hint
            r_ver = await client.post(
                f"/api/v2/byok/connections/{conn_id}/verify",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "t10-verify-after-reack"},
                json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
            )
            assert r_ver.status_code == 200, r_ver.text
            ver_body = r_ver.json()
            assert ver_body["outbound_performed"] is False
            assert ver_body["f0_tier_verified"] is True
            hint_lower = ver_body["portal_verification_hint"].lower()
            assert "attestation" in hint_lower or "do not self-certify" in hint_lower
            assert "provider" in hint_lower or "azure" in hint_lower
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_byok01_cross_owner_and_invalid_endpoint_rotation_rejected_without_mutation(
    tmp_path: Path,
) -> None:
    app, accounts = await _setup_byok_app(tmp_path, "c21_byok01_bola.db")
    u1 = accounts["learner1@example.invalid"]
    u2 = accounts["learner2@example.invalid"]
    key_1 = "synthetic-azure-key-owner1-v1-001"
    key_attacker = "synthetic-azure-key-owner2-evil01"
    try:
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c1,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c2,
        ):
            csrf1 = await _login_v2(c1, u1["email"], u1["password"])
            csrf2 = await _login_v2(c2, u2["email"], u2["password"])

            before = await _connect_and_verify_with_quota(
                app,
                c1,
                csrf=csrf1,
                user_id=u1["user_id"],
                initial_key=key_1,
                consumed_seconds=3,
            )
            conn_id = before["connection_id"]

            # Cross-owner BOLA rotation MUST return 404 and leave owner's connection untouched
            r_bola = await c2.post(
                f"/api/v2/byok/connections/{conn_id}/rotate",
                headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "t10-bola-rot-1"},
                json={"api_key": key_attacker, "f0_portal_verified_ack": True},
            )
            assert r_bola.status_code == 404, r_bola.text

            # SSRF / wrong-region rotation by owner MUST return 422 without mutating connection
            r_ssrf = await c1.post(
                f"/api/v2/byok/connections/{conn_id}/rotate",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "t10-ssrf-rot-1"},
                json={
                    "api_key": "synthetic-azure-key-validlen-9999",
                    "endpoint_url": "https://westus.stt.speech.microsoft.com",
                    "f0_portal_verified_ack": True,
                },
            )
            assert r_ssrf.status_code == 422, r_ssrf.text

            # Owner's connection state, version, region, quota, and plaintext key remain completely unchanged
            after = (await c1.get(f"/api/v2/byok/connections/{conn_id}")).json()
            assert after["key_version"] == 1
            assert after["f0_tier_verified"] is True
            assert after["outbound_gate_status"] == "ready_when_consented"
            assert after["region"] == "southeastasia"
            assert after["stable_resource_key"] == before["stable_resource_key"]
            assert after["quota"]["observed_seconds"] == 3

            vault = ByokVaultService(master_key_bytes=base64.b64decode(SYNTH_MASTER_KEY_B64))
            async with app.state.session_factory() as db:
                decrypted = await vault.decrypt_for_owner_execution(
                    db,
                    connection_id=conn_id,
                    job_owner_user_id=u1["user_id"],
                )
                assert decrypted.reveal_for_outbound_header_only() == key_1
    finally:
        await app.state.engine.dispose()
