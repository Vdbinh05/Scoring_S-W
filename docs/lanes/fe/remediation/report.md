# Frontend & Cross-Lane Loopback Remediation Report (`fix/m1-fe-review` on `66b1d0e`)

- **Date**: `2026-12-07` (`Asia/Bangkok`)
- **Bootstrap Root (`$root`)**: `D:\Code Web\sw-m1-be0a968778f0`
- **Frontend Checkout (`$fe`)**: `D:\Code Web\sw-m1-be0a968778f0\fe`
  - **Branch & Base SHA**: `fix/m1-fe-review` branched from `origin/overnight/fe` @ `66b1d0ed8f54ddd0c28c9f137d048405121de398` (`0` commits ahead of Codex-reviewed FE tip).
  - **Working-Tree Posture**: Uncommitted working-tree remediation (`0` commits created, `.git/index` untouched, `git diff --cached` empty, `apps/web/tsconfig.json` preserved byte-for-byte at SHA-256 `0066a38d0bd24f8210e92bd3cf79965eacbc35f729bc007cb35a3d2209190c55`).
- **Patched Backend Runtime (`$be`)**: `D:\Code Web\sw-m1-be0a968778f0\be-runtime`
  - **Detached Base SHA**: `95a4aec39d9eed8d63ef2f728ad844670d235f03` (`overnight/be`) + `D:\Code Web\be-candidate-20261207\be-fix.patch` (SHA-256 `ea53a0f856307ccc316b098b64498a3d558df1a21ab772e475e1d635ee8cf5d4`), `38/38` manifest SHA-256s byte-verified (`BE_CANDIDATE_VERIFIED = true`, `$be` never modified after patch apply).
- **Contract Lock (`sw-api-v1`)**:
  - Consumed BE contract pin: `21852273f6404962325db940439e6792bb1adfe8`
  - `packages/contracts/openapi.json` SHA-256: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (**unchanged**)
  - Standalone FE locked contract examples: `apps/web/tests/fixtures/sw-api-v1-examples/examples.lock.json` (`30` canonical JSON examples exported at `21852273f6404962325db940439e6792bb1adfe8`).
- **Gate Verdicts**:
  - `LOCAL_FE_RETEST`: **`PASS`**
  - `FE_WITH_PATCHED_BE_E2E`: **`PASS`**
  - **Overall Status**: **`READY FOR CODEX RE-REVIEW`**
- **Dataset & Accuracy Honesty Label**: `synthetic_input; not an accuracy measurement` (`labeled_human_count == 0` -> `accuracy_status = "not_measured"`).

---

## 1. Three-Tier Independent Verification Matrix

