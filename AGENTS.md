# AGENTS.md — IELTS AI Lab (Scoring S&W)

## 1. Tech Stack & Layout
- **Backend (`overnight/be`)**: Python 3.13 (`uv`), FastAPI modular monolith, strict Pydantic v2, SQLAlchemy 2.0 + Alembic, PostgreSQL 16, active SQL transactional-outbox DB-polling worker (`python -m app.worker` / `services/worker/runner.py`; Redis 7 + ARQ provisioned for proposed future queue relay only, not on the active runtime consumer path).
- **Contracts (`sw-api-v1` frozen & `sw-api-v2` additive)**:
  - `sw-api-v1` (byte-frozen): `packages/contracts/openapi.json` (OpenAPI 3.1.0), `packages/contracts/contract.lock`, `packages/contracts/examples/`, `packages/contracts/capabilities.md`.
  - `sw-api-v2` (locked `/api/v2/*`): `packages/contracts/v2/openapi.json`, `packages/contracts/v2/contract-v2.lock`, `packages/contracts/v2/examples/`, `packages/contracts/v2/generated/`.
- **Workspace Layout**:
  - `packages/contracts/` — Canonical `sw-api-v1` & `sw-api-v2` API contracts, schemas, examples, SHA-256 locks, validators, and generated TS/JSON artifacts.
  - `apps/api/` — FastAPI HTTP entrypoint (`/api/v1/*` + `/api/v2/*`), auth/CSRF/CORS/per-endpoint payload-cap middleware, zero-dependency RFC 7578 multipart parser, routers, Pydantic DTOs, Alembic migrations (`0001..0008`).
  - `services/` — Domain modules (`scoring/` clean-room rubric, visual grounding (optional CPU FFmpeg + Tesseract with pinned English data) & Task 1/Speaking/Writing `1:2` guards, `storage/` private visual/audio parsers & compensated deletion, `verifier/` deterministic 0-based Unicode code-point & asset-bound audio verifiers, `providers/` cloud/fixture adapters, scoped eval cache & `MandatorySpeechPolicyQuotaGateway`, `byok/` AES-256-GCM `v2:` region-bound Azure Speech `F0` vault, `quota/` atomic reservation & reconciliation, `worker/` outbox runner, `benchmark/` `sw-bench` CLI & metrics).
  - `scripts/` — Cross-platform local loopback smoke (`scripts/dev_smoke.py`) and zero-outbound-by-default preflight/live smoke harness (`scripts/live_smoke.py`).
  - `infrastructure/` — Dev Docker Compose (`127.0.0.1` loopback-only Postgres & Redis) and operational configs.
  - `datasets/` — Dataset schemas and de-identified synthetic fixtures (`synthetic_input; not an accuracy measurement`).
  - `docs/lanes/be/` — Backend lane bootstrap, plan, research sources, skills audit, tickets, outbox, report.
  - `apps/web/`, `packages/ui/`, `docs/lanes/fe/` — Frontend lane ownership (BE agents MUST NOT modify).

## 2. Core Commands (Backend)
- Validate `sw-api-v1` contract & Unicode/CRLF examples: `uv run python packages/contracts/validate.py`
- Validate `sw-api-v2` contract, lock, generated types & examples: `uv run python packages/contracts/v2/validate_v2.py`
- Sync backend dependencies (locked): `uv sync --locked --project apps/api`
- Lint backend & contract code: `uv run --project apps/api ruff check apps/api services packages/contracts scripts`
- Run unit/contract/property/Schemathesis tests: `uv run --project apps/api pytest`
- Run PostgreSQL 16 concurrency & multi-process suite: `uv run --project apps/api pytest -m postgres`
- Run database migrations: `uv run --project apps/api alembic upgrade head`
- Seed ephemeral invitation dev users: `uv run --project apps/api seed-dev-users`
- Run local API (loopback only): `uv run --project apps/api uvicorn app.main:app --host 127.0.0.1 --port 8000`
- Run continuous background outbox worker: `uv run --project apps/api python -m app.worker --poll-seconds 1.0`
- Drain background worker once: `uv run --project apps/api python -m app.worker --once`
- Run benchmark validation / dry-run: `uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run`
- Run zero-key loopback smoke walkthrough: `uv run --project apps/api python scripts/dev_smoke.py`
- Run zero-outbound live provider preflight (default `--dry-run`): `uv run --project apps/api python scripts/live_smoke.py --dry-run`

