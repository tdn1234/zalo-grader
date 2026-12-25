# Ghi chú phát hành

Cách đánh số: `MAJOR.MINOR.PATCH`. Thêm tính năng thì tăng số giữa (1.1.0), chỉ sửa lỗi thì tăng số cuối (1.0.1).
Mỗi lần lên bản: sửa file `VERSION` và thêm mục mới **lên đầu** file này. App hiện số version ở đầu trang, bấm vào để xem file này.

## 1.5.0 (25/12/2026)

- Bài **trắc nghiệm**: khung chữ nhật đỏ giờ khoanh vào **đáp án đúng** in trên đề, kể cả khi học sinh chọn sai (trước đây khoanh vào lựa chọn sai của học sinh). Không ghi thêm chữ đỏ đáp án bên cạnh cho gọn ảnh.
- Áp dụng cho mọi dạng có lựa chọn in sẵn: A/B/C/D, khoanh hoặc gạch chân từ đúng, chọn từ trong ngoặc.
- Các lựa chọn in quá sát nhau thì vẫn dùng mũi tên chỉ vào đáp án đúng như trước.
- Danh sách lỗi bên phải không đổi: "Câu 3: A → C" hoặc "Chưa chọn → C".
- Bài đã chấm trước đây vẫn hiện như cũ. Prompt mới chưa thử với Gemini thật.

## 1.4.0 (25/12/2026)

- Mục **Lịch sử chấm** hiện dung lượng cache: số bài, dung lượng (ảnh bài làm + kết quả) và kích thước file dữ liệu.
- Nút **🗑 Xoá cache**: xoá toàn bộ kết quả đã lưu (lịch sử, ảnh bài làm) rồi thu nhỏ file dữ liệu. Đáp án của lớp và số liệu thống kê vẫn giữ. Không xoá được khi đang chấm bài.
- Kết quả chấm giờ chỉ giữ **3 ngày** (trước là 30 ngày). Máy đã có file `.env` thì sửa `RETENTION_DAYS=3`.
- Bài bỏ qua hoặc file cũ trong thư mục theo dõi không còn bị hiện lại như bài mới sau khi hết hạn lưu.

## 1.3.0 (25/12/2026)

- Các câu sát nhau, chữ đỏ đáp án phải dời ra xa và có mũi tên: ghi thêm **số câu** trước đáp án (ví dụ "3. goes") để biết sửa câu nào. Chữ đáp án nằm ngay cạnh lỗi thì giữ nguyên.
- AI trả thêm số câu của mỗi lỗi, lấy theo đề ("Question 3", "Câu 3" hoặc số ở đầu câu). Danh sách lỗi bên phải ghi "Câu 3:".
- Prompt mới chưa thử với Gemini thật.

## 1.2.0 (24/12/2026)

- Câu **trắc nghiệm học sinh chưa chọn**: AI khoanh vào lựa chọn đúng in trên đề (kèm chữ đỏ ghi đáp án). Danh sách lỗi ghi "Chưa chọn → đáp án".
- Các lựa chọn in quá sát nhau: không khoanh khung (dễ trùm sang lựa chọn bên cạnh) mà vẽ **mũi tên đỏ** từ chữ đáp án chỉ vào lựa chọn đúng.
- Sửa: hai câu trắc nghiệm bỏ trống cùng hàng, cùng đáp án không còn bị gộp thành một khung.
- Prompt mới chưa thử với Gemini thật.

## 1.1.0 (24/12/2026)

- Nhận file **PDF** (kéo thả hoặc chọn file): mỗi trang thành một bài ảnh riêng ("tên - trang 2.jpg"), chấm ngữ pháp như ảnh chụp. Tối đa 10 trang mỗi file. PDF hỏng hoặc có mật khẩu thì báo lỗi.
- Thư mục theo dõi chưa nhận PDF.

## 1.0.0 (24/12/2026)

- Ô "Chọn" trên từng card ảnh có lỗi và nút "☑ Copy ảnh đã chọn", đặt cạnh nút "Copy tất cả ảnh có lỗi" (ở thanh công cụ và cuối trang).
- Banner cam "Đang dùng model trả phí" ở đầu vùng chấm bài: hiện khi chọn AI trả phí, hoặc khi Gemini đã hết lượt miễn phí và chuyển sang key trả phí. Có ghi số bài trả phí hôm nay.
- Lớp và tên học sinh trên card kéo thả chỉ để xem, chỉ đổi được ở thanh trên cùng. Mọi card kéo thả đổi theo.
- Tag "miễn phí" / "💰 trả phí" trên card to và nổi bật hơn.
- Hiện số version ở đầu trang, bấm vào để xem ghi chú phát hành.

## Trước 1.0.0 (11/12 – 22/12/2026)

- **22/12**: âm báo khi chấm xong hoặc có bài lỗi; chấm tròn màu trạng thái trên icon của tab; copy nhiều ảnh trên Windows.
- **21/12**: nút "Copy tất cả ảnh có lỗi" (dán một lần vào Zalo ra nhiều ảnh rời).
- **19/12**: tự thử lại khi lỗi tạm thời; tick "Lưu vào đáp án" trước khi chấm; hỏi lại khi tải lại trang mà còn bài đang chấm.
- **18/12**: lựa chọn AI "Gemini (chỉ trả phí, nhanh)".
- **16/12**: bắt buộc chọn tên học sinh (hoặc "Không tên"); lưu kết quả chấm vào đáp án của lớp; thống kê theo lớp, học sinh, tháng; video chấm bằng Alibaba (lỗi thì chuyển sang Gemini); ghi rõ model và miễn phí / trả phí trên card và lịch sử.
- **13/12**: Gemini trả phí dự phòng khi hết lượt miễn phí; ngữ pháp bỏ lỗi oan, gộp lỗi lặp lại, vẽ đường nối cho bài nối; mũi tên khi các lỗi sát nhau; thanh lớp dính khi cuộn; đáp án tự lưu và hoàn tác.
- **12/12**: quản lý lớp và học sinh (lưu trong `lop-hoc/classes.json`), gợi ý tên, nút "Bắt đầu chấm", ghi tên lên ảnh; ảnh không có lỗi; Alibaba Qwen và trang thống kê; xoay vòng nhiều model Gemini; thư mục theo dõi; đáp án theo lớp, lưu kết quả 30 ngày và lịch sử.
- **11/12**: bản đầu tiên: chấm phát âm qua video và chấm ngữ pháp qua ảnh bằng Gemini.
