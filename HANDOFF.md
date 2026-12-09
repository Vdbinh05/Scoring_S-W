# HANDOFF.md — Campaign 22R-F05 Backend

## 1. Mục tiêu hiện tại

Hoàn thiện chấm Academic Writing Task 1 từ ảnh riêng có bằng chứng nguồn, giữ wire C21 mặc định và profile Custom Practice của checkpoint 09. Base `c5a763738a28e991667352f194f907ff43bdd1be`.

## 2. Vừa hoàn thành & Quyết định thiết kế

- OCR CPU đọc ảnh cục bộ và đối chứng tọa độ cùng cấu trúc của bar chart một series, line graph một series hoặc bảng số. Worker chọn facts từ immutable prompt và asset snapshot. TA và overall giữ `null` theo từng attempt khi thiếu căn cứ.
- Revision `0008` lưu facts và vùng ảnh riêng với wire summary. Guard PostgreSQL bảo vệ nguồn chứng cứ đã lưu khi downgrade. V1 và V2 OpenAPI, lock, examples và generated types dùng nguyên pin của checkpoint 09.
- Runtime cần FFmpeg và Tesseract đã kiểm cùng English model pin. Thông tin chấm text, consent và quota theo gateway hiện có. Prompt OCR vẫn `UNAVAILABLE`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)

- Hash, JSON đúng cấu trúc và mock extractor từng cấp điểm cho ảnh trắng. Chỉ nhận facts từ pixel được kiểm và khớp đề.
- Chốt cả ảnh riêng ở mức incomplete bỏ lỡ ảnh rõ. OCR coi vạch trục ngắn là số và binary bỏ qua alpha cũng làm sai kết quả. Giữ kiểm tra độ tin cậy theo từng visual.

## 4. Bước tiếp theo ngay lập tức

Dùng manifest, test ledger, receipts và outbox F05 của run cô lập để đối chiếu. Câu commit theo phê duyệt là `git commit -m "fix(be): complete grounded custom writing visuals and preserve v2 compatibility"`. Bàn giao sang FE sau phê duyệt riêng của chủ dự án.

## 5. Bug / Cảnh báo tồn đọng

Ảnh nhiều series, pie, map, process, mixed và ảnh thiếu nhãn/căn cứ vẫn có thể chỉ nhận feedback partial. `OCR_AUTO=UNAVAILABLE`, `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=NOT_MEASURED`, `CALIBRATION=CLOSED`, `MOCK_LIVE=GATED`, `DEPLOY=NOT_TESTED`, `FE_V2_INTEGRATION=PENDING_FE_ACK`. Scope và kết quả cụ thể nằm ở `VISUAL-SUPPORT-MATRIX.md`.
