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
- **Mỗi lần thay đổi có ảnh hưởng tới người dùng**: tăng số trong `VERSION` (`MAJOR.MINOR.PATCH`: tính năng mới tăng số giữa, sửa lỗi tăng số cuối) và thêm mục mới **lên đầu** `RELEASE_NOTES.md` (tiếng Việt, ghi ngày). Smoke test kiểm tra bản trong `VERSION` phải có mục `## <version> ` trong release notes.

## Tính năng hiện có

1. **Chấm phát âm** (`/api/speaking`): nhận video hoặc audio.
   - ffmpeg tách âm thanh: mono, 16kHz, opus 24kbps (gửi audio rẻ hơn gửi video khoảng 8 lần).
   - Gemini trả về JSON: `transcript`, `ending_sounds[]`, `pronunciation[]`, `message`.
   - `message`: tiếng Việt, gọi "con". Dòng 1 nhận xét chung (tốc độ, độ rõ), mỗi dòng sau là `Từ "x": cách sửa`. Không khen hay động viên chung chung, không emoji. **Không chấm điểm.**
   - **Số lỗi tối đa ngẫu nhiên 2-5** (`speaking.pick_max_errors` -> `prompts.speaking_system(n)`, cả Gemini và Qwen; người dùng chọn 25/12/2026, từ 1.6.0; khoảng đổi trong `.env` bằng `SPEAKING_MIN_ERRORS`/`SPEAKING_MAX_ERRORS`, `speaking.error_range()` đọc lúc khởi động, điền sai thì tự chỉnh + cảnh báo log, từ 1.7.0): chọn lại mỗi lần gọi AI (kể cả "Chấm lại"), kết quả cache giữ nguyên. Đếm theo **từ**, `ending_sounds` + `pronunciation` cộng lại không quá n, `message` khớp hai danh sách. Là mức **tối đa**: ít lỗi hơn thì ghi đúng số nghe được; nhiều hơn thì giữ lỗi quan trọng nhất. Chỉ dặn trong prompt, code không cắt bớt. **Chưa thử với AI thật.**
   - Bỏ qua phần học sinh tự giới thiệu (chào, tên, tuổi, lớp): không nhận xét, không bắt lỗi; `transcript` vẫn ghi đủ.
   - Video chỉ có giọng học sinh. Mỗi video dưới 20 giây. Khoảng 30 bài mỗi ngày.
