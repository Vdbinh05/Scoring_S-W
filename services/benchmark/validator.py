"""Benchmark manifest schema validation, pairwise split-leakage & BM25-corpus disjointness detection,
and anti-pseudo-label / provenance guards (`sw-bench`).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jsonschema

from services.scoring.invariants import ScoringInvariantError, normalize_band_or_none
from services.scoring.rubric import (
    SPEAKING_CRITERIA_ORDER,
    TASK1_CRITERIA_ORDER,
    TASK2_CRITERIA_ORDER,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_SCHEMA_PATH = REPO_ROOT / "datasets" / "schema" / "manifest.schema.json"
DEFAULT_BM25_CORPUS_PATH = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
REQUIRED_SYNTHETIC_LABEL = "synthetic_input; not an accuracy measurement"

SPLIT_PARTITION_BY_NAME: dict[str, str] = {
    "train": "train",
    "development": "train",
    "reference": "train",
    "calibration": "calibration",
    "test": "test",
    "locked_test": "test",
}

ALLOWED_HUMAN_LABEL_PROVENANCE: frozenset[str] = frozenset(
    {
        "human_examiner_rated",
        "blind_double_human_rated",
        "senior_adjudicated_human_rated",
    }
)
FORBIDDEN_NON_HUMAN_PROVENANCE: frozenset[str] = frozenset(
    {
        "llm_generated",
        "llm_pseudo_label",
        "synthetic_fixture",
        "self_report",
        "automated_examiner",
        "model_distilled",
        "format_example",
    }
)

TASK_ALLOWED_CRITERIA: dict[str, frozenset[str]] = {
    "task2": frozenset(TASK2_CRITERIA_ORDER),
    "task1": frozenset(TASK1_CRITERIA_ORDER),
    "speaking_full": frozenset(SPEAKING_CRITERIA_ORDER),
}

WORD_RE = re.compile(r"[a-z0-9]+")
_SYNTHETIC_NOISE_WORDS = frozenset({"note", "synthetic", "input", "not", "an", "accuracy", "measurement"})


class ManifestValidationError(ValueError):
    pass


def _raw_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalized_text_tokens(text: str) -> list[str]:
    collapsed_lower = " ".join(text.lower().split())
    cleaned = collapsed_lower.replace(REQUIRED_SYNTHETIC_LABEL, " ")
    return [w for w in WORD_RE.findall(cleaned) if w not in _SYNTHETIC_NOISE_WORDS]


def _answer_fingerprint(text: str) -> str:
    collapsed = " ".join(_normalized_text_tokens(text))
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()


def _prompt_answer_fingerprint(prompt: str, answer: str) -> str:
    p_collapsed = " ".join(_normalized_text_tokens(prompt))
    a_collapsed = " ".join(_normalized_text_tokens(answer))
    return hashlib.sha256(f"{p_collapsed}||{a_collapsed}".encode()).hexdigest()


def _shingles_4gram(text: str) -> set[tuple[str, ...]]:
    words = _normalized_text_tokens(text)
    if len(words) < 4:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + 4]) for i in range(len(words) - 3)}


def _jaccard_similarity(a: set[tuple[str, ...]], b: set[tuple[str, ...]]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def item_has_synthetic_marker(manifest: dict[str, Any], item: dict[str, Any]) -> bool:
    for candidate in (
        manifest.get("synthetic_disclaimer"),
        item.get("synthetic_label"),
        item.get("prompt"),
        item.get("answer"),
    ):
        if isinstance(candidate, str) and REQUIRED_SYNTHETIC_LABEL in " ".join(candidate.lower().split()):
            return True
    return False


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


def _validate_human_labels_and_provenance(
    *,
    manifest: dict[str, Any],
    item: dict[str, Any],
    item_id: str,
    task: str,
    allow_synthetic_fixture_probe: bool,
) -> None:
    source_kind = str(item["source_kind"])
    human_labels = item.get("human_labels")
    raw_item_prov = item.get("label_provenance")
    hl_prov = human_labels.get("label_provenance") if isinstance(human_labels, dict) else None

    normalized_provs: list[tuple[str, str]] = []
    for field_label, raw_val in (
        ("label_provenance", raw_item_prov),
        ("human_labels.label_provenance", hl_prov),
    ):
        if raw_val is None:
            continue
        prov_norm = str(raw_val).strip().lower()
        if not prov_norm:
            raise ManifestValidationError(f"Item '{item_id}' has empty '{field_label}'.")
        if prov_norm in FORBIDDEN_NON_HUMAN_PROVENANCE:
            raise ManifestValidationError(
                f"Item '{item_id}' has forbidden non-human {field_label}={raw_val!r}; "
                "LLM-generated or synthetic fixture scores cannot be accepted as human calibration/accuracy ground truth."
            )
        if source_kind == "human_scored_sample" and prov_norm not in ALLOWED_HUMAN_LABEL_PROVENANCE:
            raise ManifestValidationError(
                f"Item '{item_id}' with source_kind='human_scored_sample' must use verified human {field_label} "
                f"{sorted(ALLOWED_HUMAN_LABEL_PROVENANCE)}, got {raw_val!r}."
            )
        if source_kind != "human_scored_sample" and prov_norm in ALLOWED_HUMAN_LABEL_PROVENANCE:
            raise ManifestValidationError(
                f"Item '{item_id}' with source_kind='{source_kind}' cannot claim verified human {field_label}={raw_val!r}."
            )
        normalized_provs.append((field_label, prov_norm))

    if len(normalized_provs) == 2 and normalized_provs[0][1] != normalized_provs[1][1]:
        raise ManifestValidationError(
            f"Item '{item_id}' has conflicting label_provenance ({raw_item_prov!r}) vs "
            f"human_labels.label_provenance ({hl_prov!r})."
        )

    if source_kind != "human_scored_sample":
        if human_labels is not None:
            raise ManifestValidationError(
                f"Item '{item_id}' has source_kind='{source_kind}' and cannot claim human_labels."
            )
        return

    # Strict `human_scored_sample` checks
    if item.get("synthetic_label") is not None:
        raise ManifestValidationError(
            f"Item '{item_id}' claims source_kind='human_scored_sample' while carrying synthetic_label={item.get('synthetic_label')!r}."
        )
    if not allow_synthetic_fixture_probe and item_has_synthetic_marker(manifest, item):
        raise ManifestValidationError(
            f"Item '{item_id}' claims source_kind='human_scored_sample' inside a synthetic manifest/text containing "
            f"'{REQUIRED_SYNTHETIC_LABEL}'; synthetic fixtures cannot be accepted as human ground truth."
        )

    if not isinstance(human_labels, dict):
        raise ManifestValidationError(
            f"Item '{item_id}' claims source_kind='human_scored_sample' without a valid human_labels object."
        )

    ov = human_labels.get("overall")
    if ov == 0:
        raise ManifestValidationError(f"Item '{item_id}' has invalid overall=0 in human_labels.")
    try:
        ov_norm = normalize_band_or_none(ov)
    except ScoringInvariantError as exc:
        raise ManifestValidationError(f"Item '{item_id}' has invalid overall band in human_labels: {exc}") from exc

    allowed_criteria = TASK_ALLOWED_CRITERIA.get(task)
    if allowed_criteria is None:
        raise ManifestValidationError(f"Item '{item_id}' has unsupported task='{task}' for human_labels.")

    crit_dict = human_labels.get("criteria")
    if not isinstance(crit_dict, dict):
        raise ManifestValidationError(f"Item '{item_id}' human_labels.criteria must be an object.")

    non_null_count = 1 if ov_norm is not None else 0
    for ck, cv in crit_dict.items():
        if ck not in allowed_criteria:
            raise ManifestValidationError(
                f"Item '{item_id}' (task='{task}') has wrong-task criterion '{ck}' in human_labels "
                f"(allowed: {sorted(allowed_criteria)})."
            )
        if cv == 0:
            raise ManifestValidationError(f"Item '{item_id}' has invalid {ck}=0 in human_labels.")
        try:
            c_norm = normalize_band_or_none(cv)
        except ScoringInvariantError as exc:
            raise ManifestValidationError(
                f"Item '{item_id}' has invalid criterion '{ck}' band in human_labels: {exc}"
            ) from exc
        if c_norm is not None:
            non_null_count += 1

    if non_null_count == 0:
        raise ManifestValidationError(
            f"Item '{item_id}' claims source_kind='human_scored_sample' but contains 0 non-null valid half-band labels."
        )


def _check_bm25_corpus_disjointness(
    *,
    partition_items: list[dict[str, Any]],
    partition_name: str,
    bm25_corpus_path: Path | None,
    near_dup_threshold: float,
) -> None:
    if partition_name not in {"calibration", "test"} or not partition_items:
        return
    cpath = bm25_corpus_path if bm25_corpus_path is not None else DEFAULT_BM25_CORPUS_PATH
    if not cpath.exists():
        return
    corpus_doc = json.loads(cpath.read_text(encoding="utf-8"))
    corpus_items = corpus_doc.get("items") or []
    corpus_entries = [
        (
            str(ci.get("id", "bm25")),
            _raw_sha256(str(ci.get("answer", ""))),
            _answer_fingerprint(str(ci.get("answer", ""))),
            _answer_fingerprint(str(ci.get("prompt", ""))),
            _shingles_4gram(str(ci.get("answer", ""))),
        )
        for ci in corpus_items
        if isinstance(ci, dict)
    ]

    for p_entry in partition_items:
        item_id = p_entry["item_id"]
        for cid, c_sha, c_ans_fp, c_prompt_fp, c_sh in corpus_entries:
            if p_entry["raw_sha"] == c_sha or p_entry["ans_fp"] == c_ans_fp:
                raise ManifestValidationError(
                    f"BM25 corpus leakage detected: item '{item_id}' ({p_entry['raw_split']}) duplicates "
                    f"SafeBM25Retriever corpus item '{cid}'."
                )
            if p_entry["prompt_fp"] == c_prompt_fp:
                raise ManifestValidationError(
                    f"BM25 corpus leakage detected: item '{item_id}' ({p_entry['raw_split']}) shares exact prompt "
                    f"with SafeBM25Retriever corpus item '{cid}'."
                )
            sim = _jaccard_similarity(p_entry["shingles"], c_sh)
            if sim >= near_dup_threshold:
                raise ManifestValidationError(
                    f"BM25 corpus leakage detected: near-duplicate answer (4-gram Jaccard={sim:.2f}) between "
                    f"item '{item_id}' ({p_entry['raw_split']}) and SafeBM25Retriever corpus item '{cid}'."
                )


def load_and_validate_manifest(
    manifest_path: Path,
    *,
    near_dup_threshold: float = 0.65,
    bm25_corpus_path: Path | None = None,
    allow_synthetic_fixture_probe: bool = False,
) -> dict[str, Any]:
    """Validate benchmark manifest JSON schema, label provenance/honesty rules, pairwise split disjointness
    (`train`/`development`/`reference` vs `calibration` vs `test`/`locked_test`), and BM25 corpus anti-leakage.
    """
    raw_schema = json.loads(MANIFEST_SCHEMA_PATH.read_text(encoding="utf-8"))
    schema = copy.deepcopy(raw_schema)
    item_props = schema.get("properties", {}).get("items", {}).get("items", {}).get("properties")
    if isinstance(item_props, dict):
        item_props["split"] = {
            "type": "string",
            "enum": ["development", "reference", "calibration", "locked_test", "train", "test"],
        }
        item_props["skill"] = {"type": "string", "enum": ["writing", "speaking"]}
        item_props["task"] = {"type": "string", "enum": ["task2", "task1", "speaking_full"]}
        item_props.setdefault("mode", {"type": ["string", "null"], "enum": ["daily", "advanced", "mock", None]})
        item_props.setdefault("answer_sha256", {"type": ["string", "null"], "minLength": 64, "maxLength": 64})
        item_props.setdefault("label_provenance", {"type": ["string", "null"]})
        item_props.setdefault("slice_tag", {"type": ["string", "null"]})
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
        hl_branches = item_props.get("human_labels", {}).get("anyOf", [])
        for branch in hl_branches:
            if isinstance(branch, dict) and branch.get("type") == "object":
                b_props = branch.setdefault("properties", {})
                b_props.setdefault("label_provenance", {"type": ["string", "null"]})
                c_props = b_props.get("criteria", {}).get("properties")
                if isinstance(c_props, dict):
                    c_props.setdefault(
                        "FC", {"type": ["number", "null"], "minimum": 1.0, "maximum": 9.0, "multipleOf": 0.5}
                    )
                    c_props.setdefault(
                        "P", {"type": ["number", "null"], "minimum": 1.0, "maximum": 9.0, "multipleOf": 0.5}
                    )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    try:
        jsonschema.Draft202012Validator(schema).validate(manifest)
    except jsonschema.ValidationError as exc:
        raise ManifestValidationError(f"Schema validation failed: {exc.message}") from exc

    seen_ids: set[str] = set()
    by_partition: dict[str, list[dict[str, Any]]] = {
        "train": [],
        "calibration": [],
        "test": [],
    }

    for item in manifest["items"]:
        item_id = str(item["item_id"])
        if item_id in seen_ids:
            raise ManifestValidationError(f"Duplicate item_id '{item_id}'.")
        seen_ids.add(item_id)

        source_kind = str(item["source_kind"])
        raw_split = str(item["split"])
        partition = SPLIT_PARTITION_BY_NAME[raw_split]
        task = str(item["task"])
        prompt_str = str(item["prompt"])
        answer_str = str(item["answer"])

        if source_kind == "synthetic_input":
            if item.get("synthetic_label") != REQUIRED_SYNTHETIC_LABEL:
                raise ManifestValidationError(
                    f"Item '{item_id}' with source_kind='synthetic_input' must carry synthetic_label='{REQUIRED_SYNTHETIC_LABEL}'."
                )

        actual_sha = _raw_sha256(answer_str)
        declared_sha = item.get("answer_sha256")
        if isinstance(declared_sha, str) and declared_sha.lower() != actual_sha:
            raise ManifestValidationError(
                f"Item '{item_id}' answer_sha256 mismatch: expected '{actual_sha}', got '{declared_sha}'."
            )

        _validate_human_labels_and_provenance(
            manifest=manifest,
            item=item,
            item_id=item_id,
            task=task,
            allow_synthetic_fixture_probe=allow_synthetic_fixture_probe,
        )

        by_partition[partition].append(
            {
                "item_id": item_id,
                "raw_split": raw_split,
                "writer_group": str(item["writer_group"]),
                "prompt_group": str(item["prompt_group"]),
                "raw_sha": actual_sha,
                "ans_fp": _answer_fingerprint(answer_str),
                "prompt_fp": _answer_fingerprint(prompt_str),
                "prompt_ans_fp": _prompt_answer_fingerprint(prompt_str, answer_str),
                "shingles": _shingles_4gram(answer_str),
            }
        )

    # Pairwise cross-split leakage detection across (train, calibration), (train, test), and (calibration, test)
    partition_pairs = (("train", "calibration"), ("train", "test"), ("calibration", "test"))
    for p_left, p_right in partition_pairs:
        left_items = by_partition[p_left]
        right_items = by_partition[p_right]
        if not left_items or not right_items:
            continue

        left_writers = {e["writer_group"] for e in left_items}
        right_writers = {e["writer_group"] for e in right_items}
        leaked_writers = sorted(left_writers & right_writers)
        if leaked_writers:
            raise ManifestValidationError(
                f"Split leakage detected: writer_group(s) {leaked_writers} cross '{p_left}' and '{p_right}' splits."
            )

        left_prompts = {e["prompt_group"] for e in left_items}
        right_prompts = {e["prompt_group"] for e in right_items}
        leaked_prompts = sorted(left_prompts & right_prompts)
        if leaked_prompts:
            raise ManifestValidationError(
                f"Split leakage detected: prompt_group(s) {leaked_prompts} cross '{p_left}' and '{p_right}' splits."
            )

        for li in left_items:
            for ri in right_items:
                if (
                    li["raw_sha"] == ri["raw_sha"]
                    or li["ans_fp"] == ri["ans_fp"]
                    or li["prompt_ans_fp"] == ri["prompt_ans_fp"]
                ):
                    raise ManifestValidationError(
                        f"Split leakage detected: exact duplicate answer or prompt+answer collision between "
                        f"'{ri['item_id']}' ({ri['raw_split']}) and '{li['item_id']}' ({li['raw_split']})."
                    )
                sim = _jaccard_similarity(li["shingles"], ri["shingles"])
                if sim >= near_dup_threshold:
                    raise ManifestValidationError(
                        f"Split leakage detected: near-duplicate answer (4-gram Jaccard={sim:.2f}) between "
                        f"'{ri['item_id']}' ({ri['raw_split']}) and '{li['item_id']}' ({li['raw_split']})."
                    )

    # BM25 retrieval corpus disjointness against calibration and locked_test/test holdouts
    for holdout_partition in ("calibration", "test"):
        _check_bm25_corpus_disjointness(
            partition_items=by_partition[holdout_partition],
            partition_name=holdout_partition,
            bm25_corpus_path=bm25_corpus_path,
            near_dup_threshold=near_dup_threshold,
        )

    return manifest
