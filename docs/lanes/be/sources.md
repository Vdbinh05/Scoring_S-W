# Backend Lane (`overnight/be`) — IELTS & Provider Policy Source Ledger

- **Date Read / Verified**: `2026-12-07`
- **Lane / Branch**: `BACKEND` (`overnight/be`, `base_sha`: `f01dba49995254e49756b302c6425604c65174d4`)
- **Auditor**: `@researcher`
- **Environment Verification Posture**: `docs_only` for all external AI/Speech providers (verified `0` provider API keys in local environment; live quota/entitlement claims are never fabricated).
- **Core Legal & Data Rule**: **Publicly readable on the web does NOT mean redistributable in Git, commercially reusable, or sendable to third-party cloud LLM prompts.**

---

## Part 1 — Official IELTS Assessment, Descriptors & Sample Sources

### Summary Classification Matrix

| Source ID | Original URL | Date Read | Version / Publication | Classification | Repo Redistribution Allowed? | Cloud Prompt Injection Allowed? |
|---|---|---|---|---|---|---|
| `IELTS-01` | `https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail` | `2026-12-07` | Official IELTS Partners live page (`2026`) | `descriptor` | **NO** (facts/math rules only; no verbatim prose copy) | **NO** verbatim prose; encode our own clean-room rubric schema |
| `IELTS-02` | `https://ielts.org/take-a-test/preparation-resources/writing-test-resources` | `2026-12-07` | Writing Band Descriptors & Key Assessment Criteria (**May 2023** revision) | `descriptor` | **NO** (copyright IELTS Partners: personal/non-commercial download only) | **NO** verbatim descriptor grids; use clean-room rubric criteria (`sw-rubric-v1`) |
| `IELTS-03` | `https://ielts.org/take-a-test/preparation-resources/sample-test-questions` | `2026-12-07` | Official Academic & GT Sample Test Questions (`2026`) | `human_scored_sample` (PDFs containing official band + examiner commentary) / `format_example` (unscored prompts) | **NO** (prohibited by IELTS Terms & Conditions) | **NO** (cannot upload copyrighted IELTS prompts/scripts to external LLM APIs) |
| `IELTS-04` | `https://takeielts.britishcouncil.org/results/how-is-ielts-assessed` | `2026-12-07` | British Council Take IELTS live page (`2026`) | `descriptor` | **NO** (clean-room structural rules only) | **NO** verbatim prose |
| `IELTS-05` | `https://ielts.idp.com/page/ielts-speaking-test-video-series` | `2026-12-07` | IDP Speaking Test Video Series (3-part educational series) | **`format_example`** (strictly **NOT** `human_scored_sample`) | **NO** (proprietary IDP video/transcript media) | **NO** |
| `IELTS-06` | `https://ielts.org/terms-and-conditions` | `2026-12-07` | IELTS Partners Website Terms & Conditions (`2026`) | `descriptor` (legal/IP policy) | N/A (governs all `ielts.org` assets) | Prohibits republishing, modification, commercial use, or unauthorized AI dataset ingestion |

---

### Detailed Question-by-Question Audit (IELTS Sources)

#### 1. How are IELTS Writing and Speaking officially structured, weighted, and rounded, and can a Writing/Speaking-only system claim an "Overall IELTS Band"?
- **Original URLs & Date Read**:
  - `https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail` (read `2026-12-07`)
  - `https://takeielts.britishcouncil.org/results/how-is-ielts-assessed` (read `2026-12-07`)
- **Version / SHA**: Official live web publications (no Git SHA exposed by CMS; verified `2026-12-07`).
- **Classification**: `descriptor`
- **Verified Findings**:
  - IELTS reports bands on a `0`–`9` scale in whole (`6.0`, `7.0`) or half (`6.5`, `7.5`) increments.
  - **Writing Criteria (4 criteria, 25% each per task)**:
    - Task 1: `TA` (*Task Achievement*), `CC` (*Coherence and Cohesion*), `LR` (*Lexical Resource*), `GRA` (*Grammatical Range and Accuracy*).
    - Task 2: `TR` (*Task Response*), `CC` (*Coherence and Cohesion*), `LR` (*Lexical Resource*), `GRA` (*Grammatical Range and Accuracy*).
    - Within a full Writing test, **Task 2 carries twice the weight of Task 1** (`(T1 + 2 * T2) / 3`).
  - **Speaking Criteria (4 criteria, 25% each across Parts 1–3, 11–14 minutes)**:
    - `FC` (*Fluency and Coherence*), `LR` (*Lexical Resource*), `GRA` (*Grammatical Range and Accuracy*), `P` (*Pronunciation*).
  - **Rounding Rules**: Official IELTS 4-skill Overall Band averages Listening, Reading, Writing, and Speaking and rounds `.25 -> .5` and `.75 -> next whole band` (while `.125 -> .0` and `.625 -> .5`). A system evaluating **only** Writing Task 2 (or Speaking without Listening/Reading) **cannot** compute an official 4-skill IELTS Overall Band.
