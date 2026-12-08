# HANDOFF: Frontend Lane (`overnight/fe` — Campaign 10 FE v3, Awaiting Codex Review)

## 1. Mục tiêu hiện tại
- Chốt phiên Chiến dịch 10 (Máy 2) và đẩy toàn bộ ứng viên FE v3 lên nhánh `origin/overnight/fe` từ base `FE: de5823f091deb5ad6ffd92f0f0aee21b590334aa` (`core.autocrlf=false`).
- Đối chứng BE bất biến `BE: 5612d57169c0f65871a35ed79d80968bd81824f3` (`0` chỉnh sửa) và hợp đồng `sw-api-v1` (`openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`, consumed BE pin `21852273f6404962325db940439e6792bb1adfe8`, `examples.lock.json` `30/30`).
- **Trạng thái hiện tại**: `FE_LOCAL_CANDIDATE=PASS`, `TASK2_LOOPBACK=PASS` — **đang chờ Codex trên Máy 1 nghiệm thu độc lập** (chưa merge `main`, chưa deploy).

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Điều phối Mode B**: thực thi tuần tự 4 chặng trong một Dynamic Workflow `run_workflow` duy nhất (`SWARM_STYLE` -> `BOOST_STYLE` -> `VERIFICATION` -> `HANDOFF`) trên Gemini 4 Carbon (High) (`inherit`), không mở bộ điều phối cấp cao thứ hai.
- **Đóng `FE-06-01` (P1 -> `FIXED_RETESTED`)**:
  - Định danh thao tác nộp `SubmitOperationIdentity` trước mọi `await` trong `WritingDesk.tsx` và `draft-idempotency.ts`; tách `cancelEpoch` khỏi `submitGeneration` để bảo toàn single-flight khi nhấp đúp.
  - Bỏ hẳn nhánh fallback về `answerText` cũ khi đọc `.txt` bị hủy/lỗi; khóa nút nộp kèm thông báo `raw-file-reading-status` khi đang đọc tệp -> đảm bảo `0` HTTP POST và `0` bản ghi SQLite sau `Clear Draft`.
- **Đóng `FE-06-02` (P2 -> `FIXED_RETESTED`)**:
  - Khóa fail-closed toàn bộ 14 điều khiển nhập liệu khi `isSessionHydrating` (`sessionLoading || hydratedActorKey !== activeActorKey`) kèm thông báo `session-hydration-notice` (`role="status"` nối `aria-describedby`).
  - Xóa bỏ `preHydrationEditRef` (cấm chuyển nháp `guest -> user`); gắn `authEpoch` vào `DraftFileReadCoordinator` để cô lập đổi tài khoản và đăng nhập lại cùng `user_id` (`0` rò rỉ nháp khách).
- **Nâng cấp UX/A11y (`RES-01..05`) & Đóng `QA-03-ZOOM-01` (P2 -> `FIXED_RETESTED`)**:
  - Thêm đăng xuất trong `<dialog>` di động, cập nhật `<title>` theo tuyến/ngôn ngữ, chống nháy form khách khi hydrate `/`, nối tiếp nháp và mở lại phiếu chấm từ lịch sử `/`, cảnh báo sớm cổng `speaking.assessment` trên `/speaking` kèm deep-link `?part=&prompt=` và hướng dẫn gỡ lỗi micro, mở dải khiếu nại `1.0..9.0`, tắt `spellCheck`/`autoCorrect` ở chế độ `Mock`, sửa sót tiếng Việt khi chọn `English Only` trên `/bank`.
  - Sửa tràn ngang tại `320px` + `200%` phóng chữ trong `globals.css` (`minmax(0, 1fr)`, `fieldset { min-inline-size: 0 }`, `overflow-wrap: anywhere`, `table caption` block trong container query) giữ nguyên 100% token Anti-Slop.
- **Tài liệu & Kiểm thử bàn giao trong repo cho Máy 1**:
  - Báo cáo, bảng findings, hướng dẫn chạy local và các probe độc lập nằm tại `docs/lanes/fe/campaign-10/` (`REPORT-10.md`, `FINDINGS-10.json`, `RUN-LOCAL-M2.md`, `probes/`).
  - Kiểm thử hồi quy cố định nằm tại `apps/web/tests/unit/remediation-06-lifecycle.test.ts`, `apps/web/tests/e2e/fixture.spec.ts` và `apps/web/tests/e2e/http-stub-offline.spec.ts`.
