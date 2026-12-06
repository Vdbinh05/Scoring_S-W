# BE-TKT-003 — Cloud Consent Routing Failure When `provider_id` Is Omitted & `consent.cloud_text` Is False

```yaml
ticket_id: BE-TKT-003
lane_id: overnight/be
state: retested
severity: S1
dispute_reference_kind: observable_error
mode: daily
task: task2
criterion: security
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@tester / @learner (#14)"
```

### 1. Reproduction Steps (`steps`)
1. Configure `Settings(GROQ_API_KEY="gsk_dummy...", ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True)` (both a cloud provider and a non-cloud local examiner available).
2. `POST /api/v1/submissions` with `{"consent": {"cloud_text": false}, "provider_id": null}` on a `synthetic_input; not an accuracy measurement` essay -> returns `201`.
3. `POST /api/v1/assessments` -> returns `202`, then run `AssessmentWorker.process_one()`.
4. Repeat with `Settings(GROQ_API_KEY="gsk_dummy...", ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False, ENABLE_OLLAMA_LOCAL=False)` (only cloud providers configured).

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**:
  1. When `provider_id` is omitted (`None`) and `consent.cloud_text` is `false`, `examiner_resolver` must NEVER select a cloud provider; it must select an enabled non-cloud provider (`ollama_local` or `deterministic-synthetic-stub`) if available.
  2. At `POST /api/v1/submissions`, if `consent.cloud_text` is `false` and `provider_id` is `None` while cloud providers are configured and zero non-cloud providers are enabled, reject upfront with `403 consent_required` (consistent with `provider_id="groq"`).
- **Basis**: `docs/lanes/be/plan.md` Section 4 ("Cloud transmission of learner text is blocked (403 / 422 consent_required) when consent.cloud_text is false and the selected execution path requires an external cloud provider"), `packages/contracts/openapi.json` (`ForbiddenError`).

### 3. Actual Behavior (`actual`)
- `build_examiner_resolver(None)` (`apps/api/app/main.py:43-57`) ignores `consent_cloud_text`, picks `"groq"`, and fails the job in the worker (`final_state='failed', reason_code='consent_required'`) even when a non-cloud examiner is active; and when only cloud keys exist, `POST /api/v1/submissions` returns `201` instead of `403 consent_required`.

### 4. Evidence Reference (`evidence ref`)
- Independently reproduced by `@tester` (`REPRO 3`) and `@learner` (`#14 DEFECT-LEARNER-04` on loopback `127.0.0.1:8149`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Pass `consent_cloud_text` into `examiner_resolver(provider_id, *, consent_cloud_text=...)` (including secondary/tie-breaker resolvers in worker) so `consent_cloud_text=False` never resolves to a cloud provider.
- [x] Enforce upfront `403 consent_required` in `POST /api/v1/submissions` when `not payload.consent.cloud_text`, `payload.provider_id is None`, at least one cloud provider is configured, and no non-cloud provider is enabled.
- [x] Add regression tests for both scenarios.
- [x] Independently re-verified `retested` (`PASS`) by `@tester` and `@learner`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
