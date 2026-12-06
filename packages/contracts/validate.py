# /// script
# requires-python = ">=3.13"
# dependencies = [
#   "jsonschema>=4.23.0",
#   "openapi-spec-validator>=0.7.1",
# ]
# ///
"""Validate sw-api-v1 OpenAPI 3.1.0 contract, examples, Unicode/CRLF offsets, and SHA-256 lock.

Supports both:
- `uv run packages/contracts/validate.py` (full Draft 2020-12 + OpenAPI 3.1 spec validator)
- `uv run python packages/contracts/validate.py` / `python packages/contracts/validate.py` (zero-dep stdlib validator + optional jsonschema if present)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = REPO_ROOT / "packages" / "contracts"
OPENAPI_PATH = CONTRACTS_DIR / "openapi.json"
LOCK_PATH = CONTRACTS_DIR / "contract.lock"
CAPABILITIES_MD_PATH = CONTRACTS_DIR / "capabilities.md"
EXAMPLES_DIR = CONTRACTS_DIR / "examples"
OUTBOX_READY_PATH = REPO_ROOT / "docs" / "lanes" / "be" / "outbox" / "contract-v1-ready.md"

REQUIRED_ROUTES: dict[str, set[str]] = {
    "/api/v1/auth/csrf": {"get"},
    "/api/v1/auth/login": {"post"},
    "/api/v1/auth/logout": {"post"},
    "/api/v1/auth/me": {"get"},
    "/api/v1/capabilities": {"get"},
    "/api/v1/submissions": {"post"},
    "/api/v1/assessments": {"post"},
    "/api/v1/jobs/{job_id}": {"get"},
    "/api/v1/assessments/{assessment_id}": {"get"},
    "/api/v1/assessments/{assessment_id}/disputes": {"post"},
}


def resolve_pointer(doc: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"Unsupported external $ref: {ref}")
    node: Any = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    if not isinstance(node, dict):
        raise ValueError(f"Resolved $ref {ref} is not a schema object")
    return node


def check_format(value: str, fmt: str, path: str) -> None:
    if fmt == "uuid":
        try:
            UUID(value)
        except ValueError as exc:
            raise AssertionError(f"{path}: invalid uuid {value!r}") from exc
    elif fmt == "email":
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise AssertionError(f"{path}: invalid email {value!r}")
    elif fmt == "date-time":
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AssertionError(f"{path}: invalid date-time {value!r}") from exc


def matches_js_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool))
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError(f"Unknown JSON Schema type: {expected}")


def validate_stdlib_schema(instance: Any, schema: dict[str, Any], root_doc: dict[str, Any], path: str = "$") -> None:
    if "$ref" in schema:
        target = resolve_pointer(root_doc, schema["$ref"])
        validate_stdlib_schema(instance, target, root_doc, path)
        return

    if "anyOf" in schema:
        errors: list[str] = []
        for sub in schema["anyOf"]:
            try:
                validate_stdlib_schema(instance, sub, root_doc, path)
                break
            except AssertionError as exc:
                errors.append(str(exc))
        else:
            raise AssertionError(f"{path}: failed all anyOf branches: {errors}")

    if "oneOf" in schema:
        matched = 0
        errors = []
        for sub in schema["oneOf"]:
            try:
                validate_stdlib_schema(instance, sub, root_doc, path)
                matched += 1
            except AssertionError as exc:
                errors.append(str(exc))
        if matched != 1:
            raise AssertionError(f"{path}: expected exactly 1 oneOf match, got {matched} ({errors})")

    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(matches_js_type(instance, t) for t in allowed):
            raise AssertionError(f"{path}: value {instance!r} does not match type {allowed}")

    if "enum" in schema:
        # Handle bool vs int distinction in Python (`True == 1`, `False == 0`)
        if not any(instance == item and type(instance) is type(item) for item in schema["enum"]):
            # Allow int/float numeric equality (e.g. 7 == 7.0) when neither is bool
            num_ok = (
                isinstance(instance, (int, float))
                and not isinstance(instance, bool)
                and any(
                    isinstance(item, (int, float)) and not isinstance(item, bool) and float(instance) == float(item)
                    for item in schema["enum"]
                )
            )
            if not num_ok:
                raise AssertionError(f"{path}: value {instance!r} not in enum {schema['enum']}")

    if instance is None:
        return

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            raise AssertionError(f"{path}: string shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            raise AssertionError(f"{path}: string longer than maxLength {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            raise AssertionError(f"{path}: string {instance!r} does not match pattern {schema['pattern']}")
        if "format" in schema:
            check_format(instance, schema["format"], path)

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            raise AssertionError(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            raise AssertionError(f"{path}: {instance} > maximum {schema['maximum']}")
        if "multipleOf" in schema:
            step = schema["multipleOf"]
            quotient = round(instance / step)
            if abs(instance - quotient * step) > 1e-9:
                raise AssertionError(f"{path}: {instance} is not a multipleOf {step}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            raise AssertionError(f"{path}: array len {len(instance)} < minItems {schema['minItems']}")
        if "items" in schema:
            for idx, elem in enumerate(instance):
                validate_stdlib_schema(elem, schema["items"], root_doc, f"{path}[{idx}]")

    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                raise AssertionError(f"{path}: missing required key {req!r}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(instance.keys()) - set(props.keys())
            if extra:
                raise AssertionError(f"{path}: unexpected additional properties {sorted(extra)}")
        for k, v in instance.items():
            if k in props:
                validate_stdlib_schema(v, props[k], root_doc, f"{path}.{k}")


def try_external_validators(openapi_doc: dict[str, Any], examples: dict[str, Any], schema_map: dict[str, str]) -> list[str]:
    notes: list[str] = []
    try:
        from openapi_spec_validator import validate as validate_oas  # type: ignore

        validate_oas(openapi_doc)
        notes.append("openapi-spec-validator: PASS")
    except ImportError:
        notes.append("openapi-spec-validator: skipped (stdlib validator active)")

    try:
        import jsonschema  # type: ignore
        from referencing import Registry, Resource  # type: ignore
        from referencing.jsonschema import DRAFT202012  # type: ignore

        resource = Resource.from_contents(openapi_doc, default_specification=DRAFT202012)
        registry = Registry().with_resource("urn:sw-api-v1:openapi", resource)
        for fname, ref in sorted(schema_map.items()):
            validator = jsonschema.Draft202012Validator(
                {"$ref": f"urn:sw-api-v1:openapi{ref}"},
                registry=registry,
                format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER,
            )
            validator.validate(examples[fname])
        notes.append("jsonschema Draft202012Validator: PASS")
    except ImportError:
        notes.append("jsonschema: skipped (stdlib validator active)")
    return notes


def verify_offsets(answer: str, evidence_list: list[dict[str, Any]], label: str) -> None:
    for item in evidence_list:
        if item["kind"] != "text":
            continue
        start = item["start"]
        end = item["end"]
        quote = item["quote"]
        assert 0 <= start < end <= len(answer), (
            f"{label} [{item['id']}]: out-of-bounds code-point slice [{start}:{end}] for len={len(answer)}"
        )
        actual = answer[start:end]
        assert actual == quote, (
            f"{label} [{item['id']}]: slice mismatch at [{start}:{end}]: expected {quote!r}, got {actual!r}"
        )


def main() -> int:
    raw_openapi = OPENAPI_PATH.read_bytes()
    actual_sha256 = hashlib.sha256(raw_openapi).hexdigest()
    openapi_doc = json.loads(raw_openapi.decode("utf-8"))

    # 1. OpenAPI 3.1.0 & route checks
    assert openapi_doc.get("openapi") == "3.1.0", "openapi version must be 3.1.0"
    assert openapi_doc.get("x-contract-id") == "sw-api-v1", "x-contract-id must be sw-api-v1"
    paths = openapi_doc.get("paths", {})
    for route, methods in REQUIRED_ROUTES.items():
        assert route in paths, f"Missing required route: {route}"
        present_methods = {m.lower() for m in paths[route].keys() if m.lower() in {"get", "post", "put", "patch", "delete"}}
        assert methods.issubset(present_methods), f"Route {route} missing methods {methods - present_methods}"

    # 2. Negative test: nullable band != 0 (0 MUST be rejected, null and 7.5 MUST pass)
    band_schema = {"$ref": "#/components/schemas/BandScoreOrNull"}
    validate_stdlib_schema(None, band_schema, openapi_doc, "band_null_check")
    validate_stdlib_schema(7.5, band_schema, openapi_doc, "band_75_check")
    try:
        validate_stdlib_schema(0, band_schema, openapi_doc, "band_zero_check")
    except AssertionError:
        pass
    else:
        raise AssertionError("BandScoreOrNull erroneously accepted 0; nullable band != 0 violated!")

    # 3. Validate all example files
    schema_map: dict[str, str] = openapi_doc.get("x-example-schema-map", {})
    disk_files = sorted(p.name for p in EXAMPLES_DIR.glob("*.json"))
    assert set(disk_files) == set(schema_map.keys()), (
        f"Mismatch between examples/ files and x-example-schema-map: "
        f"disk_only={set(disk_files) - set(schema_map)}, map_only={set(schema_map) - set(disk_files)}"
    )

    loaded_examples: dict[str, Any] = {}
    for fname in disk_files:
        payload = json.loads((EXAMPLES_DIR / fname).read_bytes().decode("utf-8"))
        loaded_examples[fname] = payload
        validate_stdlib_schema(payload, {"$ref": schema_map[fname]}, openapi_doc, fname)

    ext_notes = try_external_validators(openapi_doc, loaded_examples, schema_map)

    # 4. Verify standard submission/assessment evidence offsets
    std_sub = loaded_examples["submissions_create_request.json"]
    std_ass = loaded_examples["assessments_get_200.json"]
    verify_offsets(std_sub["answer"], std_ass["evidence"], "standard_task2")

    # 5. Verify unicode_crlf_submission.json (non-BMP emoji + NFD Vietnamese + CRLF + code-point offsets)
    uni_bundle = loaded_examples["unicode_crlf_submission.json"]
    uni_answer: str = uni_bundle["submission_request"]["answer"]
    uni_evidence: list[dict[str, Any]] = uni_bundle["assessment_response"]["evidence"]

    assert any(ord(ch) > 0xFFFF for ch in uni_answer), "unicode_crlf_submission.json missing non-BMP emoji"
    assert any(unicodedata.combining(ch) > 0 for ch in uni_answer), "unicode_crlf_submission.json missing NFD combining marks"
    assert uni_answer != unicodedata.normalize("NFC", uni_answer), "unicode_crlf_submission.json is already NFC; expected NFD"
    assert "\r\n" in uni_answer, "unicode_crlf_submission.json missing raw CRLF (\\r\\n)"
    verify_offsets(uni_answer, uni_evidence, "unicode_crlf_submission")

    diag_by_id = {d["evidence_id"]: d for d in uni_bundle["offset_diagnostics"]}
    for ev in uni_evidence:
        d = diag_by_id[ev["id"]]
        s, e = ev["start"], ev["end"]
        assert d["code_point_start"] == s and d["code_point_end"] == e
        assert d["utf16_code_unit_start"] == len(uni_answer[:s].encode("utf-16-le")) // 2
        assert d["utf16_code_unit_end"] == len(uni_answer[:e].encode("utf-16-le")) // 2
        assert d["utf8_byte_start"] == len(uni_answer[:s].encode("utf-8"))
        assert d["utf8_byte_end"] == len(uni_answer[:e].encode("utf-8"))

    # Confirm last item proves divergence against UTF-16, NFC, and LF-normalized indexing
    last_ev = uni_evidence[-1]
    ls, le = last_ev["start"], last_ev["end"]
    assert unicodedata.normalize("NFC", uni_answer)[ls:le] != last_ev["quote"], "Expected NFC drift on final quote"
    assert uni_answer.replace("\r\n", "\n")[ls:le] != last_ev["quote"], "Expected LF-normalization drift on final quote"
    assert len(uni_answer[:ls].encode("utf-16-le")) // 2 != ls, "Expected UTF-16 code-unit drift on final quote"

    # 6. Verify contract.lock, capabilities.md, and outbox SHA-256 consistency
    lock_doc = json.loads(LOCK_PATH.read_bytes().decode("utf-8"))
    assert lock_doc["contract_version"] == "sw-api-v1"
    assert lock_doc["openapi_path"] == "packages/contracts/openapi.json"
    assert lock_doc["sha256"] == actual_sha256, (
        f"contract.lock sha256 mismatch: lock={lock_doc['sha256']} actual={actual_sha256}"
    )
    assert actual_sha256 in CAPABILITIES_MD_PATH.read_text(encoding="utf-8"), "capabilities.md missing exact sha256"
    assert actual_sha256 in OUTBOX_READY_PATH.read_text(encoding="utf-8"), "contract-v1-ready.md missing exact sha256"

    print(
        json.dumps(
            {
                "status": "PASS",
                "contract_version": "sw-api-v1",
                "openapi_version": openapi_doc["openapi"],
                "sha256": actual_sha256,
                "routes_verified": len(REQUIRED_ROUTES),
                "examples_verified": len(disk_files),
                "unicode_crlf_quotes_verified": len(uni_evidence),
                "validators": ["stdlib-strict: PASS", *ext_notes],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
