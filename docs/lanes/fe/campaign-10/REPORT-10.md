# REPORT-10 — Machine 2 Frontend Overnight Completion Campaign (`IELTS AI Lab`)

- **Campaign / Lane**: Campaign 10 · Machine 2 Frontend Lane (`overnight/fe` -> local branch `fix/m2-fe-overnight`)
- **Generated At**: `2026-12-08T06:02:00+07:00` (`Asia/Bangkok`)
- **Campaign Root**: `E:\Scoring_S&W\m2-campaign-10`
- **Final Release Candidate Verdicts**:
  - **`FE_LOCAL_CANDIDATE`**: **`PASS`**
  - **`TASK2_LOOPBACK`**: **`PASS`** *(verified via `real local HTTP+worker with fixture examiner`: Next.js `/api/v1/*` proxy `127.0.0.1:13100` -> FastAPI `127.0.0.1:18080` + continuous SQLite outbox worker `python -B -m app.worker --poll-seconds 0.25`)*
  - **`FE-06-01` (P1)**: **`FIXED_RETESTED` (`PASS`)**
  - **`FE-06-02` (P2)**: **`FIXED_RETESTED` (`PASS`)**
  - **`QA-03-ZOOM-01` (P2 — Stage 03 Cycle 1 Finding)**: **`FIXED_RETESTED` (`PASS`)**
  - **`POSTGRES_CONCURRENCY`**: **`BLOCKED / NOT_TESTED`** (`BE-008` / `BE-010` — SQLite loopback is never used to claim PostgreSQL 16 row-lock concurrency)
  - **`LIVE_PROVIDER`**: **`NOT_TESTED`** (zero cloud API keys; `ws.itupd.io.vn` untouched per `SERVER_UNAVAILABLE_USER_REPORTED`)
  - **`IELTS_ACCURACY`**: **`not_measured`** (all synthetic inputs carry `synthetic_input; not an accuracy measurement`; deterministic fixture examiner verifies contract/software behavior only, never certified IELTS examiner scoring accuracy)
  - **`DEPLOY`**: **`NOT_TESTED`**

---

## 1. Source, Workspace & Contract Identity

| Item | Verified Value | Integrity Status |
| --- | --- | :---: |
| **Campaign Root** | `E:\Scoring_S&W\m2-campaign-10` | **VERIFIED** |
| **Parent Directory Checkout** (`E:\Scoring_S&W`) | Preserved completely untouched at `66b1d0ed8f54ddd0c28c9f137d048405121de398` (`apps/`, `docs/`, `.git` never modified) | **UNTAMPERED** |
| **Writable FE Repository** (`E:\Scoring_S&W\m2-campaign-10\fe`) | Branch `fix/m2-fe-overnight` off exact base SHA **`de5823f091deb5ad6ffd92f0f0aee21b590334aa`** (`origin/overnight/fe`), `core.autocrlf=false`, `HEAD == de5823f091deb5ad6ffd92f0f0aee21b590334aa` (`0` commits made, `.git/index` clean/unstaged) | **VERIFIED** |
| **Immutable BE Repository** (`E:\Scoring_S&W\m2-campaign-10\be`) | Detached `HEAD` at exact SHA **`5612d57169c0f65871a35ed79d80968bd81824f3`** (`origin/overnight/be`), `core.autocrlf=false`, `git status --porcelain --untracked-files=all` empty (`0` edits, `0` untracked files, `0` `.pyc`/`__pycache__`) | **IMMUTABLE** |
| **Canonical `sw-api-v1` OpenAPI SHA-256** | **`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`** (`be/packages/contracts/openapi.json` & `fe/apps/web/src/contracts/consumed-contract.json`) | **LOCKED (`10` ops)** |
| **Consumed BE Contract Pin** (`consumed_be_sha`) | **`21852273f6404962325db940439e6792bb1adfe8`** (not auto-moved; **`30/30`** vendored fixtures verified byte-for-byte against `examples.lock.json`) | **LOCKED (`30/30`)** |
| **Final Incremental Candidate Patch** | `E:\Scoring_S&W\m2-campaign-10\handoff\fe-v3-from-de5823f.patch` (`237,736` bytes, UTF-8 LF, incremental from `de5823f091deb5ad6ffd92f0f0aee21b590334aa`) | **APPLY-VERIFIED** |
| **Final Incremental Patch SHA-256** | **`60225c440811d5a63a9d9e93b015bebe05816c28ce131aa6e81502b12a1b7bdd`** | **VERIFIED** |
| **Final Candidate Manifest** | `E:\Scoring_S&W\m2-campaign-10\handoff\fe-v3-manifest.json` (`20` files: `19` modified + `1` added; `0` `.next`/`node_modules`/DB/log/secret files) | **20/20 MATCH** |

---

## 2. Honest Orchestration, Worker & Resource Ledger (`Mode B`)

### 2.1 Actual Orchestration Invocation Truth
- The owner's launch prompt began with `/swarm` and explicitly instructed **Mode B**:
  > *"Tạo một Dynamic Workflow duy nhất gồm các chặng tuần tự: 1. SWARM-style... 2. BOOST-style... 3. Verification... 4. Handoff... Không khởi chạy nhiều bộ điều phối cấp cao cùng lúc"*
- Accordingly, consistent with Master Specification Section 2 (*"Mode B ... Execute stages SWARM-style, BOOST-style and independent verification within that one workflow, sequentially at phase boundaries; do not pretend `/swarm` or `/boost` were separately invoked"*) and Section 7 (*"For Mode B the single workflow uses equivalent phase checkpoints and records `SWARM_STYLE`/`BOOST_STYLE`, not actual slash commands; no need to fabricate launcher receipts"*):
  - **Actual Top-Level Orchestrator**: A **single `run_workflow` Dynamic Workflow** executing four strictly sequential phases:
    `Stage 01 (SWARM_STYLE)` -> `Stage 02 (BOOST_STYLE)` -> `Stage 03 (VERIFICATION)` -> `Stage 04 (HANDOFF)`.
  - **Zero Nested or Concurrent Orchestrators**: No second `run_workflow`, native `/swarm` board, `/boost`, or `/teamwork` session was launched inside any worker, and no CLI launcher receipts were fabricated.
  - **Model Selection**: All coordinator, research, engineering, adversarial challenger, verification, independent review, and handoff agents executed on **Gemini 4 Carbon (High) (`inherit`)** with zero silent fallbacks to third-party or lower-tier models and zero account switches.

### 2.2 Stage & Worker Roster Log

