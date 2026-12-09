# Migration Rollback Policy (`sw-api-v1` / `sw-api-v2`)

## 1. Core Invariants

1. **Zero Silent User-Data Deletion**: Alembic `downgrade()` revisions MUST NEVER silently `DELETE` learner submissions, assessments, criteria, evidence, jobs, custom questions, preferences, receipts, or media artifact metadata to satisfy narrower legacy constraints.
2. **Zero Silent Quota-History Mutation**: Alembic `downgrade()` revisions MUST NEVER rewrite `quota_ledgers.budget_limit` or erase post-dispatch decoupled overage (`app_observed_usage > budget_limit`).
3. **Fail-Closed Pre-Flight Guards**: Online downgrades across narrowing boundaries MUST check for incompatible rows before any DDL or DML and raise `RuntimeError` when rows would lose data. Revision `0007` checks for the existence of any verified binding and locks the PostgreSQL table through the check and DDL. Revision `0008` locks assessments for the same check of persisted private visual evidence.
4. **Offline `--sql`**: `alembic -c apps/api/alembic.ini upgrade head --sql` renders deterministic DDL. Downgrade scripts crossing `0007` or `0008` require an online database for their data-preservation guards. Older boundaries retain their SQL preview behavior.

---

## 2. Supported Rollback Boundaries & Pre-Flight Checks

| Transition | In-Place `alembic downgrade` Allowed When | Pre-Flight Refusal Condition (`RuntimeError`, 0 Mutations) |
| --- | --- | --- |
| `0008_c22_visual_evidence -> 0007_c22_speaking_binding` (`22R-F05`) | All `assessments.visual_source_evidence_json` values are `NULL`. | A persisted source evidence record blocks downgrade before dropping the column. |
| `0007_c22_speaking_binding -> 0006_c22_custom_practice` (`22R-F04`) | The compatibility check confirms `speaking_audio_artifacts.single_question_binding_json` is `NULL` for every row. | The first verified single-question binding blocks the downgrade before the column is dropped. |
| `0006_c22_custom_practice -> 0005_sw_api_v2_verticals` (`C22`) | Empty DB or C21-compatible DB (`user_questions` empty; all 5 nullable C22 columns on `submissions` — `assessment_scope`, `question_source`, `custom_question_id`, `question_item_id`, `prompt_snapshot_json` — are `NULL`; all 3 nullable C22 columns on `speaking_audio_artifacts` — `custom_question_id`, `question_item_id`, `question_text_sha256` — are `NULL`). | Any row in `user_questions`, any non-null C22 column on `submissions`, or any non-null C22 column on `speaking_audio_artifacts`. Refuses BEFORE dropping any table/column and preserves 100% of rows at `0006_c22_custom_practice`. |
| `0005_sw_api_v2_verticals -> 0004_campaign12_integrity_and_speech_meters` (`C20-A-02`) | Empty DB or pure `sw-api-v1` DB (all 5 v2 tables empty; zero `part1`/`part2`/`part3` submissions; all 25 v2 columns on `submissions`, `assessments`, `assessment_evidence`, `assessment_jobs`, and `byok_connections` at null/v1-default values, allowing `assessment_jobs.pipeline_stage IN ('queued', 'terminal')` when `asr_status = 'not_applicable'` and `pa_status = 'not_applicable'`). | Any non-empty v2 table (`user_preferences`, `writing_visual_assets`, `speaking_audio_artifacts`, `writing_composites`, `privacy_receipts`), any `submissions.task IN ('part1', 'part2', 'part3')`, or any populated/non-default v2 column across the 5 extended v1 tables. |
| `0004_campaign12_integrity_and_speech_meters -> 0003_quota_overage_decouple` (`C20-A-03`) | Supported for `writing_text`, `tts_audio`, and `speech_audio` ledgers, **including** decoupled overage (`app_observed_usage > budget_limit`), preserving `budget_limit` and `app_observed_usage` verbatim (`0003` enforces `reserved_usage + unknown_reconcile_usage <= budget_limit`). *(Note: `0004`-only `speech_stt_audio` / `speech_pa_audio` meter rows are scoped to `0004+`.)* | N/A for `0003`-valid decoupled overage (preserved without mutation). |
| `0003_quota_overage_decouple -> 0002_b4_byok_and_quota_tables` (`C20-A-03`) | All `quota_ledgers` rows satisfy `app_observed_usage + reserved_usage + unknown_reconcile_usage <= budget_limit`. | One or more `quota_ledgers` rows hold decoupled overage (`app_observed_usage + reserved_usage + unknown_reconcile_usage > budget_limit`), which is incompatible with `0002`'s `ck_quota_ledgers_quota_within_budget`. |

---

## 3. Populated Database Backup & Restore Procedure

In-place `alembic downgrade` is **only** for empty or verified-compatible databases (local development, CI smoke checks, or canary rollback before incompatible writes occur). Once users create `sw-api-v2` / C22 Custom Practice records or post-dispatch quota overage incompatible with a target legacy revision, rollback MUST use backup/restore:

1. **Before `alembic upgrade` (Mandatory Snapshot)**:
   - Record the active revision:
     ```bash
     uv run --project apps/api alembic -c apps/api/alembic.ini current
     ```
   - Capture an atomic PostgreSQL backup (or verified PITR restore point) before applying schema upgrades:
     ```bash
     pg_dump --format=custom --no-owner --no-privileges --file="pre_upgrade_$(date -u +%Y%m%dT%H%M%SZ).dump" "$DATABASE_URL_PG"
     ```
2. **When `alembic downgrade` Raises a Pre-Flight `RuntimeError`**:
   - **Do NOT** manually `DELETE` learner submissions/custom questions/artifacts or `UPDATE quota_ledgers SET budget_limit = ...` to bypass the guard.
   - Prefer rolling forward with a forward-compatible hotfix migration whenever possible.
   - If full release rollback is required:
     1. Quiesce `uvicorn` API instances and `app.worker` background workers so no new writes or outbox dispatches occur.
     2. Preserve a forensic snapshot of the current database before restoring if post-upgrade writes need offline audit.
     3. Restore the pre-upgrade dump into a clean target PostgreSQL database inside a single transaction:
        ```bash
        pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --dbname="$TARGET_DATABASE_URL_PG" pre_upgrade_<timestamp>.dump
        ```
     4. Verify `alembic -c apps/api/alembic.ini current` matches the target release binary before resuming API and worker traffic.
