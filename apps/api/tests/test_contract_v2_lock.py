"""Campaign 15 TDD verification gates for `sw-api-v2` contract lock, examples, generated types, and `sw-api-v1` preservation."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

import pytest
from app._paths import REPO_ROOT

EXPECTED_V1_SHA256 = "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"

REQUIRED_V2_PATHS: dict[str, set[str]] = {
    "/api/v2/auth/csrf": {"get"},
    "/api/v2/auth/login": {"post"},
    "/api/v2/auth/logout": {"post"},
    "/api/v2/auth/me": {"get"},
    "/api/v2/users/me/preferences": {"get", "patch"},
    "/api/v2/capabilities": {"get"},
    "/api/v2/writing/visual-assets": {"post"},
    "/api/v2/writing/visual-assets/{visual_asset_id}": {"get", "delete"},
    "/api/v2/writing/submissions": {"post"},
    "/api/v2/writing/composites": {"post"},
    "/api/v2/writing/composites/{composite_id}": {"get"},
    "/api/v2/speaking/audio-artifacts": {"post"},
    "/api/v2/speaking/audio-artifacts/{audio_artifact_id}": {"get", "delete"},
    "/api/v2/speaking/submissions": {"post"},
    "/api/v2/submissions": {"get"},
    "/api/v2/submissions/{submission_id}": {"get"},
    "/api/v2/assessments": {"get", "post"},
    "/api/v2/assessments/{assessment_id}": {"get"},
    "/api/v2/assessments/{assessment_id}/disputes": {"get", "post"},
    "/api/v2/jobs/{job_id}": {"get"},
    "/api/v2/jobs/{job_id}/cancel": {"post"},
    "/api/v2/jobs/{job_id}/retry": {"post"},
    "/api/v2/byok/connections": {"get", "post"},
    "/api/v2/byok/connections/{connection_id}": {"get"},
    "/api/v2/byok/connections/{connection_id}/verify": {"post"},
    "/api/v2/byok/connections/{connection_id}/rotate": {"post"},
    "/api/v2/byok/connections/{connection_id}/disconnect": {"post"},
    "/api/v2/questions": {"get", "post"},
    "/api/v2/questions/{question_id}": {"get", "patch", "delete"},
    "/api/v2/vocabulary": {"get"},
    "/api/v2/admin/providers": {"get"},
    "/api/v2/admin/invitations": {"post"},
    "/api/v2/privacy/export": {"post"},
    "/api/v2/privacy/delete": {"post"},
}


@pytest.mark.unit
def test_c15_v1_contract_preserved_byte_for_byte_and_v2_lock_validates() -> None:
    # 1. sw-api-v1 MUST remain untouched byte-for-byte
    v1_openapi = REPO_ROOT / "packages" / "contracts" / "openapi.json"
    v1_bytes = v1_openapi.read_bytes()
    assert len(v1_bytes) == 50112
    assert hashlib.sha256(v1_bytes).hexdigest() == EXPECTED_V1_SHA256

    r_v1 = subprocess.run(
        [sys.executable, str(REPO_ROOT / "packages" / "contracts" / "validate.py")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert r_v1.returncode == 0, r_v1.stderr

    # 2. sw-api-v2 validator MUST pass OpenAPI 3.1.0, Draft 2020-12 examples, Unicode/audio spans, and lock checks
    v2_dir = REPO_ROOT / "packages" / "contracts" / "v2"
    v2_validator = v2_dir / "validate_v2.py"
    assert v2_validator.is_file(), "Missing packages/contracts/v2/validate_v2.py"

    r_v2 = subprocess.run(
        [sys.executable, str(v2_validator)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert r_v2.returncode == 0, f"validate_v2.py failed:\n{r_v2.stdout}\n{r_v2.stderr}"
    report = json.loads(r_v2.stdout)
    assert report["status"] == "PASS"
    assert report["contract_version"] == "sw-api-v2"
    assert report["v1_preserved_sha256"] == EXPECTED_V1_SHA256
    assert report["examples_verified"] >= 33

    # 3. Verify required routes, per-operation byte caps, and generated artifacts outside FE tree
    v2_raw = (v2_dir / "openapi.json").read_bytes()
    v2_sha = hashlib.sha256(v2_raw).hexdigest()
    v2_doc = json.loads(v2_raw.decode("utf-8"))
    assert v2_doc["openapi"] == "3.1.0"
    assert v2_doc["x-contract-id"] == "sw-api-v2"

    paths = v2_doc["paths"]
    for route, expected_methods in REQUIRED_V2_PATHS.items():
        assert route in paths, f"Missing required v2 route {route}"
        assert route.startswith("/api/v2/"), f"Non-v2 route leaked into sw-api-v2: {route}"
        actual_methods = {m.lower() for m in paths[route].keys() if m.lower() in {"get", "post", "patch", "delete", "put"}}
        assert expected_methods.issubset(actual_methods), f"{route} missing {expected_methods - actual_methods}"
        for method in expected_methods:
            op = paths[route][method]
            assert isinstance(op.get("x-max-body-bytes"), int) and op["x-max-body-bytes"] > 0

    assert paths["/api/v2/writing/submissions"]["post"]["x-max-body-bytes"] == 65536
    assert paths["/api/v2/writing/visual-assets"]["post"]["x-max-body-bytes"] == 5_242_880
    assert paths["/api/v2/speaking/audio-artifacts"]["post"]["x-max-body-bytes"] == 26_214_400

    lock_doc = json.loads((v2_dir / "contract-v2.lock").read_text(encoding="utf-8"))
    assert lock_doc["sha256"] == v2_sha
    assert lock_doc["v1_preserved_sha256"] == EXPECTED_V1_SHA256

    ts_types = v2_dir / "generated" / "sw-api-v2.types.ts"
    json_schemas = v2_dir / "generated" / "sw-api-v2.schemas.json"
    assert ts_types.is_file() and json_schemas.is_file()
    assert hashlib.sha256(ts_types.read_bytes()).hexdigest() == lock_doc["generated_types_sha256"]
    assert hashlib.sha256(json_schemas.read_bytes()).hexdigest() == lock_doc["generated_schemas_sha256"]

    # 4. Verify contract docs & BE-to-FE outbox carry exact v1 & v2 hashes
    for doc_rel in (
        "docs/lanes/be/CONTRACT-V2.md",
        "docs/lanes/be/CAPABILITIES-V2.md",
        "docs/lanes/be/outbox/BE-TO-FE-OUTBOX-V2.md",
    ):
        doc_file = REPO_ROOT / doc_rel
        assert doc_file.is_file(), f"Missing {doc_rel}"
        txt = doc_file.read_text(encoding="utf-8")
        assert EXPECTED_V1_SHA256 in txt
        assert v2_sha in txt


@pytest.mark.unit
def test_c15_v2_negative_schema_honesty_invariants() -> None:
    v2_dir = REPO_ROOT / "packages" / "contracts" / "v2"
    assert (v2_dir / "validate_v2.py").is_file(), "Missing validate_v2.py"
    sys.path.insert(0, str(v2_dir))
    try:
        import validate_v2  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(v2_dir))

    v2_doc = json.loads((v2_dir / "openapi.json").read_text(encoding="utf-8"))

    # 1. BandScoreOrNull MUST reject 0, booleans, and off-step 6.3, while accepting null and 7.0
    band_ref = {"$ref": "#/components/schemas/BandScoreOrNull"}
    validate_v2.validate_stdlib_schema(None, band_ref, v2_doc)
    validate_v2.validate_stdlib_schema(7.0, band_ref, v2_doc)
    for invalid_band in (0, 0.0, 6.3, 9.5, True, "7.0"):
        with pytest.raises(AssertionError):
            validate_v2.validate_stdlib_schema(invalid_band, band_ref, v2_doc)

    # 2. AssessmentV2Response & WritingCompositeV2Response MUST reject is_four_skill_ielts_overall=True
    comp_ex = json.loads((v2_dir / "examples" / "writing_composite_201.json").read_text(encoding="utf-8"))
    comp_bad = {**comp_ex, "is_four_skill_ielts_overall": True}
    with pytest.raises(AssertionError):
        validate_v2.validate_stdlib_schema(
            comp_bad,
            {"$ref": "#/components/schemas/WritingCompositeV2Response"},
            v2_doc,
        )

    # 3. ByokConnectionV2Response MUST reject leaked api_key / ciphertext_b64 / nonce_b64
    byok_ex = json.loads((v2_dir / "examples" / "byok_connection_201.json").read_text(encoding="utf-8"))
    for forbidden_secret_field in ("api_key", "ciphertext_b64", "nonce_b64"):
        leaked = {**byok_ex, forbidden_secret_field: "secret"}
        with pytest.raises(AssertionError):
            validate_v2.validate_stdlib_schema(
                leaked,
                {"$ref": "#/components/schemas/ByokConnectionV2Response"},
                v2_doc,
            )