| Phase / Stage | Agent Role | Model | Write Scope | Concrete Deliverable |
| --- | --- | --- | --- | --- |
| **Stage 00 / Bootstrap** | Top-level `run_workflow` Coordinator | Gemini 4 Carbon (High) (`inherit`) | `m2-campaign-10/` clone & `runtime/.venv` | Cloned `fe` (`de5823f...` -> `fix/m2-fe-overnight`) & `be` (`5612d57...` detached) with `core.autocrlf=false`; locked deps; captured `evidence/00-modern-web-guidance.txt`. |
| **Stage 01 (`SWARM_STYLE`)** | `@researcher` | `inherit` | Read-only | Official IELTS + 7 public product/pattern audit & `RES-01..08` decisions (`evidence/01-research.md`). |
| **Stage 01 (`SWARM_STYLE`)** | `@fe-auditor` | `inherit` | Read-only | Full 8-route & async lifecycle code audit (`evidence/01-fe-audit.md`). |
| **Stage 01 (`SWARM_STYLE`)** | `@verifier-baseline` | `inherit` | Read-only on `fe/` & `be/`; wrote `evidence/01-red/` | Baseline gates, BE zero-key smoke, and deterministic `RECONSTRUCTED` RED probes `repro-fe-06-01.mjs` & `repro-fe-06-02.mjs` (`evidence/01-baseline.md`). |
| **Stage 01 (`SWARM_STYLE`)** | `@fe-builder` (single Stage 01 writer) | `inherit` | `14` Bucket A files in `fe/apps/web` (`WritingDesk.tsx` untouched) | Implemented `A-1..A-5` (`RES-01,02,03,05`), preserved both RED probes, froze `handoff/01-fe.patch` (`6cde66d8...`) & `handoff/01-SWARM.md`. |
| **Stage 02 (`BOOST_STYLE`)** | `@boost-engineer` (single Stage 02 writer) | `inherit` | `WritingDesk.tsx`, `draft-idempotency.ts`, 3 test files | Repaired `FE-06-01` (P1) & `FE-06-02` (P2) + `RES-04` via explicit operation identity & actor-hydrated scope gate; froze `handoff/02-fe.patch` (`bb2eff53...`) & `handoff/02-BOOST.md`. |
| **Stage 02 (`BOOST_STYLE`)** | `@boost-challenger` | `inherit` | Read-only on `fe/` & `be/`; wrote `evidence/02-regressions/challenger-*` | Built & ran `11/11` adversarial interleaving schedules (`C1_A..C1_G`, `C2_A..C2_D`) -> `needs_fix: false` (`evidence/02-findings.md`). |
| **Stage 03 (`VERIFICATION` Run 1)** | `@qa-gates-browser` & `@qa-live-loopback` | `inherit` | Read-only on `fe/` & `be/`; wrote `evidence/03-*/run1/` | Ran Phase A fast gates, Phase B Playwright + `learner-ui-audit.mjs` (`268` DOM states, surfacing `QA-03-ZOOM-01`), and Phase C live FastAPI + continuous SQLite worker loopback. |
| **Stage 03 (Phase D Cycle 1)** | `@independent-reviewer` (Cycle 1) | `inherit` | 100% read-only | Triaged all evidence; confirmed `FE-06-01/02` `PASS` and blocked release solely on `QA-03-ZOOM-01` (`13/268` states at `320px` + `200%` zoom) (`evidence/03-review/independent-review-cycle1.md`). |
| **Stage 03 (Phase D Cycle 1 Fix & Retest)** | `@fe-release-fixer` (single Phase D writer) | `inherit` | Strictly `1` file: `fe/apps/web/src/app/globals.css` | Repaired `QA-03-ZOOM-01`, invalidated stale `run1` PASS claims, and reran full Phase A + Phase B (`268/268` PASS) + Phase C (`Journeys 1-6` + `20/20` repeat PASS) into `retest-cycle1/`. |
| **Stage 03 (Phase D Cycle 2)** | `@independent-reviewer` (Cycle 2) | `inherit` | 100% read-only | Verified post-edit timestamps, SQLite rows, and `268/268` zoom states -> `FE_LOCAL_CANDIDATE=PASS`, `needs_fix: false` (`evidence/03-review/independent-review-cycle2.md`). |
| **Stage 04 (`HANDOFF`)** | `@handoff-packager` | `inherit` | `fe/docs/lanes/fe/{HANDOFF,skills}.md`, `handoff/*`, `evidence/03-review/patch-apply-check.json` | Sanitized FE lane docs, exported `fe-v3-from-de5823f.patch` + manifest, verified disposable-clone apply byte-for-byte, authored final `REPORT-10`, `FINDINGS-10`, `RUN-LOCAL-M2`, `CHECKPOINT-10`. |

### 2.3 Quota & Budget Utilization
- Completed cleanly within a single overnight Mode B run using **1** bounded post-freeze CSS remediation cycle (`<= 2` allowed per defect), **0** quota warnings/exhaustions, **0** redundant full-repo rewrites, and **0** lingering background servers.

---

## 3. Skills, Anti-Slop Enforcement & Design Provenance Ledger

| Skill / Tool | Source & Revision / License | Invocation Status in Campaign 10 | Concrete Engineering Output |
| --- | --- | --- | --- |
| **`modern-web-guidance`** | Official installed Antigravity plugin (`antigravity-plugins-official/plugin/modern-web-guidance-plugin`; upstream `GoogleChrome/modern-web-guidance` @ `9eb7c2884b645e85d6da1731fcaa96f5146f01a6`, **Apache-2.0**) | **`INVOKED`** (`search` x4 + 1,377-line `retrieve "forms,accessibility,dialog,respect-os-text-scale"`, logged in `evidence/00-modern-web-guidance.txt`) | Governed `onBlur` validation + invalid-submit focus routing, Vietnamese IME `isComposing` Enter guards, `<button type="button" aria-pressed>` password reveal, error ID chaining into `aria-describedby`, dynamic SPA `<title>` updates, `lang="en"` on English passages under `vi`, native `<dialog>` without redundant `role="dialog"`/`aria-modal`, post-hydration focus stability, and `320px` + `200%` root font-scale reflow. |
| **Static & Runtime Anti-Slop + WCAG AA Gates** | `fe/apps/web/scripts/lint-check.mjs`, `tests/e2e/fixture.spec.ts` (`assertAntiSlopAndA11y`), `@playwright/test@1.65.2`, `@axe-core/playwright@4.10.2` | **`INVOKED & ENFORCED`** | Verified `0` `U+2014` em-dashes, `0` banned fonts (`Inter`, `Instrument Serif`, `Geist`, `ui-monospace`, `Consolas`, `Courier New`, `monospace`), `0` unsafe HTML sinks (`dangerouslySetInnerHTML`, `.innerHTML =`, `document.write`), `0` fake `/api` routes, strictly 3 paint tokens (`#172B32`, `#FAF8F1`, `#115B57`), 4 `rem` font sizes, weights `400`/`700`, `0px` radii, `0s` transitions/animations, and `148/148` `axe-core` WCAG 2.1 AA scans with `0` violations. |
| **`frontend-design`** | `https://github.com/anthropics/skills/tree/main/skills/frontend-design` (`c82f95bc9d46711013adb11f692bcd915f559ce0`, **Apache-2.0**) | **`REFERENCE_ONLY`** (verified in `evidence/01-research.md`) | Direct desk-and-critique-sheet hierarchy, `<= 75ch` prose measure, verbatim quote emphasis, zero SaaS hero/eyebrow/arrow-suffix cliches. |
| **`ui-ux-pro-max`** | `https://github.com/nextlevelbuilder/ui-ux-pro-max-skill` (`10c940056cce709c05df020b40e7113d62b3a30e`, **MIT**) | **`REFERENCE_ONLY`** | Adopted `>= 44-48px` tap targets, visible labels, and explicit loading/empty/error state matrices; filtered out conflicting GSAP/animation and multi-shade palette presets. |
| **`antislop-ui-ux-skill` / `unslop`** | `https://github.com/gustavo-henriq/antislop-ui-ux-skill` (`daf74e5c2b5339602fff281d96418133829b448e`, **MIT**); standalone `unslop` plugin checked | `antislop`: **`REFERENCE_ONLY`**;<br>`unslop`: **`NOT_AVAILABLE`** | Applied 2-second visual state clarity & post-render screenshot audit rubric across `81` `run1` and `69` `retest-cycle1` PNG screenshots. |
| **`hallmark-web-design`** | Upstream `https://github.com/Nutlope/hallmark` (`04977e15f3dfd6ee4b74c887dac3eb52665d6c92`, **MIT**); adapter path `batman-begun/batcave-agent-skills` (`0c929122...`) unindexed in public search on `2026-12-08` | **`REFERENCE_ONLY`** (`sloplint.mjs` not bundled/executed) | Separated non-waivable `Floor` gates (a11y, `320px` + `200%` zoom reflow, capability honesty) from `Reflex` AI-slop tells and `Finish` microcopy polish. |
| **`Astryx` (`@astryxdesign`)** | Official Meta repository `https://github.com/meta/astryx` (`d08346fa...`, **MIT**; authentic `meta` GitHub org & `@astryxdesign/*` npm identity verified `2026-12-08`) | **`REFERENCE_ONLY — DO NOT INSTALL`** | Intentionally did **not** run `@astryxdesign/cli init` (which mutates `AGENTS.md` and adds `@stylexjs/stylex`); retained CSS custom-property token discipline in `globals.css`. |
| **Workflow Process Checklists** (`test-driven-development`, `systematic-debugging`, `verification-before-completion`, `receiving-code-review`, `requesting-code-review`, `using-git-worktrees`) | Prompt process discipline names | **`NOT_AVAILABLE` as local skill packages** (`applied_as_process`) | Applied directly: deterministic RED barriers -> minimal explicit state-ownership fix -> independent adversarial challenger -> full retest after CSS edit -> disposable clone apply-check. |

