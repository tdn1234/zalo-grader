# Chấm bài tiếng Anh (Gemini)

Ứng dụng chạy trên máy cá nhân, dùng để chấm bài học sinh gửi qua Zalo:

- **Video hoặc audio → chấm phát âm.** Ứng dụng tách âm thanh bằng ffmpeg rồi gửi cho Gemini. Kết quả là nhận xét 5–6 câu, xưng "cô" và gọi "con", có nhắc các từ quan trọng bị thiếu âm cuối.
- **Ảnh bài làm → chấm ngữ pháp.** Gemini đọc đề, tự giải và tìm lỗi. Ứng dụng khoanh đỏ chỗ sai và ghi đáp án màu đỏ bên cạnh.

Ứng dụng không chấm điểm. Bạn sao chép nhận xét hoặc ảnh đã sửa rồi tự dán vào Zalo.

- **Đáp án theo lớp (tuỳ chọn):** mỗi lớp (k1.1 … k7) có một đáp án video và một đáp án ngữ pháp, lưu lâu dài. Câu nào có trong đáp án thì Gemini chấm theo đáp án, câu nào không có thì Gemini tự giải.
- **Thư mục theo dõi:** lưu ảnh/video từ Zalo vào thư mục theo lớp (`bai-nop/k3.1/`...), app tự chấm theo đáp án của lớp đó và chuyển file vào `da-cham/`.
- **Lưu kết quả 3 ngày:** gửi lại đúng file đó với cùng đáp án thì ứng dụng lấy kết quả đã lưu, không gọi Gemini nữa. Có trang lịch sử để xem lại. Quá 3 ngày thì kết quả tự xoá (đổi bằng `RETENTION_DAYS`). Mục "Lịch sử chấm" hiện dung lượng đang dùng và có nút **Xoá cache** để xoá hết ngay.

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
2. Kéo thả nhiều file vào **bất kỳ đâu trên trang** (khi kéo vào sẽ hiện khung "Thả file vào đây để chấm"), hoặc bấm vào khung nét đứt để chọn file. File kéo vào ở trạng thái **"Chờ chấm"**, chưa gửi đi: chọn lớp, nhập tên học sinh (hoặc bấm ✕ bỏ bài thừa), rồi bấm **▶ Bắt đầu chấm**. Card ảnh hiện sẵn ảnh gốc trong lúc chờ và đang chấm, bấm vào để xem ảnh lớn trong tab mới. Ứng dụng chấm mỗi lần 2 bài.
3. **Bài phát âm:**
   - Nghe lại đoạn audio.
   - Xem dòng "Gemini nghe được" để kiểm tra Gemini có nghe nhầm không.
   - Sửa nhận xét nếu cần, rồi bấm **Copy nhận xét**.
4. **Bài ngữ pháp:**
   - Bỏ chọn những lỗi Gemini đánh dấu nhầm, hoặc sửa đáp án trong ô màu đỏ. Ảnh được vẽ lại ngay.
   - Ảnh **không có lỗi** chỉ hiện ảnh đã upload và dòng **✓ Không có lỗi** (vẫn có Copy ảnh / Tải ảnh), không có nhận xét.
   - Nếu có tên học sinh và còn lỗi cần sửa, tên được ghi trong khung đỏ ở chỗ trống trên ảnh (không đè lên chữ; ảnh kín chữ thì thêm dải trắng phía trên). Bỏ tick **Ghi tên lên ảnh** nếu không muốn.
   - Bấm **Copy ảnh đã sửa** rồi dán vào Zalo bằng Ctrl+V, hoặc bấm **Tải ảnh**.
   - Ảnh chụp ngang hoặc ngược: app tự xoay thẳng trước khi chấm. Muốn chắc chắn thì bấm **↻ Xoay ảnh** dưới ảnh đang chờ chấm cho tới khi thẳng. Nếu chấm xong mới thấy ảnh chưa thẳng, bấm **↻ Xoay ảnh**, xoay tới khi thẳng rồi bấm **Chấm lại với chiều này**.
   - Bấm **🔍 Xem ảnh gốc** để mở ảnh chưa vẽ khung đỏ trong tab mới, tiện so sánh. Bài không có lỗi thì nút tên là **🔍 Xem ảnh lớn**.
   - **📋 Copy tất cả ảnh có lỗi** (đầu và cuối trang): copy mọi ảnh kéo thả còn lỗi, Ctrl+V một lần vào Zalo Web ra các ảnh rời. Cần cài thêm một lần, xem mục "Copy tất cả ảnh".
   - Bài phát âm: tick ô **Chọn** trên các card rồi bấm **☑ Copy nhận xét đã chọn** để copy chữ của nhiều nhận xét một lần. Ảnh và nhận xét phải copy, dán riêng (Chrome bỏ phần chữ khi clipboard có ảnh).