- **License / Storage / Redistribution / Cloud-Consent Rules**:
  - Mathematical formulas and criterion names (`TR`, `TA`, `CC`, `LR`, `GRA`, `FC`, `P`) are uncopyrightable functional facts; prose explanations on `ielts.org` and `britishcouncil.org` are copyright British Council, IDP: IELTS Australia, and Cambridge University Press & Assessment (personal, non-commercial use only; no republication or modification).
- **Design Decision / Test Mapped**:
  - **Contract & Schema (`sw-api-v1`, B0/B2/B3)**: Expose `overall_estimate` (task-scoped band estimate, nullable, **never** `0` when missing/failed) and `criteria[]` (`TR, CC, LR, GRA` for T2; `TA, CC, LR, GRA` for T1; `FC, LR, GRA, P` for Speaking). Explicitly forbid any 4-skill `ielts_overall_band` field.
  - **Tests Mapped**: `test_contract_no_four_skill_overall`, `test_nullable_band_not_coerced_to_zero`, `test_half_band_domain_and_rounding_invariants` (Hypothesis).

#### 2. What do the official IELTS Writing Band Descriptors specify, and how must our rubric avoid copyright infringement?
- **Original URL & Date Read**: `https://ielts.org/take-a-test/preparation-resources/writing-test-resources` (read `2026-12-07`)
- **Version / SHA**: **May 2023** revised *IELTS Writing Band Descriptors* & *Writing Key Assessment Criteria* PDFs (verified `2026-12-07`).
- **Classification**: `descriptor`
- **Verified Findings**:
  - The May 2023 revision evaluates Bands `0`–`9` per criterion independently and highlights **negative limiters** (e.g., off-topic responses, incomplete addressing of task parts, memorized templates/copied prompt text, chronic mechanical/cohesive errors) that cap a criterion band even if surface vocabulary appears advanced.
- **License / Storage / Redistribution / Cloud-Consent Rules**:
  - `https://ielts.org/terms-and-conditions` (read `2026-12-07`) strictly restricts downloads to personal, non-commercial practice and forbids republishing, mirroring in databases/repositories, modifying/adapting, or commercial AI exploitation without written permission from the IELTS Partners.
  - **Strict Prohibition**: Never commit IELTS Band Descriptor PDFs or verbatim descriptor grid text into `packages/`, `apps/`, `services/`, or `datasets/`, and never paste verbatim IELTS Band Descriptor tables into cloud LLM system prompts.