2. **Chấm ngữ pháp qua ảnh** (`/api/grammar`):
   - **PDF** (người dùng chọn 24/12/2026, từ 1.1.0): kéo thả/chọn file `.pdf` -> `POST /api/pdf-pages` (`grammar.pdf_pages`, thư viện `pypdfium2`, khoá `_pdf_lock`) vẽ mỗi trang thành JPEG cạnh dài 1600px -> trình duyệt (`splitPdf`) tạo mỗi trang một card ảnh `tên - trang N.jpg` rồi chấm như ảnh thường (không gửi PDF gốc cho AI: token mỗi trang gần bằng một ảnh, PDF có lớp chữ còn tốn thêm, và khung lỗi phải khớp ảnh canvas). Tối đa `PDF_MAX_PAGES` (10) trang; PDF hỏng/có mật khẩu -> 400. Thư mục theo dõi **chưa** nhận PDF.
   - Ảnh được xoay theo EXIF, thu nhỏ còn 1600px và lưu JPEG. Ảnh này dùng cho cả Gemini lẫn canvas, nên toạ độ khung luôn khớp.
   - **Không có đáp án sẵn.** Gemini tự đọc đề, tự giải, rồi trả về `corrections[]`, mỗi mục gồm `box_2d` ([ymin, xmin, ymax, xmax], thang 0–1000), `wrong`, `correct`, `reason`.
   - Prompt dặn khung ôm sát chữ sai, mỗi lỗi một khung, các khung không chồng nhau (`_BOX_RULES` trong prompts.py, dùng cho cả Gemini và Qwen).
   - **Số câu** (`number`, từ 1.3.0, người dùng chọn 25/12/2026): AI trả số câu như in trên đề ("Question 3"/"Câu 3" -> "3", số đầu câu "3."/"b)"), không thấy thì "". Trường **bắt buộc** trong `Correction` (google-genai đưa `default` vào schema gửi Gemini, chưa chắc API nhận); `QwenCorrection` có default "". Canvas chỉ ghi "3. goes" khi chữ đáp án phải dời ra xa (nhánh `!rect`, có mũi tên / `arrow`); danh sách lỗi ghi "Câu 3:". Gộp lỗi giữ số của lỗi đầu. Kết quả cũ không có `number` vẫn vẽ bình thường. MOCK xanh dương nhạt: số 1-5; hồng tím: câu `arrow` số 6, câu `choice` số 4.
   - **Trắc nghiệm** (bỏ trống: người dùng chọn 24/12/2026, từ 1.2.0; chọn sai + `type: "choice"`: 25/12/2026, từ 1.5.0): học sinh **chọn sai hoặc chưa chọn** thì prompt dặn khoanh vào **lựa chọn đúng in trên đề** (không khoanh lựa chọn sai), `wrong` = lựa chọn học sinh đã chọn ("" nếu chưa chọn), `correct` = lựa chọn đúng, `type: "choice"`: canvas **chỉ vẽ khung, không ghi chữ đáp án** (`it.choice`, `it.text=''`); danh sách lỗi vẫn ghi "Câu 3: A → C" hoặc "Chưa chọn → C". Áp dụng mọi dạng có lựa chọn in sẵn (A/B/C/D, khoanh/gạch chân từ đúng, chọn từ trong ngoặc). Lựa chọn in quá sát nhau thì `type: "arrow"` (Qwen cũng vậy): canvas **không vẽ khung**, đặt chữ đáp án cách lựa chọn ≥1,6 lần chiều cao chữ (`it.pointer`, `findFreeSpot`) và vẽ mũi tên đỏ chỉ vào lựa chọn; không đặt được thì quay về khung (có chữ). `_merge_near` chỉ gộp mục `box` có `wrong` (không gộp `choice`, `arrow`, `wrong` rỗng). Kết quả cũ (trắc nghiệm bỏ trống `type: "box"`) vẫn vẽ khung + chữ như trước. Bài điền bỏ trống giữ như cũ (khoanh chỗ trống, ghi chữ). Câu có nhiều đáp án đúng: người dùng bỏ qua, không xử lý riêng. MOCK: ảnh gần như toàn hồng tím -> 2 câu bỏ trống cùng hàng đáp án "B" + 1 câu chọn sai A -> C (đều `choice`) + 1 câu `arrow`. **Chưa thử với Gemini thật.**
   - **Không bắt lỗi oan** (prompt): chữ xấu, thiếu nét (t thiếu gạch, i thiếu chấm, nét chưa khép), chữ đã gạch bỏ; chỉ bắt chính tả khi rõ ràng sai/thiếu/thừa chữ cái. Code `grammar._clean()` còn: bỏ mục `wrong` = `correct` (so `_norm`: bỏ hoa thường, khoảng trắng, dấu câu; vd garden -> garden), **gộp lỗi cùng đáp án trên CÙNG MỘT DÒNG** (`_merge_near`: cách ≤ 6 lần cỡ chữ; bài chép từ lặp lại) thành một khung, đáp án ghi 1 lần; khác dòng hoặc xa hơn thì khoanh riêng từng chữ. Hướng dòng đoán theo khung (ảnh chụp xoay ngang thì chữ chạy dọc, khung cao hơn rộng).
   - **Bài nối** (`type: "match"`, mặc định `"box"`): `box_2d` = câu bên trái nối sai, `target_2d` = câu đúng cần nối (Qwen: `target_bbox_2d`). Canvas vẽ **đường đỏ nối** hai câu (chấm tròn hai đầu, không khung, không chữ; `canvas.dataset.links`). Thiếu `target_2d` hợp lệ thì thành khung thường. Kết quả cũ không có `type` vẽ như khung. MOCK: ảnh gần như toàn vàng -> 3 lỗi "Rug" sát nhau (gộp 1), 1 lỗi đáp án giống chữ (bị bỏ), 1 lỗi nối.
   - Frontend vẽ **khung chữ nhật đỏ** quanh lỗi và **chữ đỏ ghi đáp án** bên cạnh, trên canvas. Thứ tự ưu tiên vị trí chữ: bên phải, bên trái, phía trên, phía dưới, miễn không đè khung lỗi hay chữ đáp án khác. Không chỗ nào được (lỗi quá sát nhau) thì đặt chữ ở chỗ trống gần nhất (`findFreeSpot` quanh tâm khung, ưu tiên chỗ không có chữ trong ảnh, xa quá 30% cạnh ảnh thì chấp nhận đè chữ) và vẽ **mũi tên đỏ** từ chữ đáp án tới khung lỗi (`drawArrow`). `canvas.dataset.layout` dùng cho test. MOCK: ảnh gần như toàn xanh dương nhạt -> 5 lỗi sát nhau hình chữ thập.
   - **Lưu vào đáp án** (`saveAnswerBlock`, nút `.save-ans` trên mọi card ngữ pháp, kể cả "Không tên" và bài không có lỗi; chưa có lớp thì mờ): kết quả chấm chỉ có câu sai nên **bấm nút mới gọi AI** (`POST /api/results/{id}/answer-key` -> `service.read_answer_key` -> `grammar.read_answer_key`, luôn dùng Gemini, gửi ảnh đã lưu + lỗi giáo viên đã duyệt + đáp án đã dùng khi chấm). Trả về để **xem, sửa trước**, câu không đọc rõ nằm ở `skipped` (không đoán). Bấm Lưu: `POST /api/classes/{tên}/grammar-answer` **thêm vào cuối** đáp án ngữ pháp (người dùng chọn 16/12/2026), dạng `### Tên bài (ngày)` + mỗi câu một dòng; trùng tên bài thì cảnh báo. `GRAMMAR_ANSWER` dặn chỉ dùng đáp án của bài `###` khớp với ảnh. **Chưa thử với Gemini thật.**
     - **Tick trước khi chấm** (`wantAnswerOption`, `card._wantAns`): ô "Lưu vào đáp án lớp …" trên từng card ảnh đang chờ, mặc định tắt, chưa có lớp thì mờ. Chấm xong tự gọi AI đọc đáp án và mở ô xem trước, **không tự lưu** (người dùng chọn 19/12/2026).
     - **Lưu xong**: giữ ô đáp án (chỉ đọc), mờ cả hai nút "✓ Đã lưu…". Chấm lại thì ô bị xoá, nút bật lại; đáp án đã lưu của lớp **giữ nguyên** (người dùng chọn 19/12/2026).
   - **Tên học sinh trên ảnh**: khi còn ≥1 lỗi được chọn, có tên (không phải "Không tên") và tick "Ghi tên lên ảnh" (mặc định bật): nền đỏ bo nhẹ 4 góc, chữ trắng cỡ ≈1,5 lần chữ đáp án (tối đa W/14, tên dài thì thu nhỏ cho vừa chiều ngang). Vị trí do trình duyệt tự tìm (`buildInkGrid`: lưới ô, ô có độ tương phản > 45 hoặc tối là có chữ, nới 1 ô; `findFreeSpot`: tránh khung lỗi, chữ đáp án, mũi tên, chọn chỗ trống **gần tâm ảnh nhất**). Không có chỗ trống thì thêm dải trắng phía trên ảnh, tên ở giữa. `canvas.dataset.nameRect` dùng cho test.
   - Giáo viên có thể bỏ chọn lỗi Gemini đánh dấu nhầm hoặc sửa đáp án, ảnh vẽ lại ngay. Sau đó Copy ảnh (clipboard PNG) hoặc Tải ảnh.
   - **Xem ảnh gốc** (`.orig-img`, người dùng chọn 26/12/2026, từ 1.8.0): chỉ trên card có lỗi, mở `d.image` (ảnh đã chuẩn hoá, chưa vẽ) trong **tab mới** qua blob URL (Chrome chặn mở `data:` URL), tên tab `anh-goc-<id>` nên bấm lại dùng lại tab. Copy/Tải vẫn lấy ảnh đã sửa.
   - **Copy ảnh đã chọn** (`.copy-picked`, cạnh mỗi nút `.copy-all`; `pickedCards`, người dùng chọn 24/12/2026): ô tick "Chọn" (`.pick`) trên đầu card kéo thả, chỉ hiện khi card nằm trong `errorCards()`, mặc định tắt; copy giống "Copy tất cả" nhưng chỉ ảnh đã tick. `copySource` nhớ nhóm ảnh của lần copy gần nhất cho nút Thử lại / Tải ảnh về máy trong `#copyHelp`.
   - **Copy tất cả ảnh có lỗi** (`.copy-all`: trong toolbar và cuối trang; `copyAllImages`, người dùng chọn 21/12/2026: dán một lần vào Zalo Web phải ra ảnh rời): chỉ ảnh kéo thả đã chấm, còn ≥1 lỗi được chọn (`card._errCanvas`), bài thả trước đứng trước; khác tên học sinh thì `confirm`. Chrome chỉ copy được 1 ảnh/lần nên gửi JPEG tới `copy-anh/copy_helper.py` (chạy **ngoài Docker**, `127.0.0.1:8765`, Python + GTK3 qua X11/XWayland, chỉ nhận Origin `localhost:8000`), nó đưa `text/uri-list` vào clipboard (tên file **không dấu**: Chrome sập khi dán file tên có dấu nếu locale không phải UTF-8). Cài bằng `copy-anh/install.sh` (systemd user). **Windows**: `copy_helper.ps1` (PowerShell 5.1 có sẵn, `SetFileDropList`) + `install.ps1` (chép vào `%LOCALAPPDATA%\zalo-grader-copy`, shortcut trong Startup); hai file .ps1 phải giữ **UTF-8 có BOM**; phần HTTP đã test bằng pwsh trên Linux, **chưa thử trên Windows thật**. Không gọi được thì hiện hộp `#copyHelp` (`copyInstall`: lệnh theo hệ điều hành, Copy lệnh / Thử lại / Tải ảnh về máy), không tự tải ảnh. 1 ảnh thì dùng clipboard của trình duyệt.
   - **Ảnh không có lỗi**: prompt dặn trả `corrections: []`, `task_summary` và `message` rỗng; `grammar._clean()` cũng tự xoá hai trường này khi không còn lỗi (kể cả khi khung lỗi không hợp lệ bị bỏ hết). Chỉ giảm ~70 token đầu ra mỗi ảnh (~2% tổng, đã đo 12/2026: đầu vào ~1.870, thinking ~1.000-1.700 không đổi). Card chỉ hiện ảnh gốc + "✓ Không có lỗi" (`.no-err`) + Copy ảnh / Tải ảnh, không có nhận xét, danh sách lỗi, tick ghi tên; lịch sử ghi "✓ Không có lỗi". Video không đổi. MOCK: ảnh gần như toàn xanh lá -> không lỗi.