5. **Đáp án:** chọn lớp ở ô "Lớp", bấm **✎ Sửa đáp án**, dán đáp án video và/hoặc ngữ pháp mới nhất (tự lưu). Đáp án ngữ pháp có thể chỉ ghi một phần, ví dụ `1. goes  2. an`.
   - **Lấy đáp án từ bài đã chấm:** với ảnh rõ, đầy đủ, bấm **💾 Lưu vào đáp án** trên card. AI đọc lại ảnh (tốn 1 lượt gọi) và lập đáp án đầy đủ, có tính cả những chỗ bạn đã sửa. Bạn **kiểm tra, sửa** rồi bấm Lưu: đáp án được thêm vào cuối đáp án ngữ pháp của lớp, mỗi bài bắt đầu bằng dòng `### Tên bài`. Dùng được cả với bài "Không tên". Bài cũ không còn dùng thì nên xoá bớt trong **✎ Sửa đáp án** cho đỡ tốn token.
6. **Quản lý lớp và học sinh:** bấm **👥 Lớp & học sinh** cạnh ô "Lớp:". Bên trái là danh sách lớp: gõ tên lớp mới rồi Enter để thêm, ✎ để đổi tên, 🗑 để xoá. Bấm tên một lớp để sửa danh sách học sinh ở bên phải (mỗi dòng một học sinh) rồi bấm **Lưu danh sách**. Học sinh được lưu bằng **nickname: chỉ giữ từ đầu tiên** của mỗi dòng ("Bin Nguyễn" → "Bin"); trong một lớp không được trùng nickname.
   - **Danh sách lớp và học sinh nằm trong file `lop-hoc/classes.json`** (không nằm trong DB), quản lý bằng git để dùng chung giữa nhiều máy. Sửa trên giao diện thì app ghi lại file, **bạn tự commit** (`git add lop-hoc/classes.json && git commit`). Máy khác `git pull` xong thì app tự đọc lại file và **thay thế toàn bộ** danh sách (quay lại tab là trang tải lại danh sách). Nếu `git pull` bị xung đột, sửa file cho đúng JSON thì app mới đọc lại được.
   - Đáp án **không** nằm trong file này: đáp án ở trong DB, gắn với lớp theo tên lớp, dùng chung giữa các máy qua Google Drive (xem mục "Đồng bộ Google Drive").
   - **Chọn học sinh thì lớp tự chọn theo:** ở ô "Học sinh:" và ô tên trên card kéo thả, ứng dụng gợi ý học sinh của mọi lớp (lớp đang chọn lên đầu, kèm tên lớp). Gõ không dấu cũng được ("tom" → "Tôm"), chọn bằng ↑ ↓ Enter hoặc bấm chuột. Chọn một tên ở thanh trên thì ô "Lớp" đổi sang lớp của học sinh đó, đáp án lớp đó được nạp và mọi card kéo thả đổi theo; chọn tên trên một card thì chỉ tên và lớp của card đó đổi. Học sinh học 2 lớp thì hiện 2 dòng để chọn đúng lớp. Gõ tay đủ tên rồi rời ô cũng tự chọn lớp nếu tên chỉ có ở một lớp. Tên chưa có trong lớp thì có dòng **+ Thêm "…" vào lớp** để thêm nhanh. Thư mục theo dõi cũng tự đổi tên file như `bin_nguyen.jpg` thành "Bin" nếu khớp đúng một học sinh của lớp.
   - **Lớp online:** bấm tab **💻 Online** ở đầu trang. Lớp, học sinh và đáp án của tab này tách riêng với tab Offline, còn cách dùng thì giống hệt. Hai tab được đặt lớp cùng tên: lớp online khi đó ghi là `k6.1 (online)` trên card, trong lịch sử, thống kê và tên thư mục theo dõi. Mở trang thì vào tab chọn gần nhất. Mọi máy phải cùng bản app 1.12.0 trở lên trước khi sửa danh sách lớp.
   - **Video buổi học dài (tab 🎧 Buổi học online):** tab này dùng chung lớp, học sinh và đáp án với tab Online. Kéo thả video 15-20 phút (tối đa 40 phút, 1 GB) có một giáo viên và một học sinh. AI chỉ đánh giá phát âm của học sinh. Bấm mốc thời gian cạnh mỗi lỗi để nghe lại, vì AI có thể nhầm giọng. Dùng thư mục theo dõi thì để video vào `<lớp online>/buoi-hoc/`. Video ở tab Online và các thư mục khác chấm như video ngắn. Muốn đổi cách đánh giá: sửa `app/prompts_lesson.py` (không ảnh hưởng video ngắn) rồi chạy `docker compose up -d --build`. Số lỗi: `LESSON_MIN_ERRORS`, `LESSON_MAX_ERRORS` trong `.env`.