---

## 4. Official IELTS & Public Product Research + Adoption Ledger

### 4.1 Verified Research Sources (`2026-12-08`, Read-Only Public Inspection)
1. **Official IELTS Scoring & Format References** (`ielts.org/take-a-test/your-results/ielts-scoring-in-detail`, `ielts-academic-format-writing`, `ielts-general-training-format-writing`, `takeielts.britishcouncil.org/results/how-is-ielts-assessed`, `ielts.idp.com/page/ielts-speaking-test-video-series`):
   - `1.0-9.0` half-band scale (`null` when withheld, never `0` for unassessed criteria); 4 equal `25%` analytical criteria (`TA/TR, CC, LR, GRA` for Writing; `FC, LR, GRA, P` for Speaking); **Task 2 carries `2x` the weight of Task 1**; single-task practice never produces an official 4-skill IELTS Overall Band; Academic Task 1 (`150+` words, ~20m, visual chart) vs GT Task 1 (`150+` words, situational letter) vs Task 2 (`250+` words, ~40m essay); Speaking Part 1 (`4-5m`), Part 2 (`1m` prep + `1-2m` long turn), Part 3 (`4-5m`); computer-delivered Writing disables spellcheck/auto-correct.
2. **Public Competitor & Pattern References** (zero sign-ups, zero essay/audio uploads, zero copied assets/prompts):
   - `https://luyennoi.com/`: Vietnamese-first onboarding, visible quota awareness, and pairing critiques with a personal vocabulary/collocation bank (adopted UX clarity; rejected "forecast / trúng tủ" framing and unverified IDP/BC score-match claims).
   - `https://smalltalk2.me/ielts-writing`: Side-by-side submission + 4-criterion analytical feedback cards with inline highlights (adopted layout clarity; rejected post-effort login/paywall gating).
   - `https://tryielts.com/` (`landing/ielts-speaking.html` verified unindexed verbatim in public search on `2026-12-08`; root ecosystem conventions inspected without guessing unvisited copy): Pre-turn microphone check, local playback, and clear mic-blocked recovery with audio upload fallback.
   - `https://takeielts.britishcouncil.org/prepare/ielts-ready`: Strict separation between guided practice insights (`Member`/`Premium`) and certified official exam TRF assessment.
   - `https://www.parrottalk.app/`: Candid operational microcopy disclosing local browser storage scope, transient cloud evaluation consent, quota protection, and Pronunciation (`P`) uncertainty.
   - `https://www.ieltsmocks.com/`: Structured tabular submission history with direct report reopening (adopted history reopen; rejected single trend lines across incompatible `Daily` vs `Mock` protocols and out-of-scope Reading/Listening).
   - `https://themewagon.com/theme-category/admin-dashboard/`: Structural navigation/table hierarchy reference only (split MIT Lite vs paid Pro licenses verified; zero templates/CSS/icons copied; rejected KPI sparklines and multi-shade SaaS cards).

### 4.2 Concrete Adoption, Deferral & Rejection Matrix (`RES-01`..`RES-08`)

| ID | Decision Summary | Classification | Final Stage 03 Status | Verification Proof |
| --- | --- | :---: | :---: | --- |
| **`RES-01`** | Connect `/bank` -> `/speaking?part=<part>&prompt=<id>` deep-links, `/` active-draft resume links (with prompt title & word count), and honest current-view `/bank` favorite filtering | `adopt now` | **`ADOPTED_VERIFIED`** | `fixture.spec.ts`, `retest-cycle1/learner-ui-audit.json` (`OBS-03-BROWSER-02` P3 note documented) |
| **`RES-02`** | Upfront `speaking-capability-blocked-alert` in `live` mode (`Daily` & `Mock`), official Part 1-3 duration targets (`speaking-part-target-window`), and distinct `NotAllowedError`/`NotFoundError`/`NotReadableError` mic recovery microcopy | `adopt now` | **`ADOPTED_VERIFIED`** | `retest-cycle1/screenshots/prod-live-speaking-capability-blocked.png`, `learner-ui-audit.json`, Phase C Journey 5 |
| **`RES-03`** | Post-critique study loop (`critique-next-steps-bar`: `"Practice again"` focus return + `/bank` link) and reopening completed assessments on `/` via `GET /api/v1/assessments/{id}` | `adopt now` | **`ADOPTED_VERIFIED`** | `retest-cycle1/screenshots/flow-overview-reopened-critique.png`, `fixture.spec.ts` |
| **`RES-04`** | Official IELTS-on-Computer plain-text `Mock` editor rules (`spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`) + inline `150+` / `250+` (`2x` Task 1 weight) word targets (`essay-word-target`) | `adopt now` | **`ADOPTED_VERIFIED`** | `WritingDesk.tsx`, `fixture.spec.ts`, `retest-cycle1/learner-ui-audit.json` |
| **`RES-05`** | Candid bilingual (`vi`/`en`) microcopy for session-hydration lock (`session-hydration-notice`), single-task band scope (`overall-scope-explanation`), `null != 0` withheld criteria, and `AssessmentQuality` explanations (`0` em-dashes) | `adopt now` | **`ADOPTED_VERIFIED`** | `lint-check.mjs`, `268/268` DOM states in `retest-cycle1/learner-ui-audit.json` |
| **`RES-06`** | Server-side Speaking ASR/audio upload, acoustic Pronunciation (`P`) scoring, and multimodal Task 1 chart grading | `defer (BE/contract)` | **`DEFERRED_HONESTLY_GATED`** | `0` fake Next.js `/api` routes; honors `/api/v1/capabilities` `unavailable`; `P === null` without verified audio + Azure (`BE-OUTBOX-01/02`) |
| **`RES-07`** | Server-persisted cross-device history list, cloud vocabulary/favorites sync, and server account export/erasure endpoints | `defer (BE/contract)` | **`DEFERRED_HONESTLY_GATED`** | Write-only BYOK clears immediately (`0` Web Storage secrets); Export/Delete `<dialog>`s disclose `sw-api-v1` local-only scope (`BE-OUTBOX-05`) |
| **`RES-08`** | Fake 4-skill Overall bands, text-inferred Pronunciation bands, cross-protocol sparkline charts, Reading/Listening/payment surfaces, animated waveforms, and AI-slop styling | `reject` | **`REJECTED_GUARDRAILS_ENFORCED`** | Enforced by `contracts.ts`, `lint-check.mjs`, `fixture.spec.ts`, and `learner-ui-audit.mjs` (`0` violations) |