- **Design Decision / Test Mapped**:
  - **Clean-Room Rubric (`sw-rubric-v1`, B3)**: Author original, clean-room operationalized scoring dimensions covering position clarity, prompt coverage, paragraph progression, lexical precision, grammatical control, memorized-template detection, and evidence-quote grounding, versioned via `versions.rubric` and honest `quality: "provisional"` (until empirically calibrated against licensed human-scored data, `versions.calibration = null`).
  - **Tests Mapped**: `test_no_verbatim_ielts_descriptors_in_repo`, `test_off_topic_prior_band_not_inflated` (blind scoring ignores learner's self-reported prior band), `test_provisional_quality_when_uncalibrated`.

#### 3. Do official IELTS sample resources provide human-scored scripts, and can IDP's Speaking Video Series be used as labeled band ground truth?
- **Original URLs & Date Read**:
  - `https://ielts.org/take-a-test/preparation-resources/sample-test-questions` (read `2026-12-07`)
  - `https://ielts.idp.com/page/ielts-speaking-test-video-series` (read `2026-12-07`)
- **Version / SHA**: Live official portals (`2026-12-07`).
- **Classification**:
  - `sample-test-questions`: Mixed — PDFs that pair candidate scripts with an official examiner band score and examiner comments are `human_scored_sample`; standalone sample prompts without scored candidate responses are `format_example`.
  - `ielts-speaking-test-video-series`: **`format_example` ONLY** (verified: IDP explicitly states **no band score is given**; the 3-part videos depict real-world practice across Parts 1, 2, and 3 with natural hesitation and mistakes to illustrate test format, **not** a scored mock exam).
- **License / Storage / Redistribution / Cloud-Consent Rules**:
  - Even where `sample-test-questions` contains `human_scored_sample` PDFs, IELTS copyright terms prohibit copying them into Git repositories (`datasets/`), redistributing them, or sending their text to third-party cloud LLM APIs without a license.
  - All repository test fixtures in `datasets/` and `packages/contracts/examples/` **must** be original synthetic texts explicitly tagged `synthetic_input; not an accuracy measurement` and zero PII.
  - Any real learner essay or audio submitted at runtime requires explicit opt-in consent (`consent.cloud_text == true` for text providers; `consent.cloud_audio == true` when audio endpoints are enabled) before any external network call is permitted.
- **Design Decision / Test Mapped**:
  - **Dataset & Consent Gate (B0/B2/B3)**: Store only schema definitions and labeled synthetic fixtures (`synthetic_input; not an accuracy measurement`) in `datasets/`. Reject cloud provider dispatch with `403` / deterministic error if `consent.cloud_text` is `false`. Classify disputes separately into `self_report` (`unverified_dispute` — signal only, never ground truth), `human_same_submission` (record delta, keep model prediction immutable, open investigation), and `observable_error` (deterministic quote/offset/math failure).
  - **Tests Mapped**: `test_idp_video_series_classified_format_example_only`, `test_synthetic_fixtures_labeled_not_accuracy_measurement`, `test_cloud_consent_false_blocks_external_provider`, `test_dispute_reference_kind_handling`.

---

## Part 2 — External AI & Speech Provider Policy Matrix (`status: docs_only`)

> **Verification Note**: Local environment check confirmed **zero** provider API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `AZURE_SPEECH_KEY`, `OPENROUTER_API_KEY` all unset). Every row below is strictly `status: docs_only` based on official vendor documentation read `2026-12-07`. `GET /api/v1/capabilities` must report cloud providers as `unavailable` (reason: `missing_credentials` / `not_configured`) until valid server or BYOK credentials are supplied.

### Canonical Provider Table