7. **Lớp và tên học sinh:** đổi **tên** ở thanh trên ("Học sinh:") thì **tất cả card kéo thả đổi theo**; sửa tên trên một card thì **chỉ card đó đổi**, nên có thể chấm bài của nhiều học sinh cùng lúc. Đổi **lớp** ở thanh trên hay ở ô lớp trên bất kỳ card kéo thả nào thì tất cả card kéo thả đều đổi theo. Card đã chấm mà đổi lớp thì ứng dụng hỏi có chấm lại theo đáp án lớp mới không. Card từ thư mục theo dõi và lịch sử không bị ảnh hưởng. Bấm **Xoá tất cả** trước khi chuyển sang học sinh khác. Tên học sinh là **bắt buộc**, dùng để tìm trong lịch sử, thống kê và ghi lên ảnh; không muốn chọn thì chọn **Không tên** (ảnh sẽ không ghi tên).
   - **Chấm màu và âm báo:** icon của tab có chấm vàng khi đang chấm, đỏ khi còn bài lỗi, xanh dương khi xong hết. Hết lượt chấm thì trang kêu một lần (2 nốt lên: xong; 2 nốt trầm xuống: có bài lỗi), kể cả khi bạn đang ở tab khác. Tắt / bật bằng nút **🔔 Âm báo** ở đầu trang.
   - **Thông báo khi chấm xong:** bấm nút **💬 Thông báo** ở đầu trang rồi chọn **Cho phép** (chỉ cần một lần). Từ đó, khi các bài đã bấm chấm trong một tab xong hết mà bạn đang ở tab hoặc cửa sổ khác, máy hiện thông báo có tên học sinh trong 15 giây rồi tự ẩn; bấm vào để mở tab đó. Nhiều tab xong gần nhau thì thông báo hiện lần lượt. Không thấy thông báo thì xem nút này có đang ghi "tắt" hoặc "bị chặn" không.
8. **Kết quả đã lưu:** nếu card ghi "lấy từ bộ nhớ" nghĩa là bài này đã chấm rồi, không tốn token. Muốn Gemini chấm mới thì bấm **Chấm lại**. Những gì bạn sửa (nhận xét, lỗi bỏ chọn, đáp án đỏ) được tự lưu.
9. **Thư mục theo dõi (không cần kéo thả):** xem mục bên dưới.
10. **Lịch sử chấm:** mở mục "Lịch sử chấm" để lọc theo loại bài, lớp, hoặc tìm theo tên học sinh hay tên file. Bấm **Mở** để xem lại và copy.