3. **Lớp, học sinh và đáp án theo lớp** (tuỳ chọn). Có thể thêm, đổi tên, xoá lớp trên giao diện.
   - **Lớp + học sinh nằm trong `lop-hoc/classes.json`** (`app/classes_store.py`, `CLASSES_FILE`; Docker mount `./lop-hoc:/srv/lop-hoc`), **commit vào git** để dùng chung giữa nhiều máy; người dùng tự commit, app không chạy git. Dạng `{"version":1,"classes":[{"name":"k1.1","students":["Bin"]}]}`, sắp xếp tự nhiên. **Tên lớp là ID** (không phân biệt hoa thường; API `/api/classes/{tên}`, form chấm gửi tên lớp trong `class_id`, `lastClass` lưu tên; không được chứa `\ / : * ? " < > |`).
   - Mỗi lần đọc so mtime/kích thước: file đổi (git pull) thì nạp lại, **thay thế toàn bộ**. File JSON hỏng (xung đột git): `ClassesFileError` (400), không ghi đè. Ghi: file tạm + `os.replace`; chạy bằng root thì `chown` theo chủ thư mục. Frontend nạp lại danh sách lớp khi quay lại tab.
   - Học sinh lưu bằng **nickname: chỉ từ đầu tiên** mỗi dòng (`classes_store.normalize_students`: bỏ số thứ tự/gạch đầu dòng, dấu câu hai đầu); trùng nickname trong lớp -> báo lỗi (dòng giống hệt nhau thì bỏ bớt).
   - Bảng `classes` cũ trong DB: `db._migrate_classes()` xuất ra JSON (nếu chưa có file), lưu bản sao đầy đủ `data/classes-backup-*.json`, chép đáp án sang `class_answers`, rồi DROP. Chưa có file và không có bảng cũ: tạo JSON với k1.1, k2.1, k2.2, k3.1, k3.2, k4.1, k4.2, k5, k6.1, k6.2, k7.
   - **Đáp án ở DB** (bảng `class_answers`, khoá = tên lớp, COLLATE NOCASE), không chia sẻ: mỗi lớp một ô `speaking_answer`, một ô `grammar_answer` (có thể gồm nhiều bài, mỗi bài bắt đầu bằng `###`). Đổi tên lớp thì đáp án đi theo, xoá lớp thì xoá đáp án. `db.list_classes()` trả về lớp đã gộp đáp án (`id` = tên).
   - Đáp án có thể chỉ có một phần: câu nào có thì chấm theo đáp án, câu nào không có thì Gemini tự giải (`SPEAKING_ANSWER`, `GRAMMAR_ANSWER` trong prompts.py).
   - Card **kéo thả** (`card._source==='upload'`): **lớp và tên chỉ đổi ở thanh trên** (người dùng quyết định 24/12/2026, thay quyết định 16/12 cho sửa tên riêng từng card). Trên card: `select.card-cls` disabled, `input.student` readonly, không gợi ý tên. `#stuInp` -> `syncStudent` ghi tên cho mọi card kéo thả (kể cả đã chấm); `#clsSel` -> `syncClass` đổi lớp mọi card, card đã chấm thì `confirm` chấm lại. Thiếu tên thì `ensureStudent` đưa con trỏ về `#stuInp`. Card thư mục/lịch sử giữ lớp, tên riêng. Lớp chọn gần nhất lưu localStorage `lastClass`.
   - Kéo thả **không chấm ngay**: card ở trạng thái `waiting` ("Chờ chấm"), nút "▶ Bắt đầu chấm (N bài)" (`#startBtn`) mới đẩy vào hàng đợi (kể cả bài có cache). `card._state`: waiting/queued/grading/retrying/done/error. Nút "Chấm lại" vẫn chấm ngay.
   - **Tự thử lại khi lỗi tạm thời** (`scheduleRetry`, `RETRY_DELAYS` = 1, 3, 5 giây; người dùng chọn 19/12/2026): card `_state='retrying'`, có nút "Thử lại ngay"; hết 3 lần thì dừng, phải bấm "Chấm lại". Áp dụng cả khi đọc đáp án. Lỗi AI do `main._ai_error` trả 502 kèm `retryable` (false khi có lượt lại sau hơn `RETRY_SOON`=120s, sai key, bị bộ lọc chặn); mất mạng và 5xx khác coi là tạm thời. Thư mục theo dõi có cơ chế riêng.
   - **Hỏi lại khi tải lại / đóng trang** (`pageBusy`, `beforeunload`): còn bài kéo thả chờ chấm, đang chấm, chờ thử lại, hoặc AI đang đọc đáp án.
   - **Tiêu đề trang** (`updateTitle`): `Bin · k1.1 – Chấm bài tiếng Anh` theo tên + lớp ở thanh trên; "Không tên" chỉ ghi lớp; chưa chọn học sinh thì tiêu đề gốc. Trạng thái chấm là **chấm tròn màu trên icon của tab** (`#favicon`, `updateFavicon`, `gradingStatus`; người dùng chọn 21/12/2026, trước đó để emoji trong tiêu đề nhưng không chỉnh nhỏ được): vàng `checking` (chờ lượt, đang chấm, chờ tự thử lại, AI đọc đáp án), đỏ `error` (còn bài lỗi hẳn), xanh dương `done` (xong hết, không còn bài chờ bấm chấm), xám `''` (chưa chấm). **Âm báo** (`playSound`, Web Audio, người dùng chọn 22/12/2026): hết lượt chấm (`soundDue`) thì kêu 1 lần, `done` 2 nốt lên, `error` 2 nốt xuống; còn bài chờ bấm chấm (xám) thì không kêu; nút `#sndBtn` bật/tắt, lưu localStorage `sound`, mặc định bật. Chrome chỉ cho phát sau khi đã bấm vào trang. Tính cả bài kéo thả lẫn thư mục theo dõi; bài thư mục đã xong/lỗi từ trước khi mở trang (`ibBefore`) không tính. Đổi `card._state` phải qua `setState()`.
   - Quản lý đáp án ngay trên màn hình chấm (nút "✎ Sửa đáp án"). **Tự lưu** (ngừng gõ 1s hoặc rời ô; `saveAnswers()`), chỉ PUT khi khác bản đã lưu; các lần lưu nối tiếp qua `ansChain`, đọc giá trị ngay lúc gọi để đổi lớp không ghi nhầm lớp (`ansCls` = lớp của nội dung đang sửa). `grade()` và "▶ Bắt đầu chấm" `await saveAnswers()` trước khi gửi bài (server chấm theo đáp án đã lưu). Đổi lớp không hỏi bỏ thay đổi mà tự lưu lớp cũ (`saveBeforeSwitch`); ẩn/đóng tab lưu bằng `keepalive`. "↶ Hoàn tác thay đổi" đưa về `ansBase` (lúc mở panel/chọn lớp) rồi lưu. Nút "✕ Đóng" ở giữa cuối panel.
   - **Lớp & học sinh** (nút "👥 Lớp & học sinh", panel `#clsPanel`): thêm (Enter), đổi tên tại chỗ, xoá lớp; sửa danh sách học sinh (textarea, mỗi dòng một học sinh, API nhận/trả `students` dạng text nhiều dòng, **bấm "Lưu danh sách"**, không tự lưu). Một học sinh học 2 lớp thì ghi ở cả hai. Nút "✕ Đóng" cuối panel (chưa lưu thì hỏi bỏ thay đổi). Tổng số lớp + học sinh (`updateClsSummary`: cộng từng lớp, học sinh 2 lớp đếm 2 lần) hiện trong nút (`#clsSumBar`) và đầu danh sách lớp (`#clsSumHead`).
   - **Tên học sinh bắt buộc** ở card kéo thả (`ensureStudent`: Bắt đầu chấm, Chấm lại, đổi lớp chấm lại). Không muốn chọn thì chọn **"Không tên"** (`NO_NAME`, đầu danh sách gợi ý): server lưu `student=''` (`main._student`), ảnh không ghi tên, ẩn ô tick. API: không gửi tên = `None` = giữ tên đã lưu trong cache; "Không tên" = xoá tên. Vẫn gõ được tên chưa có trong lớp. Thư mục theo dõi không đoán được tên thì là "Không tên".
   - **Gợi ý tên** (`#acBox`, tự làm, không dùng `<datalist>`): không phân biệt dấu (`fold`), mỗi từ gõ khớp đầu một từ trong tên, tối đa 8 tên. Tên chưa có trong lớp: dòng "+ Thêm … vào lớp" (không tự thêm khi chấm).
     - Ô ở thanh trên (`isSharedInput`: chỉ `#stuInp`): gợi ý **mọi lớp**, lớp đang chọn lên đầu, luôn kèm tên lớp. **Chọn tên thì tự chọn lớp** của học sinh đó (`selectClassOf` -> `syncClass`: đổi `#clsSel`, mọi card, nạp lại đáp án). Gõ tay rồi rời ô (`change`): tên chỉ có ở 1 lớp và không có ở lớp đang chọn thì tự chọn lớp đó; bỏ qua nếu giá trị là tên vừa chọn từ gợi ý (`input._acPicked`) để không đè lựa chọn lớp sau đó.
     - Card thư mục/lịch sử (lớp cố định): chỉ gợi ý theo lớp của card.
   - Watcher: `db.match_student()` đổi tên lấy từ tên file sang nickname trong lớp nếu khớp đúng 1 tên khi bỏ dấu (so cả tên lẫn từ đầu tiên: `bin_nguyen` -> "Bin").
