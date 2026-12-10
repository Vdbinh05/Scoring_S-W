# Frontend Overnight Execution & Verification Report (`overnight/fe` · `IELTS AI Lab`)

## 0. Tóm tắt 3 điều cho Chủ dự án sáng mở máy

1. **Chạy bằng lệnh nào (Windows PowerShell 5.1 — lưu ý dấu `&` trong `'e:\Scoring_S&W'`):**
   ```powershell
   $env:PATH = "C:\Users\Laptop\AppData\Local\Programs\Git\cmd;C:\Users\Laptop\AppData\Local\Programs\nodejs;$env:APPDATA\npm;$env:PATH"
   Set-Location -LiteralPath 'e:\Scoring_S&W\apps\web'

   # A. Chạy giao diện chế độ Live API (mặc định nối http://127.0.0.1:8000 của BE):
   Remove-Item Env:\NEXT_PUBLIC_API_MODE -ErrorAction SilentlyContinue
   $env:NEXT_PUBLIC_API_BASE_URL = 'http://127.0.0.1:8000'
   node ./node_modules/next/dist/bin/next dev -p 3000

   # B. Chạy chế độ Dev Fixture độc lập (chỉ dùng để xem/kiểm thử kịch bản synthetic):
   $env:NEXT_PUBLIC_API_MODE = 'fixture'
   node ./node_modules/next/dist/bin/next dev -p 3100

   # C. Chạy trọn bộ kiểm thử tĩnh + Unit + Playwright E2E + Axe a11y:
   node ./scripts/lint-check.mjs
   node ./node_modules/vitest/vitest.mjs run
   $env:PW_FIXTURE_PORT='3190'; $env:PW_LIVE_PORT='3191'
   node ./node_modules/@playwright/test/cli.js test --project=fixture_e2e --project=live_backend_e2e
   ```
2. **Phần nào dùng được thật ngay bây giờ:**
   - **Đã tích hợp chạy thật hai checkout với Backend (`live_integrated` với `origin/overnight/be` @ `95a4aec39d9eed8d63ef2f728ad844670d235f03`)**: Đăng nhập mã mời Argon2id + cookie `sw_session` + `X-CSRF-Token` (`/`), kiểm tra `GET /api/v1/capabilities` (tự động khóa Mock khi capability ở trạng thái `experimental`), trọn luồng **Writing Task 2** (`/writing/task2` & `/writing`: soạn bài / nạp `.txt` nguyên bản CRLF, autosave cô lập theo tài khoản, đếm từ & đồng hồ ổn định qua re-render, nộp bài một lần với `Idempotency-Key`, theo dõi job worker, hiển thị 4 tiêu chí `TR, CC, LR, GRA`, tô sáng `<mark>` chính xác theo **0-based Unicode code point** cho cả tiếng Việt tổ hợp NFD + emoji ngoài BMP + CRLF, báo nhận xét sai qua `<dialog>` nhận mã biên nhận thật `201`), đăng xuất xóa dữ liệu máy chung, và trang `/admin` kiểm tra quyền `403` / xem trạng thái provider thật.
   - **Đã hoàn thiện UI + kiểm thử `fixture_tested` / chặn trung thực `ui_only_capability_blocked` khi BE v1 khóa tính năng**: Writing Task 1 kèm kiểm tra ảnh biểu đồ mờ/trắng (`missing_visual_chart_evidence`), Speaking Part 1–3 (xin mic sau thao tác bấm, Part 2 đếm ngược 60s chuẩn bị, kiểm tra MIME + magic-byte tệp âm thanh, ngắt `MediaStreamTrack` khi rời trang, tuyệt đối không suy điểm Pronunciation `P` từ văn bản), `/mock` preflight, `/settings` (Azure BYOK write-only chỉ giữ mask, tách bạch hạn mức cá nhân/dùng chung, xác nhận xóa/xuất dữ liệu), và `/bank` (từ vựng + xuất TSV chống công thức độc hại).
3. **Việc nào cần Chủ dự án xử lý tiếp:**
   - Bật Docker Desktop (`PostgreSQL 16` + `Redis 7` trên `127.0.0.1`) và cấp API key thật (`GROQ_API_KEY` / `OPENROUTER_API_KEY` / `GEMINI_API_KEY` trả phí, `AZURE_SPEECH_KEY` nếu dùng Speaking Pronunciation, và `CALIBRATION_VERSION` nếu mở Mock đã hiệu chuẩn) trên môi trường chạy BE.
   - Không có lỗi frontend mở; chưa merge vào `main` (`merge: NO`, `deploy: NO` đúng lệnh).

---

## 1. Baseline, Branch & Cross-Lane Contract Locks

