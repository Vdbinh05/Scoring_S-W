# BE-TKT-007 — Circular Package Import Between `services.providers` and `services.scoring`

```yaml
ticket_id: BE-TKT-007
lane_id: overnight/be
state: retested
severity: S2
dispute_reference_kind: observable_error
mode: contract_static
task: platform
criterion: reliability
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@tester"
```

### 1. Reproduction Steps (`steps`)
1. Run `uv run --project apps/api python -c "from services.providers.fixture_examiner import DeterministicFixtureExaminer"` (or import any submodule of `services.providers` before `services.scoring` in a fresh Python process).

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: Domain packages `services.providers` and `services.scoring` must import cleanly in any order without circular import failures.
- **Basis**: Modular monolith boundary hygiene (`docs/lanes/be/plan.md` Section 1).

### 3. Actual Behavior (`actual`)
- Raises `ImportError: cannot import name 'RawExaminerEvaluation' from partially initialized module 'services.providers.base' (most likely due to a circular import)`:
  `services/providers/__init__.py` -> `adapters.py` -> `base.py` -> `services/scoring/__init__.py` -> `adjudicator.py` -> `services.providers.base`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced by `@tester` via standalone Python import check (`services/providers/__init__.py`, `services/scoring/__init__.py`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Break the eager `__init__.py` import cycle between `services.providers` and `services.scoring`.
- [x] Add unit test running a subprocess `python -c "import services.providers; import services.scoring"` AND reverse order `python -c "import services.scoring; import services.providers"`.
- [x] Independently re-verified `retested` (`PASS`) by `@tester`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
