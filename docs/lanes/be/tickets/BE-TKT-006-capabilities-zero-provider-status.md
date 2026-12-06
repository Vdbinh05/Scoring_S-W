# BE-TKT-006 — `/api/v1/capabilities` Reports `writing.task2.scoring` as `"ready"` When All Providers Are Unavailable

```yaml
ticket_id: BE-TKT-006
lane_id: overnight/be
state: retested
severity: S2
dispute_reference_kind: observable_error
mode: contract_static
task: task2
criterion: contract
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: live
owner: "@builder"
reporter: "@learner (#14) / @tester"
```

### 1. Reproduction Steps (`steps`)
1. Run app with zero cloud API keys, `ENABLE_OLLAMA_LOCAL=false`, and `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false`.
2. Request `GET /api/v1/capabilities`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: When every provider in `providers[]` is `"unavailable"` (no live cloud key, no enabled local Ollama model, and no explicit fixture examiner), `writing.task2.scoring` must report `"status": "unavailable"` with truthful `reason` (`missing_credentials`: submission/outbox pipeline active, but no scoring provider is configured), rather than `"ready"` (which misleads learners and ranks higher than `"experimental"` when fixture stub IS active).
- **Basis**: `AGENTS.md` Rule 7 & `packages/contracts/openapi.json` (`CapabilitiesResponse` honesty).

### 3. Actual Behavior (`actual`)
- `apps/api/app/routers/capabilities.py:44-49` returned `writing.task2.scoring.status == "ready"` while all 6 entries in `providers[]` had `status == "unavailable"`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced on live loopback `127.0.0.1:8148` (`#14 DEFECT-LEARNER-03`) and independently verified by `@tester` (`apps/api/app/routers/capabilities.py:21-50`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Report `writing.task2.scoring` as `"unavailable"` (`missing_credentials`) when no live cloud provider, local Ollama model, or fixture examiner is enabled; `"experimental"` when only fixture examiner is enabled; `"ready"` when a real cloud or local Ollama model is enabled (update `packages/contracts/capabilities.md` to match).
- [x] Update/add regression test in `test_providers_worker_and_adversarial.py`.
- [x] Independently re-verified `retested` (`PASS`) by `@tester` and `@learner`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