4. **Lưu kết quả (cache + lịch sử)** trong bảng `results`, tự xoá sau `RETENTION_DAYS` (mặc định **3**, giảm từ 30 ngày 25/12/2026) ngày **kể từ lúc chấm**. Việc dọn chạy khi khởi động và mỗi 24 giờ; có xoá thì `db.vacuum()` (VACUUM + cắt WAL) để file DB nhỏ lại. Dọn hàng chờ thư mục theo dõi chỉ xoá bản ghi `graded`/`done` (bài bỏ qua, file cũ, lỗi giữ lại để không hiện lại như bài mới).
   - **Dung lượng + Xoá cache** (1.4.0, người dùng chọn 25/12/2026): `GET /api/cache` (`db.cache_info`: số bài, byte ảnh + dữ liệu, kích thước file DB kể cả -wal/-shm) hiện ở tiêu đề "Lịch sử chấm" (`#hInfo`) và `#cacheInfo`; nút `#cacheClear` -> `confirm` -> `DELETE /api/cache` (`db.clear_cache`): xoá **toàn bộ** `results` rồi VACUUM; giữ đáp án lớp, thống kê (`_detach_stats`), bài thư mục `graded` chuyển `done`. Không cho xoá khi trang đang chấm/đọc đáp án (`pageBusy`, `ibBusy`) hoặc thư mục theo dõi đang chấm (409). Card đã chấm trên màn hình vẫn hiện, copy được, nhưng lưu chỉnh sửa/Lưu đáp án sẽ báo không tìm thấy kết quả.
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
   - Frontend chỉ hỏi `/api/inbox` mỗi 5s khi đang quét hoặc còn bài đang chấm (kể cả khi tab bị ẩn, để tiêu đề trang cập nhật); card có nút "✓ Xong"; video nghe lại qua `/api/inbox/{id}/file`.

