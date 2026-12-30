# Ghi chú phát hành

Cách đánh số: `MAJOR.MINOR.PATCH`. Thêm tính năng thì tăng số giữa (1.1.0), chỉ sửa lỗi thì tăng số cuối (1.0.1).
Mỗi lần lên bản: sửa file `VERSION` và thêm mục mới **lên đầu** file này. App hiện số version ở đầu trang, bấm vào để xem file này.

## 1.23.1 (30/12/2026)

- Chấm ảnh: AI không còn bắt lỗi ở **chữ học sinh đã gạch bỏ** rồi viết lại (ví dụ "Her ~~is m~~ name is Lucy" là câu đúng).

## 1.23.0 (30/12/2026)

- **Đổi model Gemini**: chấm bằng **Gemini Helium** trước, rồi đến Gemini Hydrogen và 3.8 Flash. Key trả phí dùng Helium.
- **Chấm nhanh và rẻ hơn**: giảm mức "suy nghĩ" của AI khi chấm ảnh và video ngắn. Thử trên 6 ảnh, mỗi ảnh khoảng 7 giây (trước khoảng 40 giây) và bắt đúng nhiều lỗi hơn. Đọc đáp án và buổi học dài giữ như cũ.
- Nếu `.env` có ghi `GEMINI_MODELS` hoặc `GEMINI_PAID_MODELS` thì app vẫn theo `.env`; muốn dùng model mới thì sửa hai dòng đó (xem `.env.example`).

## 1.22.1 (29/12/2026)

- Ảnh ngữ pháp **không có lỗi** cũng có nút **🔍 Xem ảnh lớn**: mở ảnh trong tab mới để tự kiểm tra lại bài.

## 1.22.0 (29/12/2026)

- **Trang "Log AI"** (cạnh nút Thống kê): xem trạng thái từng request gửi cho AI: đang chờ, thành công, quá giờ, hết lượt, server bận, lỗi… kèm giờ gửi, model, học sinh, lớp, file, thời gian, token và chi phí.
- Mỗi lần gọi là một dòng: một bài phải đổi model hai lần thì có ba dòng. Bấm vào trạng thái lỗi để xem nội dung lỗi.
- Request đang chờ nằm trên cùng và tự cập nhật. Cuộn xuống thì tự tải thêm. Lọc theo trạng thái, model, tìm theo tên học sinh hoặc tên file.
- Tính cả thư mục theo dõi và lúc AI đọc đáp án. Log bắt đầu có từ bản này, giữ **30 ngày** (`AI_LOG_DAYS`), chỉ trên máy này, không lưu bài làm; "Xoá cache" không xoá log.

## 1.21.0 (29/12/2026)

- **Biết bài đang chờ gì, bao lâu**: card đang chấm ghi rõ từng bước (chờ đến lượt, đang chuẩn bị file, đã gửi và đang chờ model nào trả lời) kèm đồng hồ, ví dụ "đang chờ gemini-3.7-flash (miễn phí) trả lời… 12 giây (tổng 1 phút 42 giây)".
- Model quá chậm, hết lượt hoặc đang bận thì card ghi lý do và model vừa bị đổi.
- Chờ quá **60 giây** (buổi học dài: 3 phút) thì chữ chuyển **màu cam**.
- Chấm xong, card ghi **"chấm trong 42 giây"**. Phải chờ lượt hoặc thử lại lâu thì ghi thêm tổng thời gian chờ.
- Áp dụng cho ảnh, video, buổi học online kéo thả và lúc AI đọc đáp án. Thư mục theo dõi chưa có.

## 1.20.2 (28/12/2026)

- **Sửa lỗi bài chấm treo nhiều phút**: trước đây Gemini không trả lời thì app chờ mãi và các bài sau phải xếp hàng. Giờ mỗi lần gọi chờ tối đa **90 giây** (buổi học dài 5 phút), quá giờ thì tự chuyển sang model tiếp theo và tạm bỏ qua model bị treo 2 phút.
- Đang chọn "Gemini (miễn phí → trả phí khi hết lượt)" mà mọi model miễn phí đều quá chậm thì app chấm bằng **key trả phí**. Không muốn tốn tiền thì chọn "Gemini (chỉ miễn phí)".
- Nút **Model** ghi "Trả lời quá chậm" ở model đang bị bỏ qua. Đổi thời gian chờ bằng `GEMINI_TIMEOUT` và `LESSON_TIMEOUT` trong `.env`.
- **Sửa lỗi 500 ngay sau khi mở app** khi chấm nhiều bài cùng lúc.