| provider | modality | exact_model | meter | tier | account_entitlement | privacy | source | status |
|---|---|---|---|---|---|---|---|---|
| `groq` | `text` (Writing / Rubric LLM) | `llama-3.3-70b-versatile` (128K ctx, 32,768 max out); fast fallback/repair: `llama-3.1-8b-instant` (128K ctx); reasoning alt: `openai/gpt-oss-120b`, `openai/gpt-oss-20b` | `RPM`, `RPD`, `TPM`, `TPD` (org-level bucket; cached input tokens excluded; `retry-after` + `x-ratelimit-*` headers) | `free` (Base) vs `developer` (Pay-as-you-go) | Docs Free Base (`llama-3.3-70b-versatile`): `30 RPM`, `1,000 RPD`, `~6,000–12,000 TPM`, `100,000 TPD` (org-wide; unverified for local account — no key) | Default **no model training** & no routine inference retention; up to **30-day** diagnostic/abuse troubleshooting logs unless Console **Zero Data Retention (ZDR)** data control enabled (Batch API retains files up to 30d) | `https://console.groq.com/docs/models`, `https://console.groq.com/docs/rate-limits`, Groq Data Privacy docs (read `2026-12-07`) | `docs_only` |
| `groq` | `audio_asr` (Speaking STT) | `whisper-large-v3-turbo` (fast ASR), `whisper-large-v3` (accuracy ASR) | `RPM`, `RPD`, `ASH` (Audio Seconds/Hour), `ASD` (Audio Seconds/Day); max file `100 MB` (dev tier) | `free` (Base) vs `developer` (Pay-as-you-go) | Docs Free Base (`whisper-large-v3-turbo`): `20 RPM`, `2,000 RPD`, `7,200 ASH` (2h/hr), `28,800 ASD` (8h/day); Dev tier: `400 RPM`, `400,000 ASH` | Same Groq org policy: no training on customer audio/transcripts; up to 30d abuse/error logs unless ZDR enabled | `https://console.groq.com/docs/models`, `https://console.groq.com/docs/rate-limits` (read `2026-12-07`) | `docs_only` |
| `gemini` | `text` & `multimodal` | Current stable (`2026-12-07`): `gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-pro`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon` (**Note**: `gemini-2.5-pro` & `gemini-2.5-flash` deprecated `2026-12-01`) | `RPM`, `TPM`, `RPD` (resets midnight Pacific Time), enforced **per Google Cloud project** (`429 RESOURCE_EXHAUSTED`) | `free` (Unpaid AI Studio) vs `paid` (Billing-linked Tier 1–3) | Dynamic per-project in AI Studio Console (historical free preview caps as low as `5–10 RPM`, `25–500 RPD`, `250K TPM`; unverified without project key) | **CRITICAL SPLIT**: **Free Tier** = Google **uses prompts, inputs & responses to improve products** (including human review, outside restricted regions); **Paid Tier** = **NOT** used to train/improve Google models | `https://ai.google.dev/gemini-api/docs/pricing`, `https://ai.google.dev/gemini-api/docs/rate-limits`, `https://ai.google.dev/gemini-api/docs/models` (read `2026-12-07`) | `docs_only` |
| `azure_speech` | `audio_pronunciation` & `audio_asr` | Azure AI Speech `Speech-to-Text` + `Pronunciation Assessment` (unscripted & scripted; prosody/fluency/accuracy; locale-sensitive e.g. `en-US` for full prosody/content) | Monthly audio hours + concurrent requests; streaming `<30s` vs **continuous mode required `>30s`** (IELTS Part 2 = 2m, full test = 11–14m) | `F0` (Free) vs `S0` (Standard Pay-As-You-Go) | `F0`: **5 audio hours/month** shared, fixed non-adjustable concurrency, **no Batch API**; `S0`: `~100` default concurrent streams + `$0.30/audio hr` add-on for real-time Prosody PA | **No-data-trace** in-memory processing for real-time STT & Pronunciation Assessment; audio **not** stored at rest and **never** used to train Microsoft base models | `https://azure.microsoft.com/en-us/pricing/details/speech/`, `https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits`, `how-to-pronunciation-assessment` (read `2026-12-07`) | `docs_only` |
| `openrouter` | `text` (Allowlisted Free LLMs) | Live `/api/v1/models` catalog (`2026-12-07`, 13 free IDs): `openrouter/free` (200K), `google/gemma-4-31b-it:free` (262K), `google/gemma-4-26b-a4b-it:free` (262K), `nvidia/nemotron-3-ultra-550b-a55b:free` (1M), `nvidia/nemotron-3.5-lightning:free` (1M), `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` (256K) | `RPM`, `RPD` across all `:free` endpoints | `free_unfunded` (`<$10` lifetime credits) vs `free_funded` (`>=$10` lifetime credits) | `20 RPM` cap for all `:free` calls; `50 RPD` (`<$10` lifetime credits) vs `1,000 RPD` (`>=$10` lifetime credits) | **HIGH RISK ON `:free` DEFAULT**: OpenRouter gateway doesn't log bodies unless opted in (except in-flight CSAM scan), **but upstream `:free` providers may log & train on prompts** unless `provider.data_collection: "deny"` / `provider.zdr: true` is enforced! | `https://openrouter.ai/collections/free-models`, `https://openrouter.ai/api/v1/models` (live JSON verified `2026-12-07`), OpenRouter Privacy & Rate Limit docs | `docs_only` |

---

### Detailed Provider Policy Questions, Caveats & Design Mappings