## Kiến trúc

```
app/main.py        FastAPI; API chấm bài, lớp/đáp án, lịch sử, /api/inbox; vòng dọn dữ liệu + vòng quét thư mục; phục vụ static
app/db.py          SQLite (data/grader.db, đổi bằng DATA_DIR): class_answers, results, inbox; cache, history, purge_expired(); hàm lớp gộp JSON + đáp án
app/classes_store.py  lớp + học sinh trong lop-hoc/classes.json (git): đọc lại khi file đổi, ghi file tạm rồi đổi tên
copy-anh/          chạy ngoài Docker: đưa nhiều ảnh vào clipboard. Linux: copy_helper.py + install.sh (systemd user); Windows: copy_helper.ps1 + install.ps1 (Startup)
lop-hoc/classes.json  danh sách lớp + nickname học sinh (commit vào git)
app/service.py     grade(): chọn AI (gemini/alibaba), cache theo AI, 2 làn giới hạn số bài cùng lúc, chuyển Alibaba -> Gemini khi lỗi, ghi grading_stats; edit_metrics()
app/qwen.py        Alibaba Qwen qua openai SDK (stream), xoay vòng model Qwen, parse JSON
app/stats.py       compute(): so sánh model; by_class() theo lớp/học sinh, by_month() theo tháng
app/static/thong-ke.html  trang thống kê: theo lớp, học sinh, tháng; so sánh AI; tỷ giá + bảng giá sửa được
app/watcher.py     thư mục theo dõi: start()/stop(), scan_once(), process(), run_loop() (tự dừng khi rảnh)
app/gemini.py      generate_json(): structured output (pydantic schema), xoay vòng GEMINI_MODELS khi 429/5xx/model lỗi, MOCK_GEMINI; GeminiError.code/.retryable/.retry_at; models_status()
app/speaking.py    extract_audio() + grade() + SpeakingResult
app/grammar.py     pdf_pages() (PDF -> ảnh từng trang) + prepare_image() + _clean() kẹp toạ độ box + GrammarResult; hỗ trợ HEIC
VERSION, RELEASE_NOTES.md  số version + ghi chú phát hành (Dockerfile chép vào /srv); GET /api/version trả cả hai, header hiện "v…" (#verBtn), bấm mở hộp #relNotes (markdown tối giản mdLite)
app/prompts.py     TẤT CẢ prompt và cách xưng hô (sửa ở đây để đổi giọng văn)
app/static/index.html  vanilla JS: hàng đợi phía client (5 file cùng lúc), card kết quả, canvas draw(), panel đáp án, lịch sử
tests/smoke_test.py    kiểm tra endpoint, cache, lịch sử, dọn dữ liệu ở chế độ MOCK (không cần API key, DB tạm)
tests/ui_drop_test.mjs kéo thả THẬT qua Chrome (CDP Input.dispatchDragEvent) vào nhiều vị trí; nút Bắt đầu chấm; đồng bộ lớp/tên; vị trí tên trên ảnh; copy tất cả / đã chọn; banner trả phí. Cần server MOCK (DB sạch: chạy lại trên DB cũ thì trúng cache, test hỏng) + playwright-core
```

