"""Verifier exports."""
from services.verifier.text_verifier import (
    ALL_KNOWN_CRITERIA,
    MAX_EVIDENCE_ID_LENGTH,
    CandidateTextEvidence,
    EvidenceVerificationIssue,
    TextVerificationResult,
    VerifiedTextEvidence,
    find_all_exact_occurrences,
    verify_audio_evidence_span,
    verify_text_evidence_batch,
)

__all__ = [
    "ALL_KNOWN_CRITERIA",
    "MAX_EVIDENCE_ID_LENGTH",
    "CandidateTextEvidence",
    "EvidenceVerificationIssue",
    "TextVerificationResult",
    "VerifiedTextEvidence",
    "find_all_exact_occurrences",
    "verify_audio_evidence_span",
    "verify_text_evidence_batch",
]
