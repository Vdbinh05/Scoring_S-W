# BE-TKT-008 — QuotaManager Cross-User/Cross-Ledger `usage_event_key` BOLA & `provider_auth_halted` Retry Crash

```yaml
ticket_id: BE-TKT-008
lane_id: overnight/be
state: retested
severity: S1
dispute_reference_kind: observable_error
mode: daily
task: platform
criterion: security
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@tester / @learner (#22)"
```

### 1. Reproduction Steps (`steps`)
1. **Cross-User / Cross-Ledger BOLA**: Create `ledger_a` for User A (`budget_limit=5`) and `ledger_b` for User B (`budget_limit=0`). Reserve `usage_event_key="shared-key-1"` for User A on `ledger_a`, then call `qm.reserve(ledger_id=ledger_b, user_id=user_b, usage_event_key="shared-key-1", amount=1)` and `qm.commit_usage(hb.reservation_id)`.
2. **`provider_auth_halted` Retry Crash**: Reserve `usage_event_key="ev-401-halt"`, call `qm.reconcile_failure_or_crash(res_id, auth_rejected_401_403=True)`, then retry `qm.reserve(ledger_id=ledger_a, user_id=user_a, usage_event_key="ev-401-halt", amount=1)`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**:
  1. When `existing` reservation is found for `usage_event_key`, `QuotaManager.reserve()` MUST verify `existing.user_id == user_id and existing.ledger_id == ledger_id`; otherwise raise `QuotaError("usage_event_key_conflict", "...")` so User B can never reuse or charge User A's reservation/ledger.
  2. When `existing.state == "provider_auth_halted"`, `QuotaManager.reserve()` MUST raise a clean domain error `QuotaError("provider_auth_halted", "...")` without mutating `QuotaLedger` or crashing on `UNIQUE` insert.
- **Basis**: `#20 B4` Atomic Quota & Reconciliation rules + `AGENTS.md` Rule 9 (anti-BOLA ownership).

### 3. Actual Behavior (`actual`)
- Step 1 returned User A's `ReservationHandle(ledger_id=ledger_a)` to User B (`budget_limit=0`), charging `app_observed_usage=1` onto User A's ledger and `0` onto User B's ledger.
- Step 2 fell through all `if existing.state ...` branches in `services/quota/manager.py:139-215`, incremented `ledger.reserved_usage` + `active_in_flight`, and crashed with unhandled `sqlalchemy.exc.IntegrityError: UNIQUE constraint failed: quota_reservations.usage_event_key`.

### 4. Evidence Reference (`evidence ref`)
- Independently reproduced by `@tester` and `@learner` (`#22 DEFECT-B4-LEARNER-02`) in `services/quota/manager.py:133-265`.

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Enforce `existing.user_id == user_id and existing.ledger_id == ledger_id` immediately when `existing is not None` in `QuotaManager.reserve()`.
- [x] Explicitly reject `existing.state == "provider_auth_halted"` with `QuotaError("provider_auth_halted", ...)` before touching `QuotaLedger`.
- [x] Add dedicated regression tests for both cross-user/cross-ledger `usage_event_key` isolation and `provider_auth_halted` retry behavior.
- [x] Independently re-verified `retested` (`PASS`) by `@tester` and `@learner`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `34 passed, 1 skipped`; independent `@tester` retest + live Schemathesis + `scripts/dev_smoke.py` -> `PASS`; `@learner` live loopback `#25` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b5.py`