| Thuộc tính | Giá trị xác thực |
|---|---|
| Repository Remote | `https://github.com/Vdbinh05/Scoring_S-W` |
| Nhánh làm việc FE | `overnight/fe` (`merge: NO`, `deploy: NO`, `force-push: NO`) |
| Common Root (`base_sha` trên `origin/main`) | `f01dba49995254e49756b302c6425604c65174d4` |
| F0 Docs Checkpoint trên `origin/overnight/fe` | `b00668e9a9c712f688a1ca233686e52887752743` |
| BE Contract B0 SHA | `9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0` |
| BE Runtime SHA đồng bộ vào `apps/web/src/contracts/` | `21852273f6404962325db940439e6792bb1adfe8` |
| BE Final B5 SHA đã kiểm thử tích hợp hai checkout | `95a4aec39d9eed8d63ef2f728ad844670d235f03` |
| `packages/contracts/openapi.json` SHA-256 | `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (khớp 100% ở cả `9ad3ccd`, `2185227`, `95a4aec`) |

---

## 2. Kết quả từng Gate & Lệnh kiểm chứng thực tế

| Gate / Hạng mục | Lệnh thực thi | Kết quả | Bằng chứng & Ghi chú |
|---|---|---|---|
| **F0 Pre-Browser Gate** (`modern-web-guidance` + Anti-Slop + IELTS Research) | `npx.cmd -y modern-web-guidance@latest search/retrieve ...` + tính tương phản WCAG 2.1 bằng Node | `PASS` | `docs/lanes/fe/sources.md`, `docs/lanes/fe/skills.md`, `docs/lanes/fe/f0-design-gate.md` hoàn tất trước khi tạo `apps/web` |
| **Static Lint + `tsc --noEmit` + Anti-Slop/XSS/Secret Scan** | `node ./scripts/lint-check.mjs` | `PASS` | `0` lỗi TypeScript strict, `0` font cấm (`Inter`/`Instrument Serif`/`Geist`/`monospace`), `0` em-dash trong UI copy, `0` `dangerouslySetInnerHTML`, `0` secret rò rỉ |
| **Unit & Contract Fixture Validation** (`vitest`) | `node ./node_modules/vitest/vitest.mjs run` | `PASS` (`6/6`) | Kiểm chứng SHA-256 & examples từ `openapi.json` của BE, bộ cắt Unicode code-point `[start, end)`, thu hồi `submissionId` `404`, `resolveSubmissionProviderId`, magic-byte audio, chống formula-injection TSV |
| **Playwright `fixture_e2e`** (10 kịch bản F3 bắt buộc) | `$env:PW_FIXTURE_PORT='3190'; node ./node_modules/@playwright/test/cli.js test --project=fixture_e2e` | `PASS` (`5/5`) | Khôi phục nháp cùng user, chặn lộ nháp sang User B, double-submit + retry giữ 1 job, highlight NFD/emoji/CRLF + chặn quote bịa, thiếu audio `P = null`, Mock không hint, BYOK không lộ key, dispute nhận mã biên nhận |
| **Playwright `live_backend_e2e` (Fault-Injection Stub)** | `$env:PW_LIVE_PORT='3191'; node ./node_modules/@playwright/test/cli.js test --project=live_backend_e2e` | `PASS` (`3/3`) | Kiểm chứng BE sập (`ECONNREFUSED`), JSON hỏng (`200`), `401` giữ nguyên nháp, `409 result_not_ready`, `429 Retry-After` giữ `Idempotency-Key`, `deferred` dừng auto-poll, `experimental` khóa Mock |
| **Production Build & `next start` Smoke KHÔNG có API** | `Remove-Item Env:\NEXT_PUBLIC_API_MODE; $env:NEXT_DIST_DIR='.next/tester-f3-prod-final'; $env:NEXT_PUBLIC_API_BASE_URL='http://127.0.0.1:59993'; node ./node_modules/next/dist/bin/next build; node ./node_modules/next/dist/bin/next start -p 3175` | `PASS` (`11/11` routes build) | `0` rò rỉ MSW/fixture/secret trong `.next/static`, hiện `live-api-unavailable-banner` và thông báo `aria-live` tiếng Việt tự nhiên (không rò `"Failed to fetch"`) |
| **Blind 72-Cell Anti-Slop DOM + `@axe-core/playwright` Matrix** (`@tester`) | `9` trạng thái route x `Light/Dark` x `1440, 768, 390, 320` CSS px + `200%` zoom | `PASS` (`72/72` Anti-Slop, `18/18` Axe) | `0` vi phạm WCAG 2.1 A/AA, đúng 3 token màu, tương phản `:checked::before` `7.44:1` & `:focus-visible` `>= 7.44:1`, đúng 4 cỡ chữ, chỉ weight `400/700`, `h1 === 1`, `0` tràn ngang ở `320px` & `200%` zoom |
| **Picky Learner ("Learner khó tính") Independent Audit** (`@learner`) | 4 kịch bản synthetic (`prior band 7.0 vs bài 6.0`, `quote sai trên bài NFD+emoji+CRLF`, `Task 1 ảnh trắng`, `Speaking không Azure + BYOK`) | `PASS` (`9/9` lỗi đã retest) | Xác nhận ở cả VI & EN, Desktop `1440px` & Mobile `320px`, không neo điểm theo band tự khai, không đổi điểm khi gửi dispute |
| **Two-Checkout Loopback `live_backend_e2e` với BE thật (`95a4aec`)** | Checkout read-only `95a4aec` ở `scratch/be-readonly`, chạy `uvicorn` `:8000` + `app.worker` (SQLite tạm + `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`) + `next start` `:3000` | `PASS` (`exit 0`) | Chứng minh trọn vòng đời qua mạng loopback thật: `csrf` -> `login` (`200`) -> `submissions` (`201`) -> `assessments` (`202`) -> `jobs` (`200`) -> `assessments/{id}` (`200`, `4/4` `<mark>` khớp NFD+emoji+CRLF) -> `disputes` (`201`) -> `logout` -> `/admin` (`200`) |
| **`live_model_e2e` (Chấm bằng LLM Cloud / Azure Speech thật) & PostgreSQL Row-Lock** | Không thực thi trong sandbox đêm | `NOT TESTED / BLOCKED` | Không có API key trả phí/cloud trong môi trường và dịch vụ Docker/PostgreSQL (`127.0.0.1:5432`) đang tắt theo đúng chính sách không phát sinh chi phí |

---

## 3. Bằng chứng ảnh chụp màn hình đã khử định danh (`@tester`)

Toàn bộ ảnh chụp cửa sổ đầy đủ (không cắt cúp, dữ liệu 100% synthetic, `0` cookie/secret/PII) được lưu tại thư mục artifact phiên kiểm thử của `@tester`:
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-prod-noapi-light-1440px.png` (Production build khi tắt API hiện thông báo unavailable tiếng Việt trung thực)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-task2-result-light-1440px.png` (Trang kết quả Task 2 tô sáng `<mark>` Unicode NFD + emoji + CRLF và chặn trích dẫn sai)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-mock-experimental-blocked-light-1440px.png` (Capability `experimental` khóa chế độ Mock kèm lý do rõ ràng)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-task1-missing-chart-light-1440px.png` (Task 1 ảnh trắng gắn nhãn `incomplete` và cảnh báo thiếu bằng chứng hình ảnh ở `TA`)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-f3-speaking-dark-1440px.png` (Speaking Dark mode đạt tương phản WCAG `7.44:1` trên radio `:checked`)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-f3-writing-task2-dark-320px.png` (Mobile `320px` Dark mode không tràn ngang)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-f3-settings-light-1440px.png` (Settings BYOK mask, bảng hạn mức cá nhân/dùng chung và đúng 1 thẻ `<h1>`)
- `C:\Users\Laptop\.gemini\antigravity\brain\9b4ef99a-99c0-4039-940f-1f28b18770e6\f3-verified-f3-admin-authorized-light-1440px.png` (Admin hiển thị SHA hợp đồng BE đã khóa, không có số liệu giả)

