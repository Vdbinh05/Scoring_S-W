"""Authoritative calibration artifact gate (`BE-001`) and canonical model-family resolution (`BE-002`).

Invariants:
1. Arbitrary `CALIBRATION_VERSION` config strings NEVER unlock `quality="calibrated"` or `mode="mock"`.
2. Fixture models (`deterministic-synthetic-stub*`, `is_fixture=True`), random routers (`openrouter/free`),
   unverified config fallbacks (`unverified-config:*`), and unknown model strings NEVER qualify as calibrated
   and NEVER satisfy dual-examiner model-family independence.
3. Cross-provider or alias equivalents serving the same underlying model lineage (e.g., `llama-*` on Groq vs
   `meta-llama/*` on OpenRouter; `gemini-*` on Gemini vs `google/gemma-*` on OpenRouter) map to ONE canonical
   family (`"meta-llama"`, `"google"`) and DO NOT count as independent examiners.
4. This repository currently ships ZERO human-paired calibration artifacts (`labeled_human_count == 0`);
   `VERIFIED_CALIBRATION_ARTIFACTS` therefore remains empty (`MappingProxyType({})`) until a verified
   human cohort artifact manifest is formally audited and pinned by SHA-256.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION

_KNOWN_PROVIDER_PREFIXES: frozenset[str] = frozenset(
    {
        "groq",
        "gemini",
        "openrouter",
        "claude",
        "anthropic",
        "openai",
        "ollama_local",
        "ollama",
    }
)

_ROUTING_TIER_SUFFIXES: tuple[str, ...] = (
    ":free",
    ":nitro",
    ":extended",
    ":exacto",
    ":floor",
    ":online",
    ":thinking",
)

_FIXTURE_PROVIDER_PREFIXES: tuple[str, ...] = (
    "deterministic-synthetic-stub",
    "fixture",
    "synthetic",
)

_FIXTURE_MODEL_PREFIXES: tuple[str, ...] = (
    "deterministic-synthetic-stub",
    "fixture",
    "synthetic-",
    "stub-",
    "mock-",
    "fake-",
)

_NON_DETERMINISTIC_ROUTER_SLUGS: frozenset[str] = frozenset(
    {
        "",
        "openrouter/free",
        "openrouter/auto",
        "free",
        "auto",
        "router",
        "default",
        "unknown",
        "fixture",
    }
)


def _is_valid_sha256_hex(value: str) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdefABCDEF" for ch in value)
    )


def is_fixture_model(
    model_id_or_name: str | None,
    *,
    provider_id: str | None = None,
    is_fixture: bool = False,
) -> bool:
    """Return True if the examiner or reported `model_id` is a synthetic/deterministic fixture."""
    if is_fixture:
        return True
    if isinstance(provider_id, str):
        prov_norm = provider_id.strip().lower()
        if prov_norm.startswith(_FIXTURE_PROVIDER_PREFIXES):
            return True
    if not isinstance(model_id_or_name, str):
        return False
    raw = model_id_or_name.strip().lower()
    if not raw:
        return False
    if "deterministic-synthetic-stub" in raw:
        return True
    if raw.startswith(_FIXTURE_MODEL_PREFIXES):
        return True
    first_seg, sep, rest = raw.partition(":")
    if sep == ":" and (
        first_seg.startswith(_FIXTURE_PROVIDER_PREFIXES)
        or rest.strip().startswith(_FIXTURE_MODEL_PREFIXES)
    ):
        return True
    return False


def _normalize_model_slug(model_id_or_name: str) -> str | None:
    raw = model_id_or_name.strip().lower()
    if not raw or "\x00" in raw or "unverified" in raw:
        return None

    first_seg, sep, rest = raw.partition(":")
    if sep == ":" and first_seg in _KNOWN_PROVIDER_PREFIXES:
        slug = rest.strip()
    else:
        slug = raw

    if not slug or "unverified" in slug:
        return None

    for suffix in _ROUTING_TIER_SUFFIXES:
        if slug.endswith(suffix):
            slug = slug[: -len(suffix)].strip()

    if slug in _NON_DETERMINISTIC_ROUTER_SLUGS or slug.endswith(("/free", "/auto")):
        return None
    return slug


def resolve_model_family(
    model_id_or_name: str | None,
    provider_id: str | None = None,
    *,
    is_fixture: bool = False,
) -> str | None:
    """Resolve a model identifier (with or without provider prefix / `:free` tag) to its canonical model family.

    Returns `None` for fixtures, random/dynamic routers (`openrouter/free`), `unverified-config:*` strings,
    and unrecognized model identifiers so non-verified models can never accidentally satisfy `fam_a != fam_b`.
    """
    if is_fixture_model(model_id_or_name, provider_id=provider_id, is_fixture=is_fixture):
        return None
    if not isinstance(model_id_or_name, str):
        return None

    slug = _normalize_model_slug(model_id_or_name)
    if slug is None:
        return None

    # 1. Meta Llama lineage (including Groq `llama-*`, OpenRouter `meta-llama/*`, and Llama fine-tunes)
    if (
        slug.startswith(("llama-", "llama3", "llama4", "meta-llama/", "meta/llama"))
        or "/llama-" in slug
        or "/llama3" in slug
        or "/llama4" in slug
    ):
        return "meta-llama"

    # 2. Google Gemini & Gemma lineage (Gemini API `gemini-*` shares `"google"` family with OpenRouter `google/gemma-*`)
    if (
        slug.startswith(
            (
                "gemini-",
                "gemma-",
                "gemma2-",
                "gemma3-",
                "gemma4-",
                "google/gemini",
                "google/gemma",
                "models/gemini",
                "models/gemma",
            )
        )
        or "/gemini-" in slug
        or "/gemma-" in slug
        or "/gemma2-" in slug
        or "/gemma3-" in slug
        or "/gemma4-" in slug
    ):
        return "google"

    # 3. OpenAI GPT / GPT-OSS / o-series lineage
    if (
        slug.startswith(("openai/gpt-", "openai/o1", "openai/o3", "openai/o4", "gpt-", "o1-", "o3-", "o4-"))
        or "/gpt-oss-" in slug
        or "/gpt-4" in slug
        or "/gpt-5" in slug
    ):
        return "openai-oss"

    # 4. NVIDIA Nemotron lineage (non-Llama Nemotron-3 / Nemotron-H architectures)
    if slug.startswith(("nvidia/nemotron", "nemotron-")) or "/nemotron-" in slug:
        return "nvidia-nemotron"

    # 5. Liquid Foundation Models (`liquid/lfm-*`)
    if slug.startswith(("liquid/lfm", "lfm-")) or "/lfm-" in slug:
        return "liquid"

    # 6. Baidu ERNIE (`baidu/ernie-*`)
    if slug.startswith(("baidu/ernie", "ernie-")) or "/ernie-" in slug:
        return "baidu"

    # 7. Anthropic Claude (`claude-*`, `anthropic/claude-*`)
    if slug.startswith(("claude-", "anthropic/claude")) or "/claude-" in slug:
        return "anthropic"

    # 8. Alibaba Qwen (`qwen/*`, `qwen-*`)
    if slug.startswith(("qwen/", "qwen-", "qwen2", "qwen3")) or "/qwen" in slug:
        return "qwen"

    # 9. Mistral / Mixtral (`mistralai/*`, `mistral-*`, `mixtral-*`)
    if (
        slug.startswith(("mistralai/", "mistral-", "mixtral-", "codestral-"))
        or "/mistral-" in slug
        or "/mixtral-" in slug
    ):
        return "mistral"

    # 10. DeepSeek (`deepseek/*`, `deepseek-*`)
    if slug.startswith(("deepseek/", "deepseek-")) or "/deepseek-" in slug:
        return "deepseek"

    return None


def is_verified_reported_model_id(
    model_id_or_name: str | None,
    *,
    provider_id: str | None = None,
    is_fixture: bool = False,
) -> bool:
    """Return True iff `model_id_or_name` resolves to a concrete verified non-fixture model family."""
    return (
        resolve_model_family(
            model_id_or_name,
            provider_id=provider_id,
            is_fixture=is_fixture,
        )
        is not None
    )


def are_independent_model_families(
    model_a: str | None,
    model_b: str | None,
    *,
    provider_a: str | None = None,
    provider_b: str | None = None,
    is_fixture_a: bool = False,
    is_fixture_b: bool = False,
) -> bool:
    """Return True iff both models belong to known verified non-fixture model families AND those families differ."""
    fam_a = resolve_model_family(model_a, provider_id=provider_a, is_fixture=is_fixture_a)
    fam_b = resolve_model_family(model_b, provider_id=provider_b, is_fixture=is_fixture_b)
    return fam_a is not None and fam_b is not None and fam_a != fam_b


@dataclass(slots=True, frozen=True)
class CalibrationArtifactEntry:
    """Immutable manifest entry binding a verified human-calibrated cohort to exact model, rubric, and protocol."""

    calibration_version: str
    rubric_version: str
    protocol_version: str
    cohort_id: str
    min_human_paired_samples: int
    artifact_sha256: str
    model_id: str | None = None
    allowed_model_ids: frozenset[str] = field(default_factory=frozenset)
    verified_human_cohort: bool = True

    def __post_init__(self) -> None:
        merged = set(self.allowed_model_ids)
        if self.model_id:
            merged.add(self.model_id)
        object.__setattr__(self, "allowed_model_ids", frozenset(m.strip() for m in merged if m and m.strip()))


@dataclass(slots=True, frozen=True)
class CalibrationGateDecision:
    verified: bool
    effective_calibration_version: str | None
    reason_code: str | None = None
    cohort_id: str | None = None
    artifact_sha256: str | None = None

    def __bool__(self) -> bool:
        return self.verified


# Authoritative production registry: CLOSED (empty) because the repo currently contains zero verified human calibration artifacts.
VERIFIED_CALIBRATION_ARTIFACTS: Mapping[str, CalibrationArtifactEntry] = MappingProxyType({})


def evaluate_calibration_gate(
    calibration_version: str | None,
    model_id: str | None = None,
    rubric_version: str = RUBRIC_VERSION,
    protocol_version: str = PROTOCOL_VERSION,
    *,
    is_fixture: bool = False,
    provider_id: str | None = None,
    secondary_model_id: str | None = None,
    secondary_provider_id: str | None = None,
    secondary_is_fixture: bool = False,
    require_model_match: bool = True,
    registry: Mapping[str, CalibrationArtifactEntry] | None = None,
) -> CalibrationGateDecision:
    """Evaluate whether `(calibration_version, model_id, rubric_version, protocol_version, cohort)` passes the gate."""
    if not isinstance(calibration_version, str) or not calibration_version.strip():
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_version_missing",
        )

    if is_fixture_model(model_id, provider_id=provider_id, is_fixture=is_fixture) or is_fixture_model(
        secondary_model_id,
        provider_id=secondary_provider_id,
        is_fixture=secondary_is_fixture,
    ):
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="fixture_examiner_uncalibrated",
        )

    ver = calibration_version.strip()
    active_registry = VERIFIED_CALIBRATION_ARTIFACTS if registry is None else registry
    entry = active_registry.get(ver)
    if entry is None or entry.calibration_version != ver:
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_artifact_not_found",
        )

    if (
        not entry.verified_human_cohort
        or entry.min_human_paired_samples < 1
        or not isinstance(entry.cohort_id, str)
        or not entry.cohort_id.strip()
        or not _is_valid_sha256_hex(entry.artifact_sha256)
        or not entry.allowed_model_ids
    ):
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_cohort_unverified",
        )

    # Every pinned model inside the artifact MUST itself be a verified non-fixture model
    if any(not is_verified_reported_model_id(pinned) for pinned in entry.allowed_model_ids):
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_artifact_contains_unverified_model",
        )

    if entry.rubric_version != rubric_version:
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_rubric_mismatch",
        )

    if entry.protocol_version != protocol_version:
        return CalibrationGateDecision(
            verified=False,
            effective_calibration_version=None,
            reason_code="calibration_protocol_mismatch",
        )

    if require_model_match:
        if not isinstance(model_id, str) or not model_id.strip():
            return CalibrationGateDecision(
                verified=False,
                effective_calibration_version=None,
                reason_code="unverified_model_identity",
            )
        norm_primary = model_id.strip()
        if not is_verified_reported_model_id(
            norm_primary, provider_id=provider_id, is_fixture=is_fixture
        ):
            return CalibrationGateDecision(
                verified=False,
                effective_calibration_version=None,
                reason_code="unverified_model_identity",
            )
        if norm_primary not in entry.allowed_model_ids:
            return CalibrationGateDecision(
                verified=False,
                effective_calibration_version=None,
                reason_code="calibration_model_mismatch",
            )

    if secondary_model_id is not None:
        norm_secondary = secondary_model_id.strip() if isinstance(secondary_model_id, str) else ""
        if (
            not norm_secondary
            or not is_verified_reported_model_id(
                norm_secondary,
                provider_id=secondary_provider_id,
                is_fixture=secondary_is_fixture,
            )
            or norm_secondary not in entry.allowed_model_ids
        ):
            return CalibrationGateDecision(
                verified=False,
                effective_calibration_version=None,
                reason_code="calibration_secondary_model_mismatch",
            )
        if model_id is not None and not are_independent_model_families(
            model_id,
            norm_secondary,
            provider_a=provider_id,
            provider_b=secondary_provider_id,
            is_fixture_a=is_fixture,
            is_fixture_b=secondary_is_fixture,
        ):
            return CalibrationGateDecision(
                verified=False,
                effective_calibration_version=None,
                reason_code="dual_examiner_family_unavailable",
            )

    return CalibrationGateDecision(
        verified=True,
        effective_calibration_version=ver,
        reason_code=None,
        cohort_id=entry.cohort_id,
        artifact_sha256=entry.artifact_sha256,
    )


def verify_calibration_gate(
    calibration_version: str | None,
    model_id: str | None = None,
    rubric_version: str = RUBRIC_VERSION,
    protocol_version: str = PROTOCOL_VERSION,
    *,
    is_fixture: bool = False,
    provider_id: str | None = None,
    secondary_model_id: str | None = None,
    secondary_provider_id: str | None = None,
    secondary_is_fixture: bool = False,
    registry: Mapping[str, CalibrationArtifactEntry] | None = None,
) -> bool:
    """Authoritative boolean predicate required before emitting `quality='calibrated'`."""
    return evaluate_calibration_gate(
        calibration_version=calibration_version,
        model_id=model_id,
        rubric_version=rubric_version,
        protocol_version=protocol_version,
        is_fixture=is_fixture,
        provider_id=provider_id,
        secondary_model_id=secondary_model_id,
        secondary_provider_id=secondary_provider_id,
        secondary_is_fixture=secondary_is_fixture,
        require_model_match=True,
        registry=registry,
    ).verified


def has_verified_mock_calibration(
    calibration_version: str | None,
    *,
    model_id: str | None = None,
    secondary_model_id: str | None = None,
    rubric_version: str = RUBRIC_VERSION,
    protocol_version: str = PROTOCOL_VERSION,
    is_fixture: bool = False,
    provider_id: str | None = None,
    secondary_provider_id: str | None = None,
    secondary_is_fixture: bool = False,
    registry: Mapping[str, CalibrationArtifactEntry] | None = None,
) -> bool:
    """Shared predicate for `/api/v1/capabilities`, `AssessmentWorker`, and `execute_blind_task2_scoring`.

    When called pre-dispatch without a runtime `model_id` (e.g. `has_verified_mock_calibration(settings.calibration_version)`),
    verifies that `calibration_version` exists in the verified artifact registry for the active rubric & protocol,
    is not backed by a fixture, and pins at least 2 distinct verified canonical model families (`LEARNER-DEFECT-04`).
    When `model_id` / `secondary_model_id` are supplied, additionally enforces exact model-ID membership and
    distinct model-family independence.
    """
    decision = evaluate_calibration_gate(
        calibration_version=calibration_version,
        model_id=model_id,
        rubric_version=rubric_version,
        protocol_version=protocol_version,
        is_fixture=is_fixture,
        provider_id=provider_id,
        secondary_model_id=secondary_model_id,
        secondary_provider_id=secondary_provider_id,
        secondary_is_fixture=secondary_is_fixture,
        require_model_match=model_id is not None,
        registry=registry,
    )
    if not decision.verified or not isinstance(calibration_version, str):
        return False

    active_registry = VERIFIED_CALIBRATION_ARTIFACTS if registry is None else registry
    entry = active_registry.get(calibration_version.strip())
    if entry is None:
        return False
    distinct_families = {resolve_model_family(m) for m in entry.allowed_model_ids} - {None}
    return len(distinct_families) >= 2
