"""Regression tests for the public sw-api-v2 generated artifacts."""
from __future__ import annotations

import hashlib
import importlib
import json
import shutil
from pathlib import Path
from types import ModuleType

import pytest
from app._paths import REPO_ROOT
from jsonschema import Draft202012Validator, ValidationError

from packages.contracts.v2.generate_v2 import LOCK_FILE, SCHEMAS_FILE, TYPES_FILE, generate_artifacts

V2_DIR = REPO_ROOT / "packages" / "contracts" / "v2"


@pytest.fixture
def contract_validator(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(V2_DIR))
    return importlib.import_module("validate_v2")


@pytest.mark.unit
def test_generation_is_deterministic_and_keeps_legacy_upload_exports() -> None:
    openapi = (V2_DIR / "openapi.json").read_bytes()
    artifacts = generate_artifacts(openapi, V2_DIR / "examples")
    assert artifacts == generate_artifacts(openapi, V2_DIR / "examples")

    types = artifacts[TYPES_FILE].decode("utf-8")
    for declaration in (
        'export const SW_API_V2_CONTRACT_ID = "sw-api-v2" as const;',
        "export const SW_API_V2_DEFAULT_JSON_LIMIT_BYTES = 65536 as const;",
        "export const SW_API_V2_VISUAL_ASSET_LIMIT_BYTES = 5242880 as const;",
        "export const SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES = 26214400 as const;",
        "export interface SpeakingAudioUploadMultipartRequest {",
        "  file: Blob | File;",
        "  part: SpeakingPart;",
    ):
        assert declaration in types


@pytest.mark.unit
@pytest.mark.parametrize(
    ("example", "nested_field", "invalid_value"),
    [
        ("speaking_submission_create_request.json", ("parts", 0, "part"), "part4"),
        ("question_bank_create_request.json", ("speaking_context", "questions", 0, "position"), 0),
    ],
)
def test_standalone_bundle_validates_public_examples_and_nested_enums(
    example: str, nested_field: tuple[str | int, ...], invalid_value: str | int
) -> None:
    spec = json.loads((V2_DIR / "openapi.json").read_bytes())
    bundle = json.loads((V2_DIR / SCHEMAS_FILE).read_bytes())
    pointer = spec["x-example-schema-map"][example]
    assert pointer.startswith("#/components/schemas/")
    validator = Draft202012Validator({**bundle, "$ref": pointer})
    payload = json.loads((V2_DIR / "examples" / example).read_bytes())
    validator.validate(payload)

    position = payload
    for part in nested_field[:-1]:
        position = position[part]
    position[nested_field[-1]] = invalid_value
    with pytest.raises(ValidationError):
        validator.validate(payload)


@pytest.mark.unit
@pytest.mark.parametrize(
    "invalid_ref",
    ["#/components/schemas/Missing", "#/$defs/Missing", "https://example.invalid/schema"],
)
def test_bundle_rejects_dangling_references_outside_example_schemas(
    contract_validator: ModuleType, invalid_ref: str
) -> None:
    bundle = json.loads((V2_DIR / SCHEMAS_FILE).read_bytes())
    assert contract_validator.verify_bundle_references(bundle) > 0
    bundle["components"]["schemas"]["UnusedTestSchema"] = {
        "type": "array",
        "items": {"oneOf": [{"type": "null"}, {"$ref": invalid_ref}]},
    }
    with pytest.raises(ValueError, match=r"Generated bundle #/components/schemas/UnusedTestSchema/items/oneOf/1"):
        contract_validator.verify_bundle_references(bundle)


@pytest.mark.unit
def test_validator_rejects_missing_ts_export_even_after_lock_hash_update(
    contract_validator: ModuleType, tmp_path: Path
) -> None:
    openapi = (V2_DIR / "openapi.json").read_bytes()
    artifacts = generate_artifacts(openapi, V2_DIR / "examples")
    shutil.copytree(V2_DIR / "examples", tmp_path / "examples")
    (tmp_path / "generated").mkdir()
    for name, contents in artifacts.items():
        (tmp_path / name).write_bytes(contents)
    contract_validator.verify_generated_artifacts(openapi, tmp_path)

    types = artifacts[TYPES_FILE]
    changed = types.replace(b"export const SW_API_V2_CONTRACT_ID", b"const SW_API_V2_CONTRACT_ID", 1)
    assert changed != types
    (tmp_path / TYPES_FILE).write_bytes(changed)
    lock = json.loads(artifacts[LOCK_FILE])
    lock["generated_types_sha256"] = hashlib.sha256(changed).hexdigest()
    (tmp_path / LOCK_FILE).write_text(json.dumps(lock), encoding="utf-8")
    with pytest.raises(AssertionError, match=r"missing public exports.*SW_API_V2_CONTRACT_ID"):
        contract_validator.verify_generated_artifacts(openapi, tmp_path)
