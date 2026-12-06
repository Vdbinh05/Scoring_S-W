# BE-TKT-004 — Lax JSON Scalar Coercion (`reported_band: true/"7.5"`, `consent.cloud_text: 1/"yes"`) Violates OpenAPI 3.1

```yaml
ticket_id: BE-TKT-004
lane_id: overnight/be
state: retested
severity: S1
dispute_reference_kind: observable_error
mode: contract_static
task: task2
criterion: contract
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: live
owner: "@builder"
reporter: "@tester / @learner (#14)"
```

### 1. Reproduction Steps (`steps`)
1. On live loopback `uvicorn` (`127.0.0.1:8017`), `POST /api/v1/assessments/{id}/disputes` with `{"reason": "r", "description": "d", "reference_kind": "self_report", "reported_band": true}` (or `"reported_band": "7.5"`).
2. `POST /api/v1/submissions` (`synthetic_input; not an accuracy measurement`) with `{"consent": {"cloud_text": 1}}` or `{"consent": {"cloud_text": "yes"}}` (or non-string integers/booleans for string fields).

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: `422 validation_error` with standard `ErrorEnvelope`. `openapi.json` defines `BandScore` as `type: "number"` and `SubmissionConsent.cloud_text` as `type: "boolean"`. Privacy consent booleans and band numbers must never coerce from strings, integers, or booleans (critical for privacy integrity and Schemathesis negative fuzzing).
- **Basis**: `packages/contracts/openapi.json` (`BandScore`, `BandScoreOrNull`, `SubmissionConsent`, `CreateSubmissionRequest`, `CreateDisputeRequest`, `LoginRequest`).

### 3. Actual Behavior (`actual`)
- `POST .../disputes` with `"reported_band": true` returned **`201 Created`** and stored `reported_band = 1.0` because Pydantic's lax `float` union coerced `True -> 1.0` and `"7.5" -> 7.5` *before* `AfterValidator(_validate_band_input)` ran (`apps/api/app/schemas.py:41-45`).
- `SubmissionConsent(cloud_text=1)` and `SubmissionConsent(cloud_text="yes")` coerced non-booleans to `True`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced on live loopback `127.0.0.1:8017` (`@tester` fuzz suite) and `127.0.0.1:8147` (`@learner` `#14 DEFECT-LEARNER-01`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Enforce strict JSON scalar validation on request DTOs (`StrictBool` for `SubmissionConsent.cloud_text`, `BeforeValidator` on `BandScoreField` rejecting `bool` and `str`, and `strict=True` on string request fields in `LoginRequest`, `CreateSubmissionRequest`, `CreateDisputeRequest`).
- [x] Add automated regression tests verifying `"reported_band": true`, `"reported_band": "7.5"`, `"cloud_text": 1`, and `"cloud_text": "yes"` all return `422 validation_error`.
- [x] Independently re-verified `retested` (`PASS`) by `@tester`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
