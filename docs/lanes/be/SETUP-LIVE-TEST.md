# SETUP-LIVE-TEST.md — Post-Campaign API Key Provisioning & Bounded Live Smoke Guide

> **Security Rule**: **NEVER** paste real API keys, Azure Speech subscription keys, or `BYOK_MASTER_KEY_B64` into AI chat sessions, git commits, or shared issue trackers. Configure them strictly in your local untracked shell environment or OS secret manager after reviewing this checklist.

---

## 1. Current Gate Posture Before Key Entry
- `LIVE_PROVIDER = NOT_TESTED` (zero live external provider calls were executed during Campaign 14–19).
- `IELTS_ACCURACY = NOT_MEASURED` (`0` human-labeled IELTS benchmarks in repo; scores are `provisional` or `incomplete`).
- `CALIBRATION = CLOSED` & `MOCK_LIVE = GATED` (`VERIFIED_CALIBRATION_ARTIFACTS` is empty; `mock` mode defers honestly with `mock_calibration_unavailable`).
- `ALLOW_PAID_PROVIDERS = false` & `ALLOW_TRAINING_TIER_PROVIDERS = false` (fail-closed by default).

---

## 2. Exact Environment Variables & Official Free-Tier Prerequisites

Copy `.env.example` to an **outside-git** path (for example `D:\Secrets\sw-live-local.env`) and populate only the providers you want to activate:

### A. Disable Development Fixture Examiner First
```dotenv
APP_ENV=development
HOST=127.0.0.1
PORT=8000
ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false
ENABLE_WRITING_TASK1_LOCAL_VERTICAL=false
ALLOW_PAID_PROVIDERS=false
ALLOW_TRAINING_TIER_PROVIDERS=false
```

### B. Groq Free Tier (Recommended First Live Provider: Text + Multimodal Vision + Whisper ASR)
1. Sign in to `https://console.groq.com/keys` and verify under **Settings → Billing** that your organization is on the **Free Tier** (no Pay-As-You-Go card auto-charge enabled).
2. Create an API key and set in your local untracked env file:
   ```dotenv
   GROQ_API_KEY=<your-local-groq-key>
   GROQ_FREE_TIER_VERIFIED=true
   GROQ_MODEL=openai/gpt-oss-120b
   GROQ_VISION_MODEL=qwen/qwen3.8-27b
   GROQ_WHISPER_MODEL=whisper-large-v3-turbo
   GROQ_WHISPER_MIN_BILLED_SECONDS=10
   GROQ_FREE_TIER_MODEL_ALLOWLIST=openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b
   ```
   - **Billing/Quota Note**: Groq bills Whisper ASR (`speech_stt_audio`) with a **10-second minimum billed floor** per request (`GROQ_WHISPER_MIN_BILLED_SECONDS=10`), enforced automatically by `QuotaManager`.

### C. OpenRouter `:free` Tier (Optional Distinct Model Family for `advanced` Dual-Examiner Mode)
1. Create a key at `https://openrouter.ai/keys` (keep credit auto-topup disabled) and enable zero-data-retention/privacy guardrails.
2. Backend automatically sends `"provider": {"data_collection": "deny", "allow_fallbacks": false}` and restricts models to `:free` IDs:
   ```dotenv
   OPENROUTER_API_KEY=<your-local-openrouter-key>
   OPENROUTER_MODEL=google/gemma-4-31b-it:free
   ```
   *(Pairing Groq `openai/gpt-oss-120b` (`openai` family) + OpenRouter `google/gemma-4-31b-it:free` (`google` family) unlocks `advanced` blind dual-examiner cross-scoring across two distinct model families!)*

### D. Google Gemini API (Optional — Fail-Closed Training Policy Warning)
- Per official Google Gemini API terms (`https://ai.google.dev/gemini-api/docs/pricing`), the **Unpaid/Free tier** permits Google to use prompts/responses for product improvement.
- Therefore, `gemini` with `GEMINI_TIER=free` stays **blocked by default** (`training_tier_blocked`) unless you explicitly test only non-sensitive synthetic text and set `ALLOW_TRAINING_TIER_PROVIDERS=true` and `GEMINI_TIER_VERIFIED=true` (`GEMINI_MODEL=gemini-3.8-flash` or `gemini-3.6-flash`).

### E. Personal Azure Speech `F0` BYOK (For Speaking Pronunciation Assessment `P`)
1. Generate a 32-byte AES-256-GCM master key locally (stored strictly outside PostgreSQL):
   ```powershell
   uv run --project apps/api python -B -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
   ```
   Set `BYOK_MASTER_KEY_B64=<generated-base64>` in your local untracked env file.
2. In `https://portal.azure.com/`, open your **Speech** resource → **Pricing tier** and confirm it is **`Free F0`** (`5` audio hours/month reference cap, **strict `1` concurrent request**, paid `EnableProsodyAssessment` disabled).
   - *Important*: An Azure Speech subscription key alone cannot cryptographically prove `F0` vs `S0` billing; the backend keeps live outbound PA gated (`blocked_unverified_f0_tier`) until you confirm `F0` in Azure Portal via `f0_portal_verified_ack: true` on `POST /api/v2/byok/connections` or `POST /api/v2/byok/connections/{id}/verify` (or `AZURE_SPEECH_FREE_TIER_VERIFIED=true` for CLI smoke).

