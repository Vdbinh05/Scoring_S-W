"""Deterministic Speaking AudioEvidence timeline, ID, and criterion verifier (`BE-12-022`)."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from services.verifier.text_verifier import (
    MAX_EVIDENCE_ID_LENGTH,
    EvidenceVerificationIssue,
    verify_audio_evidence_span,
)

SPEAKING_CRITERIA: frozenset[str] = frozenset({"FC", "LR", "GRA", "P"})
VALID_SPEAKING_PARTS: frozenset[str] = frozenset({"part1", "part2", "part3"})
VALID_AUDIO_EVIDENCE_SOURCES: frozenset[str] = frozenset({"asr_transcript", "azure_pa_unscripted"})
MAX_SOURCE_MODEL_VERSION_LENGTH: int = 128


@dataclass(slots=True, frozen=True)
class CandidateAudioEvidence:
    id: str
    criterion: str
    start_ms: int
    end_ms: int
    quote: str | None = None
    comment: str | None = None
    part: str | None = None
    audio_artifact_id: str | None = None
    evidence_source: str | None = None
    source_model_version: str | None = None


@dataclass(slots=True, frozen=True)
class VerifiedAudioEvidence:
    id: str
    criterion: str
    start_ms: int
    end_ms: int
    quote: str | None = None
    comment: str | None = None
    part: str | None = None
    audio_artifact_id: str | None = None
    evidence_source: str | None = None
    source_model_version: str | None = None


@dataclass(slots=True, frozen=True)
class AudioVerificationResult:
    ok: bool
    verified: list[VerifiedAudioEvidence]
    issues: list[EvidenceVerificationIssue]


def verify_audio_evidence_batch(
    candidates: list[CandidateAudioEvidence],
    *,
    audio_duration_ms: int,
    allowed_criteria: Collection[str] = SPEAKING_CRITERIA,
) -> AudioVerificationResult:
    """Verify every `CandidateAudioEvidence` span (`0 <= start_ms < end_ms <= audio_duration_ms`)
    with strict integer checks, unique IDs (`1..128` chars, no NUL bytes), and Speaking criteria (`FC, LR, GRA, P`).
    """
    verified: list[VerifiedAudioEvidence] = []
    issues: list[EvidenceVerificationIssue] = []
    seen_ids: set[str] = set()
    valid_criteria = frozenset(allowed_criteria)

    if isinstance(audio_duration_ms, bool) or not isinstance(audio_duration_ms, int) or audio_duration_ms <= 0:
        issues.append(
            EvidenceVerificationIssue(
                evidence_id="audio-duration",
                reason="invalid_audio_duration",
                detail="audio_duration_ms must be a positive integer.",
            )
        )
        return AudioVerificationResult(ok=False, verified=[], issues=issues)

    for idx, item in enumerate(candidates):
        if not isinstance(item.id, str) or "\x00" in item.id or not item.id.strip():
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=f"invalid-audio-id-{idx + 1}",
                    reason="invalid_evidence_id",
                    detail="AudioEvidence id must be a non-empty string without NUL bytes.",
                )
            )
            continue

        ev_id = item.id.strip()
        if len(ev_id) > MAX_EVIDENCE_ID_LENGTH:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id[:32],
                    reason="evidence_id_too_long",
                    detail=f"AudioEvidence id length {len(ev_id)} exceeds {MAX_EVIDENCE_ID_LENGTH}-character limit.",
                )
            )
            continue

        if ev_id in seen_ids:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="duplicate_evidence_id",
                    detail=f"Duplicate AudioEvidence id '{ev_id}'.",
                )
            )
            continue
        seen_ids.add(ev_id)

        if not isinstance(item.criterion, str) or item.criterion not in valid_criteria:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_task_criterion",
                    detail=f"Criterion {item.criterion!r} is not valid for Speaking assessment.",
                )
            )
            continue

        if (
            isinstance(item.start_ms, bool)
            or not isinstance(item.start_ms, int)
            or isinstance(item.end_ms, bool)
            or not isinstance(item.end_ms, int)
            or (item.quote is not None and (not isinstance(item.quote, str) or "\x00" in item.quote))
            or (item.comment is not None and (not isinstance(item.comment, str) or "\x00" in item.comment))
            or (item.part is not None and item.part not in {"part1", "part2", "part3"})
        ):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_evidence_schema",
                    detail="AudioEvidence contains invalid scalar types, NUL bytes, or unknown part label.",
                )
            )
            continue

        if not verify_audio_evidence_span(item.start_ms, item.end_ms, duration_ms=audio_duration_ms):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="audio_span_out_of_bounds",
                    detail=(
                        f"AudioEvidence span [{item.start_ms}, {item.end_ms}) ms is outside valid range "
                        f"[0, {audio_duration_ms}] ms."
                    ),
                )
            )
            continue

        verified.append(
            VerifiedAudioEvidence(
                id=ev_id,
                criterion=item.criterion,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                quote=item.quote,
                comment=item.comment,
                part=item.part,
                audio_artifact_id=item.audio_artifact_id,
                evidence_source=item.evidence_source,
                source_model_version=item.source_model_version,
            )
        )

    return AudioVerificationResult(ok=len(issues) == 0, verified=verified, issues=issues)


def verify_v2_speaking_evidence_batch(
    candidates: list[CandidateAudioEvidence],
    *,
    part_artifact_durations_ms: Mapping[tuple[str, str], int],
    allowed_criteria: Collection[str] = SPEAKING_CRITERIA,
) -> AudioVerificationResult:
    """Verify `sw-api-v2` Speaking `AudioEvidence` items bound strictly to `(audio_artifact_id, part)` durations.

    Enforces:
    - Non-empty unique `id` (`1..128` chars, no NUL bytes) and valid Speaking criterion (`FC, LR, GRA, P`).
    - Non-empty `audio_artifact_id`, `part in {"part1", "part2", "part3"}`, and `(audio_artifact_id, part)` present
      in `part_artifact_durations_ms`.
    - `0 <= start_ms < end_ms <= part_artifact_durations_ms[(audio_artifact_id, part)]`.
    - `evidence_source in {"asr_transcript", "azure_pa_unscripted"}` and non-empty `source_model_version` (`<= 128` chars).
    - Every `"P"` (*Pronunciation*) evidence item MUST carry `evidence_source == "azure_pa_unscripted"`.
    """
    verified: list[VerifiedAudioEvidence] = []
    issues: list[EvidenceVerificationIssue] = []
    seen_ids: set[str] = set()
    valid_criteria = frozenset(allowed_criteria)

    if not part_artifact_durations_ms:
        issues.append(
            EvidenceVerificationIssue(
                evidence_id="audio-duration-map",
                reason="invalid_audio_duration",
                detail="part_artifact_durations_ms must contain at least one verified (audio_artifact_id, part) duration.",
            )
        )
        return AudioVerificationResult(ok=False, verified=[], issues=issues)

    for (map_art_id, map_part), map_dur in part_artifact_durations_ms.items():
        if (
            not isinstance(map_art_id, str)
            or not map_art_id.strip()
            or map_part not in VALID_SPEAKING_PARTS
            or isinstance(map_dur, bool)
            or not isinstance(map_dur, int)
            or map_dur <= 0
        ):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id="audio-duration-map",
                    reason="invalid_audio_duration",
                    detail="Every part_artifact_durations_ms entry must map (non-empty artifact_id, valid part) -> positive int ms.",
                )
            )
            return AudioVerificationResult(ok=False, verified=[], issues=issues)

    for idx, item in enumerate(candidates):
        if not isinstance(item.id, str) or "\x00" in item.id or not item.id.strip():
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=f"invalid-audio-id-{idx + 1}",
                    reason="invalid_evidence_id",
                    detail="AudioEvidence id must be a non-empty string without NUL bytes.",
                )
            )
            continue

        ev_id = item.id.strip()
        if len(ev_id) > MAX_EVIDENCE_ID_LENGTH:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id[:32],
                    reason="evidence_id_too_long",
                    detail=f"AudioEvidence id length {len(ev_id)} exceeds {MAX_EVIDENCE_ID_LENGTH}-character limit.",
                )
            )
            continue

        if ev_id in seen_ids:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="duplicate_evidence_id",
                    detail=f"Duplicate AudioEvidence id '{ev_id}'.",
                )
            )
            continue
        seen_ids.add(ev_id)

        if not isinstance(item.criterion, str) or item.criterion not in valid_criteria:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_task_criterion",
                    detail=f"Criterion {item.criterion!r} is not valid for Speaking assessment.",
                )
            )
            continue

        if not isinstance(item.audio_artifact_id, str) or "\x00" in item.audio_artifact_id or not item.audio_artifact_id.strip():
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="missing_audio_artifact_id",
                    detail="v2 AudioEvidence must specify a non-empty audio_artifact_id.",
                )
            )
            continue
        art_id = item.audio_artifact_id.strip()

        if not isinstance(item.part, str) or item.part not in VALID_SPEAKING_PARTS:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_speaking_part",
                    detail=f"v2 AudioEvidence part {item.part!r} must be one of ('part1', 'part2', 'part3').",
                )
            )
            continue

        part_key = (art_id, item.part)
        if part_key not in part_artifact_durations_ms:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="unknown_part_artifact_binding",
                    detail=f"AudioEvidence binding ({art_id!r}, {item.part!r}) does not match any submitted Speaking part artifact.",
                )
            )
            continue

        if (
            isinstance(item.start_ms, bool)
            or not isinstance(item.start_ms, int)
            or isinstance(item.end_ms, bool)
            or not isinstance(item.end_ms, int)
            or (item.quote is not None and (not isinstance(item.quote, str) or "\x00" in item.quote))
            or (item.comment is not None and (not isinstance(item.comment, str) or "\x00" in item.comment))
        ):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_evidence_schema",
                    detail="AudioEvidence contains invalid scalar types or NUL bytes.",
                )
            )
            continue

        part_duration_ms = part_artifact_durations_ms[part_key]
        if not verify_audio_evidence_span(item.start_ms, item.end_ms, duration_ms=part_duration_ms):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="audio_span_out_of_bounds",
                    detail=(
                        f"AudioEvidence span [{item.start_ms}, {item.end_ms}) ms is outside valid range "
                        f"[0, {part_duration_ms}] ms for ({art_id}, {item.part})."
                    ),
                )
            )
            continue

        if not isinstance(item.evidence_source, str) or item.evidence_source not in VALID_AUDIO_EVIDENCE_SOURCES:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_evidence_source",
                    detail=(
                        f"AudioEvidence evidence_source {item.evidence_source!r} must be "
                        "'asr_transcript' or 'azure_pa_unscripted'."
                    ),
                )
            )
            continue

        if (
            not isinstance(item.source_model_version, str)
            or "\x00" in item.source_model_version
            or not item.source_model_version.strip()
            or len(item.source_model_version.strip()) > MAX_SOURCE_MODEL_VERSION_LENGTH
        ):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_source_model_version",
                    detail="AudioEvidence source_model_version must be 1..128 clean characters.",
                )
            )
            continue
        src_ver = item.source_model_version.strip()

        if item.criterion == "P" and item.evidence_source != "azure_pa_unscripted":
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="pronunciation_evidence_requires_acoustic_pa",
                    detail="Pronunciation (P) AudioEvidence must use evidence_source='azure_pa_unscripted'.",
                )
            )
            continue

        verified.append(
            VerifiedAudioEvidence(
                id=ev_id,
                criterion=item.criterion,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                quote=item.quote,
                comment=item.comment,
                part=item.part,
                audio_artifact_id=art_id,
                evidence_source=item.evidence_source,
                source_model_version=src_ver,
            )
        )

    return AudioVerificationResult(ok=len(issues) == 0, verified=verified, issues=issues)