- Run the loopback LumiBand full stack with `infrastructure/compose.fullstack.yml` and the [PowerShell runbook](infrastructure/FULLSTACK.md).

## 3. Multi-AI Handoff & Governance Rules (Bắt buộc tuân thủ nguyên văn)
- Giữ HANDOFF.md luôn dưới 100 dòng (ghi đè trạng thái mới, xóa việc cũ đã chốt, không nối đuôi).
- Không kể lể chi tiết dòng code đã sửa (Git lo diff; chỉ ghi mục tiêu, quyết định thiết kế, lối cụt FAIL).
- Lệnh chốt phiên ("chốt phiên" / "handoff" / hoàn thành tính năng lớn): cập nhật đè HANDOFF.md theo đúng 5 mục (`## 1. Mục tiêu hiện tại`, `## 2. Vừa hoàn thành & Quyết định thiết kế`, `## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)`, `## 4. Bước tiếp theo ngay lập tức`, `## 5. Bug / Cảnh báo tồn đọng`); chỉ cập nhật AGENTS.md khi đổi stack/lệnh/cấu trúc; đề xuất 1 câu `git commit -m "..."`.
- Xác minh bối cảnh, Approval gate (chỉ phiên overnight/be được duyệt trước riêng; giữ nguyên gate dài hạn cho các phiên khác), Bảo toàn công việc, Kiếm soát phạm vi, Bằng chứng (PASS/FAIL/NOT TESTED), An toàn dữ liệu, Toàn vẹn nghiên cứu, Khả năng tái lập, An toàn vận hành.

### Chi tiết thực thi các nguyên tắc bắt buộc
1. **Xác minh bối cảnh**: Đọc `AGENTS.md`, `HANDOFF.md`, `git status -sb`, nhánh hiện tại trước khi sửa code.
2. **Approval gate**: Chỉ phiên `overnight/be` được duyệt trước riêng trong phạm vi lane BE; giữ nguyên gate dài hạn cho các phiên khác (báo kế hoạch và chờ duyệt trước khi sửa diện rộng, đẩy nhánh chính hoặc thay đổi hạ tầng).
3. **Bảo toàn công việc**: Cấm `git reset --hard`, `git checkout --`, force-push, đẩy tag, tạo PR tự động, hoặc dùng `git add .` gom nhầm file rác. Không chạm vào `main` sau empty root commit.
4. **Kiểm soát phạm vi (Kiếm soát phạm vi)**: Tuân thủ ranh giới lane; BE tuyệt đối không ghi vào `apps/web/`, `packages/ui/`, `docs/lanes/fe/`.
5. **Bằng chứng (PASS/FAIL/NOT TESTED)**: Mọi tuyên bố hoàn thành phải kèm lệnh kiểm chứng và kết quả trung thực (`PASS`, `FAIL`, `NOT TESTED`, `BLOCKED`, `fixture`, `live`). Không bao giờ dùng SQLite để tuyên bố đã kiểm chứng row-lock/concurrency của PostgreSQL. Mọi checkpoint phải được `@tester` kiểm chứng độc lập trước khi push.
6. **An toàn dữ liệu**: Không commit `.env`, API keys, DB cục bộ, PII, hay bài mẫu/descriptor IELTS có bản quyền nguyên văn. Dữ liệu giả lập phải gắn nhãn `synthetic_input; not an accuracy measurement`.
7. **Toàn vẹn nghiên cứu**: Không bịa URL, SHA, version, quota nhà cung cấp, hay độ chính xác chấm điểm. Phân biệt rõ `provisional`, `calibrated`, `incomplete`, `needs_human_review`; band chưa chấm được trả `null` (không gán `0`), không bịa điểm Overall IELTS 4 kỹ năng từ 1 bài lẻ.
8. **Khả năng tái lập**: Khóa phiên bản dependency qua `uv.lock` và khóa hợp đồng API qua `packages/contracts/contract.lock` (SHA-256).
9. **An toàn vận hành**: Dịch vụ dev chỉ bind `127.0.0.1`; xác thực invitation-only + cookie `HttpOnly`/`SameSite` + CSRF + CORS allowlist; kiểm tra quyền sở hữu tài nguyên (chống BOLA) và khóa `Idempotency-Key` cho các thao tác ghi.
