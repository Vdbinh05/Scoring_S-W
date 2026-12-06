# BE-TKT-002 — Malformed/Safety-Filtered Upstream LLM JSON Crashes Worker & Coerces Null/Bool

```yaml
ticket_id: BE-TKT-002
lane_id: overnight/be
state: retested
severity: S1
dispute_reference_kind: observable_error
mode: daily
task: task2
criterion: reliability
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@tester"
```

### 1. Reproduction Steps (`steps`)
1. Mock `GeminiAdapter` upstream HTTP 200 response with safety-filtered payload `{"candidates": [{"finishReason": "SAFETY"}]}` (or `GroqAdapter`/`OpenRouterAdapter` with `{"choices": []}` or non-JSON body) and run `AssessmentWorker.process_one()` on a `synthetic_input; not an accuracy measurement` submission.
2. Call `parse_structured_examiner_json()` with `evidence: [{"id": "e1", "criterion": "TR", "quote": "Public transit", "start": null, "end": 14}]`.
3. Call `parse_structured_examiner_json()` with `evidence: [{"id": "e1", "criterion": "TR", "quote": null, "start": false, "end": true}]`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: Any malformed, truncated, safety-blocked, or type-invalid upstream LLM payload must raise `ValueError` (never uncaught `KeyError`/`IndexError`/`TypeError`), triggering at most 1 bounded repair pass and cleanly materializing `quality="needs_human_review"` (`overall_estimate=null`) without crashing `worker.process_one()` or stranding the job in `state="processing"`. Booleans (`true`/`false`) must never be accepted as integer offsets, and `null` quotes/rationales must never coerce to `"None"`.
- **Basis**: `services/scoring/engine.py:135-162`, `packages/contracts/openapi.json` (`AssessmentResponse`, `TextEvidence`).

### 3. Actual Behavior (`actual`)
- Step 1 crashed `AssessmentWorker.process_one()` with uncaught `KeyError: 'content'`, leaving the job stranded in `state='processing'`.
- Step 2 raised uncaught `TypeError: int() argument ... not 'NoneType'` (bypassing `except ValueError:` in `engine.py`).
- Step 3 silently coerced `quote=null` into literal `"None"` and `start=false, end=true` into `start=0, end=1`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced in `services/providers/adapters.py:89-136, 218-220, 299-301, 391-393` and `services/scoring/engine.py:135-153, 214-226`.

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Harden `parse_structured_examiner_json` and all 3 `httpx` adapters (`GeminiAdapter`, `GroqAdapter`, `OpenRouterAdapter`) so missing keys/empty arrays/invalid JSON/non-int offsets (explicitly rejecting `bool`) and non-string `quote`/`criterion`/`rationale` raise `ValueError`.
- [x] Add automated regression test covering safety-blocked Gemini `candidates`, null/boolean evidence fields, and verifying `worker.process_one()` degrades cleanly to `needs_human_review` without crashing.
- [x] Independently re-verified `retested` (`PASS`) by `@tester`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