## Copy tất cả ảnh (Windows / Linux)

Trình duyệt chỉ cho copy mỗi lần 1 ảnh, nên cần một chương trình nhỏ chạy ngoài Docker. Cài một lần trên mỗi máy (không cần quyền admin / sudo), sau đó tự chạy khi đăng nhập. Chưa cài mà bấm nút copy thì trang hiện hộp hướng dẫn kèm lệnh.

**Windows:** mở thư mục mã nguồn (có file `docker-compose.yml`), bấm vào thanh địa chỉ, gõ `powershell` rồi Enter, sau đó chạy:

```powershell
powershell -ExecutionPolicy Bypass -File copy-anh\install.ps1
# gỡ: powershell -ExecutionPolicy Bypass -File copy-anh\install.ps1 -Remove
```

**Linux:**

```bash
./copy-anh/install.sh             # gỡ: ./copy-anh/install.sh --remove
```

- Chương trình chỉ nhận ảnh từ trang `http://localhost:8000` trên chính máy này.
- Ảnh tạm nằm trong `%LOCALAPPDATA%\zalo-grader-copy\anh` (Windows) hoặc `~/.cache/zalo-grader-copy` (Linux): giữ 3 lần copy gần nhất, xoá hết mỗi lần chương trình khởi động.
- Chạy lại lệnh cài khi file trong `copy-anh/` có bản mới, hoặc (Linux) khi di chuyển thư mục mã nguồn.
- Máy Mac chưa có chương trình này: bấm **Tải ảnh về máy** trong hộp hướng dẫn, rồi chọn các ảnh, copy và dán vào Zalo.

## Đồng bộ Google Drive (dùng nhiều máy)

Thống kê (kèm bảng giá, tỷ giá) và đáp án của các lớp được dùng chung giữa các máy qua thư mục `zalo-grader` trên Google Drive của bạn. **Không** đưa lên: ảnh bài làm, nhận xét, lịch sử chấm, API key. Danh sách lớp và học sinh vẫn dùng chung bằng git.

**Bước 1: tạo Client ID (làm một lần, dùng cho mọi máy)** tại https://console.cloud.google.com, bằng tài khoản Google sẽ chứa dữ liệu. Tên các mục có thể khác đôi chút.

1. Tạo một project mới, ví dụ `zalo-grader`.
2. **APIs & Services → Library**: tìm **Google Drive API**, bấm **Enable**.
3. **OAuth consent screen** (Google Auth Platform): điền tên app và email, chọn **External**. Sau đó vào **Audience**, bấm **Publish app** để chuyển sang **In production**. Để ở "Testing" thì cứ 7 ngày phải đăng nhập lại.
4. **Clients → Create client**, loại **Desktop app**. Lưu lại **Client ID** và **Client secret**, không gửi cho ai.

**Bước 2: đăng nhập (làm trên từng máy)**, trong thư mục mã nguồn:

```bash
docker compose up -d --build
docker compose run --rm -p 127.0.0.1:53682:53683 grader python -m app.drive_login
```

Dán Client ID và secret, mở link `http://127.0.0.1:53682/...` hiện ra, chọn tài khoản và cho phép. Google có thể báo app chưa được xác minh vì đây là app của riêng bạn: chọn **Advanced → Go to …**. Xong thì vài giây sau cạnh nút "Sửa đáp án" hiện trạng thái đồng bộ. Nếu là **↻ Chưa đồng bộ** thì bấm vào để đẩy dữ liệu của máy này lên. Các máy phải dùng **cùng Client ID và cùng tài khoản Google**, nếu không sẽ không thấy file của nhau.

**Khi nào đồng bộ**
- **Tự động:** chỉ tải về một lần khi app (Docker) khởi động, mất mạng thì thử lại đến khi được. Máy chỉ ngủ rồi mở lại thì app không khởi động lại, hãy tự bấm đồng bộ.
- **Bằng tay:** bấm ô trạng thái cạnh nút "Sửa đáp án", hoặc **Đồng bộ ngay** ở trang Thống kê: tải về, gộp, rồi đẩy lên.
- **Đổi máy:** bấm đồng bộ ở máy cũ, thấy **✓ Đã đồng bộ** rồi hãy tắt. Sang máy mới, bấm đồng bộ **trước khi** sửa đáp án hoặc chấm bài. Còn dữ liệu chưa đẩy thì trình duyệt hỏi lại khi đóng trang.

