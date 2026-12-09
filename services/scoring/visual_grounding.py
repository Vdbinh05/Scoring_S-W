"""Academic Writing Task 1 visual grounding, clean-room approved stimulus catalog, and multimodal vision extractors.

Invariants (`sw-api-v2` Campaign 16):
- Chart/table/map/diagram facts are NEVER inferred or fabricated from candidate `answer` prose.
- `APPROVED_VISUAL_STIMULI` provides 6 clean-room synthetic stimuli (`synthetic_input; not an accuracy measurement`).
- Private uploads require source-bound facts from the local optical and geometric verifier. A digest or visual
  extraction proposal alone cannot supply facts to the Writing examiner.
- `DeterministicVisualFixtureExtractor` runs strictly when `enable_deterministic_fixture_examiner=True` and tags
  provenance `"deterministic_fixture_not_real_vision; synthetic_input; not an accuracy measurement"`.
- `CloudMultimodalVisionExtractor` (`GroqVisionExtractor` on `qwen/qwen3.8-27b`, `GeminiVisionExtractor` on active
  Gemini models) enforces `consent_cloud_image=True` BEFORE reading API credentials or base64-encoding image bytes,
  validates HTTPS SSRF allowlists, verifies free-tier gates, validates `<= 5 MiB` image headers, reserves/settles
  `QuotaManager` units, sets `follow_redirects=False`, and rejects empty or placeholder facts.
- `build_grounded_writing_prompt` prepares transient scoring context for `AssessmentWorker` without mutating
  `Submission.prompt` or `Submission.answer`, keeping `module="general_training"` authoritative as `gt_letter`
  even when everyday nouns like `"table"`, `"map"`, or `"figure"` appear in the prompt.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

import httpx
from app.ids import utc_now
from app.schemas_v2 import (
    GtLetterContextDTO,
    ModelRunProvenanceDTO,
    PromptSnapshotV2DTO,
    StimulusKind,
    StimulusSource,
    StructuredVisualContextDTO,
    VisualGroundingSummaryDTO,
    WritingModule,
)
from pydantic import ValidationError

from services.providers.adapters import (
    GEMINI_ACTIVE_ALLOWLIST,
    GEMINI_DEPRECATED_MODELS,
    _extract_chat_completions_payload,
    _extract_gemini_payload,
    _parse_retry_after,
    _strip_reasoning_and_code_fences,
    validate_provider_endpoint_url,
)
from services.providers.base import (
    ExaminerOutputParseError,
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.quota.manager import QuotaError, QuotaManager
from services.scoring.chart_ocr_runtime import ready_chart_ocr
from services.scoring.private_visual_evidence import verify_private_visual
from services.storage.guards import StorageGuardError
from services.storage.image_guards import (
    VISUAL_ASSET_MAX_BYTES,
    inspect_and_validate_image_bytes,
    inspect_visual_content,
    read_private_visual_bytes,
)

SYNTHETIC_PROVENANCE = "synthetic_input; not an accuracy measurement"
FIXTURE_VISION_PROVENANCE = (
    "deterministic_fixture_not_real_vision; synthetic_input; not an accuracy measurement"
)

ALLOWED_STIMULUS_KINDS: frozenset[str] = frozenset(
    {
        "bar_chart",
        "line_graph",
        "pie_chart",
        "table",
        "map",
        "process_diagram",
        "mixed_chart",
    }
)

GROQ_VISION_ALLOWLIST: frozenset[str] = frozenset({"qwen/qwen3.8-27b"})

APPROVED_VISUAL_STIMULI: dict[str, StructuredVisualContextDTO] = {
    "acad-solar-bar-2018-2024-v1": StructuredVisualContextDTO(
        stimulus_kind="bar_chart",
        title="Household Solar Adoption (%) 2018-2024",
        unit="percent",
        time_points=["2018", "2021", "2024"],
        facts=[
            "North Coast: 12% (2018), 24% (2021), 39% (2024)",
            "Central Valley: 18% (2018), 29% (2021), 44% (2024)",
            "Highland Basin: 7% (2018), 9% (2021), 14% (2024)",
        ],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
    "acad-transit-line-2015-2025-v1": StructuredVisualContextDTO(
        stimulus_kind="line_graph",
        title="Annual Urban Public Transit Ridership (Millions) 2015-2025",
        unit="million_passenger_trips",
        time_points=["2015", "2018", "2021", "2025"],
        facts=[
            "Metro Rail: 42.0M (2015), 51.5M (2018), 38.0M (2021), 64.5M (2025)",
            "Express Bus: 58.0M (2015), 55.0M (2018), 41.0M (2021), 49.0M (2025)",
            "Harbor Ferry: 9.5M (2015), 11.0M (2018), 8.0M (2021), 14.5M (2025)",
        ],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
    "acad-water-table-2024-v1": StructuredVisualContextDTO(
        stimulus_kind="table",
        title="Municipal Freshwater Use by Sector (2024)",
        unit="litres_per_capita_day",
        time_points=["2024"],
        facts=[
            "Rivergate: Residential=145, Agriculture=210, Industry=85",
            "Oakridge: Residential=132, Agriculture=310, Industry=64",
            "Bayview: Residential=158, Agriculture=95, Industry=140",
        ],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
    "acad-harbor-map-redevelopment-v1": StructuredVisualContextDTO(
        stimulus_kind="map",
        title="East Harbor Waterfront Layout: 2005 vs Redevelopment Plan",
        unit=None,
        time_points=["2005", "Planned"],
        facts=[
            "North Pier cargo warehouses (2005) converted into public promenade and transit plaza (Planned)",
            "West Dock vehicle ferry slip relocated south of harbor mouth; pedestrian bridge added across inner basin",
            "Eastern coastal marshland preserved as green buffer zone without commercial construction",
        ],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
    "acad-glass-recycling-process-v1": StructuredVisualContextDTO(
        stimulus_kind="process_diagram",
        title="Closed-Loop Municipal Glass Container Recycling Process",
        unit=None,
        time_points=[],
        facts=[
            "Used household glass containers are collected, cleaned of non-glass contaminants, and optically sorted into clear, green, and amber streams",
            "Sorted glass is crushed into cullet, melted at 1500 C with raw sand and soda ash, molded into new bottles, annealed, and distributed",
        ],
        stages=[
            "Stage 1: Kerbside glass collection and transport to recovery facility",
            "Stage 2: Contaminant removal and optical color sorting",
            "Stage 3: Crushing sorted glass into cullet",
            "Stage 4: Furnace melting at 1500 C and bottle molding",
            "Stage 5: Annealing inspection and retail distribution",
        ],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
    "acad-energy-pie-mix-v1": StructuredVisualContextDTO(
        stimulus_kind="pie_chart",
        title="Regional Electricity Generation Mix (%) in 2014 and 2024",
        unit="percent",
        time_points=["2014", "2024"],
        facts=[
            "Wind & Solar: 14% (2014) -> 38% (2024)",
            "Hydroelectric: 26% (2014) -> 27% (2024)",
            "Natural Gas: 35% (2014) -> 25% (2024)",
            "Coal: 25% (2014) -> 10% (2024)",
        ],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    ),
}

_PLACEHOLDER_FACT_PATTERNS: frozenset[str] = frozenset(
    {
        "unknown",
        "n/a",
        "na",
        "none",
        "null",
        "unreadable",
        "not visible",
        "cannot determine",
        "cannot read",
        "no data",
        "placeholder",
        "hallucinated",
        "tbd",
        "...",
    }
)

_VISION_SYSTEM_PROMPT = (
    "You are a deterministic IELTS Academic Writing Task 1 visual stimulus extractor. "
    "Extract ONLY objective, directly legible facts, series values, labels, spatial changes, or process stages "
    "visible in the provided chart/table/map/diagram image. "
    "NEVER guess, extrapolate, or hallucinate unreadable numbers. If the image is blank, illegible, or contains "
    "no verifiable data facts, return {\"unreadable\": true, \"facts\": []}. "
    "Respond strictly with a single JSON object containing keys: "
    "stimulus_kind, title, unit, time_points (array of strings), facts (array of non-empty factual strings), "
    "stages (array of strings)."
)


def _build_vision_user_prompt(expected_kind: str) -> str:
    return (
        f"Extract verifiable visual facts from this Academic Task 1 stimulus (expected kind: {expected_kind}). "
        "Return strict JSON only."
    )


def _is_meaningful_fact(raw_fact: Any) -> str | None:
    if not isinstance(raw_fact, str) or "\x00" in raw_fact:
        return None
    cleaned = raw_fact.strip()
    if not (4 <= len(cleaned) <= 500):
        return None
    low = cleaned.lower().strip(" .,:;-_()[]{}")
    if low in _PLACEHOLDER_FACT_PATTERNS:
        return None
    if any(
        phrase in low
        for phrase in (
            "cannot be determined from",
            "image is unreadable",
            "no chart visible",
            "hallucinated",
            "unable to extract",
        )
    ):
        return None
    if not any(ch.isalnum() for ch in cleaned):
        return None
    return cleaned


def coerce_structured_visual_context(
    raw: StructuredVisualContextDTO | Mapping[str, Any] | str | None,
) -> StructuredVisualContextDTO | None:
    """Validate and coerce inline/JSON `StructuredVisualContextDTO`, returning `None` if missing or invalid."""
    if raw is None:
        return None
    obj: Any = raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            obj = json.loads(stripped)
        except ValueError:
            return None
    if isinstance(obj, StructuredVisualContextDTO):
        dto = obj
    elif isinstance(obj, Mapping):
        try:
            dto = StructuredVisualContextDTO.model_validate(dict(obj))
        except ValidationError:
            return None
    else:
        return None

    valid_facts = [f for raw_f in dto.facts if (f := _is_meaningful_fact(raw_f)) is not None]
    if not valid_facts:
        return None
    if len(valid_facts) == len(dto.facts) and all(a == b for a, b in zip(valid_facts, dto.facts, strict=True)):
        return dto
    return StructuredVisualContextDTO(
        stimulus_kind=dto.stimulus_kind,
        title=dto.title,
        unit=dto.unit,
        time_points=list(dto.time_points),
        facts=valid_facts,
        stages=list(dto.stages),
        source_provenance=dto.source_provenance,
    )


def _coerce_gt_letter_context(
    raw: GtLetterContextDTO | Mapping[str, Any] | str | None,
) -> GtLetterContextDTO | None:
    if raw is None:
        return None
    if isinstance(raw, GtLetterContextDTO):
        return raw
    obj: Any = raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            obj = json.loads(stripped)
        except ValueError:
            return None
    if isinstance(obj, Mapping):
        try:
            return GtLetterContextDTO.model_validate(dict(obj))
        except ValidationError:
            return None
    return None


def parse_structured_visual_context_json(
    raw_text: str,
    *,
    expected_stimulus_kind: StimulusKind = "bar_chart",
    source_provenance: str,
    provider_reported_units: int | None = None,
) -> StructuredVisualContextDTO:
    """Parse and strictly validate multimodal vision JSON output into `StructuredVisualContextDTO`."""
    try:
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Vision extractor output text is empty.")
        cleaned = _strip_reasoning_and_code_fences(raw_text, provider_reported_units=provider_reported_units)
        data = json.loads(cleaned)
        if not isinstance(data, dict):
            raise ValueError("Vision extractor output is not a JSON object.")
        if data.get("unreadable") is True or data.get("uncertain") is True:
            raise ValueError("Vision extractor flagged stimulus as unreadable or uncertain.")

        raw_kind = data.get("stimulus_kind", expected_stimulus_kind)
        if not isinstance(raw_kind, str) or raw_kind.strip() not in ALLOWED_STIMULUS_KINDS:
            raise ValueError(f"Invalid vision stimulus_kind: {raw_kind!r}.")
        kind_val: StimulusKind = raw_kind.strip()  # type: ignore[assignment]

        raw_title = data.get("title")
        if raw_title is not None and (not isinstance(raw_title, str) or "\x00" in raw_title):
            raise ValueError("Vision title must be string or null.")
        title_val = raw_title.strip()[:256] if isinstance(raw_title, str) and raw_title.strip() else None

        raw_unit = data.get("unit")
        if raw_unit is not None and (not isinstance(raw_unit, str) or "\x00" in raw_unit):
            raise ValueError("Vision unit must be string or null.")
        unit_val = raw_unit.strip()[:64] if isinstance(raw_unit, str) and raw_unit.strip() else None

        raw_tp = data.get("time_points", [])
        if raw_tp is None:
            raw_tp = []
        if not isinstance(raw_tp, list) or len(raw_tp) > 24:
            raise ValueError("Vision time_points must be a list of at most 24 strings.")
        tp_val: list[str] = []
        for item in raw_tp:
            if not isinstance(item, str) or "\x00" in item:
                raise ValueError("Vision time_points entries must be strings.")
            s = item.strip()
            if s:
                tp_val.append(s[:64])

        raw_facts = data.get("facts")
        if not isinstance(raw_facts, list) or not raw_facts or len(raw_facts) > 50:
            raise ValueError("Vision output missing non-empty facts list.")
        facts_val: list[str] = []
        for raw_f in raw_facts:
            checked = _is_meaningful_fact(raw_f)
            if checked is None:
                raise ValueError("Vision output contained empty, placeholder, or unverified fact entry.")
            facts_val.append(checked)

        raw_stages = data.get("stages", [])
        if raw_stages is None:
            raw_stages = []
        if not isinstance(raw_stages, list) or len(raw_stages) > 24:
            raise ValueError("Vision stages must be a list of at most 24 strings.")
        stages_val: list[str] = []
        for st in raw_stages:
            if not isinstance(st, str) or "\x00" in st:
                raise ValueError("Vision stages entries must be strings.")
            s = st.strip()
            if s:
                stages_val.append(s[:300])

        return StructuredVisualContextDTO(
            stimulus_kind=kind_val,
            title=title_val,
            unit=unit_val,
            time_points=tp_val,
            facts=facts_val,
            stages=stages_val,
            source_provenance=source_provenance[:256],
        )
    except ExaminerOutputParseError:
        raise
    except (ValueError, ValidationError) as exc:
        raise ExaminerOutputParseError(
            f"Vision extraction validation failed: {exc}",
            provider_reported_units=provider_reported_units,
        ) from exc


@dataclass(slots=True, frozen=True)
class VisualExtractionResult:
    context: StructuredVisualContextDTO
    provider_id: str
    model_version: str
    extraction_provenance: str
    is_fixture: bool = False
    provider_reported_units: int | None = None


class VisualExtractionPort(Protocol):
    provider_id: str
    model_version: str
    is_fixture: bool

    async def extract(
        self,
        image_bytes: bytes,
        *,
        media_type: str = "image/png",
        stimulus_kind: StimulusKind = "bar_chart",
        consent_cloud_image: bool = False,
        user_id: str | None = None,
        job_id: str | None = None,
        usage_event_key: str | None = None,
    ) -> VisualExtractionResult: ...


class DeterministicVisualFixtureExtractor:
    """Explicit offline deterministic visual fixture extractor (`ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true` only)."""

    provider_id = "deterministic-visual-fixture"
    model_version = "deterministic-visual-fixture-v1"
    is_fixture = True
    is_cloud = False

    def __init__(self, *, enable_deterministic_fixture_examiner: bool = True) -> None:
        if not enable_deterministic_fixture_examiner:
            raise ProviderPolicyError(
                self.provider_id,
                "disabled_by_policy",
                "DeterministicVisualFixtureExtractor requires ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true.",
            )
        self._enabled = True

    async def extract(
        self,
        image_bytes: bytes,
        *,
        media_type: str = "image/png",
        stimulus_kind: StimulusKind = "bar_chart",
        consent_cloud_image: bool = False,
        user_id: str | None = None,
        job_id: str | None = None,
        usage_event_key: str | None = None,
    ) -> VisualExtractionResult:
        del consent_cloud_image, user_id, job_id, usage_event_key
        img_meta = inspect_and_validate_image_bytes(
            image_bytes,
            media_type,
            max_bytes=VISUAL_ASSET_MAX_BYTES,
        )
        kind: StimulusKind = (
            stimulus_kind if stimulus_kind in ALLOWED_STIMULUS_KINDS else "bar_chart"
        )
        tag = img_meta.sha256[:8]
        v_a = 15 + (int(tag[:2], 16) % 30)
        v_b = v_a + 12
        v_c = 10 + (int(tag[2:4], 16) % 25)

        stages: list[str] = []
        if kind == "process_diagram":
            stages = [
                f"Stage 1: Raw intake and screening (fixture_sha={tag})",
                "Stage 2: Primary transformation and thermal processing",
                "Stage 3: Quality check and final distribution",
            ]
            facts = [
                f"Three-stage closed process diagram ({img_meta.width_px}x{img_meta.height_px} px, sha={tag})",
                f"Throughput yield ratio: Stage 1={v_a}%, Stage 2={v_b}%, Stage 3={v_c}%",
            ]
            tp: list[str] = []
            unit: str | None = None
        elif kind == "map":
            facts = [
                f"Northern zone converted from industrial storage to civic park (fixture_sha={tag})",
                f"Southern access road widened with dedicated pedestrian walkway ({img_meta.width_px}x{img_meta.height_px} px)",
            ]
            tp = ["Baseline", "Redeveloped"]
            unit = None
        else:
            facts = [
                f"Series Alpha: {v_a} (2020) -> {v_b} (2024) [fixture_sha={tag}]",
                f"Series Beta: {v_c} (2020) -> {v_c + 9} (2024) [{img_meta.width_px}x{img_meta.height_px} px]",
            ]
            tp = ["2020", "2024"]
            unit = "index_units"

        ctx = StructuredVisualContextDTO(
            stimulus_kind=kind,
            title=f"Deterministic Fixture Stimulus ({kind}, sha={tag})",
            unit=unit,
            time_points=tp,
            facts=facts,
            stages=stages,
            source_provenance=FIXTURE_VISION_PROVENANCE,
        )
        return VisualExtractionResult(
            context=ctx,
            provider_id=self.provider_id,
            model_version=self.model_version,
            extraction_provenance=FIXTURE_VISION_PROVENANCE,
            is_fixture=True,
            provider_reported_units=None,
        )


class CloudMultimodalVisionExtractor:
    """Base cloud multimodal vision extractor enforcing consent-first, SSRF allowlist, free-tier gates, and QuotaManager."""

    provider_id: str = "cloud_vision"
    model_version: str = "unknown"
    is_fixture: bool = False
    is_cloud: bool = True

    def __init__(
        self,
        *,
        provider_id: str,
        model: str,
        api_key_getter: Callable[[], str | None],
        breakers: CircuitBreakerRegistry | None = None,
        quota_manager: QuotaManager | None = None,
        quota_budget_limit: int = 100,
        quota_max_concurrent: int = 2,
        default_user_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.model = model
        self.model_version = model
        self._api_key_getter = api_key_getter
        self._breakers = breakers or CircuitBreakerRegistry()
        self._quota_manager = quota_manager
        self._quota_budget_limit = max(0, int(quota_budget_limit))
        self._quota_max_concurrent = max(1, int(quota_max_concurrent))
        self._default_user_id = default_user_id
        self._transport = transport

    def _preflight_tier_gate(self) -> None:
        return None

    def _build_request(
        self,
        *,
        api_key: str,
        media_type: str,
        b64_image: str,
        stimulus_kind: StimulusKind,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        raise NotImplementedError

    def _extract_upstream_response(self, resp: httpx.Response) -> tuple[str, str | None, int | None]:
        raise NotImplementedError

    async def extract(
        self,
        image_bytes: bytes,
        *,
        media_type: str = "image/png",
        stimulus_kind: StimulusKind = "bar_chart",
        consent_cloud_image: bool = False,
        user_id: str | None = None,
        job_id: str | None = None,
        usage_event_key: str | None = None,
    ) -> VisualExtractionResult:
        # 1. Enforce explicit image cloud consent BEFORE reading API key or encoding base64!
        if not consent_cloud_image:
            raise ProviderPolicyError(
                self.provider_id,
                "image_consent_required",
                f"consent_cloud_image=True is required before dispatching visual bytes to '{self.provider_id}'.",
            )

        # 2. Enforce provider tier / training-tier gates BEFORE reading API key or encoding base64
        self._preflight_tier_gate()

        # 3. Validate <= 5 MiB image bytes, magic header, dimensions, and polyglot safety
        img_meta = inspect_and_validate_image_bytes(
            image_bytes,
            media_type,
            max_bytes=VISUAL_ASSET_MAX_BYTES,
        )

        # 4. Resolve API key and check circuit breaker
        api_key = self._api_key_getter()
        if not api_key:
            raise ProviderMissingCredentialsError(self.provider_id)
        self._breakers.check_before_call(self.provider_id)

        # 5. Encode base64 and construct SSRF-validated HTTPS request
        b64_image = base64.b64encode(image_bytes).decode("ascii")
        kind: StimulusKind = (
            stimulus_kind if stimulus_kind in ALLOWED_STIMULUS_KINDS else "bar_chart"
        )
        url, headers, body = self._build_request(
            api_key=api_key,
            media_type=img_meta.media_type,
            b64_image=b64_image,
            stimulus_kind=kind,
        )

        # 6. Mandatory QuotaManager reservation & lifecycle settlement when configured
        handle_id: str | None = None
        if self._quota_manager is not None:
            eff_user_id = user_id or self._default_user_id
            if not eff_user_id:
                raise ProviderPolicyError(
                    self.provider_id,
                    "missing_quota_user_id",
                    "user_id is required when QuotaManager is attached to CloudMultimodalVisionExtractor.",
                )
            now = utc_now()
            ledger_id = await self._quota_manager.ensure_ledger(
                stable_resource_key=f"provider:{self.provider_id}",
                modality_meter="writing_text",
                period_bucket=now.strftime("%Y-%m-%d"),
                user_id=eff_user_id,
                budget_limit=self._quota_budget_limit,
                max_concurrent=self._quota_max_concurrent,
            )
            eff_key = (
                usage_event_key
                or f"vision:{self.provider_id}:{img_meta.sha256[:16]}:{secrets.token_hex(6)}"
            )
            handle = await self._quota_manager.reserve(
                ledger_id=ledger_id,
                user_id=eff_user_id,
                usage_event_key=eff_key,
                amount=1,
                job_id=job_id,
            )
            handle_id = handle.reservation_id
            try:
                await self._quota_manager.mark_dispatch_started(handle_id)
            except BaseException:
                await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle_id))
                raise

        settled = handle_id is None
        try:
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(25.0, connect=5.0),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    resp = await client.post(url, headers=headers, json=body)
            except httpx.RequestError as exc:
                self._breakers.record_failure(self.provider_id)
                if self._quota_manager is not None and handle_id is not None:
                    await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle_id))
                    settled = True
                raise ProviderTransientError(
                    self.provider_id,
                    "network_error",
                    15,
                    f"{self.provider_id} vision network request failed.",
                ) from exc

            if 300 <= resp.status_code < 400:
                if self._quota_manager is not None and handle_id is not None:
                    await self._quota_manager.commit_usage(handle_id, actual_units=0)
                    settled = True
                raise ProviderPolicyError(
                    self.provider_id,
                    "provider_redirect_blocked",
                    f"{self.provider_id} redirect HTTP {resp.status_code} blocked.",
                )
            if resp.status_code == 429:
                if self._quota_manager is not None and handle_id is not None:
                    await self._quota_manager.commit_usage(handle_id, actual_units=0)
                    settled = True
                raise ProviderRateLimitError(
                    self.provider_id,
                    _parse_retry_after(resp.headers, 30),
                    f"{self.provider_id} vision rate limit exceeded.",
                )
            if resp.status_code in {401, 403}:
                if self._quota_manager is not None and handle_id is not None:
                    await asyncio.shield(self._quota_manager.halt_on_provider_auth_error(handle_id))
                    settled = True
                raise ProviderPolicyError(
                    self.provider_id,
                    "provider_auth_rejected",
                    f"{self.provider_id} rejected vision credentials.",
                )
            if resp.status_code == 408 or resp.status_code >= 500:
                self._breakers.record_failure(self.provider_id)
                if self._quota_manager is not None and handle_id is not None:
                    await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle_id))
                    settled = True
                reason = "upstream_timeout" if resp.status_code == 408 else "upstream_5xx"
                raise ProviderTransientError(
                    self.provider_id,
                    reason,
                    15 if resp.status_code == 408 else 20,
                    f"{self.provider_id} vision HTTP {resp.status_code}.",
                )
            if resp.status_code >= 400:
                if self._quota_manager is not None and handle_id is not None:
                    await self._quota_manager.commit_usage(handle_id, actual_units=0)
                    settled = True
                raise ProviderPolicyError(
                    self.provider_id,
                    "upstream_4xx",
                    f"{self.provider_id} vision HTTP {resp.status_code}.",
                )

            self._breakers.record_success(self.provider_id)
            try:
                text_out, resolved_model, reported_tokens = self._extract_upstream_response(resp)
                effective_ver = resolved_model if resolved_model else self.model
                reported_model_id = f"{self.provider_id}:{effective_ver}"
                prov = f"cloud_vision:{reported_model_id}+asset_sha256_verified"
                ctx = parse_structured_visual_context_json(
                    text_out,
                    expected_stimulus_kind=kind,
                    source_provenance=prov,
                    provider_reported_units=reported_tokens,
                )
            except ExaminerOutputParseError as parse_exc:
                if self._quota_manager is not None and handle_id is not None:
                    await self._quota_manager.commit_usage(
                        handle_id,
                        actual_units=1,
                        provider_reported_units=parse_exc.provider_reported_units,
                    )
                    settled = True
                raise

            if self._quota_manager is not None and handle_id is not None:
                await self._quota_manager.commit_usage(
                    handle_id,
                    actual_units=1,
                    provider_reported_units=reported_tokens,
                )
                settled = True

            return VisualExtractionResult(
                context=ctx,
                provider_id=self.provider_id,
                model_version=effective_ver,
                extraction_provenance=prov,
                is_fixture=False,
                provider_reported_units=reported_tokens,
            )
        finally:
            if not settled and self._quota_manager is not None and handle_id is not None:
                try:
                    await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle_id))
                except QuotaError:
                    pass


class GroqVisionExtractor(CloudMultimodalVisionExtractor):
    """Groq multimodal chart extractor pinned to allowlisted free-tier `qwen/qwen3.8-27b`."""

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "qwen/qwen3.8-27b",
        enforce_free_only: bool = True,
        free_tier_verified: bool = True,
        free_tier_allowlist: frozenset[str] | None = None,
        base_url: str = "https://api.groq.com/openai/v1/chat/completions",
        breakers: CircuitBreakerRegistry | None = None,
        quota_manager: QuotaManager | None = None,
        quota_budget_limit: int = 100,
        quota_max_concurrent: int = 2,
        default_user_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        validated_url = validate_provider_endpoint_url("groq", base_url)
        if model not in GROQ_VISION_ALLOWLIST:
            raise ProviderPolicyError(
                "groq",
                "unallowlisted_model",
                f"Groq vision model '{model}' is not in allowlist {sorted(GROQ_VISION_ALLOWLIST)}.",
            )
        active_free = GROQ_VISION_ALLOWLIST if free_tier_allowlist is None else free_tier_allowlist
        if enforce_free_only:
            if model not in active_free:
                raise ProviderPolicyError(
                    "groq",
                    "retired_free_tier_model",
                    f"Groq vision model '{model}' is not enabled in GROQ_FREE_TIER_MODEL_ALLOWLIST.",
                )
            if not free_tier_verified:
                raise ProviderPolicyError(
                    "groq",
                    "unverified_free_tier",
                    "GROQ_FREE_TIER_VERIFIED=true is required under free-only policy.",
                )
        super().__init__(
            provider_id="groq",
            model=model,
            api_key_getter=api_key_getter,
            breakers=breakers,
            quota_manager=quota_manager,
            quota_budget_limit=quota_budget_limit,
            quota_max_concurrent=quota_max_concurrent,
            default_user_id=default_user_id,
            transport=transport,
        )
        self._endpoint_url = validated_url

    def _build_request(
        self,
        *,
        api_key: str,
        media_type: str,
        b64_image: str,
        stimulus_kind: StimulusKind,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = validate_provider_endpoint_url("groq", self._endpoint_url)
        data_uri = f"data:{media_type};base64,{b64_image}"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _VISION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _build_vision_user_prompt(stimulus_kind)},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                },
            ],
        }
        return url, headers, body

    def _extract_upstream_response(self, resp: httpx.Response) -> tuple[str, str | None, int | None]:
        return _extract_chat_completions_payload(resp, "Groq")


class GeminiVisionExtractor(CloudMultimodalVisionExtractor):
    """Gemini multimodal chart extractor enforcing active Dec 2026 allowlist and tier/training gates."""

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "gemini-3.8-flash",
        tier: str = "free",
        allow_training_tier: bool = False,
        allow_paid_tier: bool = False,
        tier_verified: bool = True,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        breakers: CircuitBreakerRegistry | None = None,
        quota_manager: QuotaManager | None = None,
        quota_budget_limit: int = 100,
        quota_max_concurrent: int = 2,
        default_user_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        validated_base = validate_provider_endpoint_url("gemini", base_url).rstrip("/")
        if model in GEMINI_DEPRECATED_MODELS or model not in GEMINI_ACTIVE_ALLOWLIST:
            raise ProviderPolicyError(
                "gemini",
                "deprecated_or_unallowlisted_model",
                f"Gemini vision model '{model}' is deprecated or outside {sorted(GEMINI_ACTIVE_ALLOWLIST)}.",
            )
        normalized_tier = tier.lower().strip()
        if normalized_tier not in {"free", "paid"}:
            raise ProviderPolicyError(
                "gemini",
                "unverified_provider_tier",
                f"Unknown GEMINI_TIER '{tier}'; expected 'free' or 'paid'.",
            )
        if normalized_tier == "paid" and not allow_paid_tier:
            raise ProviderPolicyError(
                "gemini",
                "paid_tier_blocked_by_free_only_policy",
                "Paid Gemini billing tier is blocked by default free-only policy.",
            )
        if not tier_verified:
            raise ProviderPolicyError(
                "gemini",
                "unverified_provider_tier",
                "GEMINI_TIER_VERIFIED=true is required before dispatching Gemini vision requests.",
            )
        super().__init__(
            provider_id="gemini",
            model=model,
            api_key_getter=api_key_getter,
            breakers=breakers,
            quota_manager=quota_manager,
            quota_budget_limit=quota_budget_limit,
            quota_max_concurrent=quota_max_concurrent,
            default_user_id=default_user_id,
            transport=transport,
        )
        self.tier = normalized_tier
        self.allow_training_tier = allow_training_tier
        self._base_url = validated_base

    def _preflight_tier_gate(self) -> None:
        if self.tier == "free" and not self.allow_training_tier:
            raise ProviderPolicyError(
                "gemini",
                "training_tier_blocked",
                "Gemini free tier may train on uploaded media; blocked unless ALLOW_TRAINING_TIER_PROVIDERS=true.",
            )

    def _build_request(
        self,
        *,
        api_key: str,
        media_type: str,
        b64_image: str,
        stimulus_kind: StimulusKind,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = validate_provider_endpoint_url(
            "gemini",
            f"{self._base_url}/models/{self.model}:generateContent",
        )
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": _VISION_SYSTEM_PROMPT}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": _build_vision_user_prompt(stimulus_kind)},
                        {
                            "inlineData": {
                                "mimeType": media_type,
                                "data": b64_image,
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.0,
            },
        }
        return url, headers, body

    def _extract_upstream_response(self, resp: httpx.Response) -> tuple[str, str | None, int | None]:
        return _extract_gemini_payload(resp)


def format_grounded_source_block(ctx: StructuredVisualContextDTO) -> str:
    """Format `StructuredVisualContextDTO` into a deterministic `Grounded source data:` table block.

    Emits `>= 2` pipe-delimited rows so `analyze_task1_prompt` / `execute_blind_writing_scoring`
    recognizes grounded source context across numeric charts, qualitative maps, and process diagrams.
    """
    lines: list[str] = [
        "Grounded source data:",
        "| Field | Verified Stimulus Value |",
        f"| Stimulus Kind | {ctx.stimulus_kind} |",
    ]
    if ctx.title:
        lines.append(f"| Title | {ctx.title} |")
    if ctx.unit:
        lines.append(f"| Unit | {ctx.unit} |")
    if ctx.time_points:
        lines.append(f"| Time Points | {', '.join(ctx.time_points)} |")
    for idx, fact in enumerate(ctx.facts, start=1):
        lines.append(f"| Verified Fact {idx} | {fact} |")
    for idx, stage in enumerate(ctx.stages, start=1):
        lines.append(f"| Process Stage {idx} | {stage} |")
    return "\n".join(lines)


@dataclass(slots=True, frozen=True)
class ResolvedVisualGrounding:
    is_applicable: bool
    stimulus_source: StimulusSource
    visual_asset_id: UUID | None
    approved_stimulus_id: str | None
    grounding_status: Literal["grounded", "missing_visual_incomplete", "unverified_incomplete"]
    extraction_provenance: str | None
    verified_facts_count: int
    context: StructuredVisualContextDTO | None = None
    grounded_source_block: str | None = None
    summary: VisualGroundingSummaryDTO | None = None
    model_run: ModelRunProvenanceDTO | None = None
    source_evidence: dict[str, Any] | None = None


def _find_registered_stimulus_binding(ctx: StructuredVisualContextDTO) -> str | None:
    """Resolve inline evidence only when its claim fields match the selected registry entry."""
    match = re.search(r"(?i)(?:^|[\s;,|])approved_dataset:([a-z0-9][a-z0-9._-]{2,127})(?:$|[\s;,|])", ctx.source_provenance)
    if match is None:
        return None
    stim_id = match.group(1)
    approved = APPROVED_VISUAL_STIMULI.get(stim_id)
    if approved is None or ctx.model_dump(exclude={"source_provenance"}) != approved.model_dump(
        exclude={"source_provenance"},
    ):
        return None
    return stim_id


# Curated task wordings refer to exact registry entries. Normalizing these labels
# does not change the submitted prompt or let prompt text establish source facts.
_REGISTERED_TASK_WORDINGS: dict[str, frozenset[str]] = {
    "acad-solar-bar-2018-2024-v1": frozenset({
        "the bar chart compares household solar adoption (%) between 2018 and 2024",
        "the bar chart compares household solar adoption (%) in three regions (2018-2024)",
        "the bar chart compares household solar adoption (%) in three regions in 2018, 2021, and 2024",
        "the bar chart compares household solar adoption (%) across three regions in 2018, 2021, and 2024. "
        "summarise the main features and make comparisons",
        "summarise the registered regional solar adoption bar chart",
        "compare household solar adoption across three regions",
    }),
    "acad-transit-line-2015-2025-v1": frozenset({
        "summarize annual urban public transit ridership from 2015 to 2025",
    }),
}


def _matches_registered_task(prompt: str, stimulus_id: str, source: StructuredVisualContextDTO) -> bool:
    wording = " ".join(prompt.casefold().split())
    wording = wording.removeprefix(f"[{SYNTHETIC_PROVENANCE}] ").removesuffix(".")
    if wording in _REGISTERED_TASK_WORDINGS.get(stimulus_id, ()):
        return True

    # These complete deictic instructions select the provided source without
    # claiming another subject, set of units, or observation period.
    kind = source.stimulus_kind.replace("_", " ")
    references = {f"the {kind}", f"the registered {kind}", "the registered visual"}
    if source.stimulus_kind.endswith("_chart") or source.stimulus_kind == "line_graph":
        references.add("the approved chart")
    if source.title:
        references.add(" ".join(source.title.casefold().split()))
    return any(wording == f"{verb} {ref}" for verb in ("summarise", "summarize", "describe") for ref in references)


def _build_resolved(
    *,
    stimulus_source: StimulusSource,
    visual_asset_id: UUID | None,
    approved_stimulus_id: str | None,
    grounding_status: Literal["grounded", "missing_visual_incomplete", "unverified_incomplete"],
    extraction_provenance: str | None,
    context: StructuredVisualContextDTO | None,
    model_run: ModelRunProvenanceDTO | None = None,
    source_evidence: dict[str, Any] | None = None,
) -> ResolvedVisualGrounding:
    facts_count = len(context.facts) if (grounding_status == "grounded" and context is not None) else 0
    block = (
        format_grounded_source_block(context)
        if (grounding_status == "grounded" and context is not None)
        else None
    )
    summary = VisualGroundingSummaryDTO(
        stimulus_source=stimulus_source,
        visual_asset_id=visual_asset_id,
        approved_stimulus_id=approved_stimulus_id,
        grounding_status=grounding_status,
        extraction_provenance=extraction_provenance,
        verified_facts_count=facts_count,
    )
    return ResolvedVisualGrounding(
        is_applicable=True,
        stimulus_source=stimulus_source,
        visual_asset_id=visual_asset_id,
        approved_stimulus_id=approved_stimulus_id,
        grounding_status=grounding_status,
        extraction_provenance=extraction_provenance,
        verified_facts_count=facts_count,
        context=context if grounding_status == "grounded" else None,
        grounded_source_block=block,
        summary=summary,
        model_run=model_run,
        source_evidence=source_evidence,
    )


def _private_snapshot_binding(
    snapshot_json: str | None, task_prompt: str | None, visual_asset_row: Any,
) -> PromptSnapshotV2DTO | None:
    if snapshot_json is None:
        return None
    try:
        snapshot = PromptSnapshotV2DTO.model_validate_json(snapshot_json)
    except ValidationError:
        return None
    if (
        snapshot.skill == "writing"
        and snapshot.module == "academic"
        and snapshot.task == "task1"
        and snapshot.stimulus_source == "private_upload"
        and snapshot.prompt == task_prompt
        and str(snapshot.visual_asset_id) == str(visual_asset_row.id)
        and snapshot.visual_asset_sha256 == str(visual_asset_row.sha256)
        and snapshot.visual_asset_mime == str(visual_asset_row.media_type)
        and snapshot.visual_asset_stimulus_kind == visual_asset_row.stimulus_kind
    ):
        return snapshot
    return None


async def resolve_writing_visual_grounding(
    *,
    module: WritingModule | str | None,
    task: str,
    task_prompt: str | None = None,
    stimulus_source: StimulusSource | str | None = "none",
    approved_stimulus_id: str | None = None,
    visual_asset_row: Any | None = None,
    private_storage_dir: Path | None = None,
    structured_visual_context: StructuredVisualContextDTO | Mapping[str, Any] | str | None = None,
    consent_cloud_image: bool = False,
    extractor: VisualExtractionPort | None = None,
    user_id: str | None = None,
    job_id: str | None = None,
    usage_event_key: str | None = None,
    prompt_snapshot_json: str | None = None,
    chart_tesseract_path: Path | None = None,
    chart_tessdata_dir: Path | None = None,
) -> ResolvedVisualGrounding:
    """Resolve visual evidence for the task prompt without reading candidate answer prose.

    A missing prompt is reserved for trusted registry inspection. Assessment workers
    pass the accepted submission prompt and only ground sources with a verified task wording.
    """
    norm_source: StimulusSource = (
        stimulus_source  # type: ignore[assignment]
        if stimulus_source in {"none", "approved_dataset", "private_upload", "structured_inline"}
        else "none"
    )
    asset_uuid: UUID | None = None
    if visual_asset_row is not None and getattr(visual_asset_row, "id", None):
        try:
            asset_uuid = UUID(str(visual_asset_row.id))
        except ValueError:
            asset_uuid = None

    if not (module == "academic" and task == "task1"):
        return ResolvedVisualGrounding(
            is_applicable=False,
            stimulus_source=norm_source,
            visual_asset_id=asset_uuid,
            approved_stimulus_id=approved_stimulus_id,
            grounding_status="grounded",
            extraction_provenance=None,
            verified_facts_count=0,
            context=None,
            grounded_source_block=None,
            summary=None,
            model_run=None,
        )

    if norm_source == "approved_dataset":
        clean_id = (approved_stimulus_id or "").strip() or None
        approved_ctx = APPROVED_VISUAL_STIMULI.get(clean_id) if clean_id else None
        if approved_ctx is None:
            return _build_resolved(
                stimulus_source="approved_dataset",
                visual_asset_id=None,
                approved_stimulus_id=clean_id,
                grounding_status="missing_visual_incomplete",
                extraction_provenance=None,
                context=None,
            )
        if task_prompt is not None and not _matches_registered_task(task_prompt, clean_id or "", approved_ctx):
            return _build_resolved(
                stimulus_source="approved_dataset",
                visual_asset_id=None,
                approved_stimulus_id=clean_id,
                grounding_status="unverified_incomplete",
                extraction_provenance="unverified_registered_visual_prompt_mismatch",
                context=None,
            )
        return _build_resolved(
            stimulus_source="approved_dataset",
            visual_asset_id=None,
            approved_stimulus_id=clean_id,
            grounding_status="grounded",
            extraction_provenance=f"approved_dataset:{clean_id}; {approved_ctx.source_provenance}",
            context=approved_ctx,
        )

    if norm_source == "structured_inline":
        inline_ctx = coerce_structured_visual_context(structured_visual_context)
        if inline_ctx is None:
            return _build_resolved(
                stimulus_source="structured_inline",
                visual_asset_id=None,
                approved_stimulus_id=None,
                grounding_status="unverified_incomplete",
                extraction_provenance=None,
                context=None,
            )
        registered_id = _find_registered_stimulus_binding(inline_ctx)
        if registered_id is None:
            return _build_resolved(
                stimulus_source="structured_inline",
                visual_asset_id=None,
                approved_stimulus_id=None,
                grounding_status="unverified_incomplete",
                extraction_provenance="unverified_caller_structured_context_unbound",
                context=None,
            )
        approved_ctx = APPROVED_VISUAL_STIMULI[registered_id]
        if task_prompt is not None and not _matches_registered_task(task_prompt, registered_id or "", approved_ctx):
            return _build_resolved(
                stimulus_source="structured_inline",
                visual_asset_id=None,
                approved_stimulus_id=registered_id,
                grounding_status="unverified_incomplete",
                extraction_provenance="unverified_registered_visual_prompt_mismatch",
                context=None,
            )
        return _build_resolved(
            stimulus_source="structured_inline",
            visual_asset_id=None,
            approved_stimulus_id=registered_id,
            grounding_status="grounded",
            extraction_provenance=f"structured_inline+approved_dataset:{registered_id}; {approved_ctx.source_provenance}",
            context=approved_ctx,
        )

    if norm_source == "private_upload":
        if visual_asset_row is None or private_storage_dir is None or asset_uuid is None:
            return _build_resolved(
                stimulus_source="private_upload",
                visual_asset_id=asset_uuid,
                approved_stimulus_id=None,
                grounding_status="missing_visual_incomplete",
                extraction_provenance=None,
                context=None,
            )
        try:
            raw_bytes = read_private_visual_bytes(
                private_storage_dir,
                str(visual_asset_row.object_key),
                expected_sha256=str(visual_asset_row.sha256),
            )
        except StorageGuardError:
            return _build_resolved(
                stimulus_source="private_upload",
                visual_asset_id=asset_uuid,
                approved_stimulus_id=None,
                grounding_status="missing_visual_incomplete",
                extraction_provenance=None,
                context=None,
            )

        asset_media = str(visual_asset_row.media_type)
        try:
            metadata = inspect_and_validate_image_bytes(raw_bytes, asset_media)
        except StorageGuardError:
            diagnostic = "corrupt"
        else:
            local_ocr = await asyncio.to_thread(ready_chart_ocr, chart_tesseract_path, chart_tessdata_dir)
            if local_ocr is not None:
                binding = _private_snapshot_binding(prompt_snapshot_json, task_prompt, visual_asset_row)
                reason = "unverified_private_visual_snapshot_mismatch"
                context = None
                source_evidence = None
                if binding is not None and task_prompt is not None:
                    if structured_visual_context is not None:
                        reason = "unverified_private_visual_caller_context_unbound"
                    else:
                        verified = await asyncio.to_thread(
                            verify_private_visual, raw_bytes, metadata, visual_asset_row.stimulus_kind,
                            task_prompt, ocr_path=local_ocr.executable, tessdata_dir=local_ocr.tessdata_dir,
                        )
                        reason = verified.reason
                        if verified.evidence is not None:
                            context = verified.evidence.to_context()
                            source_evidence = {
                                **verified.evidence.to_record(),
                                "asset_id": str(asset_uuid),
                                "prompt_sha256": hashlib.sha256(task_prompt.encode("utf-8")).hexdigest(),
                                "prompt_version": binding.prompt_version,
                                "ocr_engine": local_ocr.version,
                            }
                return _build_resolved(
                    stimulus_source="private_upload", visual_asset_id=asset_uuid, approved_stimulus_id=None,
                    grounding_status="grounded" if context is not None else "unverified_incomplete",
                    extraction_provenance=reason, context=context, source_evidence=source_evidence,
                )
            diagnostic = await asyncio.to_thread(inspect_visual_content, raw_bytes, metadata)

        provenance = {
            "blank": "unverified_private_visual_blank",
            "corrupt": "unverified_private_visual_decode_failed",
            "nonflat": "unverified_private_visual_no_independent_evidence",
            "uninspected": "unverified_private_visual_inspection_unavailable",
        }[diagnostic]
        model_run = None
        # The local fixture emits synthetic facts for test provenance only. No
        # cloud extractor can corroborate facts independently for these uploads.
        if (
            diagnostic in {"nonflat", "uninspected"}
            and structured_visual_context is None
            and isinstance(extractor, DeterministicVisualFixtureExtractor)
        ):
            result = await extractor.extract(
                raw_bytes,
                media_type=asset_media,
                stimulus_kind=visual_asset_row.stimulus_kind,
                consent_cloud_image=consent_cloud_image,
                user_id=user_id,
                job_id=job_id,
                usage_event_key=usage_event_key,
            )
            provenance = result.extraction_provenance
            model_run = ModelRunProvenanceDTO(
                role="visual_extractor",
                provider_id=result.provider_id,
                model_version=result.model_version,
            )
        return _build_resolved(
            stimulus_source="private_upload",
            visual_asset_id=asset_uuid,
            approved_stimulus_id=None,
            grounding_status="unverified_incomplete",
            extraction_provenance=provenance,
            context=None,
            model_run=model_run,
        )

    # stimulus_source == "none"
    return _build_resolved(
        stimulus_source="none",
        visual_asset_id=asset_uuid,
        approved_stimulus_id=None,
        grounding_status="missing_visual_incomplete",
        extraction_provenance=None,
        context=None,
    )


_GT_TRANSIENT_VISUAL_OVERRIDE_RE = re.compile(
    r"(?i)\b((?:bar|pie|line|flow)\s+(?:charts?|graphs?)|"
    r"(?:charts?|graphs?|tables?|diagrams?|maps?|plans?|figures?|illustrations?|pictures?)\s+below|"
    r"(?:shown|illustrated|depicted|given)\s+below|"
    r"below\s+(?:shows?|illustrates?|compares?|depicts?|gives?)|"
    r"summari[sz]e\s+the\s+information\s+by\s+selecting\s+and\s+reporting)\b"
)

_GT_SEMI_FORMAL_CONFLICT_RE = re.compile(
    r"(?i)\b(landlord|landlady|neighbour|neighbor|building\s+manager|line\s+manager|your\s+manager|"
    r"your\s+employer|supervisor|professor|tutor|teacher|colleague|club\s+organizer|"
    r"(?:mr|ms|mrs|miss|dr|prof)\.?\s+[a-z]+)\b"
)
_GT_FORMAL_OR_SEMI_CONFLICT_RE = re.compile(
    r"(?i)\b(landlord|landlady|neighbour|neighbor|building\s+manager|line\s+manager|your\s+manager|"
    r"your\s+employer|supervisor|professor|tutor|teacher|colleague|club\s+organizer|"
    r"(?:mr|ms|mrs|miss|dr|prof)\.?\s+[a-z]+|"
    r"dear\s+sir\s+or\s+madam|dear\s+sir/madam|local\s+council|city\s+council|airline|airport|"
    r"insurance\s+company|bank|newspaper|editor|hotel\s+management|customer\s+service|director|ministry)\b"
)


def _neutralize_gt_visual_false_positives(text: str) -> str:
    """Prevent everyday nouns in GT letter prompts (e.g. 'table below the window') from triggering
    Academic visual override regexes inside `analyze_task1_prompt` during transient scoring.
    """
    return _GT_TRANSIENT_VISUAL_OVERRIDE_RE.sub(
        lambda m: m.group(0).replace(" ", " [situational] ", 1),
        text,
    )


def _neutralize_conflicting_recipient_cues(
    text: str,
    expected_register: Literal["formal", "semi_formal", "informal"],
) -> str:
    if expected_register == "semi_formal":
        return text
    pattern = _GT_SEMI_FORMAL_CONFLICT_RE if expected_register == "formal" else _GT_FORMAL_OR_SEMI_CONFLICT_RE
    return pattern.sub(lambda m: f"{m.group(0)[0]}.{m.group(0)[1:]}", text)


def _strip_accidental_inline_grounding_markers(text: str) -> str:
    """Ensure ungrounded Academic Task 1 prompts cannot accidentally satisfy inline-data heuristics."""
    out = re.sub(r"(?m)^\s*\|", "(pipe) ", text)
    out = re.sub(r"(?:->|→|=>)", " to ", out)
    out = re.sub(r"([A-Za-z0-9])\s*[:=]\s*(\d)", r"\1 (\2", out)
    out = re.sub(r"(?i)\b(stage|step)\s*(\d+)\b", r"\1 (\2)", out)
    out = re.sub(r"(?m)^(\s*)(\d+)[\).\:]\s+", r"\1(\2) ", out)
    out = re.sub(
        r"(?i)\b(grounded\s+(?:source\s+)?data|source\s+data|dataset|data\s+values|process\s+stages)\b",
        lambda m: f"{m.group(0)[0]}.{m.group(0)[1:]}",
        out,
    )
    out = re.sub(r"(?i)\b(stages|steps)\s*:", r"\1 -", out)
    return out


def build_grounded_writing_prompt(
    raw_prompt: str,
    *,
    module: WritingModule | str | None,
    task: str,
    gt_letter_context: GtLetterContextDTO | Mapping[str, Any] | str | None = None,
    resolved_visual: ResolvedVisualGrounding | None = None,
) -> str:
    """Build transient scoring prompt context for `AssessmentWorker` WITHOUT mutating `Submission.prompt` in DB."""
    if task != "task1":
        return raw_prompt

    if module == "general_training":
        gt_ctx = _coerce_gt_letter_context(gt_letter_context)
        safe_body = _neutralize_gt_visual_false_positives(raw_prompt)
        if gt_ctx is None:
            return f"General Training Writing Task 1 — Write a letter.\nIn your letter:\n{safe_body}"

        # Neutralize only recipient tokens that conflict with explicit expected_register
        reg = gt_ctx.expected_register
        safe_body_reg = _neutralize_conflicting_recipient_cues(safe_body, reg)
        safe_purpose = _neutralize_conflicting_recipient_cues(
            _neutralize_gt_visual_false_positives(gt_ctx.purpose),
            reg,
        )
        safe_bullets = [
            _neutralize_conflicting_recipient_cues(_neutralize_gt_visual_false_positives(b), reg)
            for b in gt_ctx.required_bullets
        ]

        if gt_ctx.expected_register == "formal":
            audience_cue = "Dear Sir or Madam / local council customer service director"
        elif gt_ctx.expected_register == "informal":
            audience_cue = "close penfriend"
        else:
            audience_cue = "supervisor / building manager"

        bullet_lines = "\n".join(f"- {b}" for b in safe_bullets)
        return (
            f"General Training Writing Task 1 — Write a letter (expected register: {gt_ctx.expected_register}; "
            f"target recipient: {audience_cue}).\n"
            f"Communicative purpose: {safe_purpose}\n"
            f"In your letter, cover these required bullet points:\n{bullet_lines}\n"
            f"Prompt scenario:\n{safe_body_reg}"
        )

    if module == "academic":
        if (
            resolved_visual is not None
            and resolved_visual.grounding_status == "grounded"
            and resolved_visual.grounded_source_block
        ):
            return (
                "Academic Writing Task 1 — Summarise the information shown below by selecting and reporting "
                "the main features, and make comparisons where relevant.\n"
                f"{raw_prompt}\n\n"
                f"{resolved_visual.grounded_source_block}"
            )
        ungrounded_prompt = _strip_accidental_inline_grounding_markers(raw_prompt)
        return (
            "Academic Writing Task 1 — The chart below shows an external visual stimulus "
            "(verified visual context unavailable).\n"
            f"{ungrounded_prompt}"
        )

    return raw_prompt