| Tier / Suite | Command / Harness | Result | Evidence & Metrics |
| --- | --- | --- | --- |
| **Suite (a) Static Lint & F0 Anti-Slop** | `npm run lint` (`apps/web`) | **`PASS`** (`exit 0`) | `tsc --noEmit` + static Anti-Slop & security check (`3` paint tokens, `4` font sizes, weights `400/700`, `0` radius/motion, `0` em-dashes, `0` banned font names, `0` `innerHTML`). Log: `$root\evidence\suite-a-lint.log`. |
| **Suite (a) TypeScript Strict Check** | `npm run typecheck` (`apps/web`) | **`PASS`** (`exit 0`) | `0` errors across `src/` and `tests/`. Log: `$root\evidence\suite-a-typecheck.log`. |
| **Suite (a) Standalone Vitest Unit Suite** | `npm test` (`apps/web`) | **`PASS`** (`exit 0`) | **`4/4` files, `26/26` tests** (`sw-api-v1.test.ts` [6], `remediation-context-poll-auth.test.ts` [7], `remediation-consent-draft-idemp.test.ts` [4], `remediation-gates-nav-mic-api.test.ts` [9]). Runs standalone without BE Git objects (`INT-007`). Log: `$root\evidence\suite-a-vitest.log`. |
| **Suite (a) Production Build & Bundle Scan** | `npm run build` (`apps/web`) | **`PASS`** (`exit 0`) | Next.js `15.3.9` (`11/11` static pages); **`0` hardcoded `127.0.0.1:8000` occurrences** in `.next/static` when built with unset/relative API base (`INT-006`). Log: `$root\evidence\suite-a-build.log`. |
| **Suite (b) Fixture Browser E2E + WCAG AA Audit** | `npm run test:e2e` (`--project=fixture_e2e`) | **`PASS`** (`exit 0`) | **`5/5` scenarios** on `127.0.0.1:3122` (`@axe-core/playwright` WCAG 2.1 A/AA + computed-style Anti-Slop audit across `1440/768/390/320px` Light & Dark + all 8 routes). Log: `$root\evidence\suite-b-fixture-e2e.log`. |
| **Suite (b) HTTP-Stub & Offline Browser E2E** | `npm run test:e2e:stub` (`--project=http_stub_offline_e2e`) | **`PASS`** (`exit 0`) | **`7/7` tests** on `127.0.0.1:3123` (`live-smoke.spec.ts` deleted & project renamed so zero stub tests are named `live`, `INT-007`). Covers offline errors, capability gates, consent/draft/CRLF/nav/`lang="en"`, malformed `200`, `422 payload_too_large`, `409 result_not_ready` recovery, parked `deferred`, failed logout, scoped wipe, late `getUserMedia`, admin probe, Essay A/B race, dispute key rotation, multi-tab sync, and `L-01`/`L-02`. Log: `$root\evidence\suite-b-http-stub-e2e.log`. |
| **Suite (b) Unmodified Codex Reproducers** | `D:\Code Web\scoring-sw-review-20261207-141719\evidence\fe-extra.cjs` | **`PASS`** (`exit 0`) | **`3/3` checks** (`FE-001` Settings consent OFF -> Writing checkbox OFF; `FE-005` cleared autosaved draft stays empty across reload; `FE-006` single `aria-current="page"` on `/writing/task2`). Log: `$root\evidence\suite-b-fe-extra.json`. |
| **Suite (c) Real Chromium -> Patched FastAPI + Worker (`@tester`)** | Real Chromium against `http://127.0.0.1:3100` (`next dev`, `reactStrictMode: true`) -> `http://127.0.0.1:8000` (`uvicorn` + `app.worker` + disposable SQLite) | **`PASS`** (`exit 0`) | **`42/42` live checks** (`$root\evidence\suite-c-live-results.json`) + SQLite audit (`$root\evidence\suite-c-sqlite-audit.json`): `lost_retry_submission_row_count = 1`, `lost_retry_idempotency_row_count = 1`, `calibrated_assessments_count = 0` across `64` live submissions, `64` assessments, and `18` disputes. |
| **Suite (c) Adversarial Learner Live Audit (`@learner`)** | `$root\evidence\learner\run-full-learner-audit.cjs` on live `127.0.0.1:3100 -> 127.0.0.1:8000` | **`PASS`** (`exit 0`) | **`24/24` live adversarial checks** (`$root\evidence\learner\full-learner-audit-results.json`), including Round-1 bug discovery (`L-01`, `L-02`, `L-03`) and Round-2 live verification under `next dev` StrictMode double-mount. |

> **Honest Skill & Tool Execution Audit**: Loaded `modern-web-guidance`, `receiving-code-review`, `systematic-debugging`, `test-driven-development`, `verification-before-completion`, and `run-workflow` skills via `read_file`; executed `npx.cmd -y modern-web-guidance@latest search ...` and `retrieve "navbar,accessibility,privacy,security"` prior to editing UI code. Subagent invocation (`browser` subagent / `invoke_subagent`) was `TOOL_UNAVAILABLE` in worker toolsets; real headless Playwright Chromium against loopback `127.0.0.1` was used honestly without faking any tool invocation.

---

## 2. Preserved End-to-End Guarantees & Findings Remediation Summary

Full per-finding root causes, modified files, RED/GREEN test commands, and residual risks are recorded in `docs/lanes/fe/remediation/findings-status.json`.

1. **Immutable Essay & Account Context + Bounded Polling (`FE-002`, `INT-001`, `L-01`)**:
   - `AssessmentPollController` (`apps/web/src/lib/assessment-poll-controller.ts`) and `WritingDesk.tsx` bind every request, timer, `AbortController`, job status, and materialized critique sheet immutably to `{ generation, sessionUserId, submissionId, jobId, assessmentId, task, mode, promptId, rawPrompt, rawAnswer }`.
   - Single in-flight request per generation; respects `retry_after_seconds` and HTTP `Retry-After` (delta-seconds & RFC 9110 HTTP-date); pauses while offline and resumes on `online`; recovers cleanly from transient `409 result_not_ready` on `GET /api/v1/assessments/{id}` after `succeeded`; parks configuration-hold `deferred` jobs (`mock_calibration_unavailable`, `missing_credentials`, `dual_examiner_family_unavailable`, or null schedule) with `0` spin requests without inventing reset timestamps; bounds `provider_rate_limited` retries; separates job `state` from assessment `quality` (`null` bands remain `null`, never coerced to `0`).
   - Cancels in-flight polls immediately on prompt switch, task switch, route unmount, logout, `401`/`403`, Clear Draft, keyboard delete-to-empty, `.txt` upload, sample load, or in-flight draft edits (`L-01`), verified with `0` bleed frames via `MutationObserver` + `requestAnimationFrame`.
