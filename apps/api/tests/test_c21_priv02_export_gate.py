"""Campaign 21-LQ T17 (`C20-PRIV-02` P2) tests for metadata-only privacy export gating.

Verifies:
1. `/api/v2/capabilities` explicitly declares `privacy.self_service` as metadata-only export and
   exposes `privacy.media_archive_export` as `status="unavailable"` (`full_media_archive_unsupported`).
2. `POST /api/v2/privacy/export` returns a frozen-schema-valid `PrivacyExportV2Response` with explicit
   metadata-only headers (`X-Privacy-Export-Scope: metadata_only`, `X-Privacy-Includes-Media: false`,
   `X-Privacy-Full-Media-Archive-Supported: false`) and persists `PrivacyReceipt.details_json` with
   `export_scope="metadata_only"`, `includes_uploaded_media=False`, `full_media_archive_supported=False`,
   and accurate `excluded_visual_assets_count` / `excluded_audio_artifacts_count` when the owner has
   uploaded visuals/audio.
3. Explicitly requesting full media archive export (`?include_media=true` or JSON body requesting
   `include_media=true` / `export_scope="full_media"`) fails closed with HTTP 422
   `media_archive_export_unsupported` and creates zero export receipts.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import PrivacyReceipt
from app.main import create_app
from app.security import sha256_hex
from sqlalchemy import select

from services.storage.image_guards import synthesize_minimal_png


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


def _minimal_wav_bytes() -> bytes:
    num_frames = 16000
    pcm = b"\x01\x00" * num_frames
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(pcm),
        )
        + pcm
    )


def _validate_frozen_v2_privacy_export(body: dict[str, Any]) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    spec = json.loads((repo_root / "packages" / "contracts" / "v2" / "openapi.json").read_text(encoding="utf-8"))
    schema = {
        "$ref": "#/components/schemas/PrivacyExportV2Response",
        "components": spec["components"],
    }
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(validator.iter_errors(body), key=lambda e: list(e.path))
    assert not errors, f"Frozen PrivacyExportV2Response schema errors: {[e.message for e in errors]}"


@pytest.mark.integration
async def test_c21_priv02_capabilities_and_export_explicitly_gate_metadata_only_and_refuse_full_media_archive(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c21_priv02.db').as_posix()}"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ENABLE_PRIVACY_SELF_SERVICE=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # 1. Capabilities explicitly declare metadata-only scope & unavailable media archive export
            caps = (await client.get("/api/v2/capabilities")).json()
            feat_map = {f["id"]: f for f in caps["features"]}
            assert "privacy.self_service" in feat_map
            assert "metadata_only" in feat_map["privacy.self_service"]["reason"].lower()

            assert "privacy.media_archive_export" in feat_map
            media_cap = feat_map["privacy.media_archive_export"]
            assert media_cap["status"] == "unavailable"
            assert "metadata_only" in media_cap["reason"].lower()
            assert "full_media_archive_supported=false" in media_cap["reason"].lower()

            csrf = await _login_v2(client, u1["email"], u1["password"])

            # Upload 1 owned visual asset & 1 owned audio artifact
            vis_res = await client.post(
                "/api/v2/writing/visual-assets",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-vis-1"},
                files={"file": ("chart.png", synthesize_minimal_png(64, 48), "image/png")},
                data={"metadata": json.dumps({"stimulus_kind": "bar_chart"})},
            )
            assert vis_res.status_code == 201, vis_res.text

            aud_res = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-aud-1"},
                files={"file": ("part1.wav", _minimal_wav_bytes(), "audio/wav")},
                data={"part": "part1", "source_recording": "synthetic_fixture"},
            )
            assert aud_res.status_code == 201, aud_res.text

            # 2. Explicitly requesting full media archive export via query or JSON body MUST fail closed (422)
            r_query_refuse = await client.post(
                "/api/v2/privacy/export?include_media=true",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-refuse-q"},
            )
            assert r_query_refuse.status_code == 422, r_query_refuse.text
            assert r_query_refuse.json()["error"]["code"] == "media_archive_export_unsupported"

            r_body_refuse = await client.post(
                "/api/v2/privacy/export",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-refuse-b"},
                json={"include_media": True, "export_scope": "full_media"},
            )
            assert r_body_refuse.status_code == 422, r_body_refuse.text
            assert r_body_refuse.json()["error"]["code"] == "media_archive_export_unsupported"

            # Verify zero export receipts were persisted on refused calls
            async with app.state.session_factory() as db:
                refused_receipts = (
                    await db.execute(
                        select(PrivacyReceipt).where(
                            PrivacyReceipt.user_id_sha256 == sha256_hex(u1["user_id"]),
                            PrivacyReceipt.receipt_kind == "export",
                        )
                    )
                ).scalars().all()
                assert refused_receipts == []

            # 3. Normal metadata-only export succeeds (200), matches frozen v2 schema, and declares headers + receipt scope
            r_exp = await client.post(
                "/api/v2/privacy/export",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-exp-1"},
            )
            assert r_exp.status_code == 200, r_exp.text
            assert r_exp.headers.get("x-privacy-export-scope") == "metadata_only"
            assert r_exp.headers.get("x-privacy-includes-media") == "false"
            assert r_exp.headers.get("x-privacy-full-media-archive-supported") == "false"

            exp_body = r_exp.json()
            _validate_frozen_v2_privacy_export(exp_body)

            # Idempotent replay preserves explicit metadata-only headers
            r_exp_replay = await client.post(
                "/api/v2/privacy/export",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "priv02-exp-1"},
            )
            assert r_exp_replay.status_code == 200
            assert r_exp_replay.headers.get("x-privacy-export-scope") == "metadata_only"
            assert r_exp_replay.headers.get("x-privacy-includes-media") == "false"
            assert r_exp_replay.headers.get("x-privacy-full-media-archive-supported") == "false"

            # Persisted PrivacyReceipt explicitly records metadata_only scope & excluded owned media counts
            async with app.state.session_factory() as db:
                receipt = (
                    await db.execute(
                        select(PrivacyReceipt).where(PrivacyReceipt.id == exp_body["export_receipt_id"])
                    )
                ).scalar_one()
                details = json.loads(receipt.details_json)
                assert details["export_scope"] == "metadata_only"
                assert details["includes_uploaded_media"] is False
                assert details["full_media_archive_supported"] is False
                assert details["excluded_visual_assets_count"] == 1
                assert details["excluded_audio_artifacts_count"] == 1
    finally:
        await app.state.engine.dispose()