---

## 4. Tổng hợp Issues (`docs/lanes/fe/tickets.md`) & Cross-Lane Outbox ACKs

- **Tickets nội bộ FE (`11/11` `new -> reproduced -> fixed -> retested`, `0` open):**
  `fe/FE-QA-001` (tương phản `:checked::before` Dark/Light), `fe/FE-QA-002` (tự phục hồi `submissionId` cũ khi `404`), `fe/FE-QA-003` (khóa Mock khi capability `experimental`), `fe/FE-QA-004` (ẩn nút nạp bài mẫu trong Mock), `fe/FE-QA-005` (ghi nhận `missing_visual_chart_evidence` trên kết quả Task 1 ảnh mờ/trắng), `fe/FE-QA-006` (Việt hóa thông báo lỗi mạng `aria-live` & trạng thái `Chưa đồng bộ` sau khi sửa bài đã gửi), `fe/FE-QA-007` (kiểm tra MIME + magic-byte + decode cho upload âm thanh Speaking), `fe/FE-QA-008` (chuyển `?mode=mock` từ `/mock` sang bàn làm bài), `fe/FE-QA-009` (hiển thị `guidanceEn` khi chọn English Only & ẩn gợi ý ở Speaking Mock), `fe/FE-QA-010` (chuẩn hóa tiêu đề `<dialog>` thành `<h2>`), và `fe/FE-QA-011` (phân giải `provider_id` động theo `capabilities.providers` khi nối BE thật).
