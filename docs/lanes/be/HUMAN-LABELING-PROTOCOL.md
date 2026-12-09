# HUMAN-LABELING-PROTOCOL.md — IELTS AI Lab Blind Double-Rating & Calibration Protocol

## 1. Governance & Current Honesty Status (`Campaign 18.2`)
- **Current Empirical Status**: **`IELTS_ACCURACY = NOT_MEASURED`** (`labeled_human_count = 0`, `live_rerun_count = 0`).
- **Calibration Registry Status**: **`CALIBRATION = CLOSED`** (`VERIFIED_CALIBRATION_ARTIFACTS = {}`).
- **Research Target Sample Sizes** (*future authorized human-collection goals, NOT claimed existing datasets*):
  - Writing Task 1 (Academic + General Training): `300` double-rated submissions.
  - Writing Task 2: `500` double-rated submissions.
  - Speaking (Parts 1–3 with raw audio): `200` double-rated recordings.
- **Target Research Thresholds** (*aspirational calibration targets, NOT achieved results*):
  - Primary metric — Exact half-band agreement: `>= 85%`
  - Within `+/- 0.5` band agreement: `>= 98%`
  - Mean Absolute Error (MAE): `<= 0.10`
  - Repeated-run stability (`--no-cache`): `>= 99%`
- **Hard Prohibitions**:
  1. Never use LLM pseudo-labels, synthetic fixtures (`synthetic_input; not an accuracy measurement`), or learner `self_report` disputes as human ground truth.
  2. Never back-infer criterion scores (`TR/TA`, `CC`, `LR`, `GRA`, `FC`, `P`) from a single overall band when human raters did not grade each criterion independently.
  3. Never commit PII, learner raw audio, or copyrighted official IELTS sample essays/descriptors into the repository.

## 2. Qualified Rater & Blind Double-Grading Protocol
1. **Rater Eligibility**: Every human label record MUST carry two distinct qualified human rater pseudonymous IDs (`rater_a_id != rater_b_id`) trained on the active clean-room rubric version (`sw-rubric-v1`).
2. **Same-Submission Guarantee**: Both raters grade the exact immutable submission snapshot (`answer_sha256` for Writing; `audio_artifact_sha256` per part + verbatim transcript reference for Speaking), seeing the exact prompt/visual stimulus shown to the candidate.
3. **Blind Independence**:
   - Rater A and Rater B MUST NOT see each other's scores, rationales, AI model predictions, or learner self-reported scores.
   - All four task criteria (`TA/CC/LR/GRA` for Task 1, `TR/CC/LR/GRA` for Task 2, `FC/LR/GRA/P` for Speaking) are scored in `[1.0..9.0]` step `0.5` (or `null` if unrateable).
4. **Senior Adjudication Trigger**:
   - Triggered whenever `|overall_A - overall_B| >= 0.5` OR any criterion differs by `>= 1.0` band.
   - A third independent senior rater (`adjudicator_id not in {rater_a_id, rater_b_id}`) resolves the final consensus criterion bands without blind arithmetic averaging of divergent outliers.

## 3. Consent, De-Identification & Provenance Requirements
Every manifest item accepted by `services/benchmark/validator.py` MUST satisfy:
- `provenance.origin == "human_authentic_consented"` (for real evaluation) or `"synthetic_fixture"` (strictly restricted to math/pipeline dry-run tests with `accuracy_status = "not_measured"`).
- Explicit documented learner consent for offline research benchmarking and de-identification verification (`pii_redacted = true`: personal names, emails, phone numbers, addresses, institution IDs removed before storage outside public git).
- License & copyright provenance confirming the prompt/stimulus is clean-room authored or explicitly licensed for evaluation.

## 4. Leakage-Free Group Splits & Locked Holdout Rules
To prevent inflated agreement from prompt/writer/speaker memorization or BM25 retrieval leakage:
1. **Disjoint Group Keys**:
   - Partition into `dev_reference` (few-shot BM25 retrieval pool), `calibration` (threshold/offset fitting), and `locked_test` (final reporting holdout).
   - Enforce zero overlap on `writer_id` / `speaker_id`, `prompt_id`, and near-duplicate text SHA/n-gram fingerprints across splits (`validator.py` rejects cross-split leakage fail-closed).
2. **Locked Holdout Discipline**:
   - Prompts, rubrics, and calibration parameters MUST NOT be tuned after inspecting `locked_test` errors.
   - Repeated-run stability (`sw-bench run ... --no-cache`) MUST execute with `ScopedEvaluationCache` bypassed.

## 5. Activation Gate for `CALIBRATION` and `mock` Mode
`VERIFIED_CALIBRATION_ARTIFACTS` in `services/scoring/calibration.py` remains empty (`CLOSED`) until:
1. Double-rated human manifests pass `sw-bench` validation with `0` leakage or schema violations.
2. Live model evaluations are executed with owner-authorized credentials and `--no-cache`.
3. Computed metrics (`exact_agreement`, `within_0_5_agreement`, `mae`, `signed_bias`, `rmse`, `qwk`, `error_ge_1_0`, per-criterion/per-band breakdowns, coverage/abstention, and bootstrap 95% CIs) are audited and signed off by the project owner.