Stack: Python 3.12, FastAPI, google-genai SDK, Pillow (+pillow-heif), pypdfium2, ffmpeg, Docker.
Gemini: **gói miễn phí** của AI Studio, **xoay vòng nhiều model** qua `GEMINI_MODELS` (danh sách, thử lần lượt). Mặc định: 3.8-flash, 3.7-flash, 3.6-flash, 3.5-flash. **Không dùng bản lite** (chấm ảnh ngữ pháp kém) và 2.5-flash (Google báo 404 "no longer available to new users"), bỏ 13/12/2026. `GEMINI_MODEL` cũ chỉ được đưa lên đầu nếu khác `gemini-flash-latest` (alias này chung hạn mức với một model trong danh sách).
- 429 theo ngày (quotaId chứa `PerDay`) -> bỏ qua model đến nửa đêm giờ Thái Bình Dương (`next_reset()`); 429 theo phút -> bỏ qua theo `retryDelay` (mặc định 60s); 404/403/400 "model not found/not supported" -> bỏ qua đến khi khởi động lại; 5xx -> thử lại 1 lần sau 3s rồi bỏ qua 30s; 400 khác (dữ liệu, API key) -> báo lỗi luôn, không đổi model. Trạng thái model lưu trong bộ nhớ; số lần gọi theo ngày lưu bảng `model_usage`.
- **Dropdown "AI"** (`service.CHOICES`, `/api/providers` trả `current` = id lựa chọn, `PUT /api/settings/provider`), lưu **trong bộ nhớ**, áp dụng cho cả upload lẫn watcher: `mix` "Video: Alibaba Qwen · Ảnh: Gemini" (**mặc định** khi có `DASHSCOPE_API_KEY`, không có thì mờ), `gemini-auto` "Gemini (miễn phí → trả phí khi hết lượt)" (mặc định khi chỉ có key Gemini trả phí, không có key nào thì mặc định `gemini`), `gemini-paid` "Gemini (chỉ trả phí, nhanh)" (cả video lẫn ảnh; `gemini.paid_first`: gọi key trả phí trước, làn trả phí; key lỗi hoặc đủ giới hạn ngày thì tự dùng key miễn phí, card ghi "miễn phí"; người dùng quyết định 18/12/2026), `gemini` "chỉ miễn phí", `alibaba` (**ẩn** trừ khi `ENABLE_ALIBABA=1`). Các lựa chọn Gemini dùng chung provider `gemini` (cache, lịch sử); `service.get_provider(kind)` trả provider theo loại bài.
- **Alibaba lỗi thì tự chuyển sang Gemini** (người dùng quyết định 15/12/2026): `service.grade()` bắt `GeminiError` của Alibaba, chấm bằng Gemini (`allow_paid` bật trừ khi chọn "chỉ miễn phí"), lưu với `provider=gemini` và `usage.fallback = {from, reason}` -> cảnh báo trên card + toast. Lần sau vẫn thử Alibaba trước. Cả hai lỗi: lỗi ghi cả hai lý do, `retry_at` sớm hơn. File hỏng (ValueError) không chuyển AI.
- **Số bài cùng lúc** (`service._slot`, 2 làn): `MAX_CONCURRENCY` (2) cho Gemini miễn phí, `MAX_CONCURRENCY_PAID` (6) cho Alibaba và Gemini khi `gemini.will_use_paid()`; bài đang chờ tự đổi làn. Client gửi 5 bài cùng lúc, **không tăng thêm** vì Chrome chỉ mở 6 kết nối/máy chủ. Giới hạn bài trả phí/ngày có giữ chỗ (`_reserve_paid`).
- **Gemini trả phí dự phòng** (`GEMINI_API_KEY_PAID`, project riêng đã bật billing): `gemini.allow_paid` (service đặt theo lựa chọn). `generate_json` thử `MODELS` bằng key miễn phí (`_try_models`); không được (hết lượt/5xx/không dùng được) thì thử `GEMINI_PAID_MODELS` (mặc định gemini-3.8-flash) bằng key trả phí, tối đa `GEMINI_PAID_DAILY_LIMIT` (150) bài/ngày (đếm `model_usage` các model có hậu tố `@paid`, cùng ngày hạn mức Thái Bình Dương). Trạng thái model trả phí lưu `_state["<model>@paid"]`. `usage.paid = true` -> card ghi "trả phí" (ghi chú giờ chấm trên card và lịch sử luôn có model + nhãn miễn phí/trả phí (trên card: `feeTag(paid, true)`, class `.fee` to, nền đậm chữ trắng, trả phí có 💰; bảng lịch sử giữ cỡ nhỏ), `service.is_paid`: Alibaba luôn trả phí, `GEMINI_PAID=1` thì Gemini cũng trả phí), `grading_stats.paid` (migration tự thêm cột) -> thống kê tính tiền thật cho bài đó. `/api/models` có thêm `paid` {configured, enabled, first, models, used_today, limit}. Đã thử 13/12/2026: mức suy nghĩ thấp rẻ hơn ~80% nhưng bắt nhầm lỗi, nên giữ mặc định; 2.5-flash không còn cho tài khoản mới.
- **Alibaba Qwen (trả phí)** (`app/qwen.py`): chấm video (lựa chọn `mix`), **chưa thử với video thật**. Chấm ảnh bị ẩn: đã thử thật 13/12/2026, `qwen3-vl-plus` chấm ảnh rất kém (giải sai, toạ độ gần như bịa); `qwen3-vl-flash` không có ở Singapore. Cần `ENABLE_ALIBABA=1` + `DASHSCOPE_API_KEY` (Singapore, `DASHSCOPE_BASE_URL`) mới hiện lựa chọn `alibaba` (chấm cả ảnh) trong dropdown (MOCK thì dùng được).
  - Phát âm: `QWEN_SPEAKING_MODELS` (qwen3.8-omni-flash), audio gửi **mp3** (`extract_audio(fmt="mp3")`). Ngữ pháp: `QWEN_GRAMMAR_MODELS` (qwen3-vl-plus, qwen3-vl-flash), prompt `GRAMMAR_SYSTEM_QWEN` xin `bbox_2d` [x1,y1,x2,y2] 0-1000 -> `grammar.from_qwen()` đổi sang `box_2d` (toạ độ > 1000 coi là pixel).
  - Luôn `stream=True` (Omni chỉ hỗ trợ streaming). Không dùng structured output: `prompts.JSON_ONLY` + `qwen.parse_json()` + pydantic, JSON sai thì nhắc lại 1 lần.
  - Lỗi: 401/InvalidApiKey và Arrearage (hết tiền, code 402) báo ngay; FreeTierOnly -> bỏ model đó; 429/Throttling -> còn model cùng loại khác thì đổi model, không còn thì chờ 2 rồi 5 giây thử lại, vẫn lỗi thì bỏ 60s; 404 -> bỏ đến khi khởi động lại; 5xx/mạng -> thử lại 1 lần; 403 "Access denied by API-Key restrictions" (key giới hạn model) -> báo lỗi luôn. Mọi lỗi này đều dẫn tới chuyển sang Gemini.
  - Cache theo `provider` (cột `results.provider`, migration tự thêm cột cho DB cũ). `usage.provider` + `usage.model` hiện trên card.
