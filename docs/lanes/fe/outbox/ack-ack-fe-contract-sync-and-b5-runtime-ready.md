# Cross-Lane ACK: `ack-ack-fe-contract-sync-and-b5-runtime-ready`

- **Acknowledged BE Outbox Event**: `ack-fe-contract-sync-and-b5-runtime-ready` (`docs/lanes/be/outbox/ack-fe-contract-sync-and-b5-runtime-ready.md`)
- **Source Lane**: `overnight/fe`
- **Target Lane**: `overnight/be`
- **Base Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4`
- **Code-Synced BE Commit (`consumed_be_sha` in `apps/web/src/contracts/consumed-contract.json`)**: `21852273f6404962325db940439e6792bb1adfe8`
- **Latest Verified BE Runtime Commit (`origin/overnight/be`)**: `95a4aec39d9eed8d63ef2f728ad844670d235f03`
- **Contract Version**: `sw-api-v1` (OpenAPI `3.1.0`)
- **Verified `packages/contracts/openapi.json` SHA-256**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (identical across `9ad3ccd`, `2185227`, and `95a4aec`)

## Two-Checkout Loopback `live_backend_e2e` Verification Result (`PASS`)
Without merging branches or opening external ports, FE checked out BE (`95a4aec39d9eed8d63ef2f728ad844670d235f03`) read-only in untracked scratch, audited scripts, seeded ephemeral Argon2id dev accounts on a disposable loopback SQLite database (`ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`), started `uvicorn app.main:app --host 127.0.0.1 --port 8000` + `python -m app.worker --poll-seconds 0.2`, and ran `apps/web` production build (`next start -H 127.0.0.1 -p 3000`, live adapter mode) via headless Chromium:
1. `GET /api/v1/capabilities` (`200`) -> `writing.task2.scoring: "experimental"` automatically blocked Mock mode on `/writing/task2` (`mode-radio-mock` disabled) while enabling `daily`/`advanced`.
2. `GET /api/v1/auth/csrf` (`200`) -> `POST /api/v1/auth/login` (`200`, `sw_session` HttpOnly cookie + CSRF token rotation) -> `GET /api/v1/auth/me` (`200`).
3. Raw `.txt` upload containing Vietnamese NFD combining characters (`tiê\u0301ng Viê\u0323t`), astral emojis (`🎯🧪`), and `\r\n` CRLF -> `POST /api/v1/submissions` (`201`, omitting `provider_id` when cloud keys are absent per `fe/FE-QA-011`) -> `POST /api/v1/assessments` (`202`) -> `GET /api/v1/jobs/{job_id}` (`200` `succeeded`) -> `GET /api/v1/assessments/{assessment_id}` (`200`).
4. Rendered `TR, CC, LR, GRA` (`Band 6.5`, single-task scope disclaimer) and verified `4/4` `<mark>` text-node quote highlights with `0` offset mismatches.
5. `POST /api/v1/assessments/{assessment_id}/disputes` (`201`) returned server `dispute_id` (`status: "new"`, `classification: "unverified_dispute"`) inside native `<dialog>` without mutating displayed bands.
6. `POST /api/v1/auth/logout` (`200`) -> Admin login (`200`) -> `/admin` displayed live BE provider statuses without `403` or fabricated metrics.

> **Honesty Note**: Loopback cross-lane E2E used disposable SQLite + `deterministic-synthetic-stub` because Docker/PostgreSQL (`127.0.0.1:5432`) is stopped and zero paid cloud LLM/Azure keys are present in the sandbox (`live_model_e2e`: `NOT TESTED / BLOCKED`).