2. **Honest Logout, `401` Session Expiry, CSRF Invalidation & Scoped Storage (`INT-002`, `FE-003`, `L-02`)**:
   - Clicking `Sign out` immediately locks active study views (`sessionLocked`) and fires `SessionResetEvent` listeners (aborting polls & stopping Speaking mic tracks). If `POST /api/v1/auth/logout` fails (`503`/network/`403`), the UI keeps the workspace locked, renders `logout-error-banner` + `retry-logout-button` without falsely claiming server cookie revocation, invalidates cached CSRF tokens, and preserves unconfirmed local drafts.
   - Server-side `401` session expiry during signed-in submission (`L-02`) clears client session & cached CSRF token, marks the outgoing user's draft `unsynced` in `localStorage` under `user:<id>`, and visibly preserves `submission-error-banner` + assertive `401` announcement without leaving `submit-essay-button` stuck.
   - `IsolatedDraftStore.wipeScope` requires explicit `ExplicitStorageScope` (`guest` vs `user:<id>`), blocks wipes while `sessionLoading === true`, uses exact keys for single-key records (`user_1` never deletes `user_10`), and never calls `localStorage.clear()`, preserving User B records and third-party same-origin sentinel keys.
   - Multi-tab logout/login/consent state and Back/BFCache (`pageshow`) sync immediately via `BroadcastChannel` + `storage` events.
3. **Fail-Closed Per-User Cloud Consent (`FE-001`)**:
   - Cloud consent defaults **fail-closed (`false`)** during auth hydration, when unset, and when storage is corrupted, scoped strictly per actor (`user:<id>` vs `guest`).
   - Toggling consent in `/settings`, `/writing`, or `/speaking` persists to the active user scope, syncs across tabs and reloads, never flips `false` to `true` from drafts, never falls back to cloud providers without explicit opt-in, and sends matching `consent.cloud_text` on `POST /api/v1/submissions` while documenting per-submission BE enforcement in `sw-api-v1`.
4. **Empty Cleared Draft Persistence & Raw Unicode/CRLF Preservation (`FE-005`)**:
   - Keyboard delete-to-empty and `Clear Draft` immediately cancel pending autosaves (`ScopedDraftAutosaveScheduler`) and persist `answerText: ""` so cleared drafts never resurrect across reload, unmount, or account switch.
   - `reconcileTextareaEditPreservingCrlf` and `spliceRawPastePreservingCrlf` (`apps/web/src/lib/unicode-evidence.ts`) preserve untouched `\r\n` CRLF sequences, Vietnamese NFD combining marks (`Vie\u0323\u0302t Nam`), and non-BMP astral emojis (`🌍`) across `.txt` file loads (including immediate submit), pastes, and mid-text `<textarea>` edits, keeping all `4/4` 0-based Unicode code-point `<mark>` highlights (`TR`, `CC`, `LR`, `GRA`) exact on live loopback.
5. **Canonical Full-Wire-Payload Idempotency & Non-Mutating Dispute Receipt (`INT-003`)**:
   - `getOrMintSubmissionIntent`, `getOrMintAssessmentKey`, and `getOrMintDisputeKey` hash canonical JSON over **all** wire fields (`submissions`: `skill`, `task`, `mode`, `prompt`, `answer`, `consent`, `provider_id`, `locale`; `assessments`: `submission_id`; `disputes`: `assessment_id`, `criterion`, `reason`, `description`, `evidence_id`, `reference_kind`, `reported_band`).
   - Lost-response retries reuse the identical `Idempotency-Key` and `submission_id` (`1` SQLite row verified), while mutating `locale`, `reported_band`, `evidence_id`, or `consent` rotates the key cleanly without `409 idempotency_conflict`. Real `201` dispute receipts leave the displayed `provisional` band unchanged.
