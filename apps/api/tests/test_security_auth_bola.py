"""Security tests: invitation-only auth, logout revocation, CSRF, CORS/Origin, BOLA, body-size cap, rate limits, storage guards, and log redaction."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.db.base import Base
from app.logging_utils import RedactingLogFilter, sanitize_mapping
from app.main import create_app
from services.storage.guards import (
    StorageGuardError,
    resolve_safe_private_path,
    verify_audio_magic_bytes,
)
from services.worker.runner import AssessmentWorker
from tests.conftest import authenticate_client


@pytest.mark.security
async def test_csrf_cookie_flags_and_logout_revocation(test_env: dict[str, Any]) -> None:
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Login without CSRF header -> 403 csrf_invalid
        no_csrf = await client.post(
            "/api/v1/auth/login",
            json={"email": u1["email"], "password": u1["password"]},
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "csrf_invalid"

        # 2. Proper CSRF bootstrap + login -> check HttpOnly & SameSite=lax
        csrf_res = await client.get("/api/v1/auth/csrf")
        pre_token = csrf_res.json()["csrf_token"]
        login_res = await client.post(
            "/api/v1/auth/login",
            headers={"X-CSRF-Token": pre_token},
            json={"email": u1["email"], "password": u1["password"], "invitation_code": u1["invitation_code"]},
        )
        assert login_res.status_code == 200
        set_cookie_hdr = "; ".join(login_res.headers.get_list("set-cookie")).lower()
        assert "httponly" in set_cookie_hdr
        assert "samesite=lax" in set_cookie_hdr
        csrf_token = login_res.json()["csrf_token"]
        saved_session_cookie = client.cookies.get("sw_session")
        assert saved_session_cookie

        # 3. Mutating POST without X-CSRF-Token -> 403 csrf_invalid
        sub_no_csrf = await client.post(
            "/api/v1/submissions",
            headers={"Idempotency-Key": "idem-no-csrf"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Test prompt.",
                "answer": "[synthetic_input; not an accuracy measurement] Test answer.",
                "consent": {"cloud_text": False},
            },
        )
        assert sub_no_csrf.status_code == 403
        assert sub_no_csrf.json()["error"]["code"] == "csrf_invalid"

        # 4. Disallowed Origin -> 403 origin_not_allowed
        bad_origin = await client.post(
            "/api/v1/submissions",
            headers={
                "X-CSRF-Token": csrf_token,
                "Idempotency-Key": "idem-bad-origin",
                "Origin": "https://evil.attacker.invalid",
            },
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Test prompt.",
                "answer": "[synthetic_input; not an accuracy measurement] Test answer.",
                "consent": {"cloud_text": False},
            },
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error"]["code"] == "origin_not_allowed"

        # 5. Logout revokes session server-side; replaying old cookie fails with 401
        logout_res = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
        assert logout_res.status_code == 200

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as replay_client:
            replay_client.cookies.set("sw_session", saved_session_cookie)
            me_res = await replay_client.get("/api/v1/auth/me")
            assert me_res.status_code == 401
            assert me_res.json()["error"]["code"] == "unauthenticated"


@pytest.mark.security
async def test_bola_cross_user_isolation_and_admin_dispute_audit(test_env: dict[str, Any]) -> None:
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    u2 = test_env["accounts"]["learner2@example.invalid"]
    admin = test_env["accounts"]["admin@example.invalid"]

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c1,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c2,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_admin,
    ):
        csrf1 = await authenticate_client(c1, u1["email"], u1["password"])
        csrf2 = await authenticate_client(c2, u2["email"], u2["password"])
        await authenticate_client(c_admin, admin["email"], admin["password"])

        sub_res = await c1.post(
            "/api/v1/submissions",
            headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "bola-sub-1"},
            json={
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": "[synthetic_input; not an accuracy measurement] Public transit vs highways.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit lowers urban congestion effectively.",
                "consent": {"cloud_text": False},
            },
        )
        assert sub_res.status_code == 201
        sub_id = sub_res.json()["submission_id"]

        # Learner 2 cannot enqueue assessment on Learner 1's submission -> 404 not_found
        bola_ass = await c2.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "bola-steal-sub"},
            json={"submission_id": sub_id},
        )
        assert bola_ass.status_code == 404
        assert bola_ass.json()["error"]["code"] == "not_found"

        # Learner 1 enqueues and worker materializes
        ass_res = await c1.post(
            "/api/v1/assessments",
            headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "bola-ass-1"},
            json={"submission_id": sub_id},
        )
        assert ass_res.status_code == 202
        ass_id = ass_res.json()["assessment_id"]
        job_id = ass_res.json()["job_id"]

        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=app.state.examiner_resolver,
            retriever=app.state.retriever,
        )
        step = await worker.process_one(target_job_id=job_id)
        assert step.processed and step.final_state == "succeeded"

        # Learner 2 cannot read Learner 1's job, assessment, or file/read disputes -> all 404
        assert (await c2.get(f"/api/v1/jobs/{job_id}")).status_code == 404
        assert (await c2.get(f"/api/v1/assessments/{ass_id}")).status_code == 404
        assert (
            await c2.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "bola-disp"},
                json={
                    "reason": "unauthorized_probe",
                    "description": "[synthetic_input; not an accuracy measurement] BOLA probe.",
                    "reference_kind": "self_report",
                },
            )
        ).status_code == 404

        # Learner 1 files dispute; Learner 1 and Admin can inspect sanitized metadata, Learner 2 gets 404
        d_res = await c1.post(
            f"/api/v1/assessments/{ass_id}/disputes",
            headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "u1-disp-1"},
            json={
                "criterion": "TR",
                "reason": "prior_band_check",
                "description": "[synthetic_input; not an accuracy measurement] Prior band check.",
                "reference_kind": "self_report",
                "reported_band": 7.5,
            },
        )
        assert d_res.status_code == 201
        assert (await c2.get(f"/api/v1/assessments/{ass_id}/disputes")).status_code == 404
        admin_list = await c_admin.get(f"/api/v1/assessments/{ass_id}/disputes")
        assert admin_list.status_code == 200
        assert len(admin_list.json()["items"]) == 1


@pytest.mark.security
async def test_max_body_size_and_rate_limit_retry_after(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'limits.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        MAX_BODY_SIZE_BYTES=2048,
        RATE_LIMIT_RPM=3,
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Oversized body rejected before JSON route handler
        huge = "x" * 5000
        too_big = await client.post("/api/v1/auth/login", content=huge.encode("utf-8"))
        assert too_big.status_code == 422
        assert too_big.json()["error"]["code"] == "payload_too_large"

        # Rate limiter triggers 429 with Retry-After integer header on 4th call
        for _ in range(3):
            r = await client.get("/api/v1/capabilities")
            assert r.status_code == 200
        throttled = await client.get("/api/v1/capabilities")
        assert throttled.status_code == 429
        assert int(throttled.headers["Retry-After"]) >= 1
        assert throttled.json()["error"]["code"] == "rate_limited"
        assert throttled.json()["error"]["retryable"] is True

    await app.state.engine.dispose()


@pytest.mark.security
def test_storage_path_and_audio_magic_byte_guards_and_log_redaction(tmp_path: Path) -> None:
    root = tmp_path / "priv"
    root.mkdir()
    safe = resolve_safe_private_path(root, "01939b10-4a00-7000-8000-000000000001.wav")
    assert safe.parent == root.resolve()

    for bad_key in ("../.env", "..\\secrets.txt", "/etc/passwd", "sub/nested.wav", ".hidden"):
        with pytest.raises(StorageGuardError):
            resolve_safe_private_path(root, bad_key)

    valid_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    assert verify_audio_magic_bytes(valid_wav, "audio/wav") == "audio/wav"

    # Reject Windows PE executable disguised as audio/wav
    with pytest.raises(StorageGuardError) as exc_pe:
        verify_audio_magic_bytes(b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff", "audio/wav")
    assert exc_pe.value.code == "malicious_media_signature"

    # Reject HTML/script polyglot
    with pytest.raises(StorageGuardError) as exc_html:
        verify_audio_magic_bytes(b"<script>alert(1)</script>padding", "audio/mpeg")
    assert exc_html.value.code == "malicious_media_signature"

    # Reject mismatched MIME claim vs actual container
    with pytest.raises(StorageGuardError) as exc_mis:
        verify_audio_magic_bytes(b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00", "audio/wav")
    assert exc_mis.value.code == "mime_magic_mismatch"

    # Verify sensitive field & token redaction in logging helper
    sanitized = sanitize_mapping(
        {
            "request_id": "req_123",
            "answer": "Learner private essay text",
            "prompt": "Task prompt",
            "password": "secret",
            "x-provider-api-key": "gsk_1234567890abcdef",
            "note": "Header Authorization: Bearer gsk_1234567890abcdef and sw_session=tok123",
        }
    )
    assert sanitized["answer"] == "[REDACTED]"
    assert sanitized["prompt"] == "[REDACTED]"
    assert sanitized["password"] == "[REDACTED]"
    assert sanitized["x-provider-api-key"] == "[REDACTED]"
    assert "gsk_" not in sanitized["note"]
    assert "tok123" not in sanitized["note"]

    rec = logging.LogRecord("test", logging.INFO, __file__, 1, "Key AIzaSyA12345678901234567890 leaked", (), None)
    assert RedactingLogFilter().filter(rec) is True
    assert "AIzaSyA" not in rec.getMessage()
