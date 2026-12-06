# Backend Lane Defect Ticket Template (`overnight/be`)

> **Privacy & Integrity Rule**: All defect tickets MUST be strictly de-identified (zero PII, zero raw credentials/tokens, zero verbatim copyrighted IELTS rubric/prompt text). Any synthetic test input referenced MUST carry `synthetic_input; not an accuracy measurement`.

## Lifecycle State Machine
`new -> reproduced | unverified -> fixed -> retested | needs_human_review`

- **`new`**: Initial intake from `@tester` verification or `@learner` adversarial/loopback testing.
- **`reproduced`**: Deterministic/observable defect independently reproduced by `@tester` with exact command/request trace.
- **`unverified`**: Unverified external claim (e.g., `self_report` prior IELTS band dispute without human-scored same-submission ground truth — never force model output to match desired band).
- **`fixed`**: Patch + regression test committed/staged by `@builder`; awaiting independent re-test by `@tester`.
- **`retested`**: Independently re-verified `PASS` by `@tester` with regression test evidence.
- **`needs_human_review`**: Ambiguous rubric/calibration discrepancy (e.g., `human_same_submission` delta) or bounded evidence repair exhaustion requiring human adjudication.

---

## Ticket Schema

```yaml
ticket_id: BE-TKT-000
lane_id: overnight/be
state: new # new | reproduced | unverified | fixed | retested | needs_human_review
severity: S1 # S0 (security/data-loss/branch-safety) | S1 (contract/math/offset/auth blocker) | S2 (functional/UX) | S3 (minor/docs)
dispute_reference_kind: observable_error # observable_error | human_same_submission | self_report | n/a
mode: daily # daily | advanced | mock | contract_static | n/a
task: task2 # task1 | task2 | speaking | platform
criterion: TR # TR | CC | LR | GRA | TA | FC | P | overall_estimate | contract | security | reliability
protocol_version: sw-proto-v1
contract_version: sw-api-v1
contract_sha256: "<sha256-of-packages/contracts/openapi.json>"
evidence_Environment_mode: fixture # live | fixture | feature-gated | NOT TESTED | BLOCKED
owner: "@builder"
reporter: "@tester"
```

### 1. Reproduction Steps (`steps`)
1. Exact command, endpoint, headers (`Idempotency-Key`, CSRF, session), and synthetic payload ref.
2. Environment conditions (`127.0.0.1` loopback, DB/queue backend mode: `live` vs `fixture`).

### 2. Expected Behavior & Basis (`expected & basis`)
- Expected HTTP status, payload/schema invariant, math/offset rule, or security boundary.
- Authoritative basis (`packages/contracts/openapi.json` pointer, `AGENTS.md` rule, or `docs/lanes/be/sources.md` citation).

### 3. Actual Behavior (`actual`)
- Exact observed status, response payload, slice offset mismatch, or exception trace (redacted of secrets/PII).

### 4. Evidence Reference (`evidence ref`)
- Test path, fixture path (marked `synthetic_input; not an accuracy measurement`), commit/tree SHA, and command exit status.

### 5. Acceptance Criteria for Closure (`acceptance`)
- [ ] Root cause fixed by `@builder` without weakening schema, security, or test assertions.
- [ ] Automated regression test added covering the exact failure mode.
- [ ] Independently re-executed and marked `retested` (`PASS`) by `@tester`.