---

## 5. Route-by-Route Audit & Completion Status (All 8 FE Routes)

| Route | Primary Source File(s) | Supported Flows & Contract Backing (`sw-api-v1`) | Campaign 10 Improvements & Honest Capability Gates | Verification Status |
| --- | --- | --- | --- | :---: |
| **`/`** (Overview, Auth & History) | `src/app/page.tsx`, `src/components/AppShell.tsx` | `GET /auth/csrf`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `GET /assessments/{id}`; per-user drafts & protocol-separated history (`ALL/DAILY/ADVANCED/MOCK`) | Added `overview-session-hydrating` (`role="status"` eliminating guest sign-in flash on reload), localized login errors, `onBlur` + IME `isComposing` + Show/Hide password toggle, mobile `<dialog>` `mobile-logout-button` + `overview-logout-button`, dynamic route `<title>`, active-draft word count + `"Continue draft"` links, and `"View critique"` / `"Practice again"` actions. | **PASS** (`320..1440px`, `100%/200%` zoom, Live BE E2E) |
| **`/writing/task2`** (Task 2 Desk) | `src/app/writing/task2/page.tsx`, `src/components/WritingDesk.tsx` | Full end-to-end live `sw-api-v1` loop: `POST /submissions` -> `POST /assessments` -> `GET /jobs/{id}` -> `GET /assessments/{id}` -> `POST /assessments/{id}/disputes` | **Closed `FE-06-01` (P1) & `FE-06-02` (P2)**; preserves raw `\r\n` CRLF + NFD + astral emoji (`4/4` 0-based code-point `<mark>` spans); `Mock` mode disables spellcheck/autocorrect and gates on `capabilities`; inline `250+` (`2x` weight) target; full `1.0..9.0` dispute band range with immutable displayed bands. | **PASS** (`TASK2_LOOPBACK=PASS`, `20/20` repeat) |
| **`/writing`** (Combined Task 1 & Task 2 Desk) | `src/app/writing/page.tsx`, `src/components/WritingDesk.tsx` | Academic & General Training module selector; Task 1 (`150+` words, chart pixel-variance preflight) & Task 2 (`250+` words); live `GET /capabilities` check | Inherits `FE-06-01` & `FE-06-02` fixes; bound async `inspectUploadedChartImage` to monotonic generation + actor/task guard and session-reset cleanup; live Task 1 shows `task-capability-blocked-alert` (`writing.task1.scoring = unavailable`) and disables live submit (`0` POSTs) while keeping local drafting/timer open. | **PASS** (Fixture, Stub & Live BE Gate) |
| **`/speaking`** (Speaking Parts 1-3 Desk) | `src/app/speaking/page.tsx`, `src/lib/speaking-capture-controller.ts` | Part 1, Part 2 (`01:00` prep timer + keyword notes), Part 3; gesture-only mic recording, track teardown (`FE-004`/`L-03`), magic-byte audio upload check, `P=null` without verified audio/Azure | Added upfront `speaking-capability-blocked-alert` in `live` mode (`Daily` & `Mock`) with link to `/writing/task2`, `?part=&prompt=` deep-link preselection, stale critique clear on part switch, Part 1-3 official timing cues, specific `NotAllowedError`/`NotFoundError`/`NotReadableError` recovery microcopy, `lang="en"`, and `320px` `<audio>` width clamping. | **PASS** (Fake-media Chromium + Live BE Gate) |
| **`/mock`** (Exam Simulation Preflight) | `src/app/mock/page.tsx` | Live `GET /capabilities` readiness table for Writing & Speaking Mock protocols; time & protocol confirmation checkboxes | Fail-closed `launch-mock-button` (`aria-disabled="true"` + `preventDefault`) whenever `capabilities` closes `mock` (`experimental`/`unavailable`); localized responsive table headers, `data-label`s, and `320px` + `200%` zoom `<caption/th/td>` reflow. | **PASS** (Fixture, Stub & Live BE Gate) |
| **`/bank`** (Synthetic Question Bank & Vocab) | `src/app/bank/page.tsx`, `src/lib/tsv-export.ts` | `<search>` filter across `100%` copyright-clean `synthetic` prompts, current-view favorites, per-user local vocabulary notebook, formula-safe TSV export | Fixed hardcoded Vietnamese in `English Only` mode, added `/speaking?part=<part>&prompt=<id>` deep-links, chained `vocab-form-error` into `aria-describedby` with invalid-input focus, localized responsive table labels, and clamped `<pre>` TSV preview + `.choice-item` wrapping at `320px` + `200%` zoom. | **PASS** (`320..1440px`, `100%/200%` zoom) |
| **`/settings`** (AI Connection, Quota & Privacy) | `src/app/settings/page.tsx` | Write-only Azure BYOK input (`****` mask, `0` storage secrets), Shared vs Personal quota table, fail-closed per-user `consent.cloud_text`, native `<dialog>` local export/wipe (`FE-003`) | Chained `byok-error` into `byok-key-input` `aria-describedby` with focus routing, localized quota table headers/`data-label`s, verified immediate live BYOK wipe (`0` secrets in `localStorage`/`sessionStorage`), and fixed `320px` + `200%` zoom `.choice-item` wrapping. | **PASS** (Fixture, Stub & Live BE Gate) |
| **`/admin`** (Operations & Capability Status) | `src/app/admin/page.tsx` | Fail-closed server `probeAdminAccess` (`GET /api/v1/admin/providers`) distinguishing guest (`admin-auth-required`), learner `403` (`admin-403-forbidden`), BE `503` (`admin-role-unverified-gate`), and authorized `200` (`INT-004`) | Enforced `code { overflow-wrap: anywhere }` for 64-char `openapi_sha256` & 40-char `consumed_be_sha` at `320px` + `200%` zoom, localized table headers/`data-label`s, and verified live BE `403` (learner) and `503 capability_disabled` (admin) fail-closed rendering without email-prefix role guessing. | **PASS** (Fixture `403` & `200`, Live BE `403` & `503`) |

---

## 6. Technical Summary of Repairs & Exact Changed Files (`20` Files)

