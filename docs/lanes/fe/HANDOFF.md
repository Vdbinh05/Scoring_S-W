# HANDOFF FE-24F-R

## 1. Mục tiêu hiện tại
Chốt LumiBand V2-first trên mốc FE cd00713 và backend e790551. FE-24F-R thay logo Mimi và nghiệm thu lại build live zJKvdm_bSSKZuWr4jvow5.

## 2. Vừa hoàn thành & Quyết định thiết kế
Giữ API V2 profile custom-practice-v1 và các consumer V1 độc lập. Logo mới chỉ thay nhãn hiệu và favicon. Exact-build browser PASS 18/18 qua hai lượt có cùng BUILD_ID, quota UX và composite mất phản hồi PASS. PostgreSQL/Worker đối chiếu submission, assessment, job, attempt và outbox. Bằng chứng và gói nguồn ở FE-24FR-RELEASE-CLOSURE.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
FE-24F đã mất listener và chặn restart. FE-24F-R lần đầu thoát 0xC0000409, chưa rõ điều kiện gốc. Giữ bằng chứng lượt gián đoạn và chỉ gộp các ca đã chạy trên đúng build. Worker prerender của fixture gặp OOM lúc chạy nhiều tiến trình. Giảm số worker build cục bộ và giữ ứng dụng nguyên cấu hình.

## 4. Bước tiếp theo ngay lập tức
Đối chiếu SHA remote trong biên bản Git. Câu commit là git commit -m "feat(web): adopt LumiBand native frontend with verified V2 integration and refreshed Mimi branding".

## 5. Bug / Cảnh báo tồn đọng
Phê duyệt visual của chủ dự án, phần cứng, provider thật và độ chính xác IELTS có cổng phát hành riêng. Production dùng HTTPS với backend V2. Xem kết luận về gián đoạn Next.js trong báo cáo runtime.
