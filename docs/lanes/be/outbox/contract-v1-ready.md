# Cross-Lane Event: `contract-v1-ready`

- **Event**: `contract-v1-ready`
- **Source Lane**: `overnight/be`
- **Target Lane**: `overnight/fe`
- **Base Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4`
- **Contract Version**: `sw-api-v1`
- **Canonical Spec Path**: `packages/contracts/openapi.json` (OpenAPI `3.1.0`)
- **Contract SHA-256 (`packages/contracts/openapi.json`)**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`
- **Lockfile Path**: `packages/contracts/contract.lock`
- **Unicode + NFD + Emoji + CRLF Fixture**: `packages/contracts/examples/unicode_crlf_submission.json`

## How Frontend Consumes Without Merging Branches
Once Milestone B0 is verified by `@tester` and pushed to `origin/overnight/be` at `<BE_B0_SHA>` (tip of `origin/overnight/be`):

```powershell
git fetch origin overnight/be
$BE_SHA = (git rev-parse origin/overnight/be).Trim()
git show "$($BE_SHA):packages/contracts/contract.lock"
git show "$($BE_SHA):packages/contracts/openapi.json" > apps/web/src/contracts/openapi.json
git show "$($BE_SHA):packages/contracts/examples/unicode_crlf_submission.json" > apps/web/src/contracts/unicode_crlf_submission.json
```

## Key Contract Highlights for FE Integration
1. **Auth & CSRF**: Cookie session (`sw_session`, `HttpOnly`, `SameSite=Lax`) + `X-CSRF-Token` header on all `POST` endpoints (`GET /api/v1/auth/csrf` bootstraps token; `GET /api/v1/auth/me` refreshes session context).
2. **Idempotency**: Required `Idempotency-Key` header on `POST /api/v1/submissions`, `POST /api/v1/assessments`, and `POST /api/v1/assessments/{assessment_id}/disputes`.
3. **Async Assessment Polling**: `POST /api/v1/assessments` -> `202 {assessment_id, job_id}`; poll `GET /api/v1/jobs/{job_id}` (`queued | processing | succeeded | deferred | failed | cancelled`, honor `retry_after_seconds`); `GET /api/v1/assessments/{assessment_id}` returns `409 result_not_ready` until ready.
4. **Evidence Highlighting Invariant**: `TextEvidence.start` and `TextEvidence.end` are **0-based Unicode code-point offsets (`end` exclusive)** on the **raw unmodified** `answer` string (`Array.from(answer).slice(start, end).join('') === quote` in JS/TS — **do not** use `String.prototype.slice(start, end)` which indexes UTF-16 code units and drifts after non-BMP emoji!).
5. **Honest Scoring Semantics**: Unassessed bands are `null` (never `0`); `overall_estimate` is single-task only (never 4-skill IELTS Overall); `quality` is `provisional | calibrated | incomplete | needs_human_review`.