### 6.1 Architectural Summary of Defect Closures
1. **`FE-06-01` (P1 -> `FIXED_RETESTED`): Pre-Await Submit Operation Identity & Zero Stale-Draft Fallback (`WritingDesk.tsx`, `draft-idempotency.ts`)**:
   - Defined `SubmitOperationIdentity` (`{ cancelEpoch, expectedDraftRevision, sessionResetEpoch, authEpoch, scope, dispatchGeneration? }`) and pure validator `isSubmitOperationActive(op, current)` in `src/lib/draft-idempotency.ts`.
   - At `handleSubmitEssay` entry — **before** `await pendingFileLoad.promise` or any async boundary — `WritingDesk.tsx` snapshots `capturedCancelEpoch`, `capturedInitialRevision`, `capturedResetEpoch`, `capturedAuthEpoch`, and `submitScope`.
   - Separated `cancelEpochRef` (incremented on Clear Draft, delete-to-empty, draft/prompt edits, `.txt` load start/failure, sample load, module/task/mode/prompt switches, scope hydration, session reset, and unmount) from `submitGenerationRef` (`dispatchGeneration`, incremented only after passing `idempotency.isInFlight(submitScope, activeIntentHash)`), preserving concurrent double-click single-flight deduplication.
   - Removed the pre-await `answerText` fallback completely: if an awaited `.txt` read resolves `{ status: 'invalidated' }` or `{ status: 'failed' }` (or `isSubmitOperationActive` fails), `handleSubmitEssay` exits immediately with **`0` HTTP POSTs** and **`0` SQLite rows**, while also re-checking `isStillActiveSubmitContext()` across **7** post-await boundaries inside `runSingleFlight` and disabling `submit-essay-button` during active `.txt` reads with bilingual `raw-file-reading-status` (`role="status"`).
2. **`FE-06-02` (P2 -> `FIXED_RETESTED`): Fail-Closed Actor-Hydrated Scope Gate & Auth-Epoch File Tokens (`WritingDesk.tsx`, `draft-idempotency.ts`)**:
   - Computed `activeActorKey = "${activeUserId}::${currentAuthEpoch}"` and `isSessionHydrating = sessionLoading || hydratedActorKey !== activeActorKey`, closing the 1-frame gap between `sessionLoading` flipping `false` and the draft-hydration `useEffect` committing `hydratedActorKey` (while keeping post-hydration prompt/task switches synchronous so keyboard focus is preserved).
   - Locked all **14** mutable controls on `WritingDesk.tsx` while `isSessionHydrating === true` with bilingual `session-hydration-notice` (`role="status"`, linked via `aria-describedby`) plus fail-closed handler entry guards (`handleLoadRawTxtFile`, `persistLocalEdit`, `handleSubmitEssay`, `clear-draft-button`).
   - Deleted `preHydrationEditRef` completely (zero unverified guest-to-user draft migration), extended `DraftFileReadCoordinator` tokens with `authEpoch` (`beginRead(scope, authEpoch)`, `isCurrent(token, activeScope, activeAuthEpoch)`), and verified clean unlock on `/api/v1/auth/me` `200`, `401`, `503`, and TCP reset — permanently eliminating the historical Round 06 `9/10` HTTP-stub post-reload `.txt` upload race.
3. **`QA-03-ZOOM-01` (P2 -> `FIXED_RETESTED`): Simultaneous `320px` Viewport + `200%` Root Font-Size Reflow (`src/app/globals.css`)**:
   - Surfaced by Stage 03 `run1/learner-ui-audit.mjs` across `13/268` states (`scrollWidth = 325..367px > 320px` when `1rem = 32px`).
   - Repaired strictly in `globals.css` with zero Anti-Slop token changes: switched `.app-shell` and `.critique-grid` tracks to `minmax(0, 1fr)` with `.critique-grid > * { min-inline-size: 0 }`; reset `fieldset, fieldset.control-fieldset { min-inline-size: 0; max-inline-size: 100% }`; enforced `min-inline-size: 0; max-inline-size: 100%; overflow-wrap: anywhere` across `.choice-item`, `.choice-item > span`, `.btn`, `blockquote`, `.verbatim-sheet`, and `table.data-table caption/th/td` (adding `display: block` on `caption` in `@container (max-width: 36rem)` and `flex-shrink: 0` on radio/checkbox controls); and applied viewport-clamped inline padding below `64em` (`>= 246px` nested content measure at `320px` + `200%` zoom, full desktop `rem` paddings restored at `>= 64em`).

### 6.2 Complete Inventory of Changed Files (`handoff/fe-v3-manifest.json`)

