# CLAUDE.md: Zalo Grader

Ứng dụng chạy trên máy cá nhân, giúp giáo viên tiếng Anh chấm bài học sinh (dưới 13 tuổi) gửi qua Zalo.
Giáo viên tự tải video hoặc ảnh từ Zalo về, kéo thả vào web app, rồi copy nhận xét hoặc ảnh đã sửa để dán lại vào Zalo.
**Gửi tin Zalo vẫn làm bằng tay** (xem phần "Đã cân nhắc và loại bỏ").

Ngôn ngữ giao tiếp với người dùng: **tiếng Việt**.

## Quy trình làm việc (BẮT BUỘC)

- **Thảo luận và lập kế hoạch trước, chưa code ngay.** Khi nhận yêu cầu mới (tính năng, sửa lỗi, refactor), trước hết hãy:
  1. Đặt câu hỏi để làm rõ yêu cầu, phạm vi và các điểm còn mơ hồ.
  2. Đưa ra kế hoạch ngắn gọn: các bước, file sẽ sửa, phương án đề xuất (kèm lý do).
  3. **Chờ người dùng xác nhận** rồi mới bắt đầu implement.
- Chỉ bỏ qua bước xác nhận khi người dùng nói rõ là cứ làm luôn.

## Tính năng hiện có

1. **Chấm phát âm** (`/api/speaking`): nhận video hoặc audio.
   - ffmpeg tách âm thanh: mono, 16kHz, opus 24kbps (gửi audio rẻ hơn gửi video khoảng 8 lần).
   - Gemini trả về JSON: `transcript`, `ending_sounds[]`, `pronunciation[]`, `message`.
   - `message`: tiếng Việt, gọi "con". Dòng 1 nhận xét chung (tốc độ, độ rõ), mỗi dòng sau là `Từ "x": cách sửa` (tối đa 5). Không khen hay động viên chung chung, không emoji. **Không chấm điểm.**
   - Video chỉ có giọng học sinh. Mỗi video dưới 20 giây. Khoảng 30 bài mỗi ngày.
2. **Chấm ngữ pháp qua ảnh** (`/api/grammar`):
   - Ảnh được xoay theo EXIF, thu nhỏ còn 1600px và lưu JPEG. Ảnh này dùng cho cả Gemini lẫn canvas, nên toạ độ khung luôn khớp.
   - **Không có đáp án sẵn.** Gemini tự đọc đề, tự giải, rồi trả về `corrections[]`, mỗi mục gồm `box_2d` ([ymin, xmin, ymax, xmax], thang 0–1000), `wrong`, `correct`, `reason`.
   - Frontend vẽ **khung chữ nhật đỏ** quanh lỗi và **chữ đỏ ghi đáp án** bên cạnh, trên canvas. Thứ tự ưu tiên vị trí chữ: bên phải, bên trái, phía trên.
   - Giáo viên có thể bỏ chọn lỗi Gemini đánh dấu nhầm hoặc sửa đáp án, ảnh vẽ lại ngay. Sau đó Copy ảnh (clipboard PNG) hoặc Tải ảnh.
3. **Đáp án theo lớp** (tuỳ chọn): bảng `classes`, tạo sẵn k1.1, k2.1, k2.2, k3.1, k3.2, k4.1, k4.2, k5, k6.1, k6.2, k7. Có thể thêm, đổi tên, xoá lớp trên giao diện.
   - Mỗi lớp chỉ giữ **đáp án mới nhất**: `speaking_answer` và `grammar_answer` (text), lưu lâu dài.
   - Đáp án có thể chỉ có một phần: câu nào có thì chấm theo đáp án, câu nào không có thì Gemini tự giải (`SPEAKING_ANSWER`, `GRAMMAR_ANSWER` trong prompts.py).
   - Chọn lớp cho **từng file** (dropdown trên card). File sau mặc định dùng lớp chọn gần nhất (localStorage `lastClass`). Đổi lớp trên card thì card đó chấm lại.
   - Quản lý đáp án ngay trên màn hình chấm (nút "✎ Sửa đáp án").
4. **Lưu kết quả (cache + lịch sử)** trong bảng `results`, tự xoá sau `RETENTION_DAYS` (mặc định 30) ngày **kể từ lúc chấm**. Việc dọn chạy khi khởi động và mỗi 24 giờ.
   - Key cache: `kind + sha256(file gốc) + sha256(đáp án)`. Lớp khác nhưng cùng đáp án thì dùng chung cache. Sửa đáp án thì chấm lại. Nút "Chấm lại" gửi `force=1`.
   - Mỗi kết quả lưu kèm bản sao đáp án lúc chấm, tên học sinh (tuỳ chọn), tên lớp, bản sửa của giáo viên (`edits`: nhận xét, lỗi bỏ chọn, đáp án đỏ đã sửa). Bài ngữ pháp lưu thêm ảnh JPEG đã chuẩn hoá. **Video không được lưu.**
   - Mục "Lịch sử chấm": lọc theo loại bài, lớp, tìm theo tên học sinh hoặc tên file; mở lại card; xoá.
