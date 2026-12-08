# HANDOFF: Frontend Lane (`fix/fe-11b-01-resume-draft` — Campaign 11C `FE-11B-01` Repair)

## 1. Mục tiêu hiện tại
- Khắc phục triệt để lỗi **`FE-11B-01` (P2)**: chức năng **Tiếp tục bản nháp (Continue Draft)** từ trang Tổng quan (`/`) mở sai đề bài (`wt2-urban-transit-01` thay vì `wt2-remote-work-02`) hoặc sai phần thi (mở Task 2 thay vì Task 1).
- Nhánh thực thi cô lập: `fix/fe-11b-01-resume-draft` tách từ FE v3 base **`fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa`** (`origin/overnight/fe`, `core.autocrlf=false`), không chạm tiến trình/workspace Chiến dịch 12 Backend đang chạy trên Máy 1.
- Commit sửa mã & kiểm thử (`fe-11c.patch`, `144,711` bytes, SHA-256 `52d69bdf9ed366caa98fb98cd46feeb1f3bb1075a526097e97bfe06cbf57a5e0`): **`795e7cf54aa49c5f47d4a2bc5f306c284ed5be6d`**; đối chứng BE bất biến **`5612d57169c0f65871a35ed79d80968bd81824f3`** và hợp đồng `sw-api-v1` (`openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`, consumed pin `21852273f6404962325db940439e6792bb1adfe8`, `examples.lock.json` `30/30`).
- **Kết luận Chiến dịch 11C**: **`FE_11B_01=PASS`** (`TASK2_LOOPBACK=PASS`; chưa tuyên bố hoàn tất toàn bộ làn FE ngoài phạm vi `FE-11B-01`).

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Nguyên nhân gốc (`RC-1..RC-6`)**:
  - `apps/web/src/app/page.tsx`: `resolvePracticeHref` làm rơi `task`, `module`, `promptId`, `mode` của bản nháp Writing (trả về `/writing/task2` hoặc `/writing` trần); trên `/writing/task2` (`fixedTask="task2"`), khi chọn `wt2-remote-work-02` (`general`), `moduleKind` cũ vẫn giữ `'academic'`.
  - `apps/web/src/components/WritingDesk.tsx`: khởi tạo cứng `task2`/`academic`/`wt2-urban-transit-01`, chỉ đọc `mode` từ query mà bỏ qua `task`/`module`/`prompt`, tự ép mã đề lạ về `matchingPrompts[0]`, chạy hydrate Render #1 vào `task2`/`wt2-urban-transit-01` khi chuyển SPA từ `/` (`sessionLoading === false`), và thiếu đồng bộ `useSearchParams` + `popstate` khi Back/Forward.
- **Giải pháp tối thiểu & Tệp thay đổi (`6` tệp mã/test trong commit `795e7cf54aa49c5f47d4a2bc5f306c284ed5be6d`)**:
  - `apps/web/src/lib/nav-utils.ts`: bổ sung `buildWritingPracticeHref` (lấy `bankPrompt.task`/`bankPrompt.module` chuẩn từ `SYNTHETIC_QUESTION_BANK` để tương thích ngược cả nháp cũ lưu lệch `module`) và `resolveWritingDestination` kiểm chứng fail-closed `task`, `module`, `prompt`/`promptId`, `mode` và khóa tuyến `fixedTask="task2"`.
  - `apps/web/src/app/page.tsx`: truyền đủ `{ promptId, module, mode }` trên thẻ `resume-draft-${d.task}-${d.promptId}` và chuẩn hóa microtext không tràn ở `320px` + `200%` zoom.
  - `apps/web/src/components/WritingDesk.tsx`: bọc observer `<Suspense fallback={null}>` (`usePathname` + `useSearchParams` + `popstate`) giữ nguyên prerender tĩnh `11/11` tuyến Next.js 15; thực thi đúng thứ tự 6 bước (`pending` -> xác thực đích -> chốt `task`/`module` -> chốt `promptId` -> chốt actor scope -> hydrate nháp -> mở khóa editor, `activeScopeRef = null` khi `pending`/`invalid`); từ chối URL sai/mâu thuẫn bằng `invalid-destination-alert` (`role="alert"`) + `reset-valid-destination-button` với editor rỗng/khóa để bảo vệ tuyệt đối nháp đề mặc định trong `localStorage`; đồng bộ `moduleKind` khi đổi đề.
  - `apps/web/tests/unit/remediation-11c-resume.test.ts`, `apps/web/tests/e2e/fe-11b-01-resume.spec.ts`, `apps/web/playwright.config.ts`: bổ sung `9` bài test đơn vị và `10` kịch bản Playwright HTTP-stub tất định `R01..R10` (`0` sleep tùy tiện).
