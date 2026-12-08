# HANDOFF-11C — Campaign 11C Autonomous FE Repair (`FE-11B-01`)

- **Final Verdict**: **`FE_11B_01=PASS`** *(focused defect closure; overall multi-lane FE completion is not claimed)*
- **Branch**: `fix/fe-11b-01-resume-draft`
- **FE v3 Base SHA**: `fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa` (`origin/overnight/fe`)
- **Focused FE Fix Commit SHA**: `795e7cf54aa49c5f47d4a2bc5f306c284ed5be6d`
- **Patch Artifact**: `fe-11c.patch` (`144,711` bytes, SHA-256 `52d69bdf9ed366caa98fb98cd46feeb1f3bb1075a526097e97bfe06cbf57a5e0`)
- **Manifest Artifact**: `fe-11c-manifest.json` (`6,152` bytes, SHA-256 `d44171969ce90c93702255049b56f4d81ff43493e12ef458a153b04c9f66b916`)
- **Immutable BE Checkpoint**: `5612d57169c0f65871a35ed79d80968bd81824f3` (`0` edits; active Campaign 12 BE completely untouched)
- **Contract Lock**: `sw-api-v1` (`openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`, `30/30` `examples.lock.json` intact)

## 1. Root Cause Summary
1. **Overview URL Loss (`apps/web/src/app/page.tsx`)**: `resolvePracticeHref` discarded `task`, `module`, `promptId`, and `mode` for Writing drafts, returning bare `/writing/task2` or `/writing`. In addition, selecting `wt2-remote-work-02` (`general`) on `/writing/task2` (`fixedTask="task2"`) previously left `moduleKind` set to `'academic'` in saved draft metadata.
2. **Desk Initialization, Validation & Hydration Race (`apps/web/src/components/WritingDesk.tsx`)**: `WritingDesk` initialized hardcoded `task2` / `academic` / `wt2-urban-transit-01`, read only `mode` from query parameters, silently fell back to `matchingPrompts[0]` on invalid prompt IDs, hydrated `task2`/`wt2-urban-transit-01` on Render #1 during SPA transitions from `/` when `sessionLoading` was already `false`, and did not react to `useSearchParams()` / `popstate` transitions on Back/Forward navigation.

## 2. Changed Files (`fd2f423..795e7cf` + FE Lane Handoff)
- `apps/web/src/lib/nav-utils.ts` (`M`): Added `buildWritingPracticeHref` (using canonical `SYNTHETIC_QUESTION_BANK` task/module metadata for known prompts) and fail-closed `resolveWritingDestination`.
- `apps/web/src/app/page.tsx` (`M`): Preserved `task`, `module`, `prompt`, and `mode` on Overview `Continue draft` links (`resume-draft-<task>-<promptId>`) with `320px`-safe bilingual microtext.
- `apps/web/src/components/WritingDesk.tsx` (`M`): Added `<Suspense fallback={null}>` URL search observer (`usePathname` + `useSearchParams` + `popstate`) preserving Next.js 15 `11/11` static route prerendering; enforced strict 6-step validation-before-hydration state machine (`pending` -> validate -> task/module -> prompt -> actor scope -> hydrate -> unlock, with `null` scope when `pending`/`invalid`); added fail-closed `invalid-destination-alert` (`role="alert"`) + `reset-valid-destination-button` keeping editor empty/locked so existing default-prompt drafts are never displayed or overwritten; synchronized `moduleKind` on prompt change.
- `apps/web/tests/unit/remediation-11c-resume.test.ts` (`A`): `9` deterministic Vitest unit tests for URL generation, legacy module normalization, destination validation, and scope isolation.
- `apps/web/tests/e2e/fe-11b-01-resume.spec.ts` (`A`): `10` deterministic Chromium Playwright HTTP-stub scenarios (`R01`..`R10`, `0` arbitrary sleeps).
- `apps/web/playwright.config.ts` (`M`): Included `fe-11b-01-resume.spec.ts` in `http_stub_offline_e2e` (`22` total tests).
- `docs/lanes/fe/HANDOFF.md` (`M`): Updated `< 100`-line FE lane handoff frozen prior to manifest hashing.

