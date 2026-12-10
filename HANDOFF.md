# HANDOFF.md

## 1. Mục tiêu hiện tại

Bàn giao ứng viên INT-25F cục bộ trên commit ghép `e57d1180bd0b98818d86b41696114b5599a068d5`. Kết quả nghiệm thu từ clone sạch của ứng viên nằm trong gói INT-25F bên ngoài Git.

## 2. Vừa hoàn thành & Quyết định thiết kế

- Compose loopback full stack có migration một lần, mạng BE nội bộ và volume media chung. Hai image ứng dụng lấy revision từ checkout và pin runtime.
- Chart OCR chạy tại API và Worker dưới user ứng dụng. Nhãn trục mơ hồ hoặc có độ tin cậy thấp chỉ được chấp nhận khi lần đọc lại vùng ảnh khớp với trục đã xác lập. Mọi xác nhận điểm vẫn cần nhãn, dữ kiện và hình học nguồn.
- Tăng tương phản chữ active và focus của điều hướng mobile Dark Mode. Giữ API V1/V2 và chính sách staging.
- Câu commit ứng viên `git commit -m "fix(int): make LumiBand reproducible and verify private charts"`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)

- Dùng công thức Docker không đóng gói OCR hoặc đặt model không đọc được với user runtime.
- Suy dữ kiện từ tên ảnh hoặc nhận dạng vùng trục có nhiễu. Gán band khi thiếu bằng chứng hình ảnh.

## 4. Bước tiếp theo ngay lập tức

Xem `infrastructure/FULLSTACK.md` và báo cáo INT-25F để đối chiếu bộ bằng chứng trước quyết định push. Giữ kiểm tra độc lập theo quy tắc checkpoint.

## 5. Bug / Cảnh báo tồn đọng

- GET media hiện trả metadata theo quyền sở hữu. Phát lại bản thu lịch sử cần route được phê duyệt trong hợp đồng BE.
- Chế độ AI mô phỏng trên staging cần phương án đã phê duyệt phù hợp guard hiện hành. Provider thật và độ chính xác IELTS chưa được đo.