#### P1. Groq (`console.groq.com/docs/models`, `rate-limits`)
- **Question**: Which Groq text and Whisper models are production-stable, how are quotas metered, and what are the privacy rules?
- **Original URLs & Date Read**: `https://console.groq.com/docs/models`, `https://console.groq.com/docs/rate-limits` (`2026-12-07`).
- **Version / SHA**: Live Groq Console docs (`2026-12-07`); `status: docs_only`.
- **License / Storage / Cloud-Consent Rules**:
  - Requires `consent.cloud_text == true` before sending essays (`llama-3.3-70b-versatile` / `llama-3.1-8b-instant`) and `consent.cloud_audio == true` before sending audio (`whisper-large-v3-turbo` / `whisper-large-v3`).
  - Rate limits are **organization-wide** (not per API key); multiple workers sharing one server key compete for `30 RPM` / `6K–12K TPM` / `100K TPD` on free tier.
- **Design Decision / Test Mapped**:
  - Parse `retry-after`, `x-ratelimit-remaining-requests`, and `x-ratelimit-remaining-tokens` headers; transition throttled background jobs cleanly to `deferred` (`reason_code: "provider_rate_limited"`) with backoff rather than failing immediately or holding DB locks.
  - Record exact `versions.model` (e.g., `groq:llama-3.3-70b-versatile`) on every assessment.
  - **Tests Mapped**: `test_groq_429_retry_after_defers_job`, `test_capabilities_reports_unavailable_without_api_key`.

#### P2. Google Gemini API (`ai.google.dev/gemini-api/docs/pricing`, `rate-limits`, `models`)
- **Question**: How does Gemini Free Tier differ from Paid Tier on learner essay privacy, and which model IDs are active as of December 2026?
- **Original URLs & Date Read**: `https://ai.google.dev/gemini-api/docs/pricing`, `https://ai.google.dev/gemini-api/docs/rate-limits`, `https://ai.google.dev/gemini-api/docs/models` (`2026-12-07`).
- **Version / SHA**: Live Google AI for Developers docs (`2026-12-07`, reflecting `2026-12-01` deprecation of `gemini-2.5-pro` and `gemini-2.5-flash`); `status: docs_only`.
- **License / Storage / Cloud-Consent Rules**:
  - **CRITICAL PRIVACY GATE**: On the **Unpaid/Free Tier**, Google states prompts and responses **may be used to improve Google products and reviewed by human reviewers**. On **Paid Tiers** (Cloud Billing attached), prompts/responses are **not** used for model training.
  - Therefore, if a deployment or BYOK key is configured as `gemini` `tier="free"`, the backend **must** surface a clear privacy limitation (`limitations[]`: `"unpaid_provider_tier_may_train_on_input"`) and block dispatch unless the learner explicitly consented to cloud text processing (`consent.cloud_text == true`, and optionally block server-wide free-tier Gemini for non-synthetic user essays unless explicitly enabled by config `ALLOW_TRAINING_TIER_PROVIDERS=true`).
  - Never hardcode deprecated `gemini-2.5-flash` / `gemini-2.5-pro`; validate model ID against configurable allowlist (`gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-pro`, `gemini-4-hydrogen`).
- **Design Decision / Test Mapped**:
  - **Tests Mapped**: `test_gemini_free_tier_privacy_gate_and_limitation_banner`, `test_deprecated_model_id_rejected_by_allowlist`, `test_gemini_429_resource_exhausted_deferred`.

#### P3. Azure AI Speech (`azure.microsoft.com/en-us/pricing/details/speech/`, Pronunciation Assessment & Quotas)
- **Question**: What can Azure Speech `F0` (5h/month) realistically support for IELTS Speaking vs `S0`, and what are the technical traps of unscripted Pronunciation Assessment?
- **Original URLs & Date Read**:
  - `https://azure.microsoft.com/en-us/pricing/details/speech/` (`2026-12-07`)
  - `https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits` (`2026-12-07`)
  - `https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-pronunciation-assessment` (`2026-12-07`)
