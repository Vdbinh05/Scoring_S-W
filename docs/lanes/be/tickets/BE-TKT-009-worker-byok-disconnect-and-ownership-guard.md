# BE-TKT-009 — `AssessmentWorker` Executes Jobs Referencing Disconnected or Cross-User `byok_connection_id`

```yaml
ticket_id: BE-TKT-009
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
reporter: "@tester"
```

### 1. Reproduction Steps (`steps`)
1. Store and then disconnect a personal BYOK connection (`conn_id`) for User B (`status == "disconnected"`).
2. Have an `AssessmentJob` with `byok_connection_id = conn_id` enter `deferred` (e.g., via `reconcile_stale_leases()` after being `processing` during disconnect) or have User A's job reference User B's `conn_id` (`synthetic_input; not an accuracy measurement`).
3. Run `AssessmentWorker.process_one(target_job_id=job_id)`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: Whenever `AssessmentJob.byok_connection_id` is non-null:
  1. `AssessmentWorker` (and `reconcile_stale_leases()`) must verify `ByokConnection` exists, belongs to `job.user_id` (`failed: cross_user_key_borrowing_forbidden` if mismatched), and has `status == "active"` (`cancelled: byok_disconnected` if disconnected).
  2. `disconnect_connection` + worker guards must ensure disconnecting immediately blocks any further execution of jobs tied to that `byok_connection_id`.
- **Basis**: `#20 B4` Personal Azure BYOK Vault ("Queue carries `connection_id` only; personal key scores ONLY owner's submissions ... disconnecting immediately blocks new jobs and safely cancels/defers pending jobs referencing that `connection_id`").

### 3. Actual Behavior (`actual`)
- `services/worker/runner.py` never reads `AssessmentJob.byok_connection_id`; `worker.process_one()` ignored the disconnected `byok_connection_id` and completed with `WorkerStepOutcome(processed=True, final_state='succeeded', reason_code=None)`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced by `@tester` against `services/worker/runner.py` + `services/byok/vault.py`.

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Include `user_id` and `byok_connection_id` in `ClaimedJobPayload` (and check in `process_one` + `reconcile_stale_leases`): cancel with `byok_disconnected` when `ByokConnection` is disconnected/missing, and fail with `cross_user_key_borrowing_forbidden` if `ByokConnection.user_id != job.user_id`.
- [x] Add automated regression test covering both disconnected `byok_connection_id` (including stale-lease recovery) and cross-user `byok_connection_id` rejection in `AssessmentWorker`.
- [x] Independently re-verified `retested` (`PASS`) by `@tester`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `34 passed, 1 skipped`; independent `@tester` retest + live Schemathesis + `scripts/dev_smoke.py` -> `PASS`; `@learner` live loopback `#25` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b5.py`
