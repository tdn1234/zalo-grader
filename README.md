# Chấm bài tiếng Anh (Gemini)

Ứng dụng chạy trên máy cá nhân, dùng để chấm bài học sinh gửi qua Zalo:

- **Video hoặc audio → chấm phát âm.** Ứng dụng tách âm thanh bằng ffmpeg rồi gửi cho Gemini. Kết quả là nhận xét 5–6 câu, xưng "cô" và gọi "con", có nhắc các từ quan trọng bị thiếu âm cuối.
- **Ảnh bài làm → chấm ngữ pháp.** Gemini đọc đề, tự giải và tìm lỗi. Ứng dụng khoanh đỏ chỗ sai và ghi đáp án màu đỏ bên cạnh.

Ứng dụng không chấm điểm và không lưu lịch sử. Bạn sao chép nhận xét hoặc ảnh đã sửa rồi tự dán vào Zalo.

## Chạy bằng Docker (Windows / Mac / Linux)

1. Cài Docker Desktop.
2. Tạo file cấu hình: `cp .env.example .env` (trên Windows thì tự sao chép rồi đổi tên). Mở file `.env` và điền `GEMINI_API_KEY`. Key miễn phí lấy tại https://aistudio.google.com/apikey.
3. Chạy:
   ```bash
   docker compose up -d --build
   ```
4. Mở trình duyệt vào http://localhost:8000

Lệnh dừng: `docker compose down`. Sau khi sửa code hoặc prompt, chạy lại `docker compose up -d --build`.

Nếu muốn thử giao diện mà chưa có key, đặt `MOCK_GEMINI=1` trong file `.env`.

## Cách dùng hằng ngày

1. Lưu video hoặc ảnh từ Zalo về máy. Nên đặt tên file theo tên học sinh, ví dụ `An_lop3.mp4`.
2. Kéo thả nhiều file vào trang cùng lúc. Ứng dụng chấm mỗi lần 2 bài.
3. **Bài phát âm:**
   - Nghe lại đoạn audio.
   - Xem dòng "Gemini nghe được" để kiểm tra Gemini có nghe nhầm không.
   - Sửa nhận xét nếu cần, rồi bấm **Copy nhận xét**.
4. **Bài ngữ pháp:**
   - Bỏ chọn những lỗi Gemini đánh dấu nhầm, hoặc sửa đáp án trong ô màu đỏ. Ảnh được vẽ lại ngay.
   - Bấm **Copy ảnh đã sửa** rồi dán vào Zalo bằng Ctrl+V, hoặc bấm **Tải ảnh**.
5. Mục "Nội dung bài nói" là tuỳ chọn. Dán câu mẫu của bài hôm nay vào đó thì Gemini chấm phát âm chính xác hơn.

## Tuỳ chỉnh

| Muốn đổi | Sửa ở đâu |
|---|---|
| Giọng văn, độ dài, cách xưng hô, tiêu chí chấm | `app/prompts.py` |
| Model Gemini, số bài chấm cùng lúc | `.env` |
| Màu, cỡ chữ, vị trí đáp án đỏ trên ảnh | hàm `draw()` trong `app/static/index.html` |
| Mở cho điện thoại trong cùng mạng wifi | `docker-compose.yml`: đổi thành `"8000:8000"` |

Nếu mở từ điện thoại qua địa chỉ `http://192.168.x.x`, trình duyệt có thể chặn nút "Copy ảnh" vì kết nối không phải HTTPS. Khi đó hãy dùng "Tải ảnh".

## Lưu ý

- **Quyền riêng tư:** ở gói Gemini miễn phí, Google dùng dữ liệu gửi lên để cải thiện sản phẩm, trong đó có giọng nói và bài làm của trẻ em. Muốn tránh điều này thì gắn tài khoản thanh toán cho project trong AI Studio để chuyển sang gói trả phí.
- **Cần kiểm tra lại trước khi gửi:** Gemini có thể nghe nhầm giọng trẻ em, và vị trí khung đỏ trên chữ viết tay đôi khi bị lệch.
- **Giới hạn gói miễn phí:** khoảng 30 bài mỗi ngày, mỗi video dưới 20 giây, là dư sức. Nếu gặp lỗi "vượt giới hạn", hãy đợi khoảng một phút rồi bấm **Chấm lại**.

## Cấu trúc

```
app/main.py        API FastAPI: /api/speaking, /api/grammar
app/speaking.py    tách audio bằng ffmpeg rồi gọi Gemini (phát âm)
app/grammar.py     chuẩn hoá ảnh (xoay theo EXIF, thu nhỏ) rồi gọi Gemini (khung lỗi)
app/gemini.py      gọi Gemini với đầu ra JSON, tự thử lại khi gặp lỗi 429/503
app/prompts.py     prompt (sửa file này để đổi cách nhận xét)
app/static/        giao diện, vẽ khung đỏ trên canvas
```