| # | Repo-Relative Path (`fe/`) | Status | Bytes | Final SHA-256 | Base SHA-256 (`de5823f...`) |
| ---: | --- | :---: | ---: | --- | --- |
| 1 | `apps/web/src/app/admin/page.tsx` | `M` | `19,476` | `713de4f50dc5dd38412244d0a84140a0573c7728c7067cdc42d4e3ddd3610548` | `b6485cafce2a2ffc369bf61bad40869ba768d788ac3b02a5e6c7d167b2a6a937` |
| 2 | `apps/web/src/app/bank/page.tsx` | `M` | `29,146` | `e2383f18e4aec289f18b4b96cffb7a8cfab99829373528d979b49379490395b6` | `e5a7dfbb01598a0879008edba61be068b7ecb0a6beb9d660f465d0d560cce3d4` |
| 3 | `apps/web/src/app/globals.css` | `M` | `16,742` | `cfad5d9c2222d4255678794d47aa2c5dd83895b31e63da81e4facfb90b5edca1` | `8790f804d12dbb5f24e8b00ce8d6910d9978239f589c3cd618feae4fb65c44fd` |
| 4 | `apps/web/src/app/mock/page.tsx` | `M` | `14,655` | `4a5cc7a7c45def3fde49d2fa680afbfd75a3ea04066b4d8a5358a7fa0326d6ff` | `faaf810b6901138a7262a2a90eb7ca425552f8be59c53867073272fde917ae7b` |
| 5 | `apps/web/src/app/page.tsx` | `M` | `39,071` | `82b109974100bd84e54ead1342e27febcad35e05ebfb75f879fc1cca457d35c9` | `ecc503479167d37fa46eaab75607dbe641801e0c5be4a469a38692bab776a1bb` |
| 6 | `apps/web/src/app/settings/page.tsx` | `M` | `31,852` | `ca7ae927d13d19d0ce740935b63a0d5bac29b73b2ff9fc34c5156630c7746a52` | `ef3d183b0589020d4040916ed411ef5fea37cb1902269afc0635bdf37d053e8f` |
| 7 | `apps/web/src/app/speaking/page.tsx` | `M` | `45,638` | `60085a025dd6bcecf054f699f7804e808fbad480f5335da7d5361c44e57e95b4` | `6c6abfd431f9a6a60068fa9a281c66d486ff7aba322a6dc4dd42c1e4bfb3ba85` |
| 8 | `apps/web/src/components/AppShell.tsx` | `M` | `23,751` | `1b5134051b9b5660785f2ca59477eeb8e0c1a1744a9062628de5263487dca853` | `0472673d31df9d70e779703c459af94390f7785ce147169804cbdaa9f99fb6e1` |
| 9 | `apps/web/src/components/AssessmentCritiqueSheet.tsx` | `M` | `21,396` | `fa8fbec949242009d8361be7f20063d1056d58f75d420e858d1c96074a0f9b25` | `02fd4ea4ced53ce60ddb3cfdfb366e354ffb090b6be36a0227185ffee5e02438` |
| 10 | `apps/web/src/components/DisputeDialog.tsx` | `M` | `18,609` | `eb321d0243e518750138d53b3fa7d9b6b5cff3d2332ab552f2904395cac91573` | `d379692c85e1dcfb54add8d811f9bc310e2f5d6b5adc2cefd5c44631d50fb44a` |
| 11 | `apps/web/src/components/WritingDesk.tsx` | `M` | `81,925` | `996be7e864c5b4b2422a6275f933a18dd04dff1bf5ce965d0a8f201743ca0987` | `e4500a62850378af92328a5482ade696d3b809ae32c87ff343b39b20e35e098a` |
| 12 | `apps/web/src/lib/contracts.ts` | `M` | `31,373` | `1c7806a6bc4a5665519024079f66f0419f82a2b4fe20b1c8ad15871d75fe701b` | `058ad711aa2fd3cb452f7b99c337cd2ab8d27c239f6f5b939d6cece302ec0d4b` |
| 13 | `apps/web/src/lib/draft-idempotency.ts` | `M` | `31,579` | `f70ee1a1840ffc39fdbba62498505ecef65025787344f1a4f8f5d373ab6bba34` | `9fb3b2665f4e9f492e4ae1506bba953fc8d0a57573e205a92e5e2c1197ebf2d4` |
| 14 | `apps/web/src/lib/fixture-engine.ts` | `M` | `48,348` | `32d71161c79f7138faba884a288d0be31e0b30697a99d0ace0c4ecd389cb53c8` | `c78348e4329d881f507eef2845528a6440ebc97e75ddcfc28eabb2d926eea848` |
| 15 | `apps/web/src/lib/i18n.ts` | `M` | `31,108` | `20c38fc7c5aeed00080a0cca4240886b5a1eebb846f6153643dd1102c0fbb5ac` | `4f0b772ca6909445457bbeb779d71e963e392d1f7d2cf9a4f28a3ef3d1e59619` |
| 16 | `apps/web/tests/e2e/fixture.spec.ts` | `M` | `29,569` | `ef8fd391ed78f6f845cbaa79e0095e4fb70146470dd0c20707239b64192fe102` | `4988e17c14b78a575e6faedfc5d3ce84652d15513aaed072d81bc2d74bef69be` |
| 17 | `apps/web/tests/e2e/http-stub-offline.spec.ts` | `M` | `88,048` | `a2ea1c4abfe3756b7c6db5464fd8a165d88689f2dcdedb89f8472883d9b30dd4` | `da47e37fd884e7d0c9d7428446041ff1980bf0502c8f6237ea695bc1147b76f7` |
| 18 | `apps/web/tests/unit/remediation-06-lifecycle.test.ts` | `A` | `18,475` | `91f9f3bb6fbdcf0efb2c820b6660e37dd3b775f4f54b5e6b585bde284e4ced42` | `null` |
| 19 | `docs/lanes/fe/HANDOFF.md` | `M` | `7,430` | `124465e682ee54c98d51d0e168160132b54fca33f2b752674c5fe7a88be3e9e4` | `c7bb7115ce4ffd143a2a115cbe066194ec904e00042cb2f900a05ee71b57b016` |
| 20 | `docs/lanes/fe/skills.md` | `M` | `10,150` | `4c64211424e523825436db55da9713ce7eb4525a691a09ffe7c499cb3afba87e` | `d912032ba215e247f357310979e2de1419aaa69ebba315d8e1a5d31af2e488ba` |

**Untouched Pinned Core & Contract Files (Verified `0` Diff vs `de5823f091deb5ad6ffd92f0f0aee21b590334aa`)**:
`apps/web/src/components/LabProvider.tsx`, `apps/web/src/lib/api-client.ts`, `apps/web/src/lib/assessment-poll-controller.ts`, `apps/web/tsconfig.json` (SHA-256 `0066a38d0bd24f8210e92bd3cf79965eacbc35f729bc007cb35a3d2209190c55`), `apps/web/package.json`, `apps/web/package-lock.json`, `apps/web/src/contracts/consumed-contract.json`, `apps/web/src/contracts/openapi-types.generated.ts`, and all `30` files in `apps/web/tests/fixtures/sw-api-v1-examples/`.

---

## 7. Complete Fresh Test Execution Ledger & SQLite Row Assertions

### 7.1 Harness Provenance Notice
- Machine-1 historical audit harnesses (`D:\Code Web\sw-audit-06-20261207\evidence\fe\probe06-*.cjs`, Machine-1 `19/24` live scripts, and Machine-1 `75`-run `INT-008` script) were verified absent on Machine 2 (`ORIGINAL_HARNESS_UNAVAILABLE`).
- Equivalent deterministic zero-sleep Chromium harnesses were authored and tagged **`RECONSTRUCTED`**:
  - `evidence/01-red/repro-fe-06-01.mjs` & `repro-fe-06-02.mjs`
  - `evidence/02-regressions/verify-fe-06-01-02.mjs` & `challenger-probe.mjs`
  - `evidence/03-browser/retest-cycle1/learner-ui-audit.mjs`
  - `evidence/03-loopback-e2e/run1/real-be-loopback-e2e.mjs` (covering Journeys 1-6 + a documented `20/20` bounded representative repeat on the live local stack; the missing historical 75-run matrix is recorded honestly as not rerun at 75).
- Cloud provider keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `AZURE_SPEECH_KEY`, `BYOK_MASTER_KEY_B64`, `CLAUDE_API_KEY`) were explicitly unset in every child process.

### 7.2 Chronological Test Execution Table (Baseline -> RED -> Stage 02 GREEN -> Stage 03 `run1` -> Authoritative Post-Fix `retest-cycle1` -> Stage 04 Packaging)

