"""Real httpx cloud/local LLM provider adapters enforcing Dec 2026 allowlists and privacy gates.

Sources verified `2026-12-07` (`docs/lanes/be/sources.md`):
- Gemini: `gemini-2.5-pro` & `gemini-2.5-flash` deprecated `2026-12-01` -> rejected; free-tier training gate enforced.
- Groq: honors `retry-after` -> `ProviderRateLimitError` -> job `deferred`.
- OpenRouter: `:free` allowlist only (zero paid fallback IDs) + `provider: {"data_collection": "deny", "allow_fallbacks": false}`.
- Claude & Ollama local: disabled by default unless explicitly configured.
"""
from __future__ import annotations

import email.utils
import json
import math
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from services.providers.base import (
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
    infer_provider_model_family,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.scoring.invariants import LimitationNotice
from services.scoring.prompts import BlindScoringInput, build_isolated_examiner_messages

GEMINI_ACTIVE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-pro",
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
    }
)
GEMINI_DEPRECATED_MODELS: frozenset[str] = frozenset(
    {"gemini-2.5-pro", "gemini-2.5-flash", "gemini-1.5-pro", "gemini-1.5-flash"}
)

GROQ_RETIRED_FREE_MODELS: frozenset[str] = frozenset(
    {
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
    }
)
GROQ_FREE_ACTIVE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    }
)
GROQ_TEXT_ALLOWLIST: frozenset[str] = GROQ_FREE_ACTIVE_ALLOWLIST | GROQ_RETIRED_FREE_MODELS

OPENROUTER_FREE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "openrouter/free",
        "google/gemma-4-31b-it:free",
        "google/gemma-4-26b-a4b-it:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3.5-lightning:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "nvidia/nemotron-3.5-super-vl:free",
        "liquid/lfm-3-1.7b:free",
        "baidu/ernie-5.5-flash-preview:free",
    }
)

GEMINI_FREE_TIER_LIMITATION = LimitationNotice(
    code="unpaid_provider_tier_may_train_on_input",
    message=(
        "Processed via unpaid Gemini API tier where Google may review or use prompts to improve products; "
        "explicit learner cloud consent and ALLOW_TRAINING_TIER_PROVIDERS were enabled."
    ),
    message_vi=(
        "Được xử lý qua gói Gemini miễn phí (có thể sử dụng dữ liệu đầu vào để cải thiện sản phẩm); "
        "đã bật đồng thuận cloud và ALLOW_TRAINING_TIER_PROVIDERS."
    ),
)


def _parse_retry_after(
    headers: httpx.Headers,
    default: int = 30,
    *,
    now_utc: datetime | None = None,
) -> int:
    """Parse RFC 9110 §10.2.3 `Retry-After` as either delta-seconds or HTTP-date against UTC now."""
    raw = headers.get("retry-after")
    if not raw:
        return default
    cleaned = raw.strip()
    if not cleaned:
        return default
    try:
        numeric = float(cleaned)
    except ValueError:
        numeric = None

    if numeric is not None:
        if not math.isfinite(numeric):
            return default
        return max(1, math.ceil(numeric))

    try:
        parsed_dt = email.utils.parsedate_to_datetime(cleaned)
    except (TypeError, ValueError, IndexError, OverflowError):
        return default

    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=UTC)
    else:
        parsed_dt = parsed_dt.astimezone(UTC)

    ref_now = now_utc.astimezone(UTC) if now_utc is not None else datetime.now(UTC)
    delta_seconds = math.ceil((parsed_dt - ref_now).total_seconds())
    return max(1, delta_seconds)


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Field '{field_name}' must be a string, got {type(value).__name__}.")
    if not value:
        raise ValueError(f"Field '{field_name}' must not be empty.")
    return value


def _require_optional_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Field '{field_name}' must be string or null, got {type(value).__name__}.")
    return value


def _require_strict_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Field '{field_name}' must be a strict integer, got {type(value).__name__}.")
    return value


def _require_strict_band_scalar(value: Any, field_name: str) -> Decimal | float | int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"Field '{field_name}' must be a number or null, got {type(value).__name__}.")
    return value