5. **Thư mục theo dõi** (`app/watcher.py`): Zalo và Docker chạy cùng một máy. Host `${WATCH_DIR:-./bai-nop}` mount vào `/srv/inbox` (`INBOX_DIR`).
   - **Chỉ quét khi giáo viên bấm "Bắt đầu quét"** (`/api/inbox/start`), dừng bằng "Dừng quét" (`/api/inbox/stop`) hoặc tự dừng sau `WATCH_IDLE_MINUTES` (30) phút không có file mới. Mở app luôn ở trạng thái dừng (không lưu trạng thái). Stop: bài đang chấm dở chấm cho xong, bài đang chờ để lần Start sau.
   - Khi quét: định kỳ `WATCH_INTERVAL` (5s), **không** dùng sự kiện file (không ổn định trên Docker Desktop Windows/Mac). File chỉ được chấm khi kích thước và mtime không đổi qua 2 lần quét; bỏ qua `.crdownload/.part/.tmp`, file ẩn, thư mục `da-cham/`.
   - Thư mục con cấp 1 = tên lớp (không phân biệt hoa thường). Không trùng lớp nào hoặc file ở gốc: chấm không đáp án, card hiện cảnh báo. Không tự tạo lớp.
   - Tên học sinh lấy từ tên file, bỏ qua tên tự sinh (`IMG_`, `VID_`, dãy số, mã băm...).
   - Chấm xong chuyển vào `<lớp>/da-cham/` (trùng tên thì thêm `_2`). File lỗi để nguyên. GeminiError `retryable` (429/5xx): thử lại sau 5 phút, tối đa 3 lần.
   - File cũ hơn `WATCH_MAX_AGE_DAYS` (3) ngày: trạng thái `old`, chờ giáo viên chọn Chấm/Bỏ qua.
   - Bảng `inbox` (pending, grading, graded, error, old, skipped, done). Endpoint retry/skip chỉ đổi trạng thái, vòng quét tự nhặt bài ở lần kế tiếp (endpoint sync chạy trong threadpool, không được `create_task`). Start/stop là `async def` để tạo/huỷ task vòng quét.
   - Frontend chỉ hỏi `/api/inbox` mỗi 5s khi đang quét hoặc còn bài đang chấm; card có nút "✓ Xong"; video nghe lại qua `/api/inbox/{id}/file`.

## Kiến trúc

```
app/main.py        FastAPI; API chấm bài, lớp/đáp án, lịch sử, /api/inbox; vòng dọn dữ liệu + vòng quét thư mục; phục vụ static
app/db.py          SQLite (data/grader.db, đổi bằng DATA_DIR): classes, results, inbox; cache, history, purge_expired()
app/service.py     grade(): cache + semaphore MAX_CONCURRENCY dùng chung cho upload và thư mục theo dõi
app/watcher.py     thư mục theo dõi: start()/stop(), scan_once(), process(), run_loop() (tự dừng khi rảnh)
app/gemini.py      generate_json(): structured output (pydantic schema), retry 429/5xx, MOCK_GEMINI; GeminiError.code/.retryable
app/speaking.py    extract_audio() + grade() + SpeakingResult
app/grammar.py     prepare_image() + _clean() kẹp toạ độ box + GrammarResult; hỗ trợ HEIC
app/prompts.py     TẤT CẢ prompt và cách xưng hô (sửa ở đây để đổi giọng văn)
app/static/index.html  vanilla JS: hàng đợi phía client (2 file cùng lúc), card kết quả, canvas draw(), panel đáp án, lịch sử
tests/smoke_test.py    kiểm tra endpoint, cache, lịch sử, dọn dữ liệu ở chế độ MOCK (không cần API key, DB tạm)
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
# Máy không có ffmpeg/python deps: chạy trong image Docker
docker build -t zalo-grader-test . && docker run --rm -v "$PWD":/repo -w /repo zalo-grader-test \
  sh -c "pip install -q -r requirements-dev.txt && python tests/smoke_test.py"
```

## Trạng thái

- [x] Toàn bộ flow chạy đúng ở chế độ MOCK: đã test API bằng curl và chụp giao diện bằng Playwright.
- [x] Schema pydantic đã được kiểm tra là hợp lệ với `types.GenerateContentConfig`.
- [ ] **CHƯA test với Gemini thật** (lúc viết code không có API key). Việc đầu tiên cần làm:
  - Chạy với 3–5 video và ảnh thật.
  - Kiểm tra `message` có đúng định dạng từng dòng, xưng hô đúng, không bịa lỗi.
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
- Thư mục theo dõi (`bai-nop/`, đã gitignore) cũng chứa bài của học sinh. Container chạy bằng root nên trên Linux file trong `da-cham/` thuộc root.
- Thư mục `data/` (volume Docker `./data:/srv/data`, đã gitignore) chứa tên, ảnh bài làm và nhận xét của học sinh. Chỉ nằm trên máy giáo viên.
- Phần giao diện và prompt đều dùng tiếng Việt. Giữ nguyên tiếng Việt khi sửa.