## 3. RED / GREEN & Complete Quality Gate Results

| Suite / Gate | Command | Exit | Result |
| --- | --- | ---: | --- |
| **TDD RED (`R01`..`R10` on FE v3 `fd2f423`)** | `$env:PW_STUB_PORT="36121"; $env:PW_STUB_API_URL="http://127.0.0.1:59991"; node ./node_modules/@playwright/test/cli.js test tests/e2e/fe-11b-01-resume.spec.ts --project=http_stub_offline_e2e` | `1` | **`0` passed, `10` failed (`RED_CONFIRMED`)** |
| **TDD GREEN (`R01`..`R10` on candidate)** | *(same exact command)* | `0` | **`10` passed, `0` failed, `0` skipped (`GREEN`)** |
| **Static Lint & Anti-Slop** | `npm.cmd run lint` | `0` | **PASS** (`0` em-dashes, `0` unsafe sinks, `0` fake `/api` routes) |
| **TypeScript** | `npm.cmd run typecheck` | `0` | **PASS** (`0` errors) |
| **Vitest Unit Suite** | `npm.cmd test` | `0` | **PASS (`48/48` across `7/7` files, `0` skipped)** |
| **Next.js Production Build** | `$env:NEXT_DIST_DIR=".next-prod-11c"; npm.cmd run build` | `0` | **PASS (`11/11` static routes, `0` `127.0.0.1:8000` hits in `28` static assets)** |
| **Playwright Fixture Suite** | `$env:PW_FIXTURE_PORT="36120"; npm.cmd run test:e2e` | `0` | **PASS (`5/5`, `0` skipped, `axe-core` WCAG AA `0` violations)** |
| **Playwright HTTP-Stub Suite** | `$env:PW_STUB_PORT="36121"; $env:PW_STUB_API_URL="http://127.0.0.1:59991"; npm.cmd run test:e2e:stub` | `0` | **PASS (`22/22`: `12/12` baseline `FE-06-01`/`02` & `FE-04B-01/02/03` + `10/10` `R01..R10`)** |
| **`QA-03-ZOOM-01` (`320px` @ `200%`)** | `node evidence/verify-zoom-320-200.mjs` | `0` | **PASS (`8/8` light/dark states, `scrollWidth=320`, `0` `axe-core` violations, keyboard `Enter` recovery verified)** |
| **Disposable BE Loopback** | `node runtime/run-loopback-11c.mjs` (`127.0.0.1:36100` -> FastAPI `127.0.0.1:36180` @ `5612d57` + SQLite worker) | `0` | **PASS** (Repro A `wt2-remote-work-02` resume -> `201 -> 202 -> 200` + `1` SQLite row; Repro B Task 1 Academic & General resume + live gate; `0` leftover PIDs) |

## 4. Remaining Issues & Known Limitations
- **Remaining P0/P1/P2 Defects in `FE-11B-01` Scope**: `0`.
- **Minor Non-Blocking Note (P3)**: URL deduplication compares normalized query strings across Next router and `popstate`; canonical `URLSearchParams` strings match identically and manual non-canonical encodings (`%20` vs `+`) re-resolve idempotently.
- **Preserved Truthful Boundaries**: `POSTGRES_CONCURRENCY=NOT_TESTED` (SQLite loopback never claims PostgreSQL 16 row-lock concurrency), `LIVE_PROVIDER=NOT_TESTED` (`0` cloud API keys), `IELTS_ACCURACY=not_measured` (`synthetic_input; not an accuracy measurement`), `DEPLOY=NOT_TESTED`, `HISTORICAL_EXIT_1=HISTORICAL_EXIT_1_UNEXPLAINED`, physical microphone / Firefox / Safari / OS screen readers `NOT_TESTED`, and `BE-OUTBOX-01..05` (`sw-api-v2` live Task 1/Speaking/calibrated Mock/server history) remain backend-gated.