- **Cross-Lane Outbox & ACKs:**
  - Nhận từ BE: `docs/lanes/be/outbox/contract-v1-ready.md` (`9ad3ccd`) và `docs/lanes/be/outbox/ack-fe-contract-sync-and-b5-runtime-ready.md` (`95a4aec`).
  - Phản hồi từ FE: `docs/lanes/fe/outbox/ack-contract-v1-ready.md` (đã push ở `b00668e`) và `docs/lanes/fe/outbox/ack-ack-fe-contract-sync-and-b5-runtime-ready.md` (xác nhận tích hợp hai checkout thành công với `95a4aec`).

---

## 5. Sự thật về Model, Skill, Lệnh `/` & Chi phí quan sát được

- **Tổ chức Swarm (`/swarm`)**: Chạy thật một swarm duy nhất gồm `@coordinator`, `@lead`, `@builder`, `@tester`, `@learner`, và `@monitor` có context độc lập; `@builder` không tự nghiệm thu code của mình, `@tester` và `@learner` không sửa file repo.
- **Model coding agent**: Phiên được khởi chạy trong Antigravity Swarm; worker runtime không hiển thị trực tiếp chuỗi định danh model nội bộ hay bộ đếm token/chi phí trên từng worker -> ghi trung thực: **exact worker model string: host-assigned Antigravity swarm model (not directly introspectable inside worker toolset)**; **token/billing usage: `unknown` (dùng quota Antigravity sẵn có, `0` USD chi phí API ngoài)**. Model của coding agent hoàn toàn tách biệt với provider chấm IELTS trong ứng dụng.
- **Skill & Lệnh `/`**: Chi tiết đầy đủ tại `docs/lanes/fe/skills.md`. Plugin chính thức `modern-web-guidance` được cài cục bộ và gọi thật qua CLI trước khi viết UI; các kho thiết kế/QA bên thứ ba được đọc bản pin trong thư mục scratch ngoài repo (`reference_only`, không commit vào Git); `/teamwork`, `/boost`, `/plan`, `/browser` ghi trung thực `not invoked` (lệnh chat dành cho người điều khiển) và được thực thi bằng phân vai `/swarm`, kịch bản reproducer độc lập và `@playwright/test`.

---

## 6. Danh mục thay đổi trên `overnight/fe`, Rủi ro & Cách tái lập tích hợp hai Checkout

- **Phạm vi file thay đổi (100% thuộc quyền sở hữu FE):**
  - `docs/lanes/fe/`: `sources.md`, `skills.md`, `f0-design-gate.md`, `feature-matrix.md`, `tickets.md`, `HANDOFF.md`, `report.md`, `outbox/ack-contract-v1-ready.md`, `outbox/ack-ack-fe-contract-sync-and-b5-runtime-ready.md`.
  - `apps/web/`: cấu hình (`package.json`, `package-lock.json`, `tsconfig.json`, `next.config.mjs`, `vitest.config.ts`, `playwright.config.ts`, `.gitignore`), scripts (`lint-check.mjs`, `sync-be-contract.mjs`), hợp đồng đã khóa (`src/contracts/consumed-contract.json`, `src/contracts/openapi-types.generated.ts`), thư viện lõi (`src/lib/*`), giao diện & 8 route (`src/components/*`, `src/app/**`), và bộ test (`tests/unit/sw-api-v1.test.ts`, `tests/e2e/fixture.spec.ts`, `tests/e2e/live-smoke.spec.ts`).
- **Cách tái lập kiểm thử tích hợp hai checkout trên loopback (`127.0.0.1`):**
  1. Checkout `origin/overnight/be` vào thư mục riêng ngoài workspace FE, khởi chạy PostgreSQL/Redis (hoặc SQLite dev tạm) + `seed-dev-users` + `uvicorn app.main:app --host 127.0.0.1 --port 8000` + `python -m app.worker` theo hướng dẫn của nhánh BE.
  2. Trong `e:\Scoring_S&W\apps\web`, build và chạy production (`Remove-Item Env:\NEXT_PUBLIC_API_MODE -ErrorAction SilentlyContinue; node ./node_modules/next/dist/bin/next build; node ./node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3000`).
  3. Mở `http://127.0.0.1:3000`, đăng nhập bằng tài khoản `ephemeral_dev_accounts` vừa tạo, nộp bài Writing Task 2 và kiểm tra kết quả + báo lỗi trên giao diện.
- **Rủi ro tồn đọng cần lưu ý:**
  - Chưa kiểm thử tải thực tế với LLM trả phí và Azure Speech thật; khi bật key cloud cần xác minh lại ngưỡng timeout/rate-limit thực tế của nhà cung cấp.
  - Cần giữ nguyên biến `CORS_ALLOWED_ORIGINS` trên BE khớp chính xác với origin chạy FE (mặc định `http://127.0.0.1:3000` / `http://localhost:3000`) để trình duyệt gửi kèm cookie `sw_session` và header `X-CSRF-Token`.