| Stage / Pass | Environment Label | Command | Exit | Pass / Fail / Skip | Evidence Path |
| --- | --- | --- | ---: | --- | --- |
| **01 Baseline** | `real local HTTP+worker with fixture examiner` (BE smoke) | `python.exe -B be\packages\contracts\validate.py` + `python.exe -B be\scripts\dev_smoke.py --port 3210` | `0` | **PASS** (10 routes, 30 examples, zero-key deferred + fixture E2E + dispute) | `evidence/01-red/baseline-be-smoke.log` |
| **01 Baseline** | `static / unit` | `node ./scripts/lint-check.mjs` + `tsc --noEmit` + `vitest.mjs run` + `next build` | `0` | **PASS** (`33/33` Vitest across `5/5` files; `0` `127.0.0.1:8000` in bundle) | `evidence/01-red/baseline-fe-*.log` |
| **01 Baseline** | `FE-only fixture` | `node ./node_modules/@playwright/test/cli.js test --project=fixture_e2e` | `0` | **PASS** (`5 passed, 0 failed, 0 skipped`) | `evidence/01-red/baseline-fe-e2e-fixture.log` |
| **01 Baseline (RED)** | `HTTP stub` | `node ./node_modules/@playwright/test/cli.js test --project=http_stub_offline_e2e` | `1` | **FAIL (`9 passed, 1 failed, 0 skipped`)** — post-reload `.txt` upload hit `FE-06-02` | `evidence/01-red/baseline-fe-e2e-stub.log` |
| **01 RED Probes** | `HTTP stub` (`RECONSTRUCTED`) | `node evidence\01-red\repro-fe-06-01.mjs` & `node evidence\01-red\repro-fe-06-02.mjs` (pre & post Stage 01) | `1` / `1` | **`RED_REPRODUCED`** (`FE-06-01`: `1` POST with cleared Draft A; `FE-06-02`: silent `.txt` loss during hydration) | `evidence/01-red/fe-06-01-red.json`, `fe-06-02-red.json`, `*-post-stage01-red.json` |
| **02 `BOOST_STYLE`** | `static / unit` | `lint-check.mjs` + `tsc --noEmit` + `vitest.mjs run` + `next build` | `0` | **PASS** (`39/39` Vitest across `6/6` files, `0` failed/skipped) | `evidence/02-regressions/fe-*.log` |
| **02 `BOOST_STYLE`** | `HTTP stub` | `repro-fe-06-01.mjs` + `repro-fe-06-02.mjs` + `verify-fe-06-01-02.mjs` + `challenger-probe.mjs` + `http_stub_offline_e2e` (x3 full runs) | `0` | **PASS** (`repro-01/02` GREEN; Challenger `11/11` schedules PASS; `http_stub_offline_e2e` `12/12` x3 full runs) | `evidence/02-regressions/fe-06-*-green.json`, `challenger-probe.json`, `fe-e2e-stub*.log` |
| **03 `run1` (Pre-CSS-Fix)** | `static / unit`, `FE-only fixture`, `HTTP stub`, `real local HTTP+worker with fixture examiner` | Phase A gates (`39/39` Vitest), Phase B `fixture_e2e` (`5/5`) & `http_stub_offline_e2e` (`12/12`), Phase B `learner-ui-audit.mjs`, Phase C `real-be-loopback-e2e.mjs` | `0` (A, C, PW) / **`1` (Learner Audit)** | Phase A/C & repo PW suites passed, **but `run1/learner-ui-audit.mjs` failed (`255 pass / 13 fail / 0 skip`) on `320px` + `200%` zoom overflow (`QA-03-ZOOM-01`)** -> Cycle 1 `NEEDS_FIX` | `evidence/03-*/run1/`, `evidence/03-review/independent-review-cycle1.md` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `static / unit` | `node ./scripts/lint-check.mjs` | `0` | **PASS** (`15.4s`, `0` violations) | `evidence/03-fast-gates/retest-cycle1/fe-lint.log` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `static / unit` | `node ./node_modules/typescript/bin/tsc --noEmit` | `0` | **PASS** (`1.1s`, `0` diagnostics) | `evidence/03-fast-gates/retest-cycle1/fe-typecheck.log` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `static / unit` | `node ./node_modules/vitest/vitest.mjs run` | `0` | **PASS (`39 passed, 0 failed, 0 skipped` across `6/6` files)** | `evidence/03-fast-gates/retest-cycle1/fe-vitest.log` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `static / unit` | `$env:NEXT_DIST_DIR=".next-prod-verify"; node ./node_modules/next/dist/bin/next build` + static bundle scan | `0` | **PASS** (`11/11` routes built; `0` hits for `127.0.0.1:8000` in `28` static files / `1,101,405` bytes; `tsconfig.json` restored byte-for-byte) | `evidence/03-fast-gates/retest-cycle1/fe-build.log`, `bundle-scan.json` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `FE-only fixture` | `$env:PW_FIXTURE_PORT="3320"; node ./node_modules/@playwright/test/cli.js test --project=fixture_e2e` | `0` | **PASS (`5 passed, 0 failed, 0 skipped`, initial run, `0` retries)** | `evidence/03-browser/retest-cycle1/pw-fixture-e2e-initial.log` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `HTTP stub` | `$env:PW_STUB_PORT="3321"; node ./node_modules/@playwright/test/cli.js test --project=http_stub_offline_e2e` | `0` | **PASS (`12 passed, 0 failed, 0 skipped`, initial run, `0` retries)** | `evidence/03-browser/retest-cycle1/pw-http-stub-e2e-initial.log` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `HTTP stub` | `verify-fe-06-01-02.mjs` + `challenger-probe.mjs` + `repro-fe-06-01.mjs` + `repro-fe-06-02.mjs` | `0` | **PASS** (`11/11` adversarial schedules + both original Stage 01 RED scripts GREEN) | `evidence/03-browser/retest-cycle1/*.json` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | `FE-only fixture` + `HTTP stub` (built `.next-prod-verify`) | `node evidence\03-browser\retest-cycle1\learner-ui-audit.mjs` | `0` | **PASS (`268 passed, 0 failed, 0 skipped` DOM states; `148/148` `axe-core` WCAG 2.1 AA scans `0` violations; `69` PNGs, `0` `finding-*.png`)** | `evidence/03-browser/retest-cycle1/learner-ui-audit.json` |
| **03 `retest-cycle1` (Authoritative Post-Fix)** | **`real local HTTP+worker with fixture examiner`** | `node evidence\03-loopback-e2e\retest-cycle1\run-loopback-retest-cycle1.mjs` (fresh Alembic `0001..0003` SQLite + `uvicorn` `127.0.0.1:18080` + `python -B -m app.worker --poll-seconds 0.25` + Next proxy `127.0.0.1:13100`) | `0` | **PASS (`Journeys 1-6` + `20/20` stability repeat, `0` failed, `0` skipped; `540/541` same-origin `13100` + `1` `blob:`, `0` direct `18080`, `0` external calls)** | `evidence/03-loopback-e2e/retest-cycle1/e2e-report.json`, `sqlite-row-dumps.json` |
| **04 Packaging & Apply-Check** | `static / git clone` | `node ./scripts/lint-check.mjs` + fresh clone `git -c core.autocrlf=false apply --check` & `git apply "handoff\fe-v3-from-de5823f.patch"` | `0` | **PASS** (`20/20` files match SHA-256 byte-for-byte vs manifest & worktree; `30/30` `examples.lock.json` intact) | `evidence/03-review/patch-apply-check.json` |
| **Live Cloud Inference** | `real provider` | *(intentionally not executed per campaign rules)* | N/A | **`NOT_TESTED`** (`LIVE_PROVIDER=NOT_TESTED`) | N/A |

### 7.3 Direct SQLite Database Row Assertions (`runtime/sqlite/phase3c_live.db` — Authoritative `retest-cycle1`)