- **Banner trả phí** (`#paidBanner` đầu `#stickyTop`, `renderPaidBanner`, gọi từ `loadProviders` + `loadModels`; người dùng yêu cầu 24/12/2026): hiện khi chọn `alibaba`, `mix` (ghi rõ ảnh Gemini miễn phí hay trả phí), `gemini-paid` còn lượt trả phí hôm nay, hoặc `gemini-auto` đã hết lượt miễn phí và đang dùng key trả phí; kèm số bài trả phí hôm nay/giới hạn.
- **Trang `/thong-ke.html`** (`app/stats.py`, `GET /api/stats`, `GET/PUT /api/prices`): bảng `grading_stats` (giữ `STATS_DAYS`=365; có tên lớp + nickname, không có bài làm) ghi mỗi lần thật sự gọi AI: model, thời gian, token; `PUT /api/results/{id}` cập nhật số lỗi bỏ chọn / đáp án sửa / nhận xét sửa (`service.edit_metrics`) làm thước đo chất lượng. Bảng `prices` (USD/1M token, token suy nghĩ tính giá đầu ra) điền sẵn giá 12/2026 chưa xác minh, sửa trên trang. Gemini miễn phí: chi phí thực tế 0 (trừ khi `GEMINI_PAID=1`). Biểu đồ: Gemini `#257de0`, Alibaba `#f47230` (đã chạy validator dataviz; cam < 3:1 nên luôn có nhãn + bảng).
  - **Theo lớp, học sinh, tháng** (`classes`, `total`, `months` trong `/api/stats?days=|month=YYYY-MM&kind=`; tháng theo giờ Việt Nam): số bài, lượt gọi, token, chi phí thực tế và "nếu trả phí hết". Số bài = học sinh + file khác nhau (chấm lại không tăng); bài từ cache không tính. Tiền hiện VND + USD, tỷ giá lưu bảng `settings` (`usd_vnd`, mặc định 26000, `PUT /api/settings/usd-vnd`). `kind='answer'` = lượt đọc đáp án, tính cho lớp ở dòng "Lưu đáp án", không tính là bài.
  - Cột `class_name`/`student` NULL = số liệu cũ không rõ, `''` = không có lớp/không tên. Sửa tên trên card (`_sync_stats_owner`) hoặc đổi tên lớp thì đổi theo; xoá lớp/lịch sử vẫn giữ số liệu, `result_id` đặt NULL (`_detach_stats`) vì SQLite dùng lại id.