- **Bằng chứng xác minh trên Máy 2 (`retest-cycle1`)**:
  - Fast gates: `lint` `PASS`, `tsc --noEmit` `PASS`, Vitest `39/39` (`6/6`) `PASS`, `next build` `11/11` tuyến `PASS` (`0` chuỗi `127.0.0.1:8000` trong static bundle).
  - Browser & A11y: Playwright `fixture_e2e` `5/5`, `http_stub_offline_e2e` `12/12`, probe đối kháng `11/11`, audit người học `268/268` trạng thái DOM và `148/148` lượt quét `axe-core` WCAG 2.1 AA (`0` vi phạm).
  - Loopback BE thật (`real local HTTP+worker with fixture examiner`): FastAPI + SQLite outbox worker liên tục qua rewrite `/api/v1/*` đạt Journeys 1–6 + `20/20` vòng lặp ổn định (`0` dòng SQLite bị hủy/quá cỡ, giữ nguyên `\r\n` + Unicode NFD/emoji và điểm gốc sau khiếu nại `201`).

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Không dùng `core.autocrlf=true` khi clone, apply hoặc xuất patch FE trên Windows (làm sai byte LF/CRLF của 30 fixture `examples.lock.json`); luôn truyền `-c core.autocrlf=false`.
- Không fallback về `answerText` chụp trước `await` khi đọc `.txt` bị hủy/lỗi, không giữ `preHydrationEditRef` để chuyển nháp `guest -> user`, và không tăng `submitGeneration` trước bước kiểm tra single-flight.
- Không dùng `grid-template-columns: 1fr` thiếu `minmax(0, 1fr)`, bỏ quên reset `fieldset { min-inline-size: 0 }` hoặc bỏ sót `table caption` trong `@container (max-width: 36rem)` (gây tràn ngang tại `320px` + `200%` zoom).
- Không tái áp `fe-v1`/`fe-v2` patch lên nhánh đã chứa chúng; không dùng SQLite loopback để tuyên bố đạt concurrency PostgreSQL 16.

## 4. Bước tiếp theo ngay lập tức
1. Trên Máy 1, pull nhánh `origin/overnight/fe` với `-c core.autocrlf=false` và đọc `docs/lanes/fe/HANDOFF.md` cùng `docs/lanes/fe/campaign-10/` (`REPORT-10.md`, `FINDINGS-10.json`, `RUN-LOCAL-M2.md`).
2. Cho Codex nghiệm thu độc lập toàn bộ diff từ `de5823f091deb5ad6ffd92f0f0aee21b590334aa`, chạy lại các cổng chất lượng và bộ hồi quy đối chứng với nhánh BE bất biến `5612d57169c0f65871a35ed79d80968bd81824f3`.
3. Chỉ quyết định merge hoặc mở giai đoạn BE/`sw-api-v2` sau khi có kết luận nghiệm thu độc lập từ Codex trên Máy 1.

## 5. Bug / Cảnh báo tồn đọng
- **Lỗi FE chặn phát hành**: `0` lỗi P0/P1/P2 mở (`FE-06-01`, `FE-06-02`, `QA-03-ZOOM-01` đều `FIXED_RETESTED`; 4 ghi chú P3 nhỏ không chặn release được lưu trong `docs/lanes/fe/campaign-10/FINDINGS-10.json`).
- **Giới hạn kiểm chứng bắt buộc giữ nguyên**: `POSTGRES_CONCURRENCY=BLOCKED / NOT_TESTED` (`BE-008`/`BE-010` cần PostgreSQL 16 DSN riêng), `LIVE_PROVIDER=NOT_TESTED` (`0` cloud API key, không chạm `ws.itupd.io.vn`), `IELTS_ACCURACY=not_measured`, `DEPLOY=NOT_TESTED`.
- **Phụ thuộc BE / `sw-api-v2` (`BE-OUTBOX-01..05`)**: chấm live Writing Task 1 (`writing.task1.scoring`), chấm live Speaking + vault BYOK Azure (`speaking.assessment`), hiệu chuẩn `Mock` (`calibrated`), `UserSummary.role` / `/api/v1/admin/providers` (`INT-004`, hiện `503`), và API lịch sử/xuất/xóa tài khoản phía server.
- **Dữ liệu & thiết bị**: toàn bộ dữ liệu kiểm thử là giả lập (`synthetic_input; not an accuracy measurement`); micro vật lý, Safari/Firefox và screen reader hệ điều hành (NVDA/VoiceOver) là `NOT_TESTED`.
