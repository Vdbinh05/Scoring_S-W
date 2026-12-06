"""Hypothesis property-based test suites (#7 & #12):
1. Unicode 0-based code-point offset oracle (ASCII + Vietnamese NFD + non-BMP emoji + CRLF).
2. Band arithmetic, half-band rounding monotonicity, and null != 0 invariants.
3. Canonical idempotency payload SHA-256 key-order invariance and mutation sensitivity.
"""
from __future__ import annotations

import unicodedata
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.idempotency import canonical_payload_sha256
from services.scoring.invariants import (
    ScoringInvariantError,
    VALID_HALF_BANDS,
    compute_task_overall_band,
    enforce_assessment_cross_field_invariants,
    normalize_band_or_none,
)
from services.verifier.text_verifier import (
    CandidateTextEvidence,
    verify_text_evidence_batch,
)

# Constrained alphabet mixing ASCII, NFD Vietnamese sequences, non-BMP emojis, and CRLF
_TOKENS_STRATEGY = st.lists(
    st.sampled_from(
        [
            "urban ",
            "transit ",
            "policy ",
            unicodedata.normalize("NFD", "Việt Nam "),
            unicodedata.normalize("NFD", "đồng thuận "),
            unicodedata.normalize("NFD", "phản biện "),
            "🌍 ",
            "🚀 ",
            "📊 ",
            "\r\n",
            "\n",
        ]
    ),
    min_size=6,
    max_size=30,
)

_BAND_OR_NONE = st.sampled_from([None, *sorted(VALID_HALF_BANDS)])
_NON_NULL_BAND = st.sampled_from(sorted(VALID_HALF_BANDS))


@pytest.mark.property
@settings(max_examples=80, deadline=None)
@given(parts=_TOKENS_STRATEGY, data=st.data())
def test_property_unicode_code_point_offset_oracle(parts: list[str], data: st.DataObject) -> None:
    raw_text = "".join(parts)
    n = len(raw_text)
    assert n >= 2

    valid_starts = [i for i in range(n) if unicodedata.combining(raw_text[i]) == 0]
    start = data.draw(st.sampled_from(valid_starts))
    end = data.draw(st.integers(min_value=start + 1, max_value=min(n, start + 40)))
    while end < n and unicodedata.combining(raw_text[end]) > 0:
        end += 1
    quote = raw_text[start:end]

    # 1. Exact 0-based code-point slice on intact grapheme boundaries always verifies without relocalization
    res_exact = verify_text_evidence_batch(
        raw_text,
        [CandidateTextEvidence(id="ev-1", criterion="TR", quote=quote, start=start, end=end)],
    )
    assert res_exact.ok is True
    assert len(res_exact.verified) == 1
    assert res_exact.verified[0].start == start
    assert res_exact.verified[0].end == end
    assert raw_text[res_exact.verified[0].start : res_exact.verified[0].end] == quote

    # 2. Any slice starting on or splitting before a combining mark MUST be rejected (`BE-TKT-005`)
    comb_indices = [i for i in range(1, n) if unicodedata.combining(raw_text[i]) > 0]
    if comb_indices:
        c_idx = comb_indices[0]
        torn_prefix = raw_text[0:c_idx]
        res_torn = verify_text_evidence_batch(
            raw_text,
            [CandidateTextEvidence(id="ev-torn", criterion="TR", quote=torn_prefix, start=0, end=c_idx)],
        )
        assert res_torn.ok is False

    # 3. Fabricated quote absent from raw_text MUST always be rejected
    fabricated = quote + "\U0001F999_NOT_IN_ESSAY"
    res_bad = verify_text_evidence_batch(
        raw_text,
        [CandidateTextEvidence(id="ev-bad", criterion="TR", quote=fabricated, start=start, end=end)],
    )
    assert res_bad.ok is False
    assert res_bad.issues[0].reason == "quote_not_in_raw_submission"


@pytest.mark.property
@settings(max_examples=80, deadline=None)
@given(tr=_BAND_OR_NONE, cc=_BAND_OR_NONE, lr=_BAND_OR_NONE, gra=_BAND_OR_NONE)
def test_property_band_nullability_and_domain(
    tr: Decimal | None,
    cc: Decimal | None,
    lr: Decimal | None,
    gra: Decimal | None,
) -> None:
    # Zero is strictly forbidden as a band score
    for bad_zero in (0, 0.0, Decimal("0.0"), "0", False, True):
        with pytest.raises(ScoringInvariantError):
            normalize_band_or_none(bad_zero)  # type: ignore[arg-type]

    bands = {"TR": tr, "CC": cc, "LR": lr, "GRA": gra}
    overall = compute_task_overall_band("task2", bands)
    if any(v is None for v in bands.values()):
        assert overall is None
    else:
        assert overall in VALID_HALF_BANDS
        assert overall >= min(v for v in bands.values() if v is not None)
        assert overall <= max(v for v in bands.values() if v is not None)

    # Calibrated without calibration_version MUST always fail
    with pytest.raises(ScoringInvariantError):
        enforce_assessment_cross_field_invariants(
            task="task2",
            quality="calibrated",
            criteria_bands=bands,
            calibration_version=None,
        )


@pytest.mark.property
@settings(max_examples=60, deadline=None)
@given(
    b1=st.tuples(_NON_NULL_BAND, _NON_NULL_BAND, _NON_NULL_BAND, _NON_NULL_BAND),
    deltas=st.tuples(
        st.sampled_from([Decimal("0.0"), Decimal("0.5"), Decimal("1.0")]),
        st.sampled_from([Decimal("0.0"), Decimal("0.5"), Decimal("1.0")]),
        st.sampled_from([Decimal("0.0"), Decimal("0.5"), Decimal("1.0")]),
        st.sampled_from([Decimal("0.0"), Decimal("0.5"), Decimal("1.0")]),
    ),
)
def test_property_band_rounding_monotonicity(
    b1: tuple[Decimal, Decimal, Decimal, Decimal],
    deltas: tuple[Decimal, Decimal, Decimal, Decimal],
) -> None:
    codes = ("TR", "CC", "LR", "GRA")
    low_map = dict(zip(codes, b1, strict=True))
    high_map = {
        code: min(Decimal("9.0"), low_map[code] + delta)
        for code, delta in zip(codes, deltas, strict=True)
    }
    o_low = compute_task_overall_band("task2", low_map)
    o_high = compute_task_overall_band("task2", high_map)
    assert o_low is not None and o_high is not None
    assert o_high >= o_low


@pytest.mark.property
@settings(max_examples=60, deadline=None)
@given(
    prompt=st.text(min_size=1, max_size=80),
    answer=st.text(min_size=1, max_size=120),
    cloud_text=st.booleans(),
    mode=st.sampled_from(["daily", "advanced", "mock"]),
)
def test_property_idempotency_hash_key_order_invariant_and_mutation_sensitive(
    prompt: str,
    answer: str,
    cloud_text: bool,
    mode: str,
) -> None:
    p1 = {
        "skill": "writing",
        "task": "task2",
        "mode": mode,
        "prompt": prompt,
        "answer": answer,
        "consent": {"cloud_text": cloud_text},
    }
    p2 = {
        "consent": {"cloud_text": cloud_text},
        "answer": answer,
        "prompt": prompt,
        "mode": mode,
        "task": "task2",
        "skill": "writing",
    }
    assert canonical_payload_sha256(p1) == canonical_payload_sha256(p2)

    mutated = {**p1, "answer": answer + " "}
    assert canonical_payload_sha256(p1) != canonical_payload_sha256(mutated)