| Journey / Invariant | SQLite Table(s) Queried | Observed SQLite Truth | Verdict |
| --- | --- | --- | :---: |
| **Synthetic Tag Hygiene** | `submissions` | `25 / 25` total rows contain `synthetic_input; not an accuracy measurement` (`non_synthetic_submissions = 0`); `25 / 25` `assessment_jobs` reached `status = 'succeeded'`. | **PASS** |
| **Journey 1: Unicode/CRLF/NFD/Emoji + Dispute Immutability** | `submissions`, `assessments`, `assessment_criteria`, `assessment_evidence`, `disputes` | Row `01a252ad-b92f-77ae-93f8-df23fc0a6ce7` preserves verbatim `\r\n` + NFD `Vie\u0323\u0302t Nam` + `🌍🚀📊` (`483` Unicode code points, `consent_cloud_text = 0`); `4/4` `assessment_evidence` spans slice exact raw code-point offsets; HTTP `201` dispute `01a252ad-c42c-7e91-b744-b6a4f7933b5b` (`reported_band = 8.5`) left `overall_estimate = 6.5` and `TR/CC/LR/GRA = 6.5` **100% immutable**. | **PASS** |
| **Journey 2: Lost-Response Idempotent Retry** | `submissions`, `idempotency_records` | Replaying the dropped `201` response with `Idempotency-Key: sub-9cb01cde-a0c3-4ace-93da-65f721161a3e` produced strictly **`1` row** (`01a252ad-c55c-7b32-8458-4cf4d0e912f9`) in `submissions` and **`1` row** in `idempotency_records`. | **PASS** |
| **Journey 3: `FE-06-01` Clear Draft Pre-Dispatch Cancel** | `submissions` | **`0` rows** matching `FE0601_CANCELED_MARKER` (`0` HTTP POSTs dispatched; draft empty across reload); subsequent post-clear Draft B (`FE0601_VALID_AFTER_CLEAR`) created **`1` row** (`01a252ad-d1fe-7718-8d6f-6b32313b136b`). | **PASS** |
| **Journey 4: `FE-06-02` Auth Hydration Ownership** | `submissions`, `users` | **`0` guest keys** in Web Storage; post-hydration `.txt` upload preserved `\r\n` + Unicode and committed row `01a252ad-de8b-7320-9c06-1e5eeb37d4cf` owned by authenticated `user_id = 01a252ad-96b9-7187-add1-70fc9236aa13`. | **PASS** |
| **Journey 5: Gated Routes & `95 KB` `422` Body Limit** | `submissions` | **`0` rows** for gated Task 1, **`0` rows** for gated Speaking, and **`0` rows** for `95,273`-byte oversized payload (`422 payload_too_large` drained cleanly across Next proxy with local draft preserved). | **PASS** |
| **Journey 6: `20/20` Bounded Stability Repeat** | `submissions`, `assessment_jobs`, `assessments` | **`20 / 20` iterations PASS** (`0` canceled rows, `0` oversized rows, `20` succeeded/materialized rows, median iteration `3,030 ms`, `p95 = 3,090 ms`). | **PASS** |

---

## 8. Final Release Verdicts & Preserved Scope Boundaries

| Gate / Dimension | Final Verdict | Scope & Caveat |
| --- | :---: | --- |
| **`FE_LOCAL_CANDIDATE`** | **`PASS`** | All `FE-06-01`, `FE-06-02`, and `QA-03-ZOOM-01` defects closed & independently retested (`Cycle 2 PASS`, `needs_fix: false`). |
| **`TASK2_LOOPBACK`** | **`PASS`** | Verified end-to-end through Next.js same-origin `/api/v1/*` proxy against real pinned FastAPI + continuous SQLite outbox worker with fixture examiner. |
| **`POSTGRES_CONCURRENCY`** | **`BLOCKED / NOT_TESTED`** | `BE-008` & `BE-010` require an isolated PostgreSQL 16 runtime DSN; SQLite loopback does not test PG row locks. |
| **`LIVE_PROVIDER`** | **`NOT_TESTED`** | Zero cloud LLM/speech provider inference or API keys used; `ws.itupd.io.vn` never probed (`SERVER_UNAVAILABLE_USER_REPORTED`). |
| **`IELTS_ACCURACY`** | **`not_measured`** | Deterministic fixture examiner tests software & contract integration only, not real IELTS band accuracy. |
| **`DEPLOY`** | **`NOT_TESTED`** | Local loopback (`127.0.0.1`) only; cross-device HTTPS reverse-proxy deployment not tested. |
| **Hardware / Non-Chromium Matrix** | **`NOT_TESTED`** | Physical hardware microphone, Safari/WebKit, Firefox, and OS screen readers (NVDA/VoiceOver) were not tested in headless Chromium automation. |

---

## 9. Delta Package Proof, Proposed Commit & Next Actions for Owner Review

### 9.1 Delta Package & Disposable Clone Apply-Check Proof
- **Patch File**: `E:\Scoring_S&W\m2-campaign-10\handoff\fe-v3-from-de5823f.patch`
  - **Base Commit**: `de5823f091deb5ad6ffd92f0f0aee21b590334aa` *(incremental v3 delta — never re-apply v1 or v2 patches!)*
  - **Size & Encoding**: `237,736` bytes, UTF-8 LF
  - **SHA-256**: `60225c440811d5a63a9d9e93b015bebe05816c28ce131aa6e81502b12a1b7bdd`
- **Manifest File**: `E:\Scoring_S&W\m2-campaign-10\handoff\fe-v3-manifest.json` (`20` files: `19` `M` + `1` `A`)
- **Disposable Clone Apply-Check Proof** (`E:\Scoring_S&W\m2-campaign-10\evidence\03-review\patch-apply-check.json`):
  - Fresh local clone created at `E:\Scoring_S&W\m2-campaign-10\runtime\pkg-apply-check` with `-c core.autocrlf=false`, detached at `de5823f091deb5ad6ffd92f0f0aee21b590334aa`.
  - Both `git -c core.autocrlf=false apply --check` and `git -c core.autocrlf=false apply` exited `0`.
  - **`20 / 20`** modified/added files matched `fe-v3-manifest.json` and `E:\Scoring_S&W\m2-campaign-10\fe` **100% byte-for-byte** (including LF/CRLF line-ending counts), **`30 / 30`** `examples.lock.json` fixtures matched SHA-256, `tsconfig.json` matched base SHA-256, and `pkg-apply-check` was deleted cleanly afterward.

### 9.2 Proposed Commit Command (Not Executed — Awaiting Owner Approval)
```powershell
git -C "E:\Scoring_S&W\m2-campaign-10\fe" -c core.autocrlf=false add -- apps/web/src apps/web/tests/e2e/fixture.spec.ts apps/web/tests/e2e/http-stub-offline.spec.ts apps/web/tests/unit/remediation-06-lifecycle.test.ts docs/lanes/fe/HANDOFF.md docs/lanes/fe/skills.md
git -C "E:\Scoring_S&W\m2-campaign-10\fe" diff --cached --name-status
git -C "E:\Scoring_S&W\m2-campaign-10\fe" commit -m "fix(fe): close FE-06-01/02 lifecycle races, 320px 200% zoom reflow, and Campaign 10 UX polish"
```

### 9.3 Recommended Next Actions for Owner
1. Inspect `E:\Scoring_S&W\m2-campaign-10\handoff\REPORT-10.md`, `FINDINGS-10.json`, `RUN-LOCAL-M2.md`, `CHECKPOINT-10.md`, and `E:\Scoring_S&W\m2-campaign-10\fe\docs\lanes\fe\HANDOFF.md`.
2. Review `git -C "E:\Scoring_S&W\m2-campaign-10\fe" status --short` (confirming `20` candidate files unstaged on `fix/m2-fe-overnight` at `de5823f091deb5ad6ffd92f0f0aee21b590334aa`) or apply `handoff\fe-v3-from-de5823f.patch` onto any clean `de5823f091deb5ad6ffd92f0f0aee21b590334aa` checkout with `git -c core.autocrlf=false apply`.
3. If satisfied, run the explicit path-scoped `git add` + `git commit` commands above (avoiding `git add .`), and schedule a separate backend/`sw-api-v2` campaign when ready to address `BE-008`/`BE-010` (PostgreSQL 16 concurrency) and `BE-OUTBOX-01..05`.
