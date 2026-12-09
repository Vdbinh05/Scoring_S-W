# /// script
# requires-python = ">=3.13"
# dependencies = [
#   "jsonschema>=4.23.0",
#   "openapi-spec-validator>=0.7.1",
# ]
# ///
"""Validate `sw-api-v2` OpenAPI 3.1.0 contract, examples, Unicode/CRLF & audio timeline spans,
generated TypeScript/JSON-Schema parity, SHA-256 lock, and `sw-api-v1` byte-for-byte preservation.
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
from urllib.parse import unquote
from uuid import UUID

from generate_v2 import (
    EXPECTED_V1_SHA256,
    LOCK_FILE,
    OPENAPI_FILE,
    SCHEMA_BUNDLE_ID,
    SCHEMAS_FILE,
    TYPES_FILE,
    V1_OPENAPI_PATH,
    V2_DIR,
    generate_artifacts,
)

REPO_ROOT = V2_DIR.parents[2]
OPENAPI_PATH = V2_DIR / OPENAPI_FILE
EXAMPLES_DIR = V2_DIR / "examples"

CONTRACT_DOC_PATH = REPO_ROOT / "docs" / "lanes" / "be" / "CONTRACT-V2.md"
CAPABILITIES_DOC_PATH = REPO_ROOT / "docs" / "lanes" / "be" / "CAPABILITIES-V2.md"
OUTBOX_DOC_PATH = REPO_ROOT / "docs" / "lanes" / "be" / "outbox" / "BE-TO-FE-OUTBOX-V2.md"

LEGACY_TYPESCRIPT_EXPORTS = {
    "SW_API_V2_CONTRACT_ID",
    "SW_API_V2_DEFAULT_JSON_LIMIT_BYTES",
    "SW_API_V2_VISUAL_ASSET_LIMIT_BYTES",
    "SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES",
    "SpeakingAudioUploadMultipartRequest",
}

REQUIRED_ROUTES: dict[str, set[str]] = {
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


def resolve_pointer(doc: dict[str, Any], ref: str) -> dict[str, Any] | bool:
    if not isinstance(ref, str):
        raise ValueError(f"$ref must be a string: {ref!r}")
    if ref == "#":
        return doc
    if not ref.startswith("#/"):
        raise ValueError(f"Unsupported external $ref: {ref}")
    node: Any = doc
    for part in unquote(ref[2:]).split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(node):
            node = node[int(part)]
        else:
            raise ValueError(f"Unresolved $ref: {ref}")
    if not isinstance(node, (dict, bool)):
        raise ValueError(f"Resolved $ref {ref} is not a JSON Schema")
    return node


def verify_bundle_references(bundle: dict[str, Any]) -> int:
    """Check all references, including schemas that are absent from the example map."""
    assert bundle.get("$id") == SCHEMA_BUNDLE_ID, "Generated bundle changed its public schema ID"
    assert isinstance(bundle.get("components", {}).get("schemas"), dict), (
        "Generated bundle must expose components/schemas"
    )

    def walk(node: Any, path: str) -> int:
        if isinstance(node, list):
            return sum(walk(item, f"{path}/{index}") for index, item in enumerate(node))
        if not isinstance(node, dict):
            return 0
        ref_count = 0
        if "$ref" in node:
            try:
                resolve_pointer(bundle, node["$ref"])
            except ValueError as exc:
                raise ValueError(f"Generated bundle {path}: {exc}") from exc
            ref_count = 1
        return ref_count + sum(
            walk(value, f"{path}/{key.replace('~', '~0').replace('/', '~1')}") for key, value in node.items()
        )

    return walk(bundle, "#")


def verify_generated_artifacts(raw_openapi: bytes, v2_dir: Path) -> tuple[dict[str, Any], int]:
    actual = {name: (v2_dir / name).read_bytes() for name in (TYPES_FILE, SCHEMAS_FILE, LOCK_FILE)}
    bundle = json.loads(actual[SCHEMAS_FILE])
    refs_verified = verify_bundle_references(bundle)
    typescript = actual[TYPES_FILE].decode("utf-8")
    exports = set(re.findall(r"^export (?:const|interface|type) (\w+)", typescript, re.MULTILINE))
    missing_exports = LEGACY_TYPESCRIPT_EXPORTS.union(bundle["components"]["schemas"]).difference(exports)
    assert not missing_exports, f"{TYPES_FILE} missing public exports {sorted(missing_exports)}"

    expected = generate_artifacts(raw_openapi, v2_dir / "examples")
    for name, content in expected.items():
        assert actual[name] == content, (
            f"{name} differs from canonical generation. Run packages/contracts/v2/generate_v2.py"
        )
    return bundle, refs_verified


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
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError(f"Unknown JSON Schema type: {expected}")


def validate_stdlib_schema(
    instance: Any, schema: dict[str, Any] | bool, root_doc: dict[str, Any], path: str = "$"
) -> None:
    if isinstance(schema, bool):
        assert schema, f"{path}: schema rejects all instances"
        return
    if "$ref" in schema:
        target = resolve_pointer(root_doc, schema["$ref"])
        validate_stdlib_schema(instance, target, root_doc, path)
        return

    if "const" in schema:
        expected_const = schema["const"]
        if not (instance == expected_const and type(instance) is type(expected_const)):
            raise AssertionError(f"{path}: value {instance!r} != const {expected_const!r}")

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
        if not any(instance == item and type(instance) is type(item) for item in schema["enum"]):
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
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            raise AssertionError(f"{path}: array len {len(instance)} > maxItems {schema['maxItems']}")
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


def try_external_validators(
    openapi_doc: dict[str, Any],
    bundle: dict[str, Any],
    examples: dict[str, Any],
    schema_map: dict[str, str],
) -> list[str]:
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

        validator_class = jsonschema.Draft202012Validator
        validator_class.check_schema(bundle)
        for schema in bundle["components"]["schemas"].values():
            validator_class.check_schema(schema)
        for name, doc in (("OpenAPI", openapi_doc), ("generated bundle", bundle)):
            uri = doc.get("$id", "urn:sw-api-v2:openapi")
            resource = Resource.from_contents(doc, default_specification=DRAFT202012)
            registry = Registry().with_resource(uri, resource)
            for fname, ref in sorted(schema_map.items()):
                validator = validator_class(
                    {"$ref": f"{uri}{ref}"},
                    registry=registry,
                    format_checker=validator_class.FORMAT_CHECKER,
                )
                validator.validate(examples[fname])
            notes.append(f"jsonschema Draft202012Validator {name}: PASS")
    except ImportError:
        notes.append("jsonschema: skipped (stdlib validator active)")
    return notes


def verify_text_offsets(answer: str, evidence_list: list[dict[str, Any]], label: str) -> None:
    for item in evidence_list:
        if item["kind"] != "text":
            continue
        s, e, q = item["start"], item["end"], item["quote"]
        assert 0 <= s < e <= len(answer), f"{label} [{item['id']}]: out-of-bounds [{s}:{e}] for len={len(answer)}"
        assert answer[s:e] == q, f"{label} [{item['id']}]: slice mismatch expected {q!r}, got {answer[s:e]!r}"


def verify_audio_offsets(
    part_durations: dict[tuple[str, str], int],
    evidence_list: list[dict[str, Any]],
    label: str,
) -> None:
    for item in evidence_list:
        if item["kind"] != "audio":
            continue
        key = (item["audio_artifact_id"], item["part"])
        assert key in part_durations, f"{label} [{item['id']}]: unbound audio_artifact_id/part {key}"
        dur_ms = part_durations[key]
        s_ms, e_ms = item["start_ms"], item["end_ms"]
        assert 0 <= s_ms < e_ms <= dur_ms, (
            f"{label} [{item['id']}]: audio span [{s_ms}:{e_ms}] outside [0, {dur_ms}] for {key}"
        )


def main() -> int:
    # 0. Verify sw-api-v1 remains untouched byte-for-byte
    v1_bytes = V1_OPENAPI_PATH.read_bytes()
    v1_sha = hashlib.sha256(v1_bytes).hexdigest()
    assert len(v1_bytes) == 50112 and v1_sha == EXPECTED_V1_SHA256, (
        f"sw-api-v1 drift detected! len={len(v1_bytes)}, sha256={v1_sha}"
    )

    raw_openapi = OPENAPI_PATH.read_bytes()
    actual_sha256 = hashlib.sha256(raw_openapi).hexdigest()
    openapi_doc = json.loads(raw_openapi.decode("utf-8"))

    # 1. OpenAPI 3.1.0 & required routes + byte caps
    assert openapi_doc.get("openapi") == "3.1.0"
    assert openapi_doc.get("x-contract-id") == "sw-api-v2"
    paths = openapi_doc.get("paths", {})
    for route, methods in REQUIRED_ROUTES.items():
        assert route in paths, f"Missing required v2 route: {route}"
        assert route.startswith("/api/v2/"), f"Route {route} must use /api/v2/ namespace"
        present = {m.lower() for m in paths[route].keys() if m.lower() in {"get", "post", "put", "patch", "delete"}}
        assert methods.issubset(present), f"Route {route} missing methods {methods - present}"
        for m in methods:
            cap = paths[route][m].get("x-max-body-bytes")
            assert isinstance(cap, int) and cap > 0, f"Route {m.upper()} {route} missing positive x-max-body-bytes"

    # 2. Negative honesty checks
    band_schema = {"$ref": "#/components/schemas/BandScoreOrNull"}
    validate_stdlib_schema(None, band_schema, openapi_doc, "band_null")
    validate_stdlib_schema(6.5, band_schema, openapi_doc, "band_65")
    for bad in (0, 0.0, 6.2, 9.5, False):
        try:
            validate_stdlib_schema(bad, band_schema, openapi_doc, "band_bad")
        except AssertionError:
            pass
        else:
            raise AssertionError(f"BandScoreOrNull erroneously accepted {bad!r}!")

    # 3. Verify generated artifact parity, bundle references, and all example files
    bundle, refs_verified = verify_generated_artifacts(raw_openapi, V2_DIR)
    schema_map: dict[str, str] = openapi_doc.get("x-example-schema-map", {})
    disk_files = sorted(p.name for p in EXAMPLES_DIR.glob("*.json"))
    assert len(disk_files) >= 24, f"Expected >= 24 v2 examples, found {len(disk_files)}"
    assert set(disk_files) == set(schema_map.keys()), (
        f"Example map mismatch: disk_only={set(disk_files) - set(schema_map)}, "
        f"map_only={set(schema_map) - set(disk_files)}"
    )

    loaded: dict[str, Any] = {}
    for fname in disk_files:
        payload = json.loads((EXAMPLES_DIR / fname).read_bytes().decode("utf-8"))
        loaded[fname] = payload
        validate_stdlib_schema(payload, {"$ref": schema_map[fname]}, openapi_doc, fname)
        validate_stdlib_schema(payload, {"$ref": schema_map[fname]}, bundle, fname)

    ext_notes = try_external_validators(openapi_doc, bundle, loaded, schema_map)

    # 4. Verify Writing Unicode/CRLF text offsets & Academic visual + GT Task 1 text offsets
    w_sub = loaded["writing_submission_academic_visual_request.json"]
    w_ass = loaded["assessment_writing_academic_provisional_200.json"]
    assert "\r\n" in w_sub["answer"]
    assert any(ord(c) > 0xFFFF for c in w_sub["answer"])
    assert any(unicodedata.combining(c) > 0 for c in w_sub["answer"])
    verify_text_offsets(w_sub["answer"], w_ass["evidence"], "v2_academic_visual")

    # 5. Verify Speaking AudioEvidence asset+part+timecode bounds
    a_art1 = loaded["speaking_audio_artifact_201.json"]
    s_ass_pa = loaded["assessment_speaking_pa_provisional_200.json"]
    part_durs = {
        (a_art1["audio_artifact_id"], "part1"): a_art1["duration_ms"],
        ("0193a600-1002-7000-8000-000000000002", "part2"): 24000,
        ("0193a600-1003-7000-8000-000000000003", "part3"): 18000,
    }
    verify_audio_offsets(part_durs, s_ass_pa["evidence"], "v2_speaking_pa")

    # 6. Verify Markdown outbox docs
    for doc_p in (CONTRACT_DOC_PATH, CAPABILITIES_DOC_PATH, OUTBOX_DOC_PATH):
        txt = doc_p.read_text(encoding="utf-8")
        assert actual_sha256 in txt, f"{doc_p.name} missing v2 sha256 {actual_sha256}"
        assert EXPECTED_V1_SHA256 in txt, f"{doc_p.name} missing v1 sha256 {EXPECTED_V1_SHA256}"

    print(
        json.dumps(
            {
                "status": "PASS",
                "contract_version": "sw-api-v2",
                "openapi_version": openapi_doc["openapi"],
                "sha256": actual_sha256,
                "v1_preserved_sha256": v1_sha,
                "routes_verified": len(REQUIRED_ROUTES),
                "examples_verified": len(disk_files),
                "generated_references_verified": refs_verified,
                "validators": ["stdlib-strict: PASS", *ext_notes],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