- **Bằng chứng RED -> GREEN & Toàn bộ cổng chất lượng**:
  - **RED** trên FE v3 gốc (`fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa`): `fe-11b-01-resume.spec.ts` exit `1` (`10/10` kịch bản `R01..R10` FAIL đúng triệu chứng gốc).
  - **GREEN & Hồi quy**: `R01..R10` `10/10` `PASS` (exit `0`); `npm.cmd run lint` `PASS` (exit `0`); `npm.cmd run typecheck` `PASS` (exit `0`); Vitest **`48/48` `PASS`** (`7/7` tệp, `0` skip); `next build` **`11/11` tuyến tĩnh `PASS`** (`0` rò rỉ `127.0.0.1:8000` trên `28` tệp bundle, `tsconfig.json` nguyên vẹn SHA-256 `0066a38d...`); Playwright `fixture_e2e` **`5/5` `PASS`**; Playwright `http_stub_offline_e2e` **`22/22` `PASS`** (giữ nguyên `FE-06-01`, `FE-06-02`, `FE-04B-01/02/03`); `QA-03-ZOOM-01` (`320px` + `200%` font `32px`) **`PASS`** (`0` vi phạm `axe-core`, `scrollWidth = 320`); Loopback thật qua BE disposable `5612d57169c0f65871a35ed79d80968bd81824f3` (`36100 -> 36180` + SQLite worker) **`PASS`** cho cả Repro A (`wt2-remote-work-02` resume -> `201 -> 202 -> 200`, `1` dòng SQLite khớp nguyên văn) và Repro B (Task 1 Academic & General).
  - **Review độc lập & Đối chiếu tồn kho 11B**: `Frontend Architect` duyệt `APPROVED` ở vòng 2 sau khi dọn sạch thư mục tạm `.next`; đối chiếu bảng 20 dòng của `REPORT-10` xác nhận `19/20` hash đích khớp và dòng 19 (`docs/lanes/fe/HANDOFF.md`) lệch do cập nhật sau snapshot (`7,430`B `124465e6...` so với bản commit `fd2f423` `6,988`B `d3da7d8a...`); tạo mới hoàn toàn manifest `docs/lanes/fe/campaign-11c/fe-11c-manifest.json`. Mã `HISTORICAL_EXIT_1_UNEXPLAINED` của Chiến dịch 10/11B giữ nguyên trạng thái chưa giải thích do thiếu raw log và patch gốc từ Máy 2.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Cấm dùng `core.autocrlf=true` trên Windows (làm hỏng byte LF/CRLF của `30/30` fixture `examples.lock.json`) hoặc giữ `.next*`/`next-env.d.ts`/`tsconfig.tsbuildinfo` làm bẩn cây làm việc.
- Cấm đọc `window.location.search` bên trong `useEffect` của `useSearchParams()` khi chuyển SPA `<Link>` từ `/` (React chạy child effect trước `HistoryUpdater` của Next.js 15 nên đọc nhầm `""` cũ); phải lấy trực tiếp `usePathname()` + `useSearchParams()` cho điều hướng router và chỉ đọc `window.location` trong sự kiện `popstate`.
- Cấm để `draftScope` rơi về `wt2-urban-transit-01` khi trạng thái đích đang `pending` hoặc `invalid` (gây hydrate sớm hoặc ghi đè mất bản nháp đề mặc định trong `localStorage`).

## 4. Bước tiếp theo ngay lập tức
1. Nghiệm thu độc lập nhánh `origin/fix/fe-11b-01-resume-draft` cùng bộ hồ sơ `docs/lanes/fe/campaign-11c/` (`REPORT-11C.md`, `FINDINGS-11C.json`, `HANDOFF-11C.md`, `fe-11c-manifest.json`, `SHA256-VERIFICATION-11C.md`).
2. Lệnh kiểm chứng nhanh trong `apps/web`:
   - `npm.cmd run lint` ; `npm.cmd run typecheck` ; `npm.cmd test` ; `npm.cmd run build`
   - `$env:PW_FIXTURE_PORT="36120"; npm.cmd run test:e2e`
   - `$env:PW_STUB_PORT="36121"; $env:PW_STUB_API_URL="http://127.0.0.1:59991"; npm.cmd run test:e2e:stub`
3. Chỉ merge vào `overnight/fe` sau khi chủ dự án/reviewer độc lập xác nhận `FE_11B_01=PASS` và hoàn tất đối chiếu với nhánh BE Chiến dịch 12.

## 5. Bug / Cảnh báo tồn đọng
- **Lỗi `FE-11B-01`**: `0` lỗi P0/P1/P2 mở trong phạm vi resume nháp Writing (`FE_11B_01=PASS`); ghi chú P3 không chặn: so khớp chuỗi query thô giữa router/popstate vẫn an toàn và lũy đẳng với URL chuẩn `URLSearchParams`.
- **Giới hạn & Cổng phụ thuộc BE giữ nguyên trung thực**: `POSTGRES_CONCURRENCY=NOT_TESTED` (SQLite không thay thế kiểm chứng khóa dòng PostgreSQL 16), `LIVE_PROVIDER=NOT_TESTED` (`0` khóa API đám mây), `IELTS_ACCURACY=not_measured` (dữ liệu `synthetic_input; not an accuracy measurement`), `DEPLOY=NOT_TESTED`, `HISTORICAL_EXIT_1=HISTORICAL_EXIT_1_UNEXPLAINED`; chấm live Task 1/Speaking/Mock calibrated và lịch sử đồng bộ server vẫn thuộc lộ trình BE/`sw-api-v2` (`BE-OUTBOX-01..05`); chưa kiểm micro vật lý, Firefox/Safari và screen reader hệ điều hành.
