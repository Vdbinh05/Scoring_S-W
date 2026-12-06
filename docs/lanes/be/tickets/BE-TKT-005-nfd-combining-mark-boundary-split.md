# BE-TKT-005 — Vietnamese NFD Combining-Mark Mid-Grapheme Splitting in Text Evidence Quotes

```yaml
ticket_id: BE-TKT-005
lane_id: overnight/be
state: retested
severity: S2
dispute_reference_kind: observable_error
mode: advanced
task: task2
criterion: TR
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: live
owner: "@builder"
reporter: "@learner (#14) / @tester"
```

### 1. Reproduction Steps (`steps`)
1. Construct a `synthetic_input; not an accuracy measurement` essay where NFD `"Vie\u0323\u0302t Nam"` straddles code point `110` (`'A' * 107 + 'Vie\u0323\u0302t Nam transit.'`).
2. Run `_extract_verbatim_quotes(answer, "vi")` and `verify_text_evidence_batch(answer, candidates)`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: `verify_text_evidence_batch` must reject any span `[start, end)` that starts on an orphaned Unicode combining mark (`unicodedata.combining(raw_answer[start]) > 0`) or cuts immediately before a trailing combining mark (`end < len(raw_answer) and unicodedata.combining(raw_answer[end]) > 0`), and `_extract_verbatim_quotes` must advance `end_idx` past any contiguous combining marks so Vietnamese NFD characters are never split mid-grapheme.
- **Basis**: `AGENTS.md` & `packages/contracts/openapi.json` (bilingual Vietnamese NFD quote integrity).

### 3. Actual Behavior (`actual`)
- `_extract_verbatim_quotes` sliced at `end=110` (`'...AAAVie'`), leaving combining marks `'\u0323\u0302'` (`combining=220`) orphaned at index `110`, and `verify_text_evidence_batch` returned `ok=True`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced on live loopback `127.0.0.1:8147` (`#14 DEFECT-LEARNER-02`) and independently verified by `@tester` (`services/providers/fixture_examiner.py:123-125`, `services/verifier/text_verifier.py:102`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Reject mid-combining-sequence boundaries in `verify_text_evidence_batch` (`start` on combining mark or `end` immediately preceding a combining mark).
- [x] Advance `end_idx` past trailing combining marks in `services/providers/fixture_examiner.py` (and update Hypothesis valid-slice generator in `test_properties.py` to align with non-combining boundaries + assert mid-combining slices fail).
- [x] Add regression test for NFD `"Vie\u0323\u0302t Nam"` straddling the quote boundary.
- [x] Independently re-verified `retested` (`PASS`) by `@tester` and `@learner`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