**Cần biết**
- Nên dùng lần lượt từng máy. Hai máy cùng sửa một đáp án thì bản sửa sau cùng được dùng, bản bị thay được chép vào `data/dap-an-cu/` (giữ 90 ngày). "Sau cùng" tính theo giờ của máy, nên để máy tự cập nhật giờ.
- Các máy nên chạy cùng một phiên bản app.
- App chỉ thấy file do chính nó tạo trên Drive. Khoá đăng nhập nằm trong `rclone/` (không đưa vào git, không gửi cho ai). Ngắt kết nối: xoá thư mục `rclone/` và gỡ quyền tại https://myaccount.google.com/connections.
- Trên Drive có tên lớp và nickname học sinh: đừng chia sẻ thư mục `zalo-grader`.
- Báo file trên Drive không đọc được: chuột phải vào file đó trên Google Drive, mở quản lý phiên bản và khôi phục bản trước.

## Thư mục theo dõi

1. Tạo các thư mục con theo **đúng tên lớp** trong thư mục theo dõi (mặc định `bai-nop/` cạnh mã nguồn), ví dụ `bai-nop/k3.1`, `bai-nop/k5`. Muốn dùng thư mục khác thì đặt `WATCH_DIR` trong `.env` (Windows dùng dấu `/`, ví dụ `WATCH_DIR=D:/Bai nop`) rồi chạy lại `docker compose up -d`.
2. Cho máy hỏi nơi lưu mỗi lần tải:
   - **Zalo PC:** khi tải ảnh/video, chọn thư mục lớp tương ứng.
   - **Zalo Web trên Chrome:** Cài đặt → Tệp đã tải xuống → bật **"Hỏi vị trí lưu từng tệp trước khi tải xuống"**.
3. Đặt tên file theo tên học sinh nếu muốn (ví dụ `Nguyen_An.mp4`), app tự điền tên. Tên máy tự đặt như `IMG_1234` thì bỏ trống.
4. Bấm **▶ Bắt đầu quét** khi bắt đầu chấm bài. App quét thư mục mỗi 5 giây, chấm file mới (kể cả khi trang web đang đóng) rồi chuyển file vào `<lớp>/da-cham/`. Chấm xong thì bấm **■ Dừng quét**; nếu quên, app tự dừng sau 30 phút không có file mới. Mở app hoặc khởi động lại máy thì luôn ở trạng thái dừng, không tốn tài nguyên. Kết quả hiện ở khu vực **"Bài mới từ thư mục"**. Copy, gửi Zalo xong thì bấm **✓ Xong** để ẩn card (vẫn còn trong lịch sử).
5. File cũ hơn 3 ngày không tự chấm: app hỏi **Chấm** hay **Bỏ qua**. File lỗi để nguyên chỗ cũ, có nút **Chấm lại**. Gemini hết lượt thì app tự thử lại sau 5 phút.

## Tuỳ chỉnh

| Muốn đổi | Sửa ở đâu |
|---|---|
| Giọng văn, độ dài, cách xưng hô, tiêu chí chấm | `app/prompts.py` |
| Danh sách model Gemini (`GEMINI_MODELS`), số bài chấm cùng lúc, số ngày lưu kết quả, thư mục theo dõi | `.env` |
| Màu, cỡ chữ, vị trí đáp án đỏ trên ảnh | hàm `draw()` trong `app/static/index.html` |
| Mở cho điện thoại trong cùng mạng wifi | `docker-compose.yml`: đổi thành `"8000:8000"` |

Nếu mở từ điện thoại qua địa chỉ `http://192.168.x.x`, trình duyệt có thể chặn nút "Copy ảnh" vì kết nối không phải HTTPS. Khi đó hãy dùng "Tải ảnh".

