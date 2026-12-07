"""Benchmark manifest schema validation, split-leakage detection, and label-integrity guards (`sw-bench`)."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_SCHEMA_PATH = REPO_ROOT / "datasets" / "schema" / "manifest.schema.json"
REQUIRED_SYNTHETIC_LABEL = "synthetic_input; not an accuracy measurement"
NON_LOCKED_SPLITS = frozenset({"development", "reference", "calibration"})
WORD_RE = re.compile(r"[a-z0-9]+")


class ManifestValidationError(ValueError):
    pass


def _answer_fingerprint(text: str) -> str:
    collapsed = " ".join(WORD_RE.findall(text.lower()))
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()


def _shingles_4gram(text: str) -> set[tuple[str, ...]]:
    words = [
        w
        for w in WORD_RE.findall(text.lower())
        if w not in {"note", "synthetic", "input", "not", "an", "accuracy", "measurement"}
    ]
    if len(words) < 4:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + 4]) for i in range(len(words) - 3)}


def _jaccard_similarity(a: set[tuple[str, ...]], b: set[tuple[str, ...]]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def extract_item_cloud_consent(item: dict[str, Any]) -> bool:
    """Extract strict per-item cloud consent boolean; fail-closed (`False`) when omitted or null (`BE-012`)."""
    if "consent_cloud_text" in item and item["consent_cloud_text"] is not None:
        val = item["consent_cloud_text"]
        return isinstance(val, bool) and val is True
    consent_obj = item.get("consent")
    if isinstance(consent_obj, dict):
        val = consent_obj.get("cloud_text")
        return isinstance(val, bool) and val is True
    return False


def load_and_validate_manifest(manifest_path: Path, *, near_dup_threshold: float = 0.65) -> dict[str, Any]:
    """Validate benchmark manifest JSON schema, label honesty rules, and split leakage invariants (`#20 B3`)."""
    raw_schema = json.loads(MANIFEST_SCHEMA_PATH.read_text(encoding="utf-8"))
    schema = copy.deepcopy(raw_schema)
    item_props = schema.get("properties", {}).get("items", {}).get("items", {}).get("properties")
    if isinstance(item_props, dict):
        item_props.setdefault("consent_cloud_text", {"type": ["boolean", "null"]})
        item_props.setdefault(
            "consent",
            {
                "anyOf": [
                    {"type": "null"},
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["cloud_text"],
                        "properties": {"cloud_text": {"type": "boolean"}},
                    },
                ]
            },
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    try:
        jsonschema.Draft202012Validator(schema).validate(manifest)
    except jsonschema.ValidationError as exc:
        raise ManifestValidationError(f"Schema validation failed: {exc.message}") from exc

    seen_ids: set[str] = set()
    locked_writers: set[str] = set()
    non_locked_writers: set[str] = set()
    locked_prompts: set[str] = set()
    non_locked_prompts: set[str] = set()
    locked_fps: dict[str, str] = {}
    non_locked_fps: dict[str, str] = {}
    locked_shingles: list[tuple[str, set[tuple[str, ...]]]] = []
    non_locked_shingles: list[tuple[str, set[tuple[str, ...]]]] = []

    for item in manifest["items"]:
        item_id = str(item["item_id"])
        if item_id in seen_ids:
            raise ManifestValidationError(f"Duplicate item_id '{item_id}'.")
        seen_ids.add(item_id)

        source_kind = str(item["source_kind"])
        split = str(item["split"])
        human_labels = item.get("human_labels")

        if source_kind == "synthetic_input":
            if item.get("synthetic_label") != REQUIRED_SYNTHETIC_LABEL:
                raise ManifestValidationError(
                    f"Item '{item_id}' with source_kind='synthetic_input' must carry synthetic_label='{REQUIRED_SYNTHETIC_LABEL}'."
                )

        # Honesty guard: synthetic_input, self_report, and format_example can NEVER supply human_labels!
        if source_kind != "human_scored_sample" and human_labels is not None:
            raise ManifestValidationError(
                f"Item '{item_id}' has source_kind='{source_kind}' and cannot claim human_labels."
            )

        # Never allow Band 0 in human_labels (`nullable band != 0`)
        if isinstance(human_labels, dict):
            ov = human_labels.get("overall")
            if ov == 0:
                raise ManifestValidationError(f"Item '{item_id}' has invalid overall=0 in human_labels.")
            for ck, cv in (human_labels.get("criteria") or {}).items():
                if cv == 0:
                    raise ManifestValidationError(f"Item '{item_id}' has invalid {ck}=0 in human_labels.")

        fp = _answer_fingerprint(str(item["answer"]))
        sh = _shingles_4gram(str(item["answer"]))

        if split == "locked_test":
            locked_writers.add(str(item["writer_group"]))
            locked_prompts.add(str(item["prompt_group"]))
            locked_fps[fp] = item_id
            locked_shingles.append((item_id, sh))
        elif split in NON_LOCKED_SPLITS:
            non_locked_writers.add(str(item["writer_group"]))
            non_locked_prompts.add(str(item["prompt_group"]))
            non_locked_fps[fp] = item_id
            non_locked_shingles.append((item_id, sh))

    leaked_writers = sorted(locked_writers & non_locked_writers)
    if leaked_writers:
        raise ManifestValidationError(
            f"Split leakage detected: writer_group(s) {leaked_writers} cross locked_test and non-locked splits."
        )

    leaked_prompts = sorted(locked_prompts & non_locked_prompts)
    if leaked_prompts:
        raise ManifestValidationError(
            f"Split leakage detected: prompt_group(s) {leaked_prompts} cross locked_test and non-locked splits."
        )

    leaked_fps = set(locked_fps.keys()) & set(non_locked_fps.keys())
    if leaked_fps:
        sample_fp = next(iter(leaked_fps))
        raise ManifestValidationError(
            f"Split leakage detected: exact duplicate answer between '{locked_fps[sample_fp]}' (locked_test) "
            f"and '{non_locked_fps[sample_fp]}' (non-locked)."
        )

    for lock_id, lock_sh in locked_shingles:
        for other_id, other_sh in non_locked_shingles:
            sim = _jaccard_similarity(lock_sh, other_sh)
            if sim >= near_dup_threshold:
                raise ManifestValidationError(
                    f"Split leakage detected: near-duplicate answer (4-gram Jaccard={sim:.2f}) between "
                    f"'{lock_id}' (locked_test) and '{other_id}' (non-locked)."
                )

    return manifest
