# BE-TKT-010 — General Training Task 1 Register Detector Misclassifies Semi-Formal & Informal Letters

```yaml
ticket_id: BE-TKT-010
lane_id: overnight/be
state: retested
severity: S2
dispute_reference_kind: observable_error
mode: daily
task: task1
criterion: TA
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@learner (#22) / @tester"
```

### 1. Reproduction Steps (`steps`)
1. Call `evaluate_gt_task1_register(answer="Dear Mr. Nguyen,\nI am writing to request permission to host a quiet weekend book club meeting.\nYours sincerely,\nMinh", expected_register="semi_formal")` (`synthetic_input; not an accuracy measurement`).
2. Call `evaluate_gt_task1_register(answer="Dear Alex,\nThank you so much for inviting me to visit your seaside cottage next month.\nWarm wishes,\nMinh", expected_register="informal")` (`synthetic_input; not an accuracy measurement`).

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**:
  1. Step 1 (`Dear Mr. Nguyen` + `Yours sincerely`) must detect `semi_formal` (`matches_expected=True`).
  2. Step 2 (`Dear Alex,` + `Warm wishes`) must detect `informal` (`matches_expected=True`).
- **Basis**: `#20 B4` GT Task 1 register check (`formal | semi_formal | informal`).

### 3. Actual Behavior (`actual`)
- Step 1 returned `detected_register='formal', matches_expected=False` because `_FORMAL_MARKERS` (`services/scoring/writing_composite.py:62`) matched generic `"i am writing to"` and overrode explicit semi-formal `Dear Mr. <Surname>` + `Yours sincerely`.
- Step 2 returned `detected_register='semi_formal', matches_expected=False` because `_INFORMAL_MARKERS` (`writing_composite.py:61`) placed `\b` immediately after `,` (`r"\b(...|dear\s+[a-z]+,|...)\b"`), which never matches before whitespace/newline, making `dear\s+[a-z]+,` dead regex.

### 4. Evidence Reference (`evidence ref`)
- Reported by `@learner` (`#22 DEFECT-B4-LEARNER-01`) and independently reproduced by `@tester` (`services/scoring/writing_composite.py:61-78`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Fix formal vs semi-formal salutation/sign-off precedence (`Dear Sir or Madam` / `To Whom It May Concern` / `Yours faithfully` -> `formal`; `Dear Mr./Ms./Mrs./Dr. <Surname>` / `Yours sincerely` / `Kind regards` -> `semi_formal`, without letting `"I am writing to"` override `semi_formal`).
- [x] Fix informal salutation/closing regex (no dead `,\b` boundary after comma; recognize `Dear <FirstName>,` when not `Sir/Madam/Mr/Ms/Mrs/Dr` + `warm wishes` / `all the best` / `lots of love`).
- [x] Add regression tests for all 3 registers (`formal`, `semi_formal`, `informal`) including both reproducers above.
- [x] Independently re-verified `retested` (`PASS`) by `@tester` and `@learner`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `34 passed, 1 skipped`; independent `@tester` retest + live Schemathesis + `scripts/dev_smoke.py` -> `PASS`; `@learner` live loopback `#25` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b5.py`