## Lưu ý

- **Dữ liệu trên máy:** đáp án và lịch sử chấm (tên học sinh, ảnh bài làm, nhận xét) nằm trong thư mục `data/` cạnh mã nguồn. Muốn sao lưu thì chép thư mục này. Video không được lưu, chỉ lưu kết quả chấm.
- **Quyền riêng tư khi dùng Alibaba:** giọng nói của học sinh trong video (và ảnh bài làm, nếu bật chấm ảnh bằng Alibaba) được gửi tới Alibaba Cloud (máy chủ Singapore).
- **Quyền riêng tư:** ở gói Gemini miễn phí, Google dùng dữ liệu gửi lên để cải thiện sản phẩm, trong đó có giọng nói và bài làm của trẻ em. Muốn tránh điều này thì gắn tài khoản thanh toán cho project trong AI Studio để chuyển sang gói trả phí.
- **Cần kiểm tra lại trước khi gửi:** Gemini có thể nghe nhầm giọng trẻ em, và vị trí khung đỏ trên chữ viết tay đôi khi bị lệch.
- **Gemini trả phí dự phòng:** tạo key trong một **project riêng** đã bật billing (đừng bật billing cho project của key miễn phí), điền `GEMINI_API_KEY_PAID` trong `.env` rồi chạy lại `docker compose up -d`. Dropdown "AI" ở đầu trang khi đó mặc định là **Gemini (miễn phí → trả phí khi hết lượt)**: chấm bằng key miễn phí trước, chỉ khi tất cả model miễn phí hết lượt mới dùng key trả phí (`GEMINI_PAID_MODELS`, mặc định gemini-3.8-flash), tối đa `GEMINI_PAID_DAILY_LIMIT` bài/ngày (mặc định 150). Chọn **Gemini (chỉ trả phí, nhanh)** để dùng key trả phí ngay từ đầu, chấm được nhiều bài cùng lúc (mọi bài đều tính tiền; key lỗi hoặc đủ giới hạn ngày thì tự dùng key miễn phí). Chọn **Gemini (chỉ miễn phí)** để tắt (mở lại app sẽ về mặc định). Bài chấm trả phí có nhãn "trả phí" trên card; nút **Model** hiện số bài trả phí hôm nay; trang thống kê tính tiền thật. Nên đặt cảnh báo ngân sách trong Google Cloud Billing. Bài chấm bằng key trả phí không bị Google dùng để cải thiện sản phẩm.
- **Chấm video bằng Alibaba Qwen:** điền `DASHSCOPE_API_KEY` trong `.env` rồi chạy lại `docker compose up -d`. Ô "AI" khi đó mặc định là **Video: Alibaba Qwen · Ảnh: Gemini**. Alibaba lỗi (hết tiền, quá tốc độ, mất mạng...) thì app tự chấm bằng Gemini (miễn phí trước, hết lượt thì dùng key trả phí nếu có), hiện thông báo và ghi lý do trên card. Chấm ảnh bằng Alibaba bị ẩn vì `qwen3-vl-plus` chấm ngữ pháp kém; muốn hiện: `ENABLE_ALIBABA=1`.
- **Số lỗi phát âm mỗi bài:** app chọn ngẫu nhiên số lỗi tối đa từ `SPEAKING_MIN_ERRORS` (2) đến `SPEAKING_MAX_ERRORS` (5) mỗi lần chấm. Bài ít lỗi hơn thì ghi đúng số lỗi nghe được. Đổi trong `.env` rồi chạy lại `docker compose up -d`; bài đã chấm thì bấm "Chấm lại".
- **Số bài chấm cùng lúc:** Gemini miễn phí `MAX_CONCURRENCY` (2), AI trả phí `MAX_CONCURRENCY_PAID` (6). Kéo thả gửi tối đa 5 bài cùng lúc.
- **Trang "Log AI":** xem trạng thái từng request gửi cho AI (đang chờ, thành công, quá giờ, hết lượt, lỗi…), bấm vào lỗi để xem chi tiết. Log giữ 30 ngày (`AI_LOG_DAYS`), chỉ trên máy này.
- **Trang "Thống kê":** xem số bài, lượt gọi AI, token và số tiền (VND + USD) **theo lớp, theo học sinh và theo tháng**. Bấm vào lớp để xem từng học sinh, bấm vào tháng để xem chi tiết tháng đó. Tỷ giá sửa được trên trang (điền sẵn 26.000, cần kiểm tra lại). Trang cũng so sánh từng model về chi phí mỗi bài, thời gian chấm, tỷ lệ gọi lỗi và **tỷ lệ bạn phải sửa** (lỗi bỏ chọn, đáp án đỏ sửa, nhận xét sửa), lọc theo 7/30/90 ngày và loại bài. Bảng giá sửa được ngay trên trang (giá điền sẵn là giá tham khảo 12/2026, cần kiểm tra lại). Số liệu thống kê giữ 1 năm rồi tự xoá, có tên lớp và tên học sinh nhưng không có bài làm.
- **Xoay vòng model:** gói miễn phí tính hạn mức riêng cho từng model Gemini. Khi một model hết lượt, app tự chuyển sang model tiếp theo trong `GEMINI_MODELS` (xem `.env.example`). Bấm nút **Model** ở góc trên để xem model nào còn lượt; hạn mức ngày đặt lại khoảng 15:00 giờ Việt Nam (14:00 vào mùa hè). Mỗi card ghi rõ bài được chấm bằng model nào. Không dùng bản "lite" (chấm kém). Hết lượt tất cả model thì dùng key trả phí dự phòng (nếu có) hoặc chờ hạn mức đặt lại.
- **Thời gian chờ Gemini:** mỗi lần gọi chờ tối đa `GEMINI_TIMEOUT` giây (90), buổi học dài `LESSON_TIMEOUT` giây (300). Quá giờ thì chuyển sang model tiếp theo; mọi model miễn phí đều quá giờ thì dùng key trả phí (nếu có, trừ khi chọn "chỉ miễn phí"). Đổi trong `.env` rồi chạy lại `docker compose up -d`.
- **Giới hạn gói miễn phí:** khoảng 30 bài mỗi ngày, mỗi video dưới 20 giây, là dư sức. Nếu gặp lỗi "vượt giới hạn", hãy đợi khoảng một phút rồi bấm **Chấm lại**.

