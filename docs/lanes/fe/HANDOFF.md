# HANDOFF — Frontend Lane (`overnight/fe` — v2 `CHECKPOINT_WIP`)

## 1. Mục tiêu hiện tại
Lưu tiến độ (`CHECKPOINT_WIP`, **không phải nghiệm thu**) gói FE v2 lên `overnight/fe` từ base `66b1d0ed8f54ddd0c28c9f137d048405121de398` bằng bản vá tích lũy `fe-v2.patch` (`D:\Code Web\sw-fix-05-20261207-2030\bundle-v2-05r\`, SHA-256 `d331ee77bec2c8bdc9535623b688abf5dd771da5dd4f70725244e3f396b28c3c`), giữ nguyên verdict kỹ thuật `FE_LOCAL_COMMIT=NEEDS_FIX` từ kiểm toán vòng 06 (`D:\Code Web\sw-audit-06-20261207\`). SHA commit mới ghi tại biên nhận ngoài repo, không tự tham chiếu trong file này.

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Trạng thái kỹ thuật v2 (vòng 06, nguồn `D:\Code Web\sw-audit-06-20261207\evidence\fe\reviewer-result.md`)**:
  - Giữ nguyên hợp đồng `sw-api-v1` (`openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`, `examples.lock.json` 30/30) và kế thừa các sửa v1 + `FE-04B-01/02/03` (`DraftFileReadCoordinator`, `authEpoch` theo từng request, single-flight theo `(scope, intentHash)`).
  - Đã `PASS` ở vòng 06 (fixture/stub loopback): `npm ci --offline`, `lint`, `typecheck`, `build` (0 chuỗi `127.0.0.1:8000` trong static assets), Vitest `33/33`, Chromium fixture `5/5`, 3 probe 05R (`6/6`, gồm `FE-04B-01/02/03`).
  - **Bộ HTTP stub vòng 06**: **9 đạt / 1 lỗi** (tại ca nạp `.txt` sau reload, `playwright-http-stub.log`, exit 1); chạy riêng ca lỗi đạt `1/1` (`playwright-http-stub-focused.log`) **không xóa kết quả lỗi của lần chạy đầu**.
- **Tích hợp & BE đối chứng**:
  - BE v2 (`overnight/be`): `BE_LOCAL_COMMIT=RECOMMEND` chỉ cho Writing Task 2 Daily local fixture (vòng 06: `108 pass, 0 fail, 5 PG skip`; `BE-008`/`BE-010` chưa kiểm chứng PG runtime; `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=not_measured`, `DEPLOY=NOT_TESTED`).
  - Tích hợp vòng 06 (`D:\Code Web\sw-audit-06-20261207\evidence\integration\`): Chromium `19/19` (`browser-live-results.json`), learner `24/24` (`learner-retest-results.json`) trên SQLite + fixture. Ma trận 75 lượt mới và báo cáo tổng hợp vòng 06 còn thiếu (`75/75` thuộc vòng `05R`, không tính cho vòng 06).
- **Lệnh commit checkpoint WIP**: `git commit -m "wip(fe): checkpoint Writing v2; FE-06-01 and FE-06-02 remain open"`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Không coi lượt chạy lại riêng lẻ `1/1` là đủ để xóa kết quả `9 pass / 1 fail` của bộ HTTP stub hoặc tuyên bố đạt gate.
- Không clone/apply/xuất patch FE trên Windows với `core.autocrlf=true` (làm đổi LF sang CRLF và sai SHA-256 30 fixture `sw-api-v1-examples`); luôn dùng `-c core.autocrlf=false`.
- Không khóa single-flight theo `DraftScope` bỏ qua `intentHash`, không gọi `AbortController.abort()` khi logout làm gãy kiểm chứng `401` trễ, và không xóa trắng `csrf_token` sau khi `login()` nhận token mới.
- Không áp lại `fe-v2.patch` lên commit đã chứa nó; không tạo root `HANDOFF.md` ở nhánh FE (thuộc lane BE); không upload thư mục bằng chứng `D:\Code Web\sw-audit-06-20261207\`.

## 4. Bước tiếp theo ngay lập tức
1. **Tuần sau khi quay lại**: checkout từ nhánh `overnight/fe` đã push (KHÔNG áp lại `fe-v2.patch`), đọc file handoff này, giữ nhánh BE v2 (`overnight/be`) làm đối chứng.
2. Mở điểm bắt đầu `apps/web/src/components/WritingDesk.tsx`:
   - **Sửa `FE-06-01` (P1) trước**: chặn đường `Submit` chụp `answerText` trước `await` rồi vẫn gửi POST khi đọc tệp bị `Clear` vô hiệu (`WritingDesk.tsx:907,909,1711`); phải đảm bảo `0` POST sau `Clear`.
   - **Sửa `FE-06-02` (P2) tiếp theo**: xử lý chọn `.txt` lúc reload trước khi `/api/v1/auth/me` hoàn tất (`WritingDesk.tsx:576,582,813,825,1583`) sao cho tệp được nạp đúng tài khoản hoặc khóa chọn tệp kèm giải thích rõ đến khi auth sẵn sàng.
3. Chạy lại hai probe vòng 06 (`evidence/fe/probe06-extra.cjs`, `evidence/fe/probe06-hydration.cjs` trong `D:\Code Web\sw-audit-06-20261207\`) và toàn bộ bộ Playwright HTTP stub (10/10), sau đó mới chạy lại tích hợp và ma trận 75 lượt mới.

## 5. Bug / Cảnh báo tồn đọng
- **`FE-06-01` (P1 — MỞ, chặn `FE_LOCAL_COMMIT`)** tại `apps/web/src/components/WritingDesk.tsx:907,909,1711`:
  - **Tái hiện**: có nháp sẵn, chọn `.txt` và giữ `File.arrayBuffer`, nhấn `Submit` rồi nhấn `Clear` trước lúc POST, sau đó nhả tệp.
  - **Hiện tại / Mong đợi**: editor rỗng nhưng vẫn gửi `1` POST chứa nháp đã xóa; **phải là `0` POST**.
  - **Probe**: `D:\Code Web\sw-audit-06-20261207\evidence\fe\probe06-extra.cjs` (exit 1).
- **`FE-06-02` (P2 — MỞ, chặn `FE_LOCAL_COMMIT`)** tại `apps/web/src/components/WritingDesk.tsx:576,582,813,825,1583`:
  - **Tái hiện**: reload, trì hoãn `auth/me`, chọn `.txt` trước khi xác định tài khoản (giữ `File.arrayBuffer`), để auth hydrate xong rồi nhả tệp.
  - **Hiện tại / Mong đợi**: tệp mất im lặng (editor rỗng, draft không lưu tệp); **phải nạp đúng tài khoản hoặc khóa chọn tệp có giải thích đến khi sẵn sàng**.
  - **Probe**: `D:\Code Web\sw-audit-06-20261207\evidence\fe\probe06-hydration.cjs` (exit 1).
- **Cảnh báo khác**: `FE_LOCAL_COMMIT=NEEDS_FIX`; dữ liệu kiểm thử là giả lập (`synthetic_input; not an accuracy measurement`); `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=not_measured`, `DEPLOY=NOT_TESTED`; không merge `main` và không deploy.