- Tất cả model (kể cả key trả phí nếu được dùng) hết lượt -> `GeminiError(code=429, retry_at=...)`; watcher hẹn `next_try_at` theo `retry_at`, không tính vào số lần thử. `usage.model` = model thực sự đã chấm (hiện trên card, lịch sử). `GET /api/models` + nút "Model" ở header.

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
  - 12/12/2026: key gọi được các model trong danh sách mặc định; đã thử thật: 3.8 và 3.7 hết lượt ngày, xoay sang 3.6-flash chấm được (prompt chữ). Chưa kiểm tra chất lượng chấm của từng model với bài thật.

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
- Kéo thả: **cả cửa sổ** nhận file (listener ở `window`, lớp phủ `#dropOverlay`, đếm `dragDepth` để không nhấp nháy). **Không** gán `dataTransfer.dropEffect`: nguồn kéo chỉ cho phép move/link (trình quản lý file, Zalo...) sẽ bị Chrome chặn thả (lỗi đã gặp ở 0c31124). Trước đây chỉ khung nét đứt nhận nên thả lệch là bị bỏ qua im lặng. Loại file đoán theo đuôi khi `file.type` rỗng; file 0 byte và kéo không kèm file (vd từ cửa sổ Zalo) có thông báo. Card kéo thả nằm ngay dưới thanh chọn lớp, trên khu vực thư mục theo dõi và lịch sử.
- Giao diện: `.classbar` + 2 panel + `.toolbar` nằm trong `#stickyTop` (`position:sticky`, chỉ dính trong `.cards-zone` = vùng card kéo thả; khung `.drop` không dính). Lớp + tên học sinh (thanh trên và mọi card) chữ to, đậm, đỏ. Màu riêng: nhãn Ngữ pháp tím (`.tag.k-grammar`), Phát âm xanh lá (`.tag.k-speaking`), Chấm lại vàng cam, Đóng/Xoá tất cả đỏ, ✓ Xong xanh lá, Sửa đáp án xanh ngọc, **đỏ khi lớp đang chọn có đáp án** video hoặc ngữ pháp (`#ansToggle.has-ans`, đặt trong `updateAnsInfo`), Lớp & học sinh xanh tím than.
- `navigator.clipboard.write` (copy ảnh) chỉ chạy trên `localhost` hoặc HTTPS.
- Khi chọn Alibaba: giọng nói và ảnh bài làm của học sinh được gửi tới Alibaba Cloud (Singapore). Đã ghi trong README.
- Thư mục theo dõi (`bai-nop/`, đã gitignore) cũng chứa bài của học sinh. Container chạy bằng root nên trên Linux file trong `da-cham/` thuộc root.
- Thư mục `data/` (volume Docker `./data:/srv/data`, đã gitignore) chứa tên, ảnh bài làm và nhận xét của học sinh. Chỉ nằm trên máy giáo viên.
- `lop-hoc/classes.json` **có commit vào git** nhưng chỉ chứa tên lớp và nickname (từ đầu tiên) của học sinh, theo quyết định của người dùng (12/12/2026). Không đưa đáp án, tên đầy đủ hay dữ liệu chấm vào file này.
- Phần giao diện và prompt đều dùng tiếng Việt. Giữ nguyên tiếng Việt khi sửa.