def parse_structured_examiner_json(
    raw_text: str,
    *,
    model_id: str,
    extra_limitations: tuple[LimitationNotice, ...] = (),
    allow_span_only_repair: bool = False,
) -> RawExaminerEvaluation:
    """Strictly validate examiner JSON without coercing null -> 'None' or bool -> int (`BE-TKT-002`)."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Examiner output text is empty or non-string.")
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Examiner payload is not a JSON object.")

    criteria_raw = data.get("criteria")
    evidence_raw = data.get("evidence")
    if not isinstance(evidence_raw, list):
        raise ValueError("Examiner JSON evidence field must be a list.")

    criteria: list[RawCriterionScore] = []
    if allow_span_only_repair and criteria_raw is None:
        criteria = []
    else:
        if not isinstance(criteria_raw, list) or not criteria_raw:
            raise ValueError("Examiner JSON missing non-empty criteria list.")
        for idx, item in enumerate(criteria_raw):
            if not isinstance(item, dict):
                raise ValueError(f"criteria[{idx}] must be an object.")
            code = _require_non_empty_str(item.get("code"), f"criteria[{idx}].code").strip()
            band = _require_strict_band_scalar(item.get("band"), f"criteria[{idx}].band")
            rationale = _require_non_empty_str(item.get("rationale"), f"criteria[{idx}].rationale").strip()
            if not rationale:
                raise ValueError(f"criteria[{idx}].rationale must not be blank.")
            rationale_vi = _require_optional_str(item.get("rationale_vi"), f"criteria[{idx}].rationale_vi")
            criteria.append(
                RawCriterionScore(
                    code=code,
                    band=band,
                    rationale=rationale,
                    rationale_vi=rationale_vi,
                )
            )

    evidence: list[RawEvidenceItem] = []
    for idx, ev in enumerate(evidence_raw):
        if not isinstance(ev, dict):
            raise ValueError(f"evidence[{idx}] must be an object.")
        ev_id_raw = ev.get("id")
        ev_id = (
            _require_non_empty_str(ev_id_raw, f"evidence[{idx}].id").strip()
            if ev_id_raw is not None
            else f"ev-{idx + 1}"
        )
        criterion = _require_non_empty_str(ev.get("criterion"), f"evidence[{idx}].criterion").strip()
        quote = _require_non_empty_str(ev.get("quote"), f"evidence[{idx}].quote")
        start = _require_strict_int(ev.get("start"), f"evidence[{idx}].start")
        end = _require_strict_int(ev.get("end"), f"evidence[{idx}].end")
        comment = _require_optional_str(ev.get("comment"), f"evidence[{idx}].comment")
        evidence.append(
            RawEvidenceItem(
                id=ev_id,
                criterion=criterion,
                quote=quote,
                start=start,
                end=end,
                comment=comment,
            )
        )

    return RawExaminerEvaluation(
        model_id=model_id,
        criteria=criteria,
        evidence=evidence,
        extra_limitations=extra_limitations,
    )


def _extract_gemini_text(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
        candidates = payload["candidates"]
        if not isinstance(candidates, list) or not candidates:
            raise ValueError("Gemini response contains no candidates.")
        first = candidates[0]
        parts = first["content"]["parts"]
        if not isinstance(parts, list) or not parts:
            raise ValueError("Gemini candidate contains no content parts.")
        text_out = parts[0]["text"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("Gemini returned incomplete, safety-filtered, or non-JSON candidate output.") from exc
    if not isinstance(text_out, str) or not text_out.strip():
        raise ValueError("Gemini candidate text is empty.")
    return text_out


def _extract_chat_completions_text(resp: httpx.Response, provider_label: str) -> tuple[str, str | None]:
    try:
        payload = resp.json()
        choices = payload["choices"]
        if not isinstance(choices, list) or not choices:
            raise ValueError(f"{provider_label} response contains no choices.")
        text_out = choices[0]["message"]["content"]
        resolved_model = payload.get("model")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"{provider_label} returned incomplete or malformed chat completion JSON.") from exc
    if not isinstance(text_out, str) or not text_out.strip():
        raise ValueError(f"{provider_label} completion content is empty.")
    return text_out, (str(resolved_model) if isinstance(resolved_model, str) and resolved_model else None)


class GeminiAdapter:
    provider_id = "gemini"
    is_fixture = False
    is_cloud = True

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "gemini-3.8-flash",
        tier: str = "free",
        allow_training_tier: bool = False,
        allow_paid_tier: bool = True,
        tier_verified: bool = True,
        breakers: CircuitBreakerRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if model in GEMINI_DEPRECATED_MODELS or model not in GEMINI_ACTIVE_ALLOWLIST:
            raise ProviderPolicyError(
                "gemini",
                "deprecated_or_unallowlisted_model",
                f"Gemini model '{model}' is deprecated or not in the Dec 2026 allowlist {sorted(GEMINI_ACTIVE_ALLOWLIST)}.",
            )
        normalized_tier = tier.lower().strip()
        if normalized_tier not in {"free", "paid"}:
            raise ProviderPolicyError(
                "gemini",
                "unverified_provider_tier",
                f"Gemini tier '{tier}' is unknown; expected verified 'free' or 'paid'.",
            )
        if normalized_tier == "paid" and not allow_paid_tier:
            raise ProviderPolicyError(
                "gemini",
                "paid_tier_blocked_by_free_only_policy",
                "Paid Gemini billing tier is blocked by default free-only server policy.",
            )
        if not tier_verified:
            raise ProviderPolicyError(
                "gemini",
                "unverified_provider_tier",
                "GEMINI_TIER_VERIFIED=true is required before dispatching Gemini requests.",
            )
        self._api_key_getter = api_key_getter
        self.model = model
        self.model_family = infer_provider_model_family(model, provider_id="gemini")
        self.tier = normalized_tier
        self.allow_training_tier = allow_training_tier
        self._allow_paid_tier = allow_paid_tier
        self._tier_verified = tier_verified
        self._breakers = breakers or CircuitBreakerRegistry()
        self._transport = transport

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        if not consent_cloud_text:
            raise ProviderPolicyError("gemini", "consent_required", "Cloud consent is required for Gemini.")
        if self.tier == "free" and not self.allow_training_tier:
            raise ProviderPolicyError(
                "gemini",
                "training_tier_blocked",
                "Gemini free tier may train on prompts; blocked unless ALLOW_TRAINING_TIER_PROVIDERS=true.",
            )
        api_key = self._api_key_getter()
        if not api_key:
            raise ProviderMissingCredentialsError("gemini")

        self._breakers.check_before_call("gemini")
        sys_msg, user_msg = build_isolated_examiner_messages(
            inp, examiner_role=examiner_role, repair_feedback=repair_feedback
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": sys_msg}]},
            "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        }

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=5.0), transport=self._transport) as client:
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=body,
                )
        except httpx.RequestError as exc:
            self._breakers.record_failure("gemini")
            raise ProviderTransientError("gemini", "network_error", 15, "Gemini network request failed.") from exc

        if resp.status_code == 429:
            raise ProviderRateLimitError("gemini", _parse_retry_after(resp.headers, 30), "Gemini RESOURCE_EXHAUSTED.")
        if resp.status_code in {401, 403}:
            raise ProviderPolicyError("gemini", "provider_auth_rejected", "Gemini rejected credentials.")
        if resp.status_code >= 500:
            self._breakers.record_failure("gemini")
            raise ProviderTransientError("gemini", "upstream_5xx", 20, f"Gemini HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            raise ProviderPolicyError("gemini", "upstream_4xx", f"Gemini HTTP {resp.status_code}.")

        self._breakers.record_success("gemini")
        text_out = _extract_gemini_text(resp)
        try:
            upstream_ver = resp.json().get("modelVersion")
        except ValueError:
            upstream_ver = None
        resolved_gem = upstream_ver.strip() if isinstance(upstream_ver, str) and upstream_ver.strip() else self.model
        extra = (GEMINI_FREE_TIER_LIMITATION,) if self.tier == "free" else ()
        return parse_structured_examiner_json(
            text_out,
            model_id=f"gemini:{resolved_gem}",
            extra_limitations=extra,
            allow_span_only_repair=bool(repair_feedback),
        )


class GroqAdapter:
    provider_id = "groq"
    is_fixture = False
    is_cloud = True

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "openai/gpt-oss-120b",
        enforce_free_only: bool = False,
        free_tier_verified: bool = True,
        breakers: CircuitBreakerRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if model not in GROQ_TEXT_ALLOWLIST:
            raise ProviderPolicyError(
                "groq",
                "unallowlisted_model",
                f"Groq model '{model}' is not in allowlist {sorted(GROQ_TEXT_ALLOWLIST)}.",
            )
        if enforce_free_only:
            if model in GROQ_RETIRED_FREE_MODELS:
                raise ProviderPolicyError(
                    "groq",
                    "retired_free_tier_model",
                    f"Groq retired '{model}' from Free/Developer tiers on 2026-08-16.",
                )
            if not free_tier_verified:
                raise ProviderPolicyError(
                    "groq",
                    "unverified_free_tier",
                    "GROQ_FREE_TIER_VERIFIED=true is required under free-only policy.",
                )
        self._api_key_getter = api_key_getter
        self.model = model
        self.model_family = infer_provider_model_family(model, provider_id="groq")
        self._breakers = breakers or CircuitBreakerRegistry()
        self._transport = transport

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        if not consent_cloud_text:
            raise ProviderPolicyError("groq", "consent_required", "Cloud consent is required for Groq.")
        api_key = self._api_key_getter()
        if not api_key:
            raise ProviderMissingCredentialsError("groq")

        self._breakers.check_before_call("groq")
        sys_msg, user_msg = build_isolated_examiner_messages(
            inp, examiner_role=examiner_role, repair_feedback=repair_feedback
        )
        body = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user_msg},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=5.0), transport=self._transport) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=body,
                )
        except httpx.RequestError as exc:
            self._breakers.record_failure("groq")
            raise ProviderTransientError("groq", "network_error", 15, "Groq network request failed.") from exc

        if resp.status_code == 429:
            raise ProviderRateLimitError("groq", _parse_retry_after(resp.headers, 30), "Groq rate limit exceeded.")
        if resp.status_code in {401, 403}:
            raise ProviderPolicyError("groq", "provider_auth_rejected", "Groq rejected credentials.")
        if resp.status_code >= 500:
            self._breakers.record_failure("groq")
            raise ProviderTransientError("groq", "upstream_5xx", 20, f"Groq HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            raise ProviderPolicyError("groq", "upstream_4xx", f"Groq HTTP {resp.status_code}.")

        self._breakers.record_success("groq")
        text_out, resolved = _extract_chat_completions_text(resp, "Groq")
        reported_model_id = f"groq:{resolved}" if resolved else f"groq:unverified-config:{self.model}"
        return parse_structured_examiner_json(
            text_out,
            model_id=reported_model_id,
            allow_span_only_repair=bool(repair_feedback),
        )


class OpenRouterAdapter:
    provider_id = "openrouter"
    is_fixture = False
    is_cloud = True

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "google/gemma-4-31b-it:free",
        fallback_models: tuple[str, ...] = (),
        breakers: CircuitBreakerRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        for candidate in (model, *fallback_models):
            if not (candidate == "openrouter/free" or candidate.endswith(":free")):
                raise ProviderPolicyError(
                    "openrouter",
                    "paid_model_disallowed_in_free_adapter",
                    f"Model '{candidate}' is not a ':free' endpoint; paid fallbacks are strictly forbidden.",
                )
            if candidate not in OPENROUTER_FREE_ALLOWLIST:
                raise ProviderPolicyError(
                    "openrouter",
                    "unallowlisted_free_model",
                    f"OpenRouter free model '{candidate}' is not in verified Dec 2026 allowlist.",
                )
        families = {
            infer_provider_model_family(candidate, provider_id="openrouter")
            for candidate in (model, *fallback_models)
        }
        self._api_key_getter = api_key_getter
        self.model = model
        self.fallback_models = fallback_models
        self.model_family = next(iter(families)) if (len(families) == 1 and "unknown" not in families) else "unknown"
        self._breakers = breakers or CircuitBreakerRegistry()
        self._transport = transport

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        if not consent_cloud_text:
            raise ProviderPolicyError("openrouter", "consent_required", "Cloud consent is required for OpenRouter.")
        api_key = self._api_key_getter()
        if not api_key:
            raise ProviderMissingCredentialsError("openrouter")

        self._breakers.check_before_call("openrouter")
        sys_msg, user_msg = build_isolated_examiner_messages(
            inp, examiner_role=examiner_role, repair_feedback=repair_feedback
        )
        body: dict[str, object] = {
            "model": self.model,
            "temperature": 0.1,
            "provider": {
                "data_collection": "deny",
                "allow_fallbacks": False,
            },
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user_msg},
            ],
        }
        if self.fallback_models:
            body["models"] = [self.model, *self.fallback_models]

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=5.0), transport=self._transport) as client:
                resp = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=body,
                )
        except httpx.RequestError as exc:
            self._breakers.record_failure("openrouter")
            raise ProviderTransientError("openrouter", "network_error", 15, "OpenRouter network request failed.") from exc

        if resp.status_code == 429:
            raise ProviderRateLimitError("openrouter", _parse_retry_after(resp.headers, 30), "OpenRouter rate limited.")
        if resp.status_code in {401, 403}:
            raise ProviderPolicyError("openrouter", "provider_auth_rejected", "OpenRouter rejected credentials.")
        if resp.status_code >= 500:
            self._breakers.record_failure("openrouter")
            raise ProviderTransientError("openrouter", "upstream_5xx", 20, f"OpenRouter HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            raise ProviderPolicyError("openrouter", "upstream_4xx", f"OpenRouter HTTP {resp.status_code}.")

        self._breakers.record_success("openrouter")
        text_out, resolved = _extract_chat_completions_text(resp, "OpenRouter")
        has_verified_upstream = bool(resolved and resolved.strip().lower() != "openrouter/free")
        reported_model_id = (
            f"openrouter:{resolved}" if has_verified_upstream else f"openrouter:unverified-config:{self.model}"
        )
        return parse_structured_examiner_json(
            text_out,
            model_id=reported_model_id,
            allow_span_only_repair=bool(repair_feedback),
        )


class DisabledProviderAdapter:
    """Adapter for providers disabled by default policy (`claude`, `ollama_local`)."""

    is_fixture = False
    model_family = "unknown"

    def __init__(self, provider_id: str, reason: str, *, reason_code: str = "disabled_by_policy") -> None:
        self.provider_id = provider_id
        self.reason = reason
        self.reason_code = reason_code

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        raise ProviderPolicyError(self.provider_id, self.reason_code, self.reason)