6. **Single `aria-current="page"`, `lang="en"`, Capability Gates, Relative Proxy Base, Error UX & Speaking Mic Lifecycle (`FE-006`, `FE-004`, `L-03`, `BE-001`, `INT-004..008`)**:
   - `resolveActiveNavHref` (`apps/web/src/lib/nav-utils.ts`) ensures strictly ONE link per visible nav has `aria-current="page"` (`/writing/task2` never marks `/writing` current); English prompts, quotes, rationales, and vocab terms carry `lang="en"` when UI locale is `vi` (`FE-006`).
   - `SpeakingCaptureController` (`apps/web/src/lib/speaking-capture-controller.ts`) tokenizes fake/browser `getUserMedia` + `MediaRecorder` + `URL.revokeObjectURL`, supports React StrictMode `mount -> teardown({ unmounting: true }) -> mount` in `next dev` (`L-03`), stops every track immediately when `getUserMedia` resolves late after route exit/cancel/logout, leaves UI unstuck on permission denial, and keeps live Speaking scoring gated (`P = null`, never `0`) (`FE-004`).
   - `/mock` preflight (`launch-mock-button`) and `/writing` Task 1 live submit are gated fail-closed by `GET /api/v1/capabilities` while keeping local Task 1 practice open (`BE-001`, `INT-005`).
   - Removed all `email.toLowerCase().startsWith('admin')` heuristics (`INT-004`); `/admin` probes `GET /api/v1/admin/providers` and fails closed honestly (`admin-auth-required` when signed out, `admin-403-forbidden` on server `403`, `admin-role-unverified-gate` on `503 capability_disabled`).
   - `resolveAdapterBoundary` defaults unset/`""`/`"/"` `NEXT_PUBLIC_API_BASE_URL` to relative `baseUrl: ""` for same-origin Next.js rewrites while preserving explicit `http://127.0.0.1:<port>` (`INT-006`); all `next dev`/`next start` scripts bind `-H 127.0.0.1`.
   - `api-client.ts` guards `await resp.text()` stream failures (`response_body_read_failed`) and localizes cross-origin `422 payload_too_large` structured errors without losing the learner's draft (`INT-008`).

---

## 3. `REMAINING_BE_DEPENDENCIES` & Honest Environment Caveats

1. **`REMAINING_BE_DEPENDENCIES` — Authoritative Role Field in `sw-api-v1` (`INT-004`)**:
   - Locked `packages/contracts/openapi.json` (`SHA-256: 64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) omits `role` on `UserSummary` (`/api/v1/auth/me`, `/api/v1/auth/login`), and patched BE currently gates `GET /api/v1/admin/providers` with `503 capability_disabled` for `admin`-role users (while returning `403 forbidden` for `learner`-role users). Consequently, FE removes all client email-prefix guessing and fails closed (`admin-role-unverified-gate`) on `503` until `sw-api-v2` / unlocked contract adds `UserSummary.role` or enables `/api/v1/admin/providers` (`200 OK`).
2. **`REMAINING_BE_DEPENDENCIES` — Per-Submission vs Server-Persisted Global Consent (`FE-001`)**:
   - `sw-api-v1` enforces `consent.cloud_text` authoritatively on each `POST /api/v1/submissions` request and does not expose a cross-device user-preferences endpoint; FE stores default consent fail-closed (`false`) per user scope in browser storage and documents per-submission BE enforcement honestly.
3. **`REMAINING_BE_DEPENDENCIES` — Closed Feature & Calibration Gates (`BE-001`, `INT-005`, `FE-004`)**:
   - `VERIFIED_CALIBRATION_ARTIFACTS` on BE is intentionally empty (`0` human-scored calibration cohorts) and `0` live cloud LLM/Azure Speech keys are configured: Mock mode, `quality="calibrated"`, live `writing.task1.scoring`, live `speaking.assessment`, BYOK vault routes, and server-side privacy export/delete remain fail-closed.
4. **Honest Runtime & Measurement Boundaries (`not_measured` / `PG_RUNTIME_BLOCKED` / `NOT_TESTED`)**:
   - **Scoring Accuracy**: `not_measured` (all E2E essays use `synthetic_input; not an accuracy measurement` against `deterministic-synthetic-stub`; `0` human examiner labels, `0` live cloud LLM/Azure API calls — `LIVE_MODEL_NOT_TESTED`).
   - **PostgreSQL 16 Multi-Process Concurrency (`BE-008`, `BE-010`)**: `IMPLEMENTED / PG_RUNTIME_BLOCKED` (`com.docker.service` stopped on host; disposable loopback SQLite was used strictly for HTTP/CSRF/worker/Unicode protocol integration and is **never** claimed as PostgreSQL row-lock verification).
   - **Cross-Device / Secondary Browser / Assistive Tech**: Multi-device HTTPS reverse-proxy deployment (`INT-006` beyond local build/rewrite verification), Safari/WebKit, Firefox, physical microphone hardware, and live OS screen readers (NVDA/VoiceOver) are `NOT_TESTED` in this loopback session.
