# CLAUDE.md: Zalo Grader

Ứng dụng chạy trên máy cá nhân, giúp giáo viên tiếng Anh chấm bài học sinh (dưới 13 tuổi) gửi qua Zalo.
Giáo viên tự tải video hoặc ảnh từ Zalo về, kéo thả vào web app, rồi copy nhận xét hoặc ảnh đã sửa để dán lại vào Zalo.
**Gửi tin Zalo vẫn làm bằng tay** (xem phần "Đã cân nhắc và loại bỏ").

Ngôn ngữ giao tiếp với người dùng: **tiếng Việt**.

## Tính năng hiện có

1. **Chấm phát âm** (`/api/speaking`): nhận video hoặc audio.
   - ffmpeg tách âm thanh: mono, 16kHz, opus 24kbps (gửi audio rẻ hơn gửi video khoảng 8 lần).
   - Gemini trả về JSON: `transcript`, `ending_sounds[]`, `pronunciation[]`, `message`.
   - `message`: 5–6 câu tiếng Việt, xưng "cô" và gọi "con". Tập trung vào phát âm và các từ quan trọng bị thiếu âm cuối. **Không chấm điểm.**
   - Video chỉ có giọng học sinh. Mỗi video dưới 20 giây. Khoảng 30 bài mỗi ngày.
   - "Nội dung bài nói" là tuỳ chọn, gửi kèm để Gemini tham khảo.
2. **Chấm ngữ pháp qua ảnh** (`/api/grammar`):
   - Ảnh được xoay theo EXIF, thu nhỏ còn 1600px và lưu JPEG. Ảnh này dùng cho cả Gemini lẫn canvas, nên toạ độ khung luôn khớp.
   - **Không có đáp án sẵn.** Gemini tự đọc đề, tự giải, rồi trả về `corrections[]`, mỗi mục gồm `box_2d` ([ymin, xmin, ymax, xmax], thang 0–1000), `wrong`, `correct`, `reason`.
   - Frontend vẽ **khung chữ nhật đỏ** quanh lỗi và **chữ đỏ ghi đáp án** bên cạnh, trên canvas. Thứ tự ưu tiên vị trí chữ: bên phải, bên trái, phía trên.
   - Giáo viên có thể bỏ chọn lỗi Gemini đánh dấu nhầm hoặc sửa đáp án, ảnh vẽ lại ngay. Sau đó Copy ảnh (clipboard PNG) hoặc Tải ảnh.
3. **Không lưu lịch sử, không cơ sở dữ liệu.** Ứng dụng không giữ trạng thái.

## Kiến trúc

```
app/main.py        FastAPI; semaphore MAX_CONCURRENCY (mặc định 2); phục vụ static
app/gemini.py      generate_json(): structured output (pydantic schema), retry 429/5xx, MOCK_GEMINI
app/speaking.py    extract_audio() + grade() + SpeakingResult
app/grammar.py     prepare_image() + _clean() kẹp toạ độ box + GrammarResult; hỗ trợ HEIC
app/prompts.py     TẤT CẢ prompt và cách xưng hô (sửa ở đây để đổi giọng văn)
app/static/index.html  vanilla JS: hàng đợi phía client (2 file cùng lúc), card kết quả, canvas draw()
tests/smoke_test.py    kiểm tra endpoint ở chế độ MOCK (không cần API key)
```

Stack: Python 3.12, FastAPI, google-genai SDK, Pillow (+pillow-heif), ffmpeg, Docker.
Gemini: **gói miễn phí** của AI Studio, model đặt qua `GEMINI_MODEL` (mặc định `gemini-flash-latest`).

## Chạy

```bash
# Docker (cách chính, dùng được trên mọi hệ điều hành)
cp .env.example .env   # điền GEMINI_API_KEY
docker compose up -d --build     # http://localhost:8000

# Dev không dùng Docker (máy cần có ffmpeg)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
MOCK_GEMINI=1 uvicorn app.main:app --reload    # chế độ giả lập, không cần key

# Smoke test (MOCK, cần ffmpeg): pip install -r requirements-dev.txt
python tests/smoke_test.py
```

## Trạng thái

- [x] Toàn bộ flow chạy đúng ở chế độ MOCK: đã test API bằng curl và chụp giao diện bằng Playwright.
- [x] Schema pydantic đã được kiểm tra là hợp lệ với `types.GenerateContentConfig`.
- [ ] **CHƯA test với Gemini thật** (lúc viết code không có API key). Việc đầu tiên cần làm:
  - Chạy với 3–5 video và ảnh thật.
  - Kiểm tra `message` có đúng 5–6 câu, xưng hô đúng, không bịa lỗi.
  - Kiểm tra `box_2d` có khoanh đúng chữ viết tay không (độ lệch, khung quá to hay quá nhỏ).
  - Kiểm tra tên model `gemini-flash-latest` còn hợp lệ không.

## Việc tiếp theo có thể làm

- Tinh chỉnh `prompts.py` dựa trên kết quả thật.
- Nếu khung lỗi bị lệch, thử các cách: tăng `MAX_SIDE` trong grammar.py, đổi sang model Pro cho bài ngữ pháp, hoặc yêu cầu Gemini khoanh cả cụm từ.
- Cho phép giáo viên tự vẽ thêm khung hoặc kéo dịch khung trên canvas.
- Chấm nhiều ảnh (nhiều trang) của cùng một học sinh trong một request.
- Tuỳ chọn, giai đoạn sau: Cloudflare Tunnel hoặc Access để dùng trên điện thoại. Khi đó cần HTTPS thì clipboard ảnh mới hoạt động.

## Đã cân nhắc và loại bỏ (đừng đề xuất lại nếu không có lý do mới)

- **Gửi video thẳng cho Claude API:** Claude không nhận audio hay video; chuyển giọng nói thành chữ sẽ làm mất lỗi phát âm. Vì vậy chọn Gemini, vì Gemini nghe được audio.
- **Zalo OA API:** cần OA đã xác thực (giấy phép kinh doanh) và gói Tăng trưởng (khoảng 2,5 triệu/năm). Người dùng là cá nhân nên chưa dùng.
- **Tự động gửi tin trên Zalo Web bằng Selenium/Playwright:** dễ hỏng, có nguy cơ khóa tài khoản và gửi nhầm học sinh. Người dùng đã chọn gửi tay.
- **Điều khiển gemini.google.com bằng Playwright:** vi phạm điều khoản và dễ bị chặn. Dùng Gemini API miễn phí thay thế.
- **Chạy trên Cloudflare Workers:** gói miễn phí chỉ cho dùng trình duyệt 10 phút/ngày, gói 5 USD thì chi phí cho trình duyệt chạy 24/7 cao, và Workers không chạy được ffmpeg. Vì vậy chọn chạy trên máy cá nhân bằng Docker.
- **Azure Pronunciation Assessment:** chấm được đến từng âm vị nhưng phức tạp hơn và có báo cáo chấm sai với giọng trẻ em. Chọn Gemini cho đơn giản. Có thể xem lại nếu cần chấm điểm định lượng.

## Lưu ý

- Gói Gemini miễn phí dùng dữ liệu gửi lên để cải thiện sản phẩm, trong đó có giọng nói của trẻ em. Đã ghi lưu ý trong README.
- `navigator.clipboard.write` (copy ảnh) chỉ chạy trên `localhost` hoặc HTTPS.
- Phần giao diện và prompt đều dùng tiếng Việt. Giữ nguyên tiếng Việt khi sửa.
