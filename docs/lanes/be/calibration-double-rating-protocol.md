# Calibration Blind Double-Rating & Promotion Protocol (`BE-12-026` Reference)

> **Canonical Protocol Specification**: See [benchmark-human-labeling-protocol.md](./benchmark-human-labeling-protocol.md) (`SW-BE-CALIBRATION-PROTOCOL-V1`) for the complete clean-room IP/consent rules, blind dual-examiner rating + `|delta| >= 0.5` Senior Rater C adjudication workflow, Dataset Card YAML template, quarantined `locked_test` holdout governance, and `VERIFIED_CALIBRATION_ARTIFACTS` promotion thresholds.

## Quick Governance Summary (`services/scoring/calibration.py` & `sw-bench`)

1. **Zero Pseudo-Labels**: `sw-bench` (`services/benchmark/validator.py`) rejects `llm_generated`, `llm_pseudo_label`, `synthetic_fixture`, `self_report`, and any item containing `synthetic_input; not an accuracy measurement` from being accepted as `human_scored_sample` accuracy/calibration ground truth.
2. **Blind Dual Rating + Senior Adjudication (`No Mechanical Averaging`)**:
   - Independent `Rater A` and `Rater B` score all 4 task criteria (`TR/CC/LR/GRA`, `TA/CC/LR/GRA`, or `FC/LR/GRA/P`) on `[1.0..9.0]` step `0.5`, blinded to learner identity, self-reports, model outputs, and each other.
   - Any `|delta| >= 0.5` on overall or any single criterion routes to blind **`Senior Rater C`** (never averaged mechanically). Pre-adjudication human-human IRR must satisfy `QWK >= 0.80` and `within_0.5 >= 0.90`.
3. **Quarantined Splits & BM25 Disjointness**:
   - `train` (`development`/`reference`), `calibration`, and quarantined `locked_test` (`test`) are enforced pairwise disjoint across `writer_group`, `prompt_group`, `answer_sha256`, normalized `prompt + answer`, and 4-gram Jaccard (`< 0.65`), and disjoint from `datasets/synthetic_writing_task2.json` (`SafeBM25Retriever`).
4. **`VERIFIED_CALIBRATION_ARTIFACTS` Gate**:
   - Remains empty (`MappingProxyType({})`, `IELTS_ACCURACY=not_measured`) until a `>= 200`-item quarantined `locked_test` human cohort passes `within_half_band_agreement >= 0.85`, `MAE <= 0.40`, `QWK >= 0.78`, `|signed_bias| <= 0.15`, `abstention_rate <= 0.10`, slice bias parity `<= 0.20`, and pins `>= 2` independent verified canonical LLM families.