## Cấu trúc

```
app/main.py        API FastAPI: chấm bài, lớp/đáp án, lịch sử
app/db.py          SQLite: đáp án theo lớp, kết quả chấm (cache 3 ngày), hàng chờ thư mục theo dõi
app/classes_store.py  danh sách lớp + học sinh trong lop-hoc/classes.json (git)
app/service.py     logic chấm dùng chung (chọn AI, cache, giới hạn số bài chấm cùng lúc)
app/qwen.py        gọi Alibaba Qwen (API tương thích OpenAI), xoay vòng model Qwen
app/stats.py       số liệu trang thống kê so sánh
app/static/thong-ke.html  trang thống kê so sánh AI
app/drive_sync.py  đồng bộ thống kê + đáp án qua Google Drive (rclone)
app/drive_login.py đăng nhập Google Drive (chạy một lần trên mỗi máy)
app/watcher.py     thư mục theo dõi: quét, chấm, chuyển vào da-cham/
app/speaking.py    tách audio bằng ffmpeg rồi gọi Gemini (phát âm)
app/orient.py      nhận ra ảnh bị xoay ngang / ngược bằng Tesseract (chạy trên máy)
app/grammar.py     chuẩn hoá ảnh (xoay thẳng, thu nhỏ) rồi gọi Gemini (khung lỗi)
app/gemini.py      gọi Gemini với đầu ra JSON, tự thử lại khi gặp lỗi 429/503
app/prompts.py     prompt (sửa file này để đổi cách nhận xét)
app/static/        giao diện, vẽ khung đỏ trên canvas
copy-anh/          chương trình chạy ngoài Docker: đưa nhiều ảnh vào clipboard (Windows, Linux)
```