- **Version / SHA**: Live Microsoft Azure & Microsoft Learn docs (`2026-12-07`); `status: docs_only`.
- **Technical & Entitlement Caveats**:
  1. **`F0` 5 Hours/Month Ceiling**: `5 hours = 300 minutes` total per month (~21 full 14-minute IELTS Speaking mock tests or ~150 2-minute Part 2 monologues), fixed non-adjustable concurrency, and **no Batch Transcription API**. `S0` is required for scale (`~100` concurrent streams) and bills `$0.30/audio hour` extra for real-time Prosody PA.
  2. **`>30s` Audio Trap**: Streaming/short-audio single-shot REST PA only supports snippets `<30s`. IELTS Speaking Part 2 (`1–2 min`) and full tests (`11–14 min`) **require Speech SDK continuous recognition mode** or deterministic VAD/utterance chunking with timestamp offset reconstruction (ms on raw audio file), and `EnableMiscue` is unsupported in continuous mode.
  3. **Unscripted STT Divergence & Locale Caveat**: Unscripted PA (omitting `ReferenceText`) uses a different internal acoustic/STT path than standard Azure STT (Microsoft notes two-pass STT -> PA may be needed when exact transcript fidelity matters), and Prosody/Content scores have strict locale restrictions (primarily `en-US`). Furthermore, Azure PA scores phonetic/prosodic delivery (`Pronunciation` / partial `Fluency`), **not** IELTS `LR`, `GRA`, or topical `Coherence`.
- **License / Storage / Cloud-Consent Rules**:
  - Real-time STT & PA follow Microsoft's **no-data-trace** policy (processed in memory, no audio stored at rest, no model training). Still requires learner `consent.cloud_audio == true` before any audio leaves local private storage.
- **Design Decision / Test Mapped**:
  - Keep Speaking / Azure PA marked `unavailable` or `experimental` (`planned` in B0 `capabilities`) unless speech pipeline + chunk offset mapper + credentials exist; never map raw Azure `PronScore` (`0–100`) linearly to an IELTS Overall Speaking band!
  - **Tests Mapped**: `test_capabilities_speaking_honest_status`, `test_audio_evidence_offsets_ms_validation`.

#### P4. OpenRouter Free Models (`openrouter.ai/collections/free-models`, `/api/v1/models`)
- **Question**: Which `:free` models actually exist on OpenRouter on `2026-12-07`, what are the rate limits, and what are the billing/privacy traps?
- **Original URLs & Date Read**:
  - `https://openrouter.ai/collections/free-models` (`2026-12-07`)
  - `https://openrouter.ai/api/v1/models` (live JSON catalog queried `2026-12-07`, `13` free models active)
- **Version / SHA**: Live API snapshot `2026-12-07` (`13` free IDs: `openrouter/free`, `google/gemma-4-31b-it:free`, `google/gemma-4-26b-a4b-it:free`, `nvidia/nemotron-3-ultra-550b-a55b:free`, `nvidia/nemotron-3.5-lightning:free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `nvidia/nemotron-3.5-super-vl:free`, `liquid/lfm-3-1.7b:free`, `baidu/ernie-5.5-flash-preview:free`, `particle-ai/particle-1:free`, `scaledown/toolcall:free`, `recursive/flint-v1.1:free`, `~recursive/flint-latest:free`); `status: docs_only`.
- **License / Storage / Cloud-Consent Rules**:
  1. **Silent Paid Fallback Trap**: If an OpenRouter request specifies a `models` fallback array mixing `:free` and paid IDs, rate-limiting on `:free` (`20 RPM`, `50 RPD` unfunded / `1,000 RPD` with `>=$10` historical credits) silently bills the paid fallback! Backend free-tier adapter **must** enforce `model.endswith(":free") or model == "openrouter/free"` across every candidate in the allowlist.
  2. **Upstream Prompt Logging / Training Trap**: Many `:free` providers subsidize inference by logging and training on prompts! OpenRouter adapter **must** attach `"provider": {"data_collection": "deny"}` (and optionally `"zdr": true`) on every API call unless `ALLOW_TRAINING_TIER_PROVIDERS=true` is explicitly configured AND disclosed, plus require `consent.cloud_text == true`.
  3. **Dynamic Model Churn**: Because `:free` IDs rotate frequently (e.g., `gemma-4-31b-it:free` and `nemotron-3-ultra-550b-a55b:free` are live on `2026-12-07`, while older `:free` slugs vanish), store allowlisted IDs in configuration, record the exact resolved `model` returned by OpenRouter in `versions.model`, and validate structured output strictly with bounded repair (`<=1` retry) before falling back to `incomplete` / `needs_human_review`.
- **Design Decision / Test Mapped**:
  - **Tests Mapped**: `test_openrouter_allowlist_rejects_paid_fallback_ids`, `test_openrouter_request_includes_data_collection_deny`, `test_invalid_provider_json_bounded_repair_and_honest_quality`.