## 1.20.1 (27/12/2026)

- **Sửa trạng thái model sai sau khi khởi động lại app**: app nhớ model nào đã hết lượt hôm nay, không còn hiện "Sẵn sàng" rồi chấm mới báo hết lượt. Bài đầu tiên cũng không phải thử lại các model đã hết lượt.
- Model chưa chấm được bài nào hôm nay ghi **"Chưa dùng hôm nay"** thay cho "Sẵn sàng", vì Google chỉ báo hết lượt khi gọi thử.

## 1.20.0 (27/12/2026)

- **Thông báo chấm xong hiện 15 giây** rồi tự ẩn (trước đây Ubuntu ẩn sau khoảng 4 giây). Bấm vào thông báo hoặc quay lại cửa sổ đó thì ẩn ngay.
- Nhiều tab chấm xong gần nhau thì thông báo hiện lần lượt, mỗi cái đủ 15 giây.

## 1.19.0 (27/12/2026)

- **Xoay ảnh trước khi chấm**: dưới ảnh đang chờ chấm có nút **↻ Xoay ảnh**, mỗi lần bấm xoay 90 độ, không tốn lượt AI. Bấm "▶ Bắt đầu chấm" thì chấm đúng theo chiều đang thấy.
- Không bấm xoay thì app vẫn tự nhận ra ảnh ngang hoặc ngược như trước.

## 1.18.0 (27/12/2026)

- **Nhớ tab đã chọn**: tải lại trang, mở app ở tab Chrome mới hoặc mở lại app đều vào tab chọn gần nhất (Offline, Online hoặc Buổi học online), kèm lớp chọn gần nhất của tab đó. Trước đây luôn về Offline.

## 1.17.0 (27/12/2026)

- **Lớp Offline và lớp Online được đặt cùng tên**, ví dụ cả hai tab đều có k6.1. Học sinh, đáp án, lịch sử và thống kê của hai lớp tách riêng.
- Tab Online và tab Buổi học online hiện "k6.1". Trên card, trong lịch sử và trang thống kê, lớp này ghi là **"k6.1 (online)"** để không nhầm. Dùng thư mục theo dõi thì đặt tên thư mục là `k6.1 (online)`.
- Thêm lớp Offline trùng tên một lớp Online có sẵn cũng được: lớp Online tự chuyển sang tên có đuôi "(online)", dữ liệu giữ nguyên.
- **Lỗi khi thêm hoặc đổi tên lớp** hiện bằng chữ đỏ ngay dưới ô nhập và giữ đến khi bạn gõ lại, không còn tắt sau 2 giây.

## 1.16.0 (27/12/2026)

- **Thông báo khi chấm xong một học sinh**: khi mọi bài đã bấm chấm trong tab đều xong mà bạn đang ở tab hoặc cửa sổ khác, máy hiện một thông báo có tên học sinh, lớp và số bài. Bấm vào thông báo để mở đúng tab đó. Có bài lỗi thì thông báo ghi rõ.
- **Cần bật một lần**: bấm nút **💬 Thông báo** ở đầu trang rồi chọn **Cho phép** khi Chrome hỏi.
- Bài từ thư mục theo dõi có thông báo riêng. Chế độ Không làm phiền của máy sẽ ẩn thông báo.

## 1.15.1 (27/12/2026)

- **Sửa lỗi đồng bộ Google Drive báo "Invalid Credentials"**: xảy ra khi đồng hồ máy chạy nhanh lúc mới mở máy, thường gặp ở máy cài song song Windows và Ubuntu. App giờ tự xin khoá mới rồi thử lại, không cần đăng nhập lại.
- Nếu Google vẫn từ chối thì app báo rõ là cần đăng nhập lại.

## 1.15.0 (27/12/2026)

- **Xem ảnh gốc ngay khi vừa thả vào**: card ảnh hiện ảnh thu nhỏ trong lúc chờ chấm, đang chấm và khi báo lỗi. Bấm vào ảnh để xem ảnh lớn trong tab mới. Không gọi AI, không tốn token.
- Trang PDF và ảnh HEIC (iPhone) cũng xem trước được. Chấm xong thì ảnh thu nhỏ ẩn đi vì card đã có ảnh kết quả.
- Ảnh xem trước là ảnh bạn thả vào: ảnh ngang hoặc ngược chỉ được app tự xoay khi chấm.

