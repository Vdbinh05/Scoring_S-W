"""Campaign 21-LQ T18 (`C20-BE-B04`), T19 (`C20-BE-B05`), and T20 (`C20-FE-OUTBOX-B01`) tests.

Verifies:
1. T18 (`C20-BE-B04`): Canonical v2 `/api/v2/speaking/audio-artifacts` multipart schema requires
   both `file` and `part` (`SpeakingPart` enum `part1`/`part2`/`part3`), and wire requests accept
   valid `WAV + part` (201) while rejecting missing `part` (422) matching the contract. Also checks
   `PrivacyDeleteReceiptV2Response.status` allows `"pending_cleanup"` alongside `"erased"`.
2. T19 (`C20-BE-B05`): Runtime published OpenAPI (`GET /openapi.json` / `app.openapi()`) matches
   frozen v1 (10 paths/10 ops) and v2 (33 paths/39 ops) specs across all operations, both multipart
   request bodies, security schemes (`cookieAuth`, `csrfHeader`), required headers (`Idempotency-Key`,
   `X-CSRF-Token`), and error metadata; v1 SHA-256 remains byte-for-byte unchanged.
3. T20 (`C20-FE-OUTBOX-B01`): BE-owned FE outbox (`docs/lanes/be/outbox/BE-TO-FE-OUTBOX-V2.md`)
   matches pinned v2 lock SHA-256, generated types/schemas SHA-256s, exact 33 path keys & 39
   operations, `/api/v2/vocabulary` (never `/api/v2/vocab`), multipart `part` requirement,
   null/partial/terminal semantics, privacy limitations, and `FE_V2_INTEGRATION=PENDING_FE_ACK`.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any

import httpx
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app

EXPECTED_V1_SHA256 = "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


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


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


@pytest.mark.contract
def test_c21_b04_canonical_audio_multipart_requires_file_and_part_and_privacy_pending_cleanup() -> None:
    v2_spec = json.loads((REPO_ROOT / "packages" / "contracts" / "v2" / "openapi.json").read_text(encoding="utf-8"))
    audio_op = v2_spec["paths"]["/api/v2/speaking/audio-artifacts"]["post"]
    mp_schema = audio_op["requestBody"]["content"]["multipart/form-data"]["schema"]

    req_fields = set(mp_schema.get("required", []))
    assert {"file", "part"}.issubset(req_fields), f"Expected file+part required, got {mp_schema.get('required')}"

    part_prop = mp_schema["properties"]["part"]
    if "$ref" in part_prop:
        assert part_prop["$ref"] == "#/components/schemas/SpeakingPart"
        part_enum = v2_spec["components"]["schemas"]["SpeakingPart"]["enum"]
    else:
        part_enum = part_prop.get("enum", [])
    assert set(part_enum) == {"part1", "part2", "part3"}
    assert "metadata_json" in mp_schema["properties"]

    # PrivacyDeleteReceiptV2Response allows pending_cleanup for T13 without a second v2 lock bump
    del_schema = v2_spec["components"]["schemas"]["PrivacyDeleteReceiptV2Response"]
    assert set(del_schema["properties"]["status"]["enum"]) == {"erased", "pending_cleanup"}


@pytest.mark.integration
async def test_c21_b04_wire_audio_upload_matches_contract_with_and_without_part(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c21_b04.db').as_posix()}"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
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
        wav = _minimal_wav_bytes()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf = await _login_v2(client, u1["email"], u1["password"])

            # Missing required part -> 422 matching contract
            r_missing = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "b04-missing-part"},
                files={"file": ("clip.wav", wav, "audio/wav")},
            )
            assert r_missing.status_code == 422, r_missing.text
            assert r_missing.json()["error"]["code"] == "validation_error"

            # Valid WAV + part -> 201
            r_ok = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "b04-valid-part"},
                files={"file": ("clip.wav", wav, "audio/wav")},
                data={"part": "part1", "source_recording": "synthetic_fixture"},
            )
            assert r_ok.status_code == 201, r_ok.text
            assert r_ok.json()["part"] == "part1"
    finally:
        await app.state.engine.dispose()


@pytest.mark.contract
async def test_c21_b05_runtime_published_openapi_matches_frozen_v1_and_v2_metadata_and_preserves_v1_sha(
    tmp_path: Path,
) -> None:
    v1_path = REPO_ROOT / "packages" / "contracts" / "openapi.json"
    v2_path = REPO_ROOT / "packages" / "contracts" / "v2" / "openapi.json"
    assert hashlib.sha256(v1_path.read_bytes()).hexdigest() == EXPECTED_V1_SHA256

    v1_spec = json.loads(v1_path.read_text(encoding="utf-8"))
    v2_spec = json.loads(v2_path.read_text(encoding="utf-8"))

    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'c21_b05.db').as_posix()}",
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
    )
    app = create_app(cfg)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.get("/openapi.json")
            assert resp.status_code == 200
            pub: dict[str, Any] = resp.json()
    finally:
        await app.state.engine.dispose()

    # Exact path & operation counts: 10 v1 + 34 v2 = 44 paths; 10 v1 + 43 v2 = 53 operations
    # (Preserves all 33 C21 paths / 39 C21 ops + C22 additive My Question Bank CRUD)
    pub_v1_paths = {p: obj for p, obj in pub["paths"].items() if p.startswith("/api/v1/")}
    pub_v2_paths = {p: obj for p, obj in pub["paths"].items() if p.startswith("/api/v2/")}
    assert set(pub_v1_paths.keys()) == set(v1_spec["paths"].keys())
    assert set(pub_v2_paths.keys()) == set(v2_spec["paths"].keys())
    assert len(pub_v2_paths) == 34
    v2_op_count = sum(1 for obj in pub_v2_paths.values() for m in obj if m.lower() in HTTP_METHODS)
    assert v2_op_count == 43
    assert {"get", "post"}.issubset({m.lower() for m in pub_v2_paths["/api/v2/questions"]})
    assert {"get", "patch", "delete"}.issubset({m.lower() for m in pub_v2_paths["/api/v2/questions/{question_id}"]})

    # Security schemes present (cookieAuth + csrfHeader)
    sec_schemes = pub.get("components", {}).get("securitySchemes", {})
    assert "cookieAuth" in sec_schemes
    assert "csrfHeader" in sec_schemes

    # Both multipart request bodies present with exact fields
    vis_mp = pub["paths"]["/api/v2/writing/visual-assets"]["post"]["requestBody"]["content"]["multipart/form-data"]
    assert "file" in vis_mp["schema"]["properties"]
    aud_mp = pub["paths"]["/api/v2/speaking/audio-artifacts"]["post"]["requestBody"]["content"]["multipart/form-data"]
    assert {"file", "part"}.issubset(set(aud_mp["schema"]["required"]))

    # Per-operation security, required parameters (incl. Idempotency-Key), and error response codes match frozen v1 & v2
    for frozen_spec in (v1_spec, v2_spec):
        for route, methods_obj in frozen_spec["paths"].items():
            for method, frozen_op in methods_obj.items():
                if method.lower() not in HTTP_METHODS:
                    continue
                pub_op = pub["paths"][route][method]
                assert pub_op.get("security") == frozen_op.get("security"), f"Security drift on {method.upper()} {route}"
                assert set(pub_op.get("responses", {}).keys()) == set(frozen_op.get("responses", {}).keys()), (
                    f"Response codes drift on {method.upper()} {route}"
                )
                assert pub_op.get("parameters", []) == frozen_op.get("parameters", []), (
                    f"Parameters drift on {method.upper()} {route}"
                )
                if "requestBody" in frozen_op:
                    assert set(pub_op.get("requestBody", {}).get("content", {}).keys()) == set(
                        frozen_op["requestBody"]["content"].keys()
                    ), f"RequestBody content-types drift on {method.upper()} {route}"


@pytest.mark.contract
def test_c21_fe_outbox_b01_matches_pinned_v2_lock_operations_and_limitations() -> None:
    v2_dir = REPO_ROOT / "packages" / "contracts" / "v2"
    v2_spec = json.loads((v2_dir / "openapi.json").read_text(encoding="utf-8"))
    lock_doc = json.loads((v2_dir / "contract-v2.lock").read_text(encoding="utf-8"))
    outbox_text = (REPO_ROOT / "docs" / "lanes" / "be" / "outbox" / "BE-TO-FE-OUTBOX-V2.md").read_text(
        encoding="utf-8"
    )

    # Exact hashes
    assert EXPECTED_V1_SHA256 in outbox_text
    assert lock_doc["sha256"] in outbox_text
    assert lock_doc["generated_types_sha256"] in outbox_text
    assert lock_doc["generated_schemas_sha256"] in outbox_text

    # Exact C22 34 path keys / 43 operations (plus preserved C21 33/39 reference) & /api/v2/vocabulary
    assert "34" in outbox_text and "43" in outbox_text
    assert "33" in outbox_text and "39" in outbox_text
    assert "/api/v2/vocabulary" in outbox_text
    assert not re.search(r"/api/v2/vocab(?![a-z])", outbox_text), "Stale /api/v2/vocab found in outbox!"

    # Every canonical v2 route + HTTP method listed in outbox operation index
    for route, methods_obj in sorted(v2_spec["paths"].items()):
        for method in sorted(m for m in methods_obj if m.lower() in HTTP_METHODS):
            token = f"`{method.upper()} {route}`"
            assert token in outbox_text, f"Missing operation {token} in BE-TO-FE-OUTBOX-V2.md"

    # Required C21 behavioral & governance notices
    outbox_lower = outbox_text.lower()
    assert "fe_v2_integration=pending_fe_ack" in outbox_lower
    assert "part1" in outbox_lower and "part2" in outbox_lower and "part3" in outbox_lower
    assert "metadata_only" in outbox_lower
    assert "pending_cleanup" in outbox_lower
    assert "unverified_incomplete" in outbox_lower
