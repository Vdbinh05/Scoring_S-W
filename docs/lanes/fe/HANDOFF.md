# HANDOFF: Frontend Lane (`overnight/fe` - Campaign 14 Modern Focus Lab Checkpoint)

## 1. Mục tiêu hiện tại
- Chốt checkpoint tái thiết kế toàn diện giao diện Frontend IELTS AI Lab (`apps/web`) dành cho người học Gen Z Việt Nam theo hướng **Concept B - Modern Focus Lab** (`DESIGN.md`), thay thế hoàn toàn giao diện khung dây 3 màu cũ của bản `aba17999938f9934fa8b73261cc50c6c9c661c7b`.
- **Trạng thái hợp đồng hiện tại**: Đang khóa và tuân thủ 100% **`sw-api-v1`** (`packages/contracts/openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`, `examples.lock.json` `30/30`), chưa nâng cấp sang BE v2 và chưa triển khai Custom Practice.
- Bảo toàn 100% bất biến nghiệp vụ và vòng đời đã kiểm chứng (`FE-11B-01` `R01-R10`, `FE-06-01`, `FE-06-02`, `FE-04B-01..03`, chống BOLA, BYOK write-only) và khắc phục `FE-OUTBOX-12-01` (`64 KiB` / `65,536 bytes`).

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Hệ thống thiết kế Modern Focus Lab (`globals.css`, `layout.tsx`, `StudioIcons.tsx`)**:
  - Tự host cặp font tiếng Việt + học thuật qua `next/font/google`: `Be Vietnam Pro` (`400/500/600/700`, UI song ngữ VI/EN) kết hợp `Source Serif 4` (`400/600`, đề bài và bài luận `lang="en"`, bề rộng đọc `<= 68ch`); `0` gói thư viện runtime mới (`package.json` giữ nguyên).
  - Bảng màu ngữ nghĩa hai chế độ độc lập không đảo màu cơ học: Sáng (`Alabaster & Cotton Parchment` `#F5F5F2` / `#FFFFFF` / `#FCFBF8`, nhấn `#0F524B`) và Tối (`Deep Cedar-Charcoal Studio` `#111615` / `#171E1D` / `#1E2725`, nhấn `#2EA897`).
- **Tái thiết kế trọn bộ 8 tuyến theo nguyên lý Operate vs Read**:
  - `AppShell.tsx` & `page.tsx`: Rail trái thích ứng `240px <-> 60px` (tự thu gọn `60px` trên Writing/Speaking), thanh mobile `52px` + `<dialog>` có màn mờ `backdrop` và nút đóng; trang Tổng quan ưu tiên vùng **Tiếp tục bài đang viết** (`FE-11B-01` Task 1 & Task 2) ngay trên màn hình đầu.
  - `WritingDesk.tsx` & `speaking/page.tsx`: Bàn viết 2 cột (Prompt Folio không cắt dòng + tờ giấy viết chủ đạo, thanh segmented 1 hàng, bộ đếm từ/đồng hồ duy nhất); phòng Speaking tách Cue Card Part 2 + đồng hồ chuẩn bị 60s/sổ nháp với buồng thu trung thực (không sóng âm giả, giữ `P = null` khi chưa nối Azure Speech).
  - `AssessmentCritiqueSheet.tsx`, `DisputeDialog.tsx`, `bank/page.tsx`, `mock/page.tsx`, `settings/page.tsx`, `admin/page.tsx`, `i18n.ts`: Phiếu nhận xét 5 bước ưu tiên **Điểm bạn đã làm tốt**, tô sáng trích dẫn `<mark>` 2 mức giữ nguyên 100% vị trí Unicode/CRLF; chuẩn hóa thông báo `422 payload_too_large` đúng ngưỡng BE `64 KiB (65,536 bytes)` (`FE-OUTBOX-12-01`).
- **Bằng chứng kiểm chứng trên đúng snapshot 19 tệp này**:
  - `lint` `PASS`, `typecheck` `PASS`, Vitest `49/49` `PASS` (`7/7` tệp), `next build` `11/11` tuyến tĩnh `PASS` (`0` rò rỉ `127.0.0.1:8000`).
  - Playwright `fixture_e2e` `5/5` `PASS`; `http_stub_offline_e2e` `22/22` `PASS` (`10/10` `FE-11B-01` `R01-R10` + `12/12` race/auth/offline); Responsive & WCAG 2.2 AA `194/194` `scrollWidth <= innerWidth` (gồm `320x720 @ 200%`), `0/34` lỗi `axe-core`; Loopback BE `5612d571` (`44100 -> 44180`, SQLite + worker) `13/13` `PASS`; Phê bình thị giác nội bộ 2 vòng (`VISUAL-REVIEW-14.md`) `PASS`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Cấm quay lại quy tắc khung dây F0 cũ (`border-radius: 0 !important`, khóa 3 màu, đảo màu tối cơ học, in mã kỹ thuật `code points [x, y]` / `[snake_case]` ra giao diện học viên) hoặc rơi sang AI SaaS slop (gradient tím, sao `✦`, sóng âm giả, streak/XP giả).
- Cấm để `.table-wrapper` (`overflow-x: auto`) thiếu `position: relative`: các thẻ `.sr-only` (`position: absolute`) trong ô bảng sẽ làm phình `documentElement.scrollWidth` ở mức phóng chữ `320px @ 200%`.
- Cấm dùng `core.autocrlf=true`, để sót `.next*`/`next-env.d.ts`/`tsconfig.tsbuildinfo`, hoặc sửa `tsconfig.json` trong commit.

## 4. Bước tiếp theo ngay lập tức
1. **Tích hợp BE v2**: Đối chiếu và đồng bộ hợp đồng API v2 mới (OpenAPI + lock + client types) sau khi nhánh BE v2 được nghiệm thu độc lập.
2. **Triển khai Custom Practice**: Xây dựng luồng tạo đề luyện tập tự chọn (Custom Practice) trên nền hệ thống thiết kế `Modern Focus Lab` (`DESIGN.md`) mà không phá vỡ bất biến `FE-11B-01` và `FE-06-01/02`.
3. Lệnh kiểm chứng nhanh trong `apps/web` trước mọi thay đổi tiếp theo:
   - `npm.cmd run lint` ; `npm.cmd run typecheck` ; `npm.cmd test` ; `npm.cmd run build`

## 5. Bug / Cảnh báo tồn đọng
- **P3 không chặn (`PERF-CLS-OVERVIEW-01`)**: Trên tuyến `/` ở chế độ fixture, chuyển tiếp client từ khung khôi phục phiên sang bảng đã đăng nhập đo được `CLS = 0.11852` (các tuyến học tập chính `/speaking` `0.00018`, `/settings` `0.00148`, `/bank` `0.00163`, `/writing/task2` `0.02973` đều rất thấp).
- **Trạng thái tích hợp BE v2 & Custom Practice**: Chưa bắt đầu (`FE_V2_INTEGRATION=NOT_STARTED`, `CUSTOM_PRACTICE=NOT_STARTED`; hiện chỉ tương thích `sw-api-v1`).
- **Giới hạn phạm vi kiểm chứng giữ nguyên trung thực**: `POSTGRES_CONCURRENCY=NOT_TESTED` (SQLite loopback không thay thế PostgreSQL 16 row-locks); `LIVE_PROVIDER=NOT_TESTED` (`0` khóa API đám mây); `IELTS_ACCURACY=not_measured`; `GEN_Z_USER_RESEARCH=internal_critique_only`.