## 1.14.0 (27/12/2026)

- **Giá mỗi bài trên card**: cạnh nhãn "trả phí" có số tiền của lần chấm đó. Bài miễn phí ghi 0 đ, kèm số tiền nếu phải trả phí. Rê chuột để xem USD và số token.
- **Tổng tiền hôm nay** cạnh nút Thống kê ở đầu trang: chi phí thực tế / nếu trả phí hết. Gộp mọi lớp, tính cả chấm lại và đọc đáp án, tính lại từ 0 giờ mỗi ngày (giờ Việt Nam).
- Bài lấy từ bộ nhớ hiện giá của lần chấm gốc và không cộng thêm vào tổng.
- Đây là số **ước tính** theo bảng giá và tỷ giá ở trang Thống kê. Model chưa có trong bảng giá thì ghi "chưa có giá".

## 1.13.0 (27/12/2026)

- **Tab 🎧 Buổi học online**: dùng chung lớp, học sinh và đáp án với tab Online, nhưng video được chấm theo kiểu buổi học dài. Tab Online vẫn chấm video ngắn như tab Offline.
- Tab này nhận video 15-20 phút (tối đa 40 phút, 1 GB) có cả giọng giáo viên và học sinh. AI chỉ đánh giá phát âm của học sinh, nhắc tối đa 5-10 lỗi.
- Mỗi lỗi có **mốc thời gian**, bấm vào để nghe lại đúng đoạn đó. AI có thể nhầm giọng giáo viên với học sinh, nên nghe lại trước khi gửi. Nhận xét gửi Zalo không ghi mốc thời gian.
- Cách đánh giá **tách riêng** với video ngắn: sửa bên này không ảnh hưởng bên kia. Video ngắn vẫn chấm như cũ.
- Thư mục theo dõi: để video buổi học vào `<lớp online>/buoi-hoc/`. Để ngoài thư mục đó thì chấm như video ngắn.
- Buổi học dài luôn chấm bằng Gemini và tốn nhiều token hơn video ngắn (20 phút khoảng 38.000 token âm thanh).
- Đây là bản đầu, **chưa thử với video buổi học thật**.

## 1.12.0 (27/12/2026)

- **Tab Offline / Online** ở đầu trang. Lớp online có danh sách lớp, học sinh và đáp án riêng; mọi tính năng chấm bài dùng giống nhau. Mở trang luôn vào tab Offline.
- Đang ở tab nào thì thêm, sửa lớp và học sinh của tab đó trong "Lớp & học sinh". Tên lớp online phải khác tên lớp offline.
- Đổi tab khi còn bài trên màn hình thì app hỏi rồi xoá các bài đó, để không ghi nhầm học sinh. Kết quả đã chấm vẫn có trong lịch sử.
- **Lịch sử** và **Thống kê** có bộ lọc Offline / Online.
- Thư mục theo dõi: tạo thư mục con theo tên lớp online như lớp thường.
- Dùng nhiều máy: cập nhật app trên **mọi máy** trước khi sửa danh sách lớp. Bản cũ lưu lại danh sách sẽ biến lớp online thành offline.

## 1.11.0 (27/12/2026)

- **Đồng bộ Google Drive bằng tay**: app chỉ tự tải đáp án và thống kê về **một lần khi khởi động**. Sau đó bạn tự bấm ô trạng thái cạnh nút "Sửa đáp án" (hoặc "Đồng bộ ngay" ở trang Thống kê) để tải về và đẩy lên. Chấm bài và sửa đáp án không còn phải chờ Google Drive.
- Có dữ liệu chưa đẩy lên thì ô trạng thái hiện **↻ Chưa đồng bộ, bấm để đồng bộ**, và trình duyệt **hỏi lại khi đóng hoặc tải lại trang**.
- Dùng nhiều máy: bấm đồng bộ **trước khi** sửa đáp án và **trước khi** đổi máy. App không còn tự lấy bản mới trước khi chấm.
- **Chấm phát âm**: card có ô **Chọn** như bài ngữ pháp. Nút **☑ Copy nhận xét đã chọn** copy chữ nhận xét của các bài đã tick để dán một lần. Ảnh và nhận xét phải copy riêng, vì Chrome bỏ phần chữ khi clipboard có ảnh.

## 1.10.0 (26/12/2026)