---

## 3. Step 1 — Run Zero-Outbound Preflight Diagnostics (`0` Requests Sent)
Before making any network call, run `scripts/live_smoke.py` in its default `--dry-run` mode:

```powershell
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --output-json .\storage\live-preflight.json
```

Verify in the printed JSON (`outbound_requests_sent: 0`):
- `free_only_policy_enforced: true`
- `fixture_examiner_enabled: false`
- `ready_free_text_providers` lists `["groq"]` (or `["groq", "openrouter"]`)
- `byok_vault_master_key_ready: true`
- zero secret values appear anywhere in `.\storage\live-preflight.json`.

---

## 4. Step 2 — Direct Provider Adapter Diagnostics (`adapter_diagnostic`) vs Local App Smoke (`--suite app-smoke`)

> **Scope Warning (`C20-OPS-02`)**: The five `--execute-live` checks below are **direct provider adapter diagnostics (`probe_kind: "adapter_diagnostic"`)** ONLY — they do **NOT** qualify full HTTP API + worker + deterministic span verification + BYOK vault E2E behavior:
> - `writing_task2` / `writing_gt_task1` invoke the text examiner adapter directly (skipping deterministic verifier & repair).
> - `writing_academic_visual` invokes Groq Vision extraction only using a structured synthetic RGB bar-chart PNG (`synthetic_bar_chart_png`).
> - `speaking_stt_rubric` invokes Groq Whisper ASR only (no rubric scoring or worker ledger).
> - `speaking_pa_byok` invokes direct `AZURE_SPEECH_KEY` / `AZURE_SPEECH_REGION` / `AZURE_SPEECH_FREE_TIER_VERIFIED=true` env credentials (bypassing BYOK vault/gateway/ledger). Pass `--speech-wav <consented-human.wav>` for real speech recognition; without `--speech-wav`, it falls back to a non-silent synthetic tone labeled `synthetic_input; not_real_human_speech`.
> - For bounded local application + consent + BYOK vault + worker + persisted DB smoke (zero live calls, `MockTransport` only), run `--suite app-smoke`:
>   ```powershell
>   uv run --project apps/api python -B scripts/live_smoke.py --suite app-smoke
>   ```

Each direct `adapter_diagnostic` check enforces a hard request cap (`--max-requests`) and forbids combining `--dry-run` with `--execute-live`:

```powershell
# 1. Writing Task 2 direct text adapter diagnostic (worst-case 2 requests)
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --suite adapter-diagnostic --execute-live --opt-in-cloud `
  --verticals writing_task2 --max-requests 2

# 2. General Training Task 1 direct text adapter diagnostic (worst-case 2 requests)
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --suite adapter-diagnostic --execute-live --opt-in-cloud `
  --verticals writing_gt_task1 --max-requests 2

# 3. Academic Visual direct Groq Vision extractor diagnostic (1 vision request, synthetic bar chart PNG)
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --suite adapter-diagnostic --execute-live --opt-in-cloud `
  --verticals writing_academic_visual --max-requests 3

# 4. Speaking direct Whisper ASR adapter diagnostic (pass --speech-wav for consented human audio)
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --suite adapter-diagnostic --execute-live --opt-in-cloud `
  --verticals speaking_stt_rubric --speech-wav D:\Secrets\consented-sample.wav --max-requests 3

# 5. Optional: Direct env-key Azure Speech F0 short-audio PA adapter diagnostic (NOT BYOK vault; <=30s, max_concurrent=1)
uv run --project apps/api python -B scripts/live_smoke.py `
  --env-file D:\Secrets\sw-live-local.env `
  --suite adapter-diagnostic --execute-live --opt-in-cloud `
  --verticals speaking_pa_byok --speech-wav D:\Secrets\consented-sample.wav --max-requests 1
```

---

## 5. Step 3 — Full HTTP API + Worker Live IELTS Trial (`/api/v2/*`)
1. Load your untracked env vars into two local PowerShell sessions, start `uvicorn` (`127.0.0.1:8000`) and `python -B -m app.worker --poll-seconds 0.5`.
2. Confirm `GET http://127.0.0.1:8000/api/v2/capabilities` shows `status: "ready"` for your configured verticals.
3. Connect your Personal Azure Speech `F0` key write-only via `POST /api/v2/byok/connections` (`consent_cloud_audio: true`, `f0_portal_verified_ack: true` after checking Azure Portal; `GET /api/v2/byok/connections` will display `masked_key: "****"` and `outbound_gate_status: "ready_when_consented"`).
4. Submit a Writing or Speaking `daily` attempt with explicit per-submission consent (`cloud_text`, `cloud_image`, `cloud_audio`), enqueue `POST /api/v2/assessments`, poll `GET /api/v2/jobs/{job_id}` until `succeeded`, and inspect `GET /api/v2/assessments/{assessment_id}` (`quality: "provisional"`, verified spans/timecodes, `model_runs` provenance, `is_four_skill_ielts_overall: false`).
5. **What Remains Closed Until Formal Benchmarking**:
   - `mock` mode and `quality: "calibrated"` remain gated until human double-rated manifests collected under `HUMAN-LABELING-PROTOCOL.md` are validated with `sw-bench` and registered in `services/scoring/calibration.py`.