- **Dùng chung nhiều máy qua Google Drive**: thống kê (kèm bảng giá, tỷ giá) và đáp án của các lớp tự đồng bộ. Trang Thống kê cộng số liệu của mọi máy. Ảnh bài làm, nhận xét và lịch sử chấm không đưa lên Drive.
- Đẩy lên 10 giây sau khi sửa hoặc chấm xong. Tải về mỗi 5 phút, và luôn kiểm tra đáp án mới nhất trước khi chấm hoặc khi mở "Sửa đáp án". Không kết nối được thì app hỏi trước khi chấm bằng bản trong máy.
- Đáp án sửa ở hai máy: bản sửa sau cùng được dùng, bản bị thay được chép vào `data/dap-an-cu/` (giữ 90 ngày).
- Cạnh nút "Sửa đáp án" có trạng thái đồng bộ, bấm vào để đồng bộ ngay. Thấy **✓ Đã đồng bộ** rồi hãy đổi máy.
- Cần đăng nhập Google một lần trên mỗi máy, xem README mục "Đồng bộ Google Drive". Chưa đăng nhập thì app chạy như trước.

## 1.9.0 (26/12/2026)

- **Ảnh bị xoay ngang hoặc ngược**: app tự nhận ra và xoay thẳng trước khi chấm, để khung đỏ nằm đúng chữ sai. Trước đây ảnh ngang thường bị khoanh lệch và bỏ sót lỗi.
- Việc nhận ra chiều ảnh chạy trên máy, không tốn lượt AI, mỗi ảnh chậm thêm vài giây. Không chắc chắn (ví dụ ảnh toàn chữ viết tay) thì giữ nguyên ảnh.
- Nút **↻ Xoay ảnh** trên bài ngữ pháp kéo thả: xoay cho thẳng, xem trước rồi bấm "Chấm lại với chiều này".
- Ảnh trên card, ảnh copy và "Xem ảnh gốc" đều là ảnh đã xoay thẳng. Bài đã chấm trước đây thì bấm "Chấm lại".

## 1.8.1 (26/12/2026)

- **Chấm ngữ pháp**: đáp án dài trên ảnh giờ tự xuống dòng và nhỏ chữ cho vừa, không còn bị cắt mất chữ ở mép ảnh. Đáp án ngắn vẫn như cũ.
- Ô sửa đáp án bên phải tự cao lên để thấy cả câu.
- Bài đã chấm mở lại cũng được vẽ theo cách mới, không cần chấm lại.

## 1.8.0 (26/12/2026)

- **Chấm ngữ pháp**: nút **🔍 Xem ảnh gốc** trên bài có lỗi, mở ảnh chưa vẽ khung đỏ trong tab mới để so sánh. Mỗi bài một tab, bấm lại thì dùng lại tab đó.
- Có ở bài kéo thả, bài từ thư mục theo dõi và bài mở lại từ lịch sử. Copy ảnh và Tải ảnh vẫn lấy ảnh đã sửa.

## 1.7.0 (26/12/2026)

- **Chấm phát âm**: khoảng số lỗi tối đa (mặc định 2 đến 5) giờ đổi được trong file `.env`: `SPEAKING_MIN_ERRORS` và `SPEAKING_MAX_ERRORS`. Muốn số cố định thì đặt hai số bằng nhau.
- Sửa xong chạy lại `docker compose up -d`. Bài đã chấm giữ nguyên kết quả, bấm "Chấm lại" để áp dụng số mới.
- Điền sai (không phải số, nhỏ hơn 1, min lớn hơn max) thì app tự chỉnh và ghi cảnh báo vào log.

## 1.6.0 (25/12/2026)

- **Chấm phát âm**: mỗi bài nhắc tối đa **2 đến 5 lỗi**, số này được chọn ngẫu nhiên mỗi lần chấm (trước đây bài nhiều lỗi thường ra đủ 5 dòng).
- Lỗi đếm theo từ. Bài nhiều lỗi hơn thì giữ lỗi quan trọng nhất (âm cuối, từ mang nghĩa chính). Bài ít lỗi hơn thì ghi đúng số lỗi nghe được, không bắt thêm cho đủ.
- Danh sách lỗi trên card cũng theo giới hạn này, khớp với nhận xét.
- Bấm "Chấm lại" thì chọn số mới. Bài đã chấm trước đây giữ nguyên kết quả.
- Prompt mới chưa thử với AI thật.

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
