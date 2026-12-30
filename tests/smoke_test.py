"""Smoke test ở chế độ MOCK (không gọi Gemini). Cần ffmpeg trong PATH.
Chạy: python tests/smoke_test.py
"""
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["MOCK_GEMINI"] = "1"
os.environ["DRIVE_REMOTE"] = "off"   # có test tắt MOCK khi vòng nền đang chạy: không bao giờ đụng Drive thật
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grader-test-")  # DB riêng cho test
os.environ["INBOX_DIR"] = tempfile.mkdtemp(prefix="grader-inbox-")
os.environ["CLASSES_FILE"] = str(Path(tempfile.mkdtemp(prefix="grader-classes-")) / "classes.json")  # không đụng lop-hoc/ thật
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def make_video(freq: int = 440) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "v.mp4"
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=5",
             "-f", "lavfi", "-i", f"sine=frequency={freq}", "-t", "2", "-shortest", str(out)],
            check=True,
        )
        return out.read_bytes()


def make_image() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1800), "white").save(buf, format="JPEG")
    return buf.getvalue()


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["mock"] is True


def test_version():
    root = Path(__file__).resolve().parents[1]
    v = client.get("/api/version").json()
    assert v["version"] == (root / "VERSION").read_text(encoding="utf-8").strip()
    assert v["notes"].startswith("# Ghi chú phát hành") and f"## {v['version']} " in v["notes"]   # bản hiện tại phải có mục trong release notes


def test_speaking():
    r = client.post("/api/speaking", files={"file": ("hs.mp4", make_video(), "video/mp4")}, )
    assert r.status_code == 200, r.text
    assert r.json()["message"]
    assert r.json()["usage"]["total"] > 0


def test_speaking_random_max_errors():
    from app import gemini, prompts, qwen, speaking

    low, high = speaking.MIN_ERRORS, speaking.MAX_ERRORS
    assert {speaking.pick_max_errors() for _ in range(2000)} == set(range(low, high + 1))
    real = gemini.MOCK, gemini.generate_json, qwen.generate_json, speaking.extract_audio, speaking.pick_max_errors
    sent = []
    try:
        gemini.MOCK = False
        speaking.extract_audio = lambda *a, **k: b"audio"
        gemini.generate_json = lambda parts, schema, system, **kw: sent.append(system)
        qwen.generate_json = lambda kind, parts, schema, system: sent.append(system)
        for n in (2, 5):   # mỗi lần chấm chọn lại số, cả hai AI đều nhận đúng số đó
            speaking.pick_max_errors = lambda n=n: n
            for provider in ("gemini", qwen.PROVIDER):
                speaking.grade(b"x", "a.mp4", "This is my pen.", provider)
                assert sent[-1] == prompts.speaking_system(n) and f"TỐI ĐA {n} lỗi" in sent[-1]
                assert "<<" not in sent[-1]
        assert len(sent) == 4
    finally:
        gemini.MOCK, gemini.generate_json, qwen.generate_json, speaking.extract_audio, speaking.pick_max_errors = real


def test_speaking_error_range_env():
    from unittest.mock import patch

    from app import speaking

    cases = [
        (None, None, (2, 5)),    # không có trong .env
        ("", " ", (2, 5)),       # để trống
        ("1", "3", (1, 3)),
        ("3", "3", (3, 3)),
        ("abc", "4", (2, 4)),    # không phải số -> mặc định
        ("0", "-2", (1, 1)),
        ("6", "3", (3, 6)),      # min > max -> đổi chỗ
    ]
    for low, high, expected in cases:
        env = {"SPEAKING_MIN_ERRORS": low, "SPEAKING_MAX_ERRORS": high}
        with patch.dict(os.environ):
            for name, value in env.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value
            assert speaking.error_range() == expected, (low, high)


def test_speaking_bad_file():
    r = client.post("/api/speaking", files={"file": ("bad.mp4", b"not a video", "video/mp4")})
    assert r.status_code == 400


def test_grammar():
    r = client.post("/api/grammar", files={"file": ("bai.jpg", make_image(), "image/jpeg")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["image"].startswith("data:image/jpeg;base64,")
    assert all(len(c["box_2d"]) == 4 for c in d["corrections"])
    assert d["usage"]["total"] > 0


def _pdf(n: int, size=(300, 420)) -> bytes:
    pages = [Image.new("RGB", size, (255, 255, 255)) for _ in range(n)]
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:])
    return buf.getvalue()


def test_pdf_pages():
    r = client.post("/api/pdf-pages", files={"file": ("bai.pdf", _pdf(2), "application/pdf")})
    assert r.status_code == 200, r.text
    pages = r.json()["pages"]
    assert len(pages) == 2 and all(p.startswith("data:image/jpeg;base64,") for p in pages)
    import base64
    im = Image.open(io.BytesIO(base64.b64decode(pages[0].split(",", 1)[1])))
    assert max(im.size) == 1600 and abs(im.size[0] / im.size[1] - 300 / 420) < 0.01   # cạnh dài 1600, giữ tỷ lệ trang
    # trang PDF chấm như ảnh bình thường
    g = client.post("/api/grammar", files={"file": ("bai - trang 1.jpg", base64.b64decode(pages[0].split(",", 1)[1]), "image/jpeg")})
    assert g.status_code == 200, g.text
    r = client.post("/api/pdf-pages", files={"file": ("dai.pdf", _pdf(11, (50, 50)), "application/pdf")})
    assert r.status_code == 400 and "11 trang" in r.json()["detail"]
    r = client.post("/api/pdf-pages", files={"file": ("hong.pdf", b"%PDF-1.4 rac", "application/pdf")})
    assert r.status_code == 400 and "PDF" in r.json()["detail"]


def test_preview_heic():
    # HEIC: Chrome không mở được -> server đổi sang JPEG để xem trước, không chấm, không lưu
    import base64
    before = len(client.get("/api/history").json())
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (200, 180, 160)).save(buf, format="HEIF")
    r = client.post("/api/preview", files={"file": ("iphone.heic", buf.getvalue(), "")})
    assert r.status_code == 200, r.text
    im = Image.open(io.BytesIO(base64.b64decode(r.json()["image"].split(",", 1)[1])))
    assert im.format == "JPEG" and im.size == (640, 480)
    assert client.post("/api/preview", files={"file": ("hong.heic", b"rac", "")}).status_code == 400
    assert len(client.get("/api/history").json()) == before


def test_grammar_no_errors():
    # MOCK: ảnh xanh lá = bài không có lỗi -> không có tóm tắt / nhận xét, lịch sử ghi "Không có lỗi"
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (20, 200, 40)).save(buf, format="JPEG")
    d = client.post("/api/grammar", files={"file": ("dung-het.jpg", buf.getvalue(), "image/jpeg")}).json()
    assert d["corrections"] == [] and d["message"] == "" and d["task_summary"] == ""
    assert d["image"].startswith("data:image/jpeg;base64,")
    row = next(r for r in client.get("/api/history?q=dung-het").json())
    assert row["summary"] == "✓ Không có lỗi"

    from app.grammar import Correction, GrammarResult, _clean
    r = _clean(GrammarResult(task_summary="x", message="Khen", corrections=[
        Correction(number="", type="box", target_2d=[], box_2d=[0, 0, 0, 0], wrong="a", correct="b", reason="")]))   # khung lỗi không hợp lệ bị bỏ -> coi như không lỗi
    assert r.corrections == [] and r.message == "" and r.task_summary == ""


def test_grammar_clean_merge_and_match():
    from app.grammar import Correction, GrammarResult, QwenCorrection, QwenGrammarResult, _clean, from_qwen
    C = lambda box, wrong, correct, **kw: Correction(**{"type": "box", "target_2d": [], "number": "", **kw}, box_2d=box, wrong=wrong,
                                                     correct=correct, reason="")
    r = _clean(GrammarResult(task_summary="x", message="m", corrections=[
        C([100, 100, 140, 190], "Rgu", "Rug"), C([100, 220, 140, 310], "Rgu", "Rug"),   # cùng dòng, sát nhau -> gộp
        C([100, 800, 140, 890], "Rug", "rug."),                                          # giống đáp án -> bỏ
        C([500, 100, 540, 190], "Rgu", "Rug"),                                           # cùng lỗi nhưng xa -> giữ riêng
        C([100, 340, 140, 430], "go", "goes"),                                           # khác đáp án -> giữ riêng
        C([600, 80, 640, 380], "a", "b", type="match", target_2d=[700, 600, 740, 920]),
        C([800, 80, 840, 380], "a", "b", type="match", target_2d=[]),                     # thiếu câu đúng -> khung thường
    ]), (1000, 1000))
    boxes = [(c.type, c.box_2d, c.correct) for c in r.corrections]
    assert boxes[0] == ("box", [100, 100, 140, 310], "Rug") and r.corrections[0].wrong == "Rgu", boxes
    assert ("box", [500, 100, 540, 190], "Rug") in boxes and ("box", [100, 340, 140, 430], "goes") in boxes
    assert not any(b[2] == "rug." for b in boxes)
    m = [c for c in r.corrections if c.type == "match"]
    assert len(m) == 1 and m[0].target_2d == [700, 600, 740, 920]
    assert any(c.box_2d == [800, 80, 840, 380] and c.type == "box" for c in r.corrections)
    assert len(r.corrections) == 5

    # trắc nghiệm bỏ trống (wrong rỗng): cùng hàng cùng đáp án vẫn khoanh riêng; type "choice"/"arrow" giữ nguyên, không gộp
    r = _clean(GrammarResult(task_summary="x", message="m", corrections=[
        C([200, 150, 240, 210], "", "B"), C([200, 300, 240, 360], "", "B"),
        C([500, 400, 530, 450], "", "an", type="arrow"), C([500, 460, 530, 510], "", "an", type="arrow"),
        C([700, 100, 740, 160], "A", "C", type="choice"), C([700, 200, 740, 260], "A", "C", type="choice"),   # chọn sai, cùng hàng
    ]), (1000, 1000))
    assert [c.type for c in r.corrections] == ["box", "box", "arrow", "arrow", "choice", "choice"], [(c.type, c.box_2d) for c in r.corrections]
    q = from_qwen(QwenGrammarResult(task_summary="", message="", corrections=[
        QwenCorrection(type="arrow", number="6", bbox_2d=[400, 500, 450, 530], wrong="", correct="an", reason=""),
        QwenCorrection(type="choice", bbox_2d=[100, 200, 160, 240], wrong="A", correct="C", reason="")]), 1000, 1000)
    assert q.corrections[0].type == "arrow" and q.corrections[0].box_2d == [500, 400, 530, 450] and q.corrections[0].number == "6"
    assert q.corrections[1].type == "choice" and q.corrections[1].target_2d == []
    from app import prompts
    for p in (prompts.GRAMMAR_SYSTEM, prompts.GRAMMAR_SYSTEM_QWEN):
        assert '"choice"' in p and "KHÔNG khoanh lựa chọn sai" in p
    # gộp lỗi lặp lại: giữ số câu của lỗi đầu tiên
    r = _clean(GrammarResult(task_summary="", message="", corrections=[
        C([100, 100, 140, 190], "Rgu", "Rug", number="4"), C([100, 220, 140, 310], "Rgu", "Rug", number="4")]), (1000, 1000))
    assert len(r.corrections) == 1 and r.corrections[0].number == "4"

    # cùng dòng, cách vài chữ -> gộp; dòng kề -> khoanh riêng
    G = lambda *bs, size=(1000, 1000): sorted(c.box_2d for c in _clean(GrammarResult(  # noqa: E731
        task_summary="", message="", corrections=[C(b, "Foder", "Folder") for b in bs]), size).corrections)
    assert G([100, 100, 130, 200], [104, 320, 134, 420], [145, 100, 175, 200]) == [[100, 100, 134, 420], [145, 100, 175, 200]]
    # ảnh xoay ngang (chữ chạy dọc): chữ ở 3 chỗ xa nhau không gộp thành khung khổng lồ, 1 dòng dọc thì gộp
    far = [[190, 555, 270, 600], [185, 265, 600, 310], [600, 750, 665, 781]]
    assert G(*far, size=(720, 1280)) == sorted(far)
    assert G([200, 280, 260, 310], [300, 275, 360, 305], size=(720, 1280)) == [[200, 275, 360, 310]]

    q = from_qwen(QwenGrammarResult(task_summary="", message="", corrections=[
        QwenCorrection(type="match", bbox_2d=[80, 600, 380, 640], target_bbox_2d=[600, 700, 920, 740], wrong="a",
                       correct="b", reason=""),
        QwenCorrection(bbox_2d=[10, 20, 30, 40], wrong="x", correct="y", reason="")]), 1000, 1000)
    assert q.corrections[0].type == "match" and q.corrections[0].target_2d == [700, 600, 740, 920]
    assert q.corrections[1].type == "box" and q.corrections[1].target_2d == []

    # MOCK ảnh vàng: 3 lỗi giống nhau gộp 1, lỗi "garden -> Garden." bị bỏ, 1 lỗi nối
    buf = io.BytesIO()
    Image.new("RGB", (1000, 800), (240, 230, 40)).save(buf, format="JPEG")
    d = client.post("/api/grammar", files={"file": ("noi-cau.jpg", buf.getvalue(), "image/jpeg")}).json()
    assert [c["type"] for c in d["corrections"]] == ["box", "match"], d["corrections"]
    assert d["corrections"][0]["box_2d"] == [100, 100, 140, 430] and d["corrections"][1]["target_2d"]


def test_grammar_resizes():
    from app.grammar import MAX_SIDE, prepare_image

    im = Image.open(io.BytesIO(prepare_image(make_image())))
    assert max(im.size) <= MAX_SIDE


def make_text_image(turn: int = 0) -> bytes:
    """Trang chữ in, sau đó xoay NGƯỢC chiều kim đồng hồ turn độ (muốn thẳng lại thì xoay theo chiều kim đồng hồ turn độ)."""
    from PIL import ImageDraw, ImageFont

    im = Image.new("RGB", (900, 1200), "white")
    d = ImageDraw.Draw(im)
    for i in range(12):
        d.text((60, 60 + i * 80), "Where does your mother work every morning", font=ImageFont.load_default(36), fill="black")
    buf = io.BytesIO()
    im.rotate(turn, expand=True).save(buf, format="PNG")
    return buf.getvalue()


def test_auto_rotate():
    from app import grammar, orient

    assert orient.pick({0: 0, 90: 4, 180: 0, 270: 43}) == 270     # số đo của ảnh lỗi thật
    assert orient.pick({0: 2, 180: 3, 90: 0, 270: 0}) == 0         # ít từ: không chắc -> giữ nguyên
    assert orient.pick({0: 5, 180: 9, 90: 0, 270: 0}) == 0         # chênh lệch không rõ
    for turn in (0, 90, 180, 270):
        image = grammar.prepare_image(make_text_image(turn))
        assert orient.detect(image) == turn, turn
        fixed, deg = grammar.straighten(image, None)
        assert deg == turn and Image.open(io.BytesIO(fixed)).size == (900, 1200)
    assert orient.detect(grammar.prepare_image(make_image())) == 0   # ảnh trắng
    real = orient._count_words
    try:   # máy không có Tesseract: vẫn chấm được
        def missing(im):
            raise FileNotFoundError("tesseract")
        orient._count_words = missing
        orient.detect.cache_clear()
        assert orient.detect(grammar.prepare_image(make_text_image(90))) == 0
    finally:
        orient._count_words = real
        orient.detect.cache_clear()


def test_rotate_api_and_cache():
    import base64

    data = make_text_image(90)

    def post(**form):
        r = client.post("/api/grammar", files={"file": ("ngang.png", data, "image/png")}, data=form)
        assert r.status_code == 200, r.text
        d = r.json()
        return d, Image.open(io.BytesIO(base64.b64decode(d["image"].split(",")[1]))).size

    d, size = post()
    assert size == (900, 1200) and d["usage"]["rotate"] == 90 and d["usage"]["auto_rotated"] is True
    d, size = post(rotate="0")        # giáo viên chọn chiều khác: không lấy kết quả cũ
    assert not d["cached"] and size == (1200, 900) and d["usage"]["rotate"] == 0 and not d["usage"]["auto_rotated"]
    assert post(rotate="0")[0]["cached"] and post()[0]["cached"]
    r = client.post("/api/grammar", files={"file": ("ngang.png", data, "image/png")}, data={"rotate": "45"})
    assert r.status_code == 400


def _class(name: str) -> dict:
    return next(c for c in client.get("/api/classes").json() if c["name"] == name)


def test_classes_seeded_and_crud():
    names = [c["name"] for c in client.get("/api/classes").json()]
    for n in ["k1.1", "k2.1", "k5", "k7"]:
        assert n in names
    assert names.index("k2.2") < names.index("k5") < names.index("k6.1")
    r = client.post("/api/classes", json={"name": "k9"})
    assert r.status_code == 200, r.text
    assert client.post("/api/classes", json={"name": "k9"}).status_code == 400
    assert r.json()["id"] == "k9"                                               # tên lớp là ID
    assert client.post("/api/classes", json={"name": "K9"}).status_code == 400   # không phân biệt hoa thường
    assert client.post("/api/classes", json={"name": "a/b"}).status_code == 400  # tên lớp cũng là tên thư mục
    client.put("/api/classes/k9", json={"grammar_answer": "1. a", "students": "Bin"})
    r = client.put("/api/classes/k9", json={"name": "k9.1"}).json()
    assert r["id"] == r["name"] == "k9.1" and r["grammar_answer"] == "1. a" and r["students"] == "Bin"  # đáp án đi theo tên mới
    assert client.put("/api/classes/k9", json={"name": "x"}).status_code == 404
    assert client.delete("/api/classes/k9").status_code == 404
    assert client.delete("/api/classes/K9.1").status_code == 200
    assert client.delete("/api/classes/k9.1").status_code == 404
    client.post("/api/classes", json={"name": "k9.1"})                          # tạo lại: không còn đáp án cũ
    assert _class("k9.1")["grammar_answer"] == ""
    client.delete("/api/classes/k9.1")


def test_cache_and_answers():
    k3 = _class("k3.1")
    video = make_video(freq=660)  # khác video ở test_speaking để không trúng cache
    files = lambda: {"file": ("an.mp4", video, "video/mp4")}  # noqa: E731

    r1 = client.post("/api/speaking", files=files(), data={"class_id": k3["id"], "student": "An"}).json()
    assert r1["cached"] is False and r1["answer"] == "" and r1["class_name"] == "k3.1"

    r2 = client.post("/api/speaking", files=files(), data={"class_id": k3["id"]}).json()
    assert r2["cached"] is True and r2["id"] == r1["id"] and r2["student"] == "An"

    # thêm đáp án -> chấm mới, lưu bản sao đáp án
    client.put(f"/api/classes/{k3['id']}", json={"speaking_answer": "This is my pen."})
    r3 = client.post("/api/speaking", files=files(), data={"class_id": k3["id"]}).json()
    assert r3["cached"] is False and r3["answer"] == "This is my pen."

    # Chấm lại (force) -> luôn gọi Gemini
    r4 = client.post("/api/speaking", files=files(), data={"class_id": k3["id"], "force": "1"}).json()
    assert r4["cached"] is False and r4["id"] != r3["id"]

    # đáp án ngữ pháp riêng, không ảnh hưởng bài nói
    client.put(f"/api/classes/{k3['id']}", json={"grammar_answer": "1. goes"})
    assert client.post("/api/speaking", files=files(), data={"class_id": k3["id"]}).json()["cached"] is True

    # đổi đáp án lớp sau khi chấm: lịch sử vẫn giữ đáp án cũ
    client.put(f"/api/classes/{k3['id']}", json={"speaking_answer": "New text"})
    assert client.get(f"/api/results/{r3['id']}").json()["answer"] == "This is my pen."


def test_grammar_cache_keeps_image_and_edits():
    k5 = _class("k5")
    img = make_image()
    r1 = client.post("/api/grammar", files={"file": ("b.jpg", img, "image/jpeg")}, data={"class_id": k5["id"]}).json()
    edits = {"message": "Sửa tay", "corrections": [{"on": False, "correct": "x"}, {"on": True, "correct": "an"}]}
    assert client.put(f"/api/results/{r1['id']}", json={"edits": edits, "student": "Bình"}).status_code == 200
    r2 = client.post("/api/grammar", files={"file": ("b.jpg", img, "image/jpeg")}, data={"class_id": k5["id"]}).json()
    assert r2["cached"] is True and r2["edits"] == edits and r2["student"] == "Bình"
    assert r2["image"].startswith("data:image/jpeg;base64,")


def test_history_filters_and_delete():
    rows = client.get("/api/history").json()
    assert rows and {"id", "kind", "class_name", "student", "summary", "created_at"} <= rows[0].keys()
    assert all(r["kind"] == "grammar" for r in client.get("/api/history?kind=grammar").json())
    assert all(r["class_name"] == "k5" for r in client.get("/api/history?class_name=k5").json())
    assert [r["student"] for r in client.get("/api/history?q=Bình").json()] == ["Bình"]
    rid = rows[-1]["id"]
    assert client.delete(f"/api/results/{rid}").status_code == 200
    assert client.get(f"/api/results/{rid}").status_code == 404


def test_purge_expired():
    from app import db

    row = db.save_result(kind="speaking", file_hash="old", answer="", class_name="", student="", filename="old.mp4",
                         result={"transcript": "", "ending_sounds": [], "pronunciation": [], "message": ""}, usage={})
    with db._conn() as con:
        con.execute("UPDATE results SET created_at = '2000-01-01T00:00:00Z' WHERE id = ?", (row["id"],))
    assert db.find_cached("speaking", "old", "") is None
    assert db.purge_expired() >= 1
    assert db.get_result(row["id"]) is None


def test_cache_info_and_clear():
    from app import db

    db.save_result(kind="speaking", file_hash="xoa-cache", answer="", class_name="k5", student="", filename="x.mp4",
                   result={"transcript": "", "ending_sounds": [], "pronunciation": [], "message": ""}, usage={})
    info = client.get("/api/cache").json()
    assert info["count"] >= 1 and info["bytes"] > 0 and info["file_bytes"] > 0 and info["retention_days"] == db.RETENTION_DAYS
    n_stats = len(db.stats_rows("2000-01-01T00:00:00Z"))
    r = client.delete("/api/cache").json()
    assert r["deleted"] == info["count"] and r["count"] == 0 and r["bytes"] == 0
    assert client.get("/api/history").json() == []
    assert db.find_cached("speaking", "xoa-cache", "") is None
    assert len(db.stats_rows("2000-01-01T00:00:00Z")) == n_stats      # thống kê vẫn giữ
    assert client.get("/api/classes").status_code == 200


def _tick_and_wait():
    import asyncio

    from app import watcher

    async def go():
        tasks = await watcher.tick()
        if tasks:
            await asyncio.gather(*tasks)
    asyncio.run(go())


def _inbox_items():
    return client.get("/api/inbox").json()["items"]


def test_watcher_student_names():
    from app.watcher import student_from_filename as s

    assert s("Nguyen_Van_An.mp4") == "Nguyen Van An"
    assert s("Bình (1).jpg") == "Bình"
    for auto in ["IMG_1234.jpg", "VID_20261212_101010.mp4", "1702345678901.jpg", "zalo_abc.jpg",
                 "3f2a9c1b7d4e5f60a1b2.jpg", "Screenshot 2026-12-12.png"]:
        assert s(auto) == "", auto


def test_watcher_flow():
    from app import watcher

    root = watcher.INBOX_DIR
    k31 = _class("k3.1")
    client.put(f"/api/classes/{k31['id']}", json={"grammar_answer": "1. goes"})
    (root / "k3.1").mkdir(parents=True, exist_ok=True)
    (root / "lop-la").mkdir(exist_ok=True)
    img = Image.new("RGB", (900, 700), "#fdfdfd")
    buf = io.BytesIO(); img.save(buf, format="JPEG")
    (root / "k3.1" / "Hoa.jpg").write_bytes(buf.getvalue())
    (root / "lop-la" / "IMG_0001.jpg").write_bytes(buf.getvalue())
    (root / "k3.1" / "Dang_tai.mp4.crdownload").write_bytes(b"xx")   # đang tải dở: bỏ qua
    (root / "k3.1" / "ghi-chu.txt").write_text("không phải bài")      # không phải ảnh/video: bỏ qua
    old = root / "k3.1" / "Cu.jpg"
    old.write_bytes(make_image())
    os.utime(old, (time.time() - 10 * 86400,) * 2)

    _tick_and_wait()                       # lần quét 1: mới thấy file, chưa chắc tải xong
    assert _inbox_items() == []
    _tick_and_wait()                       # lần quét 2: kích thước không đổi -> chấm

    items = {i["path"]: i for i in _inbox_items()}
    hoa = items["k3.1/da-cham/Hoa.jpg"]
    assert hoa["status"] == "graded" and hoa["student"] == "Hoa" and hoa["class_known"]
    assert not (root / "k3.1" / "Hoa.jpg").exists() and (root / "k3.1" / "da-cham" / "Hoa.jpg").exists()
    r = client.get(f"/api/results/{hoa['result_id']}").json()
    assert r["class_name"] == "k3.1" and r["answer"] == "1. goes" and r["student"] == "Hoa"

    la = items["lop-la/da-cham/IMG_0001.jpg"]
    assert la["status"] == "graded" and la["student"] == "" and la["class_known"] is False
    # cùng nội dung ảnh nhưng khác đáp án (không có lớp) -> kết quả riêng
    assert la["result_id"] != hoa["result_id"]

    assert items["k3.1/Cu.jpg"]["status"] == "old"
    assert not any("crdownload" in p or p.endswith(".txt") for p in items)

    # file được phục vụ để nghe lại; ngoài thư mục thì không
    assert client.get(f"/api/inbox/{hoa['id']}/file").status_code == 200

    # Xong -> ẩn khỏi danh sách
    assert client.post(f"/api/inbox/{hoa['id']}/done").status_code == 200
    assert "k3.1/da-cham/Hoa.jpg" not in {i["path"] for i in _inbox_items()}

    # file cũ: bỏ qua tất cả rồi chấm lại riêng
    assert client.post("/api/inbox/old/skip").json()["count"] == 1
    from app import db
    cu = db.inbox_find_open("k3.1/Cu.jpg")
    assert cu["status"] == "skipped"
    _tick_and_wait()
    assert db.inbox_get(cu["id"])["status"] == "skipped"   # không tự chấm lại
    assert client.post(f"/api/inbox/{cu['id']}/retry").status_code == 200
    _tick_and_wait()
    assert db.inbox_get(cu["id"])["status"] == "graded"
    assert (root / "k3.1" / "da-cham" / "Cu.jpg").exists()

    # cùng tên file lần sau -> đổi tên trong da-cham, không ghi đè
    (root / "k3.1" / "Hoa.jpg").write_bytes(make_image())
    _tick_and_wait(); _tick_and_wait()
    assert (root / "k3.1" / "da-cham" / "Hoa_2.jpg").exists()


def test_watcher_start_stop():
    from app import watcher

    assert client.get("/api/inbox").json()["running"] is False      # mặc định: đang dừng
    with TestClient(app) as c:                                        # giữ event loop cho vòng quét
        assert c.post("/api/inbox/start").json()["running"] is True
        st = c.get("/api/inbox").json()
        assert st["running"] is True and st["stop_at"]
        assert c.post("/api/inbox/stop").json()["running"] is False
        assert c.get("/api/inbox").json()["running"] is False
    assert not watcher.is_running()


def test_watcher_idle_auto_stop():
    import asyncio

    from app import watcher

    old = watcher.IDLE_MINUTES, watcher.INTERVAL
    watcher.IDLE_MINUTES, watcher.INTERVAL = 0.002, 0.05             # ~0,12 giây
    try:
        async def go():
            watcher.start()
            assert watcher.is_running()
            await asyncio.sleep(0.6)
            return watcher.is_running()
        assert asyncio.run(go()) is False
    finally:
        watcher.IDLE_MINUTES, watcher.INTERVAL = old
        watcher.stop()


def test_watcher_errors():
    from app import db, watcher

    root = watcher.INBOX_DIR
    (root / "k5").mkdir(exist_ok=True)
    (root / "k5" / "Hong.mp4").write_bytes(b"day khong phai video")
    _tick_and_wait(); _tick_and_wait()
    item = db.inbox_find_open("k5/Hong.mp4")
    assert item["status"] == "error" and item["error"]
    assert (root / "k5" / "Hong.mp4").exists()            # file lỗi để nguyên

    # người dùng xoá file -> bản ghi lỗi biến mất
    (root / "k5" / "Hong.mp4").unlink()
    _tick_and_wait()
    assert db.inbox_get(item["id"]) is None


def test_watcher_retry_on_quota():
    from app import db, gemini, service, watcher

    root = watcher.INBOX_DIR
    (root / "k5" / "Lan.jpg").write_bytes(make_image())
    real = service.grade

    async def quota(*a, **k):
        raise gemini.GeminiError("Vượt giới hạn", 429)
    service.grade = quota
    try:
        _tick_and_wait(); _tick_and_wait()
    finally:
        service.grade = real
    item = db.inbox_find_open("k5/Lan.jpg")
    assert item["status"] == "pending" and item["attempts"] == 1 and item["next_try_at"]
    assert not db.inbox_due()   # chưa đến giờ thử lại
    db.inbox_update(item["id"], next_try_at="")
    _tick_and_wait()
    assert db.inbox_get(item["id"])["status"] == "graded"


class _FakeRes:
    def __init__(self, parsed):
        self.parsed, self.text, self.usage_metadata = parsed, "{}", None


def _rotation_env(behaviour: dict):
    """Giả lập API: behaviour[model] = list mã lỗi lần lượt cho mỗi lần gọi (None = thành công)."""
    from google.genai import errors
    from pydantic import BaseModel

    from app import gemini

    class Out(BaseModel):
        ok: bool

    calls = []

    def fake(model, parts, config, paid=False):
        calls.append(model + ("@paid" if paid else ""))
        seq = behaviour.get(model, [None])
        code = seq.pop(0) if len(seq) > 1 else seq[0]
        if code is None:
            return _FakeRes(Out(ok=True))
        if code == "day":
            raise errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded",
                                       "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
        if code == "minute":
            raise errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded",
                                       "details": [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                                                   {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"}]}})
        if code == 404:
            raise errors.ClientError(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": f"models/{model} is not found for API version v1beta"}})
        if code == 400:
            raise errors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "Request contains an invalid argument."}})
        raise errors.ServerError(code, {"error": {"code": code, "status": "UNAVAILABLE", "message": "overloaded"}})

    gemini._state.clear()
    gemini._call_model = fake
    gemini.time.sleep = lambda s: None
    return gemini, Out, calls


def test_model_rotation():
    import time as _t

    from app import gemini
    real_call, real_models, real_sleep = gemini._call_model, gemini.MODELS, gemini.time.sleep
    gemini.MODELS = ["m-a", "m-b", "m-c", "m-d"]
    try:
        # a hết lượt ngày, b không tồn tại, c lỗi 5xx 2 lần -> d chấm
        g, Out, calls = _rotation_env({"m-a": ["day"], "m-b": [404], "m-c": [503, 503], "m-d": [None]})
        _res, usage = g.generate_json(["x"], Out, "sys")
        assert usage["model"] == "m-d" and calls == ["m-a", "m-b", "m-c", "m-c", "m-d"]
        st = {m["model"]: m for m in g.models_status()["models"]}
        assert st["m-a"]["status"] == "day" and abs(st["m-a"]["until"] - g.next_reset()) < 2
        assert st["m-b"]["status"] == "unavailable" and st["m-c"]["status"] == "server"
        assert st["m-d"]["status"] == "ready" and st["m-d"]["ok_today"] >= 1 and st["m-a"]["fail_today"] >= 1

        # lần sau bỏ qua các model đang hết lượt, gọi thẳng d
        calls.clear()
        g.generate_json(["x"], Out, "sys")
        assert calls == ["m-d"]

        # hết lượt theo phút: chờ theo retryDelay rồi model dùng lại được
        g, Out, calls = _rotation_env({"m-a": ["minute", None], "m-b": [None]})
        assert g.generate_json(["x"], Out, "sys")[1]["model"] == "m-b"
        until = g._state["m-a"]["until"]
        assert g._state["m-a"]["status"] == "minute" and 15 < until - _t.time() < 19
        g._state["m-a"]["until"] = _t.time() - 1
        assert g.generate_json(["x"], Out, "sys")[1]["model"] == "m-a"

        # tất cả hết lượt -> lỗi 429 kèm giờ có lượt lại, không gọi API thêm lần nào
        g, Out, calls = _rotation_env({m: ["day"] for m in gemini.MODELS})
        try:
            g.generate_json(["x"], Out, "sys"); raise AssertionError("phải lỗi")
        except g.GeminiError as e:
            assert e.code == 429 and e.retry_at and "có lượt lại" in str(e)
        calls.clear()
        try:
            g.generate_json(["x"], Out, "sys")
        except g.GeminiError as e:
            assert e.retry_at and calls == []

        # lỗi do dữ liệu (400 thường): không đổi model, báo lỗi luôn
        g, Out, calls = _rotation_env({"m-a": [400]})
        try:
            g.generate_json(["x"], Out, "sys"); raise AssertionError("phải lỗi")
        except g.GeminiError as e:
            assert e.code == 400 and calls == ["m-a"]
    finally:
        gemini._call_model, gemini.MODELS, gemini.time.sleep = real_call, real_models, real_sleep
        gemini._state.clear()


def test_gemini_timeout():
    """Gọi thật qua SDK tới server giả trên máy: model "slow" không trả lời -> hết giờ, đổi model ngay, không thử lại."""
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from google import genai
    from pydantic import BaseModel

    from app import gemini as g

    class Out(BaseModel):
        ok: bool

    calls, release = [], threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            model = self.path.split("/models/")[1].split(":")[0]
            calls.append((self.path.split("/")[1], model, self.headers["x-goog-api-key"]))
            if model.startswith("slow"):
                release.wait(20)
                return
            code = 504 if model == "gateway" else 200
            body = {"error": {"code": 504, "status": "DEADLINE_EXCEEDED", "message": "Deadline expired"}} if code == 504 else \
                {"candidates": [{"content": {"role": "model", "parts": [{"text": '{"ok": true}'}]}, "finishReason": "STOP"}]}
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    names = ("GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL")
    env = {k: os.environ.get(k) for k in names}
    real = g.MODELS, g.TIMEOUT, g.PAID_KEY, g.PAID_MODELS, g.allow_paid, g.paid_first, genai.Client
    try:
        os.environ.update(GEMINI_API_KEY="free", GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{server.server_port}")
        g._clients.clear(); g._state.clear()
        g.TIMEOUT, g.PAID_KEY, g.allow_paid, g.paid_first = 1, "", False, False

        # hết giờ và 504: mỗi model gọi đúng 1 lần rồi sang model sau; bài kế tiếp bỏ qua model bị treo
        g.MODELS = ["slow", "gateway", "good"]
        started = time.monotonic()
        res, usage = g.generate_json(["x"], Out, "sys")
        assert res.ok and usage["model"] == "good" and time.monotonic() - started < 10
        assert calls == [("v1beta", m, "free") for m in g.MODELS]
        assert [m["status"] for m in g.models_status()["models"]] == ["timeout", "timeout", "ready"]
        g.generate_json(["x"], Out, "sys")
        assert len(calls) == 4 and calls[-1][1] == "good"

        # mọi model miễn phí đều treo: chỉ miễn phí -> báo quá chậm, trang web được tự thử lại; có key trả phí -> dùng key đó
        g._state.clear(); calls.clear()
        g.MODELS = ["slow"]
        try:
            g.generate_json(["x"], Out, "sys"); raise AssertionError("phải lỗi")
        except g.GeminiError as e:
            assert "quá chậm" in str(e) and e.retryable and 0 < e.retry_at - time.time() <= 120
        g._state.clear(); calls.clear()
        g.PAID_KEY, g.PAID_MODELS, g.allow_paid = "paid", ["good"], True
        assert g.generate_json(["x"], Out, "sys")[1]["paid"] is True
        assert [c[1:] for c in calls] == [("slow", "free"), ("good", "paid")]

        # nhiều bài đầu tiên cùng lúc: chỉ tạo một client
        made = []

        def slow_client(**kw):
            made.append(1)
            time.sleep(0.1)
            return real[-1](**kw)

        genai.Client = slow_client
        g._clients.clear()
        with ThreadPoolExecutor(5) as ex:
            assert len({id(c) for c in ex.map(lambda _i: g._get_client(), range(5))}) == 1
        assert len(made) == 1

        # .env điền sai thì dùng mặc định, không thành chờ mãi
        for raw, want in (("", 90), ("0", 90), ("abc", 90), ("-5", 90), ("45", 45)):
            os.environ["GEMINI_TIMEOUT"] = raw
            assert g.timeout_from_env("GEMINI_TIMEOUT", 90) == want, raw
    finally:
        os.environ.pop("GEMINI_TIMEOUT", None)
        release.set()
        server.shutdown()
        g.MODELS, g.TIMEOUT, g.PAID_KEY, g.PAID_MODELS, g.allow_paid, g.paid_first, genai.Client = real
        g._clients.clear(); g._state.clear()
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_progress():
    """Đang chấm: /api/progress báo đúng bước (chờ lượt, chờ model nào, ghi chú đổi model); xong thì xoá."""
    import threading

    from google.genai import errors

    from app import gemini as g, grammar, progress, service

    release, calls = threading.Event(), []

    def fake(model, parts, config, paid=False):
        calls.append(model)
        if model == g.MODELS[0]:
            raise errors.ServerError(504, {"error": {"code": 504, "status": "DEADLINE_EXCEEDED", "message": "Deadline expired"}})
        assert release.wait(20)
        return _FakeRes(grammar.GrammarResult(task_summary="", corrections=[], message=""))

    got = {}

    def send(job, color):
        got[job] = one.post("/api/grammar", files={"file": ("a.png", _img(color), "image/png")}, headers={"X-Job-Id": job})

    def wait_for(ok):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            p = client.get("/api/progress?ids=j1,j2,khong-co").json()
            if ok(p):
                return p
            time.sleep(0.02)
        raise AssertionError(p)

    real = g.MOCK, g._call_model, g.allow_paid, dict(service.LIMITS)
    threads = [threading.Thread(target=send, args=a, daemon=True) for a in (("j1", (11, 22, 33)), ("j2", (44, 55, 66)))]
    # `with`: các request chung một event loop như server thật (không thì mỗi request một loop, bài xếp hàng không được đánh thức)
    one = TestClient(app)
    one.__enter__()
    try:
        g._state.clear()
        g.MOCK, g._call_model, g.allow_paid = False, fake, False
        service.LIMITS["free"] = 1
        threads[0].start()
        p = wait_for(lambda p: p.get("j1", {}).get("model") == g.MODELS[1])["j1"]
        assert p["step"] == "ai" and p["paid"] is False and p["seconds"] >= 0
        assert p["note"] == f"{g.MODELS[0]} trả lời quá chậm, đã đổi model"
        threads[1].start()
        p = wait_for(lambda p: p.get("j2", {}).get("step") == "queue")
        assert set(p) == {"j1", "j2"} and p["j2"]["note"] == ""   # ghi chú của bài nào chỉ hiện ở bài đó
        release.set()
        for t in threads:
            t.join(20)
        assert [got[j].status_code for j in ("j1", "j2")] == [200, 200]
        assert isinstance(got["j1"].json()["latency_ms"], int)
        assert client.get("/api/progress?ids=j1,j2").json() == {} and not progress._jobs
        assert calls.count(g.MODELS[0]) == 1
        for r in got.values():   # test sau đọc bài mới nhất trong lịch sử
            client.delete(f"/api/results/{r.json()['id']}")
    finally:
        release.set()
        one.__exit__(None, None, None)
        g.MOCK, g._call_model, g.allow_paid = real[:3]
        service.LIMITS.update(real[3])
        g._state.clear()


def test_ai_log():
    """Mỗi lần gọi AI một dòng: lỗi rồi đổi model thì có đủ các dòng, đúng trạng thái, đúng bài; phân trang, lọc, dọn, app tắt giữa chừng."""
    from app import ai_log, db, gemini as g, grammar

    logs = lambda **p: client.get("/api/logs", params=p).json()  # noqa: E731
    with db._conn() as con:
        con.execute("DELETE FROM ai_calls")
    real = g.MOCK, g._call_model, g.allow_paid, g.MODELS, g.time.sleep, os.environ.get("GEMINI_API_KEY")
    seen_running = []
    try:
        os.environ["GEMINI_API_KEY"] = "khoa-bi-mat"
        behaviour = {"m-a": ["day"], "m-b": [503, 503], "m-c": [404], "m-d": [504], "m-e": [None]}
        _rotation_env(behaviour)
        fake = g._call_model

        def call(model, parts, config, paid=False):
            seen_running.append([(r["model"], r["status"]) for r in logs()["running"]])
            res = fake(model, parts, config, paid)
            res.parsed = grammar.GrammarResult(task_summary="", corrections=[], message="")
            return res

        g.MOCK, g._call_model, g.allow_paid, g.MODELS = False, call, False, list(behaviour)
        r = client.post("/api/grammar", files={"file": ("Bài Tôm.png", _img((91, 12, 33)), "image/png")}, data={"student": "Tôm"})
        assert r.status_code == 200, r.text
        client.delete(f"/api/results/{r.json()['id']}")
        d = logs()
        assert [(x["model"], x["status"]) for x in d["rows"]] == [
            ("m-e", "ok"), ("m-d", "timeout"), ("m-c", "unavailable"), ("m-b", "server"), ("m-b", "server"), ("m-a", "day")]
        assert d["running"] == [] and d["next"] is None and d["models"] == list(behaviour)
        assert seen_running[0] == [("m-a", "running")] and seen_running[-1] == [("m-e", "running")]
        assert all((x["kind"], x["student"], x["filename"], x["source"]) == ("grammar", "Tôm", "Bài Tôm.png", "") for x in d["rows"])
        assert "PerDay" in d["rows"][-1]["error"] and d["rows"][-1]["input_tokens"] is None and d["rows"][0]["error"] == ""
        assert all(isinstance(x["ms"], int) for x in d["rows"])

        # lọc
        assert [x["model"] for x in logs(status="ok")["rows"]] == ["m-e"] and len(logs(status="fail")["rows"]) == 5
        assert len(logs(model="m-b")["rows"]) == 2 and len(logs(q="tom")["rows"]) == 6 and logs(q="khong co")["rows"] == []

        # tải tiếp: không trùng, không sót dù có log mới chen vào
        p1 = logs(limit=4)
        with ai_log.call("gemini", "m-moi"):
            pass
        p2 = logs(limit=4, before=p1["next"])
        assert [x["id"] for x in p1["rows"] + p2["rows"]] == [x["id"] for x in d["rows"]] and p2["next"] is None

        # không để lộ API key; app tắt giữa chừng; ghi log hỏng không làm hỏng việc chấm
        try:
            with ai_log.call("gemini", "m-x"):
                raise ValueError("key khoa-bi-mat sai")
        except ValueError:
            pass
        assert logs()["rows"][0]["error"] == "key *** sai"
        ai_log.Call("gemini", "m-y", False)
        assert [x["model"] for x in logs(status="running")["running"]] == ["m-y"]
        db.ai_calls_interrupted()
        assert logs()["running"] == [] and logs()["rows"][0]["status"] == "interrupted"
        start, db.ai_call_start = db.ai_call_start, None
        try:
            with ai_log.call("gemini", "m-z") as c:
                pass
            assert c._id is None
        finally:
            db.ai_call_start = start

        with db._conn() as con:
            con.execute("UPDATE ai_calls SET started_at = '2020-01-01T00:00:00Z' WHERE model = 'm-b'")
        db.purge_expired()
        assert logs(model="m-b")["rows"] == [] and logs(model="m-a")["rows"]
    finally:
        g.MOCK, g._call_model, g.allow_paid, g.MODELS, g.time.sleep = real[:5]
        os.environ.pop("GEMINI_API_KEY") if real[5] is None else os.environ.update(GEMINI_API_KEY=real[5])
        g._state.clear()
    assert client.get("/log-ai.html").status_code == 200


def test_day_quota_survives_restart():
    import json as _j
    import time as _t

    from app import db, gemini
    real = gemini._call_model, gemini.MODELS, gemini.time.sleep, os.environ.get("GEMINI_API_KEY")
    gemini.MODELS = ["r-a", "r-b", "r-c"]

    def restart():
        gemini._state.clear()
        gemini.load_state()
        return {m["model"]: m["status"] for m in gemini.models_status()["models"]}

    try:
        os.environ["GEMINI_API_KEY"] = "key-1"
        g, Out, calls = _rotation_env({"r-a": ["day"], "r-b": ["minute"], "r-c": [None]})
        g.generate_json(["x"], Out, "sys")
        assert restart() == {"r-a": "day", "r-b": "ready", "r-c": "ready"}   # chỉ nhớ hết lượt ngày
        g, Out, calls = _rotation_env({"r-b": [None]})
        g.load_state()
        g.generate_json(["x"], Out, "sys")
        assert calls == ["r-b"]                       # không gọi lại model đã hết lượt
        assert "key-1" not in db.get_setting(g.DAY_STATE)
        os.environ["GEMINI_API_KEY"] = "key-2"        # đổi key: hạn mức khác, thử lại từ đầu
        assert restart()["r-a"] == "ready"
        os.environ["GEMINI_API_KEY"] = "key-1"
        assert restart()["r-a"] == "day"
        saved = _j.loads(db.get_setting(g.DAY_STATE))
        saved["r-a"]["until"] = _t.time() - 1         # Google đã đặt lại hạn mức trong lúc app tắt
        db.set_setting(g.DAY_STATE, _j.dumps(saved))
        assert restart()["r-a"] == "ready"
        for bad in ("{hỏng", "[]", '{"r-a": 1}'):      # dữ liệu hỏng: bỏ qua, app vẫn chạy
            db.set_setting(g.DAY_STATE, bad)
            assert restart()["r-a"] == "ready"
    finally:
        gemini._call_model, gemini.MODELS, gemini.time.sleep = real[:3]
        os.environ.pop("GEMINI_API_KEY") if real[3] is None else os.environ.update(GEMINI_API_KEY=real[3])
        db.set_setting(gemini.DAY_STATE, "{}")
        gemini._state.clear()


def test_paid_fallback():
    from app import db, gemini, service

    real = (gemini._call_model, gemini.MODELS, gemini.time.sleep, gemini.PAID_KEY, gemini.PAID_MODELS,
            gemini.PAID_DAILY_LIMIT, gemini.allow_paid, gemini.paid_first)
    gemini.MODELS, gemini.PAID_MODELS = ["f-a", "f-b"], ["p-a"]
    try:
        # chưa có key trả phí: lựa chọn "miễn phí -> trả phí" bị mờ, không chọn được
        gemini.PAID_KEY = ""
        ps = {p["id"]: p for p in client.get("/api/providers").json()["providers"]}
        assert not ps["gemini-auto"]["available"] and "GEMINI_API_KEY_PAID" in ps["gemini-auto"]["reason"]
        assert client.put("/api/settings/provider", json={"provider": "gemini-auto"}).status_code == 400

        gemini.PAID_KEY = "test-paid-key"
        assert client.put("/api/settings/provider", json={"provider": "gemini-auto"}).json()["current"] == "gemini-auto"
        assert gemini.allow_paid and service.get_provider() == "gemini"   # cache/lịch sử dùng chung provider gemini

        # còn lượt miễn phí: không đụng key trả phí
        g, Out, calls = _rotation_env({"f-a": [None]})
        assert "paid" not in g.generate_json(["x"], Out, "sys")[1] and calls == ["f-a"]

        # hết lượt miễn phí -> chấm bằng key trả phí, usage đánh dấu paid
        g, Out, calls = _rotation_env({"f-a": ["day"], "f-b": [503, 503], "p-a": [None]})
        _r, usage = g.generate_json(["x"], Out, "sys")
        assert usage["model"] == "p-a" and usage["paid"] is True and calls == ["f-a", "f-b", "f-b", "p-a@paid"]
        s = client.get("/api/models").json()
        assert s["paid"]["configured"] and s["paid"]["enabled"] and s["paid"]["used_today"] >= 1
        assert [m["model"] for m in s["models"]] == ["f-a", "f-b"]   # key trả phí không lẫn vào bảng miễn phí

        # vượt giới hạn trả phí trong ngày -> báo hết lượt như cũ, không gọi key trả phí
        gemini.PAID_DAILY_LIMIT = g.paid_used_today()
        calls.clear()
        try:
            g.generate_json(["x"], Out, "sys"); raise AssertionError("phải lỗi")
        except g.GeminiError as e:
            assert e.code == 429 and "bài trả phí hôm nay" in str(e) and "p-a@paid" not in calls
        gemini.PAID_DAILY_LIMIT = 50

        # chọn "chỉ trả phí, nhanh": gọi key trả phí trước dù còn lượt miễn phí, chạy ở làn trả phí
        gemini._state.clear()
        assert client.put("/api/settings/provider", json={"provider": "gemini-paid"}).json()["current"] == "gemini-paid"
        assert service.get_provider("speaking") == service.get_provider("grammar") == "gemini"
        assert service._lane("gemini") == "paid" and client.get("/api/models").json()["paid"]["first"]
        g, Out, calls = _rotation_env({"p-a": [None], "f-a": [None]})
        assert g.generate_json(["x"], Out, "sys")[1]["paid"] is True and calls == ["p-a@paid"]
        # key trả phí hết lượt / lỗi 400 -> chấm bằng key miễn phí, không đánh dấu paid
        for err in ("day", 400):
            g, Out, calls = _rotation_env({"p-a": [err], "f-a": [None]})
            assert "paid" not in g.generate_json(["x"], Out, "sys")[1] and calls == ["p-a@paid", "f-a"], err
            assert service._lane("gemini") == ("free" if err == "day" else "paid")
        # đủ giới hạn ngày -> key miễn phí, làn miễn phí
        g, Out, calls = _rotation_env({"p-a": [None], "f-a": [None]})
        gemini.PAID_DAILY_LIMIT = g.paid_used_today()
        assert "paid" not in g.generate_json(["x"], Out, "sys")[1] and calls == ["f-a"]
        assert service._lane("gemini") == "free"
        gemini.PAID_DAILY_LIMIT = 50

        # chọn "chỉ miễn phí": hết lượt thì báo lỗi, không dùng key trả phí
        client.put("/api/settings/provider", json={"provider": "gemini"})
        assert not gemini.allow_paid and not gemini.paid_first
        g, Out, calls = _rotation_env({"f-a": ["day"], "f-b": ["day"], "p-a": [None]})
        try:
            g.generate_json(["x"], Out, "sys"); raise AssertionError("phải lỗi")
        except g.GeminiError as e:
            assert e.code == 429 and calls == ["f-a", "f-b"]

        # thống kê: bài trả phí tính tiền thật, bài miễn phí = 0
        client.put("/api/prices/st-model", json={"input_per_m": 1.0, "output_per_m": 1.0, "provider": "gemini"})
        u = {"input": 1000, "output": 0, "thinking": 0, "model": "st-model", "provider": "gemini"}
        rows = [db.save_result(kind="speaking", file_hash=h, answer="", class_name="", student="", filename="a.mp3",
                               result={}, usage=uu, latency_ms=10) for h, uu in (("h1", u), ("h2", {**u, "paid": True}))]
        m = next(x for x in client.get("/api/stats?days=7&kind=speaking").json()["models"] if x["model"] == "st-model")
        assert m["count"] == 2 and m["paid_count"] == 1 and not m["free_tier"] and abs(m["actual_cost_total"] - 0.001) < 1e-9
        for r in rows:
            db.delete_result(r["id"])   # không để lại trong lịch sử cho test sau
    finally:
        (gemini._call_model, gemini.MODELS, gemini.time.sleep, gemini.PAID_KEY, gemini.PAID_MODELS,
         gemini.PAID_DAILY_LIMIT, gemini.allow_paid, gemini.paid_first) = real
        gemini._state.clear()
        service._choice = "gemini"


def test_thinking_level():
    """Mức suy nghĩ theo từng model: "minimal" chỉ gửi cho model nhận được, model khác dùng "low"."""
    from app import gemini

    real_call, real_models, real_sleep = gemini._call_model, gemini.MODELS, gemini.time.sleep
    sent = []
    gemini.MODELS = ["gemini-helium", "gemini-4-hydrogen", "gemini-2.5-flash"]
    try:
        for level, expected in (("minimal", ["MINIMAL", "LOW", None]), ("low", ["LOW", "LOW", None]), (None, [None] * 3)):
            g, Out, _calls = _rotation_env({})
            fake = g._call_model

            def call(model, parts, config, paid=False):
                t = config.thinking_config
                sent.append(t.thinking_level.value if t else None)
                fake(model, parts, config, paid)
                if model != g.MODELS[-1]:
                    from google.genai import errors
                    raise errors.ClientError(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "model not found"}})
                return _FakeRes(Out(ok=True))

            g._call_model = call
            sent.clear()
            g.generate_json(["x"], Out, "sys", thinking=level)
            assert sent == expected, (level, sent)
    finally:
        gemini._call_model, gemini.MODELS, gemini.time.sleep = real_call, real_models, real_sleep
        gemini._state.clear()


def test_models_env_and_api():
    from app import gemini

    os.environ.pop("GEMINI_MODELS", None)
    os.environ["GEMINI_MODEL"] = "gemini-flash-latest"            # .env cũ: không được chặn xoay vòng
    assert gemini._models_from_env()[0] == "gemini-helium" and len(gemini._models_from_env()) == 3
    assert not any("lite" in m for m in gemini._models_from_env())   # bản lite đã bỏ khỏi mặc định
    os.environ["GEMINI_MODEL"] = "gemini-3.6-flash"               # đặt riêng: lên đầu, không trùng
    ms = gemini._models_from_env()
    assert ms[0] == "gemini-3.6-flash" and ms.count("gemini-3.6-flash") == 1
    os.environ["GEMINI_MODELS"] = "x-1, x-2 ,x-1"
    assert gemini._models_from_env() == ["x-1", "x-2"]
    os.environ.pop("GEMINI_MODELS"); os.environ.pop("GEMINI_MODEL")

    s = client.get("/api/models").json()
    assert s["reset_at"] and [m["model"] for m in s["models"]] == gemini.MODELS
    assert client.get("/api/history").json()[0]["model"] == "mock"


def test_watcher_waits_when_all_exhausted():
    import time as _t

    from app import db, gemini, service, watcher

    root = watcher.INBOX_DIR
    (root / "k5" / "Mai.jpg").write_bytes(make_image())
    real = service.grade
    at = _t.time() + 3600

    async def exhausted(*a, **k):
        raise gemini.GeminiError("Hết lượt tất cả model Gemini, có lượt lại khoảng 15:00.", 429, at)
    service.grade = exhausted
    try:
        _tick_and_wait()     # lần đầu chỉ ghi nhận file, chưa chấm
        for _ in range(4):   # nhiều lần quét vẫn chỉ chờ, không chuyển sang lỗi
            _tick_and_wait()
            it = db.inbox_find_open("k5/Mai.jpg")
            assert it["status"] == "pending" and it["next_try_at"] > db.iso_after(50)  # hẹn đúng giờ có lượt
            if it["next_try_at"]:
                db.inbox_update(it["id"], next_try_at="")
    finally:
        service.grade = real
    it = db.inbox_find_open("k5/Mai.jpg")
    assert it["status"] == "pending" and it["attempts"] == 0 and "có lượt lại" in it["error"]


def test_qwen_parse_and_bbox():
    from app.grammar import QwenGrammarResult, from_qwen
    from app.qwen import parse_json

    raw = '```json\n{"task_summary": "x", "message": "m", "corrections": [' \
          '{"bbox_2d": [100, 200, 300, 260], "wrong": "go", "correct": "goes", "reason": "r"}]}\n```'
    res = parse_json(raw, QwenGrammarResult)
    g = from_qwen(res, 1600, 1200)
    assert g.corrections[0].box_2d == [200, 100, 260, 300]          # [x1,y1,x2,y2] -> [ymin,xmin,ymax,xmax]
    res.corrections[0].bbox_2d = [800, 600, 1600, 900]               # toạ độ pixel (model cũ) -> 0-1000
    assert from_qwen(res, 1600, 1200).corrections[0].box_2d == [500, 500, 750, 1000]
    try:
        parse_json("xin lỗi, tôi không đọc được ảnh", QwenGrammarResult); raise AssertionError("phải lỗi")
    except ValueError:
        pass


def _qwen_env(behaviour: dict):
    """Giả lập Alibaba: behaviour[model] = list hành động lần lượt: 'ok', 'badjson', mã lỗi (int) hoặc chuỗi mã lỗi."""
    import httpx
    import openai

    from app import qwen

    calls = []
    good = '{"task_summary": "t", "message": "m", "corrections": []}'
    usage = {"prompt_tokens": 1000, "completion_tokens": 300, "total_tokens": 1300,
             "prompt_tokens_details": {"image_tokens": 800, "text_tokens": 200, "cached_tokens": 0},
             "completion_tokens_details": {"reasoning_tokens": 100}}

    def fake(model, messages):
        calls.append(model)
        seq = behaviour[model]
        act = seq.pop(0) if len(seq) > 1 else seq[0]
        if act == "ok":
            return good, usage
        if act == "badjson":
            return "Đây là kết quả: không phải JSON", usage
        code, body_code = (act, "") if isinstance(act, int) else {"free": (403, "AllocationQuota.FreeTierOnly"),
                                                                   "arrear": (400, "Arrearage"),
                                                                   "unbought": (403, "AccessDenied.Unpurchased"),
                                                                   "throttle": (429, "Throttling.RateQuota")}[act]
        resp = httpx.Response(code, request=httpx.Request("POST", "https://x/chat/completions"))
        raise openai.APIStatusError(f"Error code: {code}", response=resp,
                                    body={"error": {"code": body_code or str(code), "message": "lỗi giả lập"}})

    qwen._state.clear()
    qwen._stream = fake
    qwen.time.sleep = lambda s: None
    return qwen, calls


def test_qwen_rotation_and_errors():
    from app import gemini, qwen
    from app.grammar import QwenGrammarResult

    real = qwen._stream, dict(qwen.MODELS), qwen.time.sleep
    qwen.MODELS["grammar"] = ["q-a", "q-b", "q-c"]
    try:
        # q-a bị giới hạn tốc độ, q-b hết gói miễn phí -> q-c chấm
        q, calls = _qwen_env({"q-a": ["throttle"], "q-b": ["free"], "q-c": ["ok"]})
        _res, usage = q.generate_json("grammar", [], QwenGrammarResult, "sys")
        assert usage["model"] == "q-c" and usage["provider"] == "alibaba" and calls == ["q-a", "q-b", "q-c"]
        assert usage["output"] == 200 and usage["thinking"] == 100 and usage["input_by_modality"] == {"IMAGE": 800, "TEXT": 200}
        st = {m["model"]: m["status"] for m in q.models_status()["models"]}
        assert st["q-a"] == "rate" and st["q-b"] == "quota" and st["q-c"] == "ready"

        # JSON sai lần đầu -> nhắc lại -> được
        q, calls = _qwen_env({"q-a": ["badjson", "ok"], "q-b": ["ok"], "q-c": ["ok"]})
        assert q.generate_json("grammar", [], QwenGrammarResult, "sys")[1]["model"] == "q-a" and calls == ["q-a", "q-a"]

        # hết tiền: báo ngay, không thử model khác
        q, calls = _qwen_env({"q-a": ["arrear"], "q-b": ["ok"], "q-c": ["ok"]})
        try:
            q.generate_json("grammar", [], QwenGrammarResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 402 and "hết tiền" in str(e) and calls == ["q-a"]

        # chưa kích hoạt Model Studio: báo ngay, có hướng dẫn
        q, calls = _qwen_env({"q-a": ["unbought"], "q-b": ["ok"], "q-c": ["ok"]})
        try:
            q.generate_json("grammar", [], QwenGrammarResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 403 and "kích hoạt" in str(e) and calls == ["q-a"]

        # key sai: báo ngay
        q, calls = _qwen_env({"q-a": [401], "q-b": ["ok"], "q-c": ["ok"]})
        try:
            q.generate_json("grammar", [], QwenGrammarResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 401 and calls == ["q-a"]

        # 5xx: thử lại 1 lần rồi sang model khác; tất cả bận -> lỗi 429 có giờ thử lại
        q, calls = _qwen_env({"q-a": [503], "q-b": ["throttle"], "q-c": [404]})
        try:
            q.generate_json("grammar", [], QwenGrammarResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 429 and e.retry_at and calls == ["q-a", "q-a", "q-b", "q-c"]
    finally:
        qwen._stream, qwen.time.sleep = real[0], real[2]
        qwen.MODELS.clear(); qwen.MODELS.update(real[1])
        qwen._state.clear()


def test_provider_switch_cache_and_stats():
    from app import service

    assert client.get("/api/providers").json()["current"] == "gemini"      # mặc định khi chưa có key trả phí
    assert client.put("/api/settings/provider", json={"provider": "openai"}).status_code == 400
    # Alibaba ẩn khỏi danh sách trừ khi ENABLE_ALIBABA=1
    assert "alibaba" not in [p["id"] for p in client.get("/api/providers").json()["providers"]]
    assert client.put("/api/settings/provider", json={"provider": "alibaba"}).status_code == 400
    os.environ["ENABLE_ALIBABA"] = "1"
    assert "alibaba" in [p["id"] for p in client.get("/api/providers").json()["providers"]]
    img = Image.new("RGB", (1000, 800), "#fafafa"); buf = io.BytesIO(); img.save(buf, format="JPEG")
    data = buf.getvalue()
    post = lambda: client.post("/api/grammar", files={"file": ("so-sanh.jpg", data, "image/jpeg")}).json()  # noqa: E731
    try:
        g1 = post()
        assert g1["provider"] == "gemini" and g1["cached"] is False
        assert client.put("/api/settings/provider", json={"provider": "alibaba"}).json()["current"] == "alibaba"
        a1 = post()
        assert a1["provider"] == "alibaba" and a1["cached"] is False and a1["usage"]["model"] == "mock-qwen"
        a2 = post()
        assert a2["cached"] is True and a2["id"] == a1["id"]               # cache riêng theo AI
        assert client.get("/api/models").json()["provider"] == "alibaba"

        # giáo viên bỏ chọn 1 lỗi, sửa nhận xét -> thống kê chất lượng
        edits = {"message": "Sửa lại nhận xét", "corrections": [{"on": False, "correct": "goes"}, {"on": True, "correct": "an"}]}
        client.put(f"/api/results/{a1['id']}", json={"edits": edits})
        client.put("/api/prices/mock-qwen", json={"input_per_m": 1.0, "output_per_m": 2.0, "note": "test"})
        s = client.get("/api/stats?days=7&kind=grammar").json()
        q = next(m for m in s["models"] if m["model"] == "mock-qwen")
        assert q["provider"] == "alibaba" and q["count"] == 1 and q["unchecked_rate"] == 0.5
        assert q["answer_changed_rate"] == 0 and q["message_edited_rate"] == 1.0
        # mock-qwen: 2000 token vào, 250 ra + 400 suy nghĩ -> (2000*1 + 650*2)/1e6
        assert abs(q["cost_per_item"] - 0.0033) < 1e-9 and abs(q["monthly_estimate"] - 0.0033 * 900) < 1e-6
        gm = next(m for m in s["models"] if m["model"] == "mock" and m["kind"] == "grammar")
        assert gm["free_tier"] and gm["actual_cost_total"] == 0.0
        assert {p["provider"] for p in s["providers"]} == {"gemini", "alibaba"}
        assert "gemini-3.8-flash" in {p["model"] for p in client.get("/api/prices").json()["prices"]}
    finally:
        service.set_provider("gemini")
        os.environ.pop("ENABLE_ALIBABA", None)


def test_qwen_waits_on_rate_limit():
    from app import gemini, qwen
    from app.speaking import SpeakingResult

    real = qwen._stream, dict(qwen.MODELS), qwen.time.sleep, qwen.parse_json
    qwen.MODELS["speaking"] = ["q-o"]
    qwen.parse_json = lambda text, schema: "ok"
    try:
        # chỉ có 1 model: 429 thì chờ rồi thử lại, không khoá model làm các bài khác lỗi theo
        q, calls = _qwen_env({"q-o": ["throttle", "throttle", "ok"]})
        assert q.generate_json("speaking", [], SpeakingResult, "sys")[1]["model"] == "q-o"
        assert calls == ["q-o"] * 3 and not q._state
        # vẫn 429 sau khi đã chờ: mới khoá model và báo lỗi
        q, calls = _qwen_env({"q-o": ["throttle"]})
        try:
            q.generate_json("speaking", [], SpeakingResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 429 and e.retry_at and calls == ["q-o"] * 3 and q._state["q-o"]["status"] == "rate"
    finally:
        qwen._stream, qwen.time.sleep, qwen.parse_json = real[0], real[2], real[3]
        qwen.MODELS.clear(); qwen.MODELS.update(real[1])
        qwen._state.clear()


def test_qwen_connection_lost_without_httpx():
    # image Docker thật chỉ có httpx2 (requirements-dev mới cài httpx): không được phụ thuộc httpx
    from app import gemini, qwen
    from app.speaking import SpeakingResult

    real = qwen._stream, dict(qwen.MODELS), qwen.time.sleep, sys.modules.get("httpx")
    sys.modules["httpx"] = None   # import httpx -> ImportError
    try:
        errs = qwen._transport_errors()
        assert errs, "không tìm thấy thư viện HTTP của openai SDK"

        def lost(model, messages):
            raise errs[0]("mất kết nối giữa chừng")
        qwen.MODELS["speaking"], qwen._stream, qwen.time.sleep = ["q-o"], lost, lambda s: None
        try:
            qwen.generate_json("speaking", [], SpeakingResult, "sys"); raise AssertionError("phải lỗi")
        except gemini.GeminiError as e:
            assert e.code == 429 and qwen._state["q-o"]["status"] == "server"
    finally:
        sys.modules.pop("httpx")
        if real[3]:
            sys.modules["httpx"] = real[3]
        qwen._stream, qwen.time.sleep = real[0], real[2]
        qwen.MODELS.clear(); qwen.MODELS.update(real[1])
        qwen._state.clear()


def test_mix_video_alibaba_and_fallback():
    import asyncio

    from app import gemini, qwen, service, speaking

    # mặc định: có key Alibaba -> video chấm bằng Alibaba; không có -> như cũ
    assert service.default_choice() == "gemini"
    os.environ["DASHSCOPE_API_KEY"] = "test"
    assert service.default_choice() == "mix"
    os.environ.pop("DASHSCOPE_API_KEY")

    real = speaking.grade
    video = make_video(700)
    post = lambda **d: client.post("/api/speaking", files={"file": ("mix.mp4", video, "video/mp4")}, data=d)  # noqa: E731
    broken = {"alibaba": gemini.GeminiError("Tài khoản Alibaba hết tiền (Arrearage).", 402)}
    calls = []

    def fake(data, filename, answer="", provider="gemini"):
        calls.append(provider)
        if provider in broken:
            raise broken[provider]
        return real(data, filename, answer, provider)
    try:
        assert client.put("/api/settings/provider", json={"provider": "mix"}).json()["current"] == "mix"
        assert service.get_provider("speaking") == "alibaba" and service.get_provider("grammar") == "gemini"
        s = client.get("/api/models").json()
        assert s["provider"] == "gemini" and [m["model"] for m in s["video_models"]] == qwen.MODELS["speaking"]

        # Alibaba lỗi -> Gemini chấm, có ghi lý do (cả khi mở lại từ lịch sử)
        speaking.grade = fake
        d = post().json()
        assert calls == ["alibaba", "gemini"] and d["provider"] == "gemini" and d["cached"] is False
        assert d["usage"]["fallback"]["from"] == "alibaba" and "hết tiền" in d["usage"]["fallback"]["reason"]
        assert "fallback" in client.get(f"/api/results/{d['id']}").json()["usage"]
        # gửi lại khi Alibaba vẫn lỗi: thử Alibaba, lấy kết quả Gemini đã lưu, không gọi Gemini lần nữa
        calls.clear()
        d2 = post().json()
        assert calls == ["alibaba"] and d2["cached"] and d2["id"] == d["id"] and d2["usage"]["fallback"]
        # Alibaba dùng lại được -> chấm bằng Alibaba, không còn cảnh báo
        ali_err = broken.pop("alibaba")
        d3 = post().json()
        assert d3["provider"] == "alibaba" and not d3["cached"] and "fallback" not in d3["usage"]
        # cả hai cùng lỗi: báo lỗi nêu cả hai, hẹn giờ theo Gemini
        at = time.time() + 3600
        broken.update(alibaba=ali_err, gemini=gemini.GeminiError("Hết lượt Gemini.", 429, at))
        r = post(force="1")
        assert r.status_code == 502 and "hết tiền" in r.json()["detail"] and "Hết lượt Gemini" in r.json()["detail"]
        assert service._both_failed(ali_err, broken["gemini"]).retry_at == at
        # trang web chỉ tự thử lại lỗi tạm thời: hết lượt lâu (cả ngày), sai key, bị bộ lọc chặn thì không
        assert r.json()["retryable"] is False
        for err, want in [(("hết lượt phút", 429, time.time() + 40), True), (("bận", 503), True),
                          (("sai key", 400), False), (("bị chặn",), False)]:
            broken["gemini"] = gemini.GeminiError(*err)
            r = post(force="1")
            assert r.status_code == 502 and r.json()["retryable"] is want, (err, r.json())
        # file hỏng: lỗi của file, không chuyển AI
        speaking.grade = real
        assert client.post("/api/speaking", files={"file": ("x.mp4", b"hong", "video/mp4")}).status_code == 400
        assert asyncio.run(asyncio.sleep(0)) is None and service._active == {"free": 0, "paid": 0}
        for x in (d, d3):
            client.delete(f"/api/results/{x['id']}")
    finally:
        speaking.grade = real
        service.set_provider("gemini")


def test_concurrency_lanes():
    import asyncio

    from app import gemini, service

    async def run(lane_of, n, on_start=None):
        peak = {"free": 0, "paid": 0}

        async def job(i):
            async with service._slot(lane_of):
                for k in peak:
                    peak[k] = max(peak[k], service._active[k])
                if on_start:
                    on_start(i)
                await asyncio.sleep(0.01)
        await asyncio.wait_for(asyncio.gather(*(job(i) for i in range(n))), 10)
        assert service._active == {"free": 0, "paid": 0} and not service._waiters
        return peak

    assert service.LIMITS == {"free": 2, "paid": 6}
    assert asyncio.run(run(lambda: "free", 12)) == {"free": 2, "paid": 0}
    assert asyncio.run(run(lambda: "paid", 20)) == {"free": 0, "paid": 6}
    # đang chờ ở làn miễn phí mà hết lượt miễn phí -> các bài còn lại sang làn trả phí
    lane = {"v": "free"}
    assert asyncio.run(run(lambda: lane["v"], 12, lambda i: i == 1 and lane.update(v="paid"))) == {"free": 2, "paid": 6}

    assert service._lane("alibaba") == "paid" and service._lane("gemini") == "free"
    real = gemini.PAID_KEY, gemini.allow_paid, gemini.PAID_DAILY_LIMIT
    try:
        gemini.PAID_KEY, gemini.allow_paid = "k", True
        assert service._lane("gemini") == "free"                    # còn lượt miễn phí
        for m in gemini.MODELS:
            gemini._mark(m, "day", time.time() + 60, "x")
        assert service._lane("gemini") == "paid"
        # giữ chỗ: nhiều bài cùng lúc không vượt giới hạn bài trả phí trong ngày
        gemini.PAID_DAILY_LIMIT = gemini.paid_used_today() + 2
        assert gemini._reserve_paid() and gemini._reserve_paid() and not gemini._reserve_paid()
        gemini._release_paid(); gemini._release_paid()
        gemini.allow_paid = False
        assert service._lane("gemini") == "free"
    finally:
        gemini.PAID_KEY, gemini.allow_paid, gemini.PAID_DAILY_LIMIT = real
        gemini._state.clear()


def test_db_migration_old_results_table():
    import json
    import sqlite3

    from app import classes_store, db

    old_path, old_file = db.DB_PATH, classes_store.CLASSES_FILE
    tmpdir = Path(tempfile.mkdtemp())
    tmp = tmpdir / "old.db"
    con = sqlite3.connect(tmp)
    con.execute("CREATE TABLE results (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, file_hash TEXT NOT NULL, "
                "answer_hash TEXT NOT NULL, class_name TEXT NOT NULL DEFAULT '', student TEXT NOT NULL DEFAULT '', "
                "filename TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL DEFAULT '', result TEXT NOT NULL, edits TEXT, "
                "image BLOB, usage TEXT, created_at TEXT NOT NULL)")
    con.execute("CREATE TABLE classes (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, speaking_answer TEXT NOT NULL "
                "DEFAULT '', grammar_answer TEXT NOT NULL DEFAULT '', students TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)")
    con.execute("INSERT INTO classes(name, grammar_answer, students, updated_at) VALUES "
                "('k9', '1. goes', 'Bin Nguyễn\nTôm Trần\nbin lê', '2026-01-01')")
    con.execute("INSERT INTO classes(name, updated_at) VALUES ('k10', '2026-01-01')")
    con.execute("INSERT INTO results(kind, file_hash, answer_hash, result, created_at) VALUES "
                "('grammar', 'h', '', '{}', '2099-01-01T00:00:00Z')")
    con.commit(); con.close()
    try:
        db.DB_PATH = tmp
        classes_store.CLASSES_FILE = tmpdir / "lop-hoc" / "classes.json"
        db.init()
        assert db.find_cached("grammar", "h", "", "gemini")["provider"] == "gemini"
        assert db.find_cached("grammar", "h", "", "alibaba") is None
        data = json.loads(classes_store.CLASSES_FILE.read_text(encoding="utf-8"))
        assert data == {"version": 1, "classes": [{"name": "k9", "students": ["Bin", "Tôm"]},   # chỉ giữ từ đầu tiên, trùng thì bỏ
                                                  {"name": "k10", "students": []}]}
        assert db.get_class_by_name("K9")["grammar_answer"] == "1. goes"       # đáp án chép sang class_answers
        con = sqlite3.connect(tmp)
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='classes'").fetchone()   # bảng cũ đã xoá
        con.close()
        backup = list(Path(db.DATA_DIR).glob("classes-backup-*.json"))
        assert backup and "Bin Nguyễn" in backup[-1].read_text(encoding="utf-8")                # bản sao đầy đủ
        db.init()                                                               # chạy lại: không đổi gì
        assert json.loads(classes_store.CLASSES_FILE.read_text(encoding="utf-8")) == data

        # thống kê cũ chưa có lớp/học sinh: lấy từ lịch sử; id trùng nhưng khác giờ chấm (id dùng lại) -> không rõ
        con = sqlite3.connect(tmp)
        con.execute("UPDATE results SET class_name = 'k9', student = 'Bin' WHERE id = 1")
        for c in ("class_name", "student", "file_hash"):
            con.execute(f"ALTER TABLE grading_stats DROP COLUMN {c}")
        con.executemany("INSERT INTO grading_stats(result_id, created_at, provider, model, kind, latency_ms) "
                        "VALUES (1, ?, 'gemini', 'm', 'grammar', 1)", [("2099-01-01T00:00:00Z",), ("2098-01-01T00:00:00Z",)])
        con.commit(); con.close()
        db.init()
        con = sqlite3.connect(tmp)
        assert con.execute("SELECT class_name, student, file_hash FROM grading_stats ORDER BY id").fetchall() == \
            [("k9", "Bin", "h"), (None, None, None)]
        con.close()
    finally:
        db.DB_PATH, classes_store.CLASSES_FILE = old_path, old_file


def _img(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 700), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_no_name_student():
    data = _img((250, 249, 240))
    post = lambda **f: client.post("/api/grammar", files={"file": ("kt.jpg", data, "image/jpeg")}, data=f).json()  # noqa: E731
    r = post(student="Bin")
    assert r["student"] == "Bin" and r["cached"] is False
    r = post()                                    # không gửi tên: giữ tên đã lưu
    assert r["student"] == "Bin" and r["cached"] is True
    r = post(student="Không tên")                 # chọn "Không tên": bỏ tên
    assert r["student"] == "" and r["cached"] is True
    client.put(f"/api/results/{r['id']}", json={"student": "Na"})
    client.put(f"/api/results/{r['id']}", json={"student": ""})        # ô tên đang trống: không xoá tên
    assert client.get(f"/api/results/{r['id']}").json()["student"] == "Na"
    client.put(f"/api/results/{r['id']}", json={"student": "khong ten"})
    assert client.get(f"/api/results/{r['id']}").json()["student"] == ""


def test_paid_label():
    from app import service, stats

    r = client.post("/api/grammar", files={"file": ("phi.jpg", _img((252, 240, 246)), "image/jpeg")}).json()
    assert r["paid"] is False and client.get("/api/history?q=phi.jpg").json()[0]["paid"] is False
    assert service.is_paid("gemini", {"paid": True}) and service.is_paid("alibaba", {}) and not service.is_paid("gemini", {})
    old, stats.GEMINI_PAID = stats.GEMINI_PAID, True    # key chính cũng trả phí
    try:
        assert client.get(f"/api/results/{r['id']}").json()["paid"] is True
    finally:
        stats.GEMINI_PAID = old


def test_cost_on_card_and_today():
    from app import db, stats

    old = {p["model"]: p for p in db.list_prices()}.get("mock")
    with db._conn() as con:
        con.execute("DELETE FROM prices WHERE model = 'mock'")
    try:
        send = lambda **f: client.post("/api/grammar", files={"file": ("gia.jpg", _img((249, 238, 243)), "image/jpeg")}, data=f).json()  # noqa: E731
        r = send()
        assert r["cost"] == {"usd": None, "vnd": None}                              # model chưa có giá
        assert client.get("/api/stats/today").json()["unpriced"] >= 1

        client.put("/api/prices/mock", json={"input_per_m": 1.0, "output_per_m": 2.0, "audio_per_m": 3.0})
        r = client.get(f"/api/results/{r['id']}").json()                            # sửa giá: bài cũ có giá ngay
        usd = 3100 / 1e6
        assert abs(r["cost"]["usd"] - usd) < 1e-9 and abs(r["cost"]["vnd"] - usd * stats.usd_vnd()) < 1e-6
        audio = stats.usage_cost({"model": "mock", "input": 100, "input_by_modality": {"AUDIO": 60}, "output": 5, "thinking": 5, "total": 110})
        assert abs(audio["usd"] - (40 + 60 * 3 + 10 * 2) / 1e6) < 1e-12

        a = client.get("/api/stats/today").json()
        assert send()["cached"] is True                                            # từ bộ nhớ: tổng không đổi
        assert client.get("/api/stats/today").json() == a
        r2 = send(force="1")                                                        # chấm lại miễn phí: chỉ tăng "nếu trả phí hết"
        b = client.get("/api/stats/today").json()
        assert abs(b["full_cost"] - a["full_cost"] - usd) < 1e-9 and abs(b["actual_cost"] - a["actual_cost"]) < 1e-12
        with db._conn() as con:
            con.execute("UPDATE grading_stats SET paid = 1 WHERE result_id = ?", (r2["id"],))
        c = client.get("/api/stats/today").json()
        assert abs(c["actual_cost"] - b["actual_cost"] - usd) < 1e-9
        start = stats.datetime.now(stats.VN_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        with db._conn() as con:                                                     # 23:59:59 hôm qua giờ Việt Nam: không tính
            con.execute("UPDATE grading_stats SET created_at = ? WHERE result_id = ?",
                        (db._iso((start - db.timedelta(seconds=1)).astimezone(stats.timezone.utc)), r2["id"]))
        assert client.get("/api/stats/today").json()["calls"] == c["calls"] - 1
    finally:
        with db._conn() as con:
            con.execute("DELETE FROM prices WHERE model = 'mock'")
        if old:
            db.upsert_price("mock", old["provider"], old["input_per_m"], old["output_per_m"], old["audio_per_m"], old["note"])


def test_answer_key():
    from app.grammar import AnswerItem, AnswerKey, format_answer_key

    I = lambda s, n, a, c="": AnswerItem(section=s, number=n, answer=a, context=c)  # noqa: E731,E741
    assert format_answer_key(AnswerKey(title="Unit 3\n### x", skipped=[], items=[
        I("Bài 1", "1", "goes", "She ... to school"), I("Bài 1", "2.", "an"), I("Bài 2:", "", "B"), I("Bài 2:", "3", " ")]),
        "16/12/2026") == "### Unit 3 ### x (16/12/2026)\nBài 1:\n1. goes (She ... to school)\n2. an\nBài 2:\n- B"
    assert format_answer_key(AnswerKey(title="x", items=[], skipped=[]), "d") == ""

    client.post("/api/classes", json={"name": "dk1"})
    client.put("/api/classes/dk1", json={"grammar_answer": "1. cũ", "speaking_answer": "Hello"})
    r = client.post("/api/grammar", files={"file": ("dk.jpg", _img((251, 244, 238)), "image/jpeg")},
                    data={"student": "Không tên", "class_id": "dk1"}).json()
    n = len(r["corrections"])
    assert n == 2
    url = f"/api/results/{r['id']}/answer-key"
    body = {"class_name": "DK1", "corrections": [{"on": False, "correct": "x"}, {"on": True, "correct": "đáp án cô sửa"}]}
    k = client.post(url, json=body).json()
    assert k["text"].startswith("### Bài giả lập (") and "1. đáp án cô sửa\n2. reads (She ... books)" in k["text"], k
    assert k["skipped"] and k["usage"]["total"] > 0
    assert _class("dk1")["grammar_answer"] == "1. cũ"                          # mới xem trước, chưa lưu
    assert client.post(url, json={"class_name": "khong-co"}).status_code == 404
    assert client.post("/api/results/999999/answer-key", json=body).status_code == 404

    u = "/api/classes/dk1/grammar-answer"
    c = client.post(u, json={"text": k["text"]}).json()
    assert c["grammar_answer"] == "1. cũ\n\n" + k["text"] and c["speaking_answer"] == "Hello"   # thêm vào cuối
    assert client.post(u, json={"text": "  "}).status_code == 400
    assert client.post("/api/classes/khong-co/grammar-answer", json={"text": "a"}).status_code == 404
    v = client.post("/api/speaking", files={"file": ("a.mp4", make_video(700), "video/mp4")}).json()
    assert client.post(f"/api/results/{v['id']}/answer-key", json=body).status_code == 400          # video không có nút này

    st = next(x for x in client.get("/api/stats").json()["classes"] if x["class_name"] == "dk1")
    assert st["count"] == 1 and st["calls"] == 2 and st["answers"]["calls"] == 1                     # lượt đọc đáp án tính riêng
    assert [(s["student"], s["count"], s["calls"]) for s in st["students"]] == [("", 1, 1)]
    assert all(x["kind"] != "answer" or x["message_edited_rate"] is None for x in client.get("/api/stats").json()["models"])


def test_stats_by_class_student_month():
    from app import db, stats

    client.post("/api/classes", json={"name": "tk1"})
    img, img2 = _img((245, 251, 238)), _img((238, 244, 251))
    post = lambda d, **f: client.post("/api/grammar", files={"file": ("tk.jpg", d, "image/jpeg")},  # noqa: E731
                                      data={"class_id": "tk1", **f}).json()
    cls = lambda q="", n="tk1": next((c for c in client.get("/api/stats" + q).json()["classes"] if c["class_name"] == n), None)  # noqa: E731
    r = post(img, student="Bin")
    r = post(img, student="Bin", force="1")       # chấm lại: 1 bài, 2 lượt gọi
    post(img, student="Bin")                      # lấy từ bộ nhớ: không tính
    post(img2, student="Không tên")
    c = cls()
    assert (c["count"], c["calls"]) == (2, 3)
    assert [(s["student"], s["count"], s["calls"]) for s in c["students"]] == [("Bin", 1, 2), ("", 1, 1)]
    assert c["input"] == 3 * 1800 and c["output"] == 3 * 650 and c["tokens"] == c["input"] + c["output"]

    client.put("/api/prices/mock", json={"input_per_m": 1.0, "output_per_m": 2.0, "note": "test"})
    c = cls()
    assert c["actual_cost"] == 0 and abs(c["full_cost"] - 3 * (1800 + 1300) / 1e6) < 1e-9 and c["unpriced"] == 0
    with db._conn() as con:                       # một lượt chấm bằng key trả phí
        con.execute("UPDATE grading_stats SET paid = 1 WHERE result_id = ?", (r["id"],))
    assert abs(cls()["actual_cost"] - 3100 / 1e6) < 1e-9

    client.put(f"/api/results/{r['id']}", json={"student": "Na"})              # sửa tên: cả 2 lượt của bài đó đổi theo
    assert [(s["student"], s["calls"]) for s in cls()["students"]] == [("Na", 2), ("", 1)]
    client.put("/api/classes/tk1", json={"name": "tk2"})                       # đổi tên lớp: đổi theo
    assert cls() is None and cls(n="tk2")["calls"] == 3
    client.delete(f"/api/results/{r['id']}")                                   # xoá lịch sử, xoá lớp: vẫn giữ số liệu
    client.delete("/api/classes/tk2")
    assert cls(n="tk2")["calls"] == 3
    with db._conn() as con:
        assert not con.execute("SELECT 1 FROM grading_stats WHERE result_id = ?", (r["id"],)).fetchone()

    # theo tháng, giờ Việt Nam: 17:00 UTC ngày cuối tháng đã là tháng sau
    assert [d.strftime("%Y-%m-%d %H") for d in stats.month_range("2026-12")] == ["2026-11-30 17", "2026-12-31 17"]
    now = db._now()
    start = stats.month_range(stats._month_of(db._iso(now)))[0]
    prev = stats._month_of(db._iso(start - db.timedelta(hours=1)))
    with db._conn() as con:
        ids = [x[0] for x in con.execute("SELECT id FROM grading_stats WHERE class_name = 'tk2' ORDER BY id")]
        con.execute("UPDATE grading_stats SET created_at = ? WHERE id = ?", (db._iso(start - db.timedelta(hours=1)), ids[0]))
        con.execute("UPDATE grading_stats SET created_at = ? WHERE id = ?", (db._iso(start), ids[1]))
    assert cls(f"?month={prev}", "tk2")["calls"] == 1
    assert cls(f"?month={stats._month_of(db._iso(now))}", "tk2")["calls"] == 2
    s = client.get("/api/stats?days=7").json()
    months = {m["month"]: m for m in s["months"]}
    assert months[prev]["calls"] >= 1 and s["months"][0]["month"] > prev                  # bảng tháng không phụ thuộc bộ lọc ngày
    assert client.get("/api/stats?month=2026-13").status_code == 400

    # quá 1 năm thì xoá
    with db._conn() as con:
        con.execute("UPDATE grading_stats SET created_at = ? WHERE id = ?", (db._iso(now - db.timedelta(days=366)), ids[0]))
    db.purge_expired()
    with db._conn() as con:
        assert not con.execute("SELECT 1 FROM grading_stats WHERE id = ?", (ids[0],)).fetchone()

    assert s["usd_vnd"] == 26000
    assert client.put("/api/settings/usd-vnd", json={"usd_vnd": 25500}).status_code == 200
    assert client.put("/api/settings/usd-vnd", json={"usd_vnd": 1}).status_code == 400
    assert client.get("/api/stats").json()["usd_vnd"] == 25500


def test_classes_json_file():
    import json

    from app import classes_store, db

    path = classes_store.CLASSES_FILE
    c = client.post("/api/classes", json={"name": "k9.9"}).json()
    r = client.put(f"/api/classes/{c['id']}", json={"students": "  Bin  Nguyễn \n\n1. Tôm Trần\n- Na,\nBin  Nguyễn"})
    assert r.status_code == 200 and r.json()["students"] == "Bin\nTôm\nNa"
    r = client.put(f"/api/classes/{c['id']}", json={"students": "Bin Nguyễn\nBin Lê"})
    assert r.status_code == 400 and "Trùng" in r.json()["detail"]                # rút gọn ra trùng tên -> báo lỗi
    data = json.loads(path.read_text(encoding="utf-8"))
    assert {"name": "k9.9", "students": ["Bin", "Tôm", "Na"]} in data["classes"] and data["version"] == 1
    assert "speaking_answer" not in path.read_text(encoding="utf-8")            # đáp án không nằm trong JSON
    names = [x["name"] for x in data["classes"]]
    assert names == sorted(names, key=classes_store.natural_key)                 # sắp xếp ổn định cho git diff

    # file đổi từ bên ngoài (git pull) -> nạp lại, THAY THẾ toàn bộ
    time.sleep(0.01)
    path.write_text(json.dumps({"version": 1, "classes": [{"name": "k9.9", "students": ["Su"]},
                                                          {"name": "moi", "students": []}]}), encoding="utf-8")
    got = {x["name"]: x["students"] for x in client.get("/api/classes").json()}
    assert got == {"k9.9": "Su", "moi": ""}
    # file hỏng (xung đột git) -> báo lỗi rõ, không ghi đè
    good = path.read_text(encoding="utf-8")
    path.write_text("<<<<<<< HEAD\n{}", encoding="utf-8")
    r = client.get("/api/classes")
    assert r.status_code == 400 and "JSON" in r.json()["detail"]
    assert client.post("/api/classes", json={"name": "x"}).status_code == 400
    assert path.read_text(encoding="utf-8").startswith("<<<<<<<")
    path.write_text(good, encoding="utf-8")

    assert db.fold("Lê  Đức_") == "le duc"
    assert db.match_student("su", "K9.9") == "Su"                                # bỏ dấu, không phân biệt hoa thường
    assert db.match_student("Su Nguyen", "k9.9") == "Su"                         # khớp từ đầu tiên
    assert db.match_student("Na", "k9.9") == "Na" and db.match_student("Bo", "k9.9") == "Bo"
    assert db.match_student("su", "") == "su" and db.match_student("su", "khong-co-lop") == "su"
    client.put("/api/classes/k9.9", json={"students": "Sú\nSu"})
    assert db.match_student("su", "k9.9") == "su"                                # khớp 2 tên -> giữ nguyên

    # khôi phục danh sách lớp mặc định cho các test sau
    db.classes_store.write_all([{"name": n} for n in db.DEFAULT_CLASSES])


def test_online_classes():
    import json

    from app import classes_store, db

    path = classes_store.CLASSES_FILE
    try:
        c = client.post("/api/classes", json={"name": "on1", "type": "online"}).json()
        assert c["type"] == "online" and client.post("/api/classes", json={"name": "off1"}).json()["type"] == "offline"
        client.put("/api/classes/on1", json={"students": "Bin\nTôm", "grammar_answer": "1. goes", "type": "offline"})
        client.put("/api/classes/off1", json={"students": "Bin"})
        r = client.post("/api/classes", json={"name": "ON1", "type": "online"})  # cùng một tab: không được trùng tên
        assert r.status_code == 400 and "Online" in r.json()["detail"]
        assert client.post("/api/classes", json={"name": "x1", "type": "khac"}).status_code == 400
        c = client.put("/api/classes/on1", json={"name": "on2"}).json()          # đổi tên: vẫn là lớp online, giữ đáp án
        assert (c["type"], c["students"], c["grammar_answer"]) == ("online", "Bin\nTôm", "1. goes")
        items = {x["name"]: x for x in json.loads(path.read_text(encoding="utf-8"))["classes"]}
        assert items["on2"]["type"] == "online" and "type" not in items["off1"]

        for i, cls in enumerate(("on2", "off1", "")):
            r = client.post("/api/grammar", files={"file": (f"o{i}.jpg", _img((240, 240, 200 + i)), "image/jpeg")},
                            data={"class_id": cls, "student": "Bin"})
            assert r.status_code == 200, r.text
        names = lambda g: {x["filename"] for x in client.get(f"/api/history?q=o&group={g}").json()} & {"o0.jpg", "o1.jpg", "o2.jpg"}  # noqa: E731
        assert names("online") == {"o0.jpg"} and names("offline") == {"o1.jpg", "o2.jpg"} and len(names("")) == 3
        on, off, both = (client.get(f"/api/stats?group={g}").json() for g in ("online", "offline", ""))
        assert [(x["class_name"], x["online"], x["count"]) for x in on["classes"]] == [("on2", True, 1)]
        assert "on2" not in [x["class_name"] for x in off["classes"]] and not any(x["online"] for x in off["classes"])
        assert on["total"]["calls"] + off["total"]["calls"] == both["total"]["calls"]
    finally:
        classes_store.write_all([{"name": n} for n in db.DEFAULT_CLASSES])


def test_same_name_both_tabs():
    """Offline và Online cùng tên: lớp online lưu "<tên> (online)", hiện tên ngắn; học sinh, đáp án, lịch sử, thống kê tách riêng."""
    from app import classes_store, db

    add = lambda name, type="offline": client.post("/api/classes", json={"name": name, "type": type})  # noqa: E731
    put = lambda cls, **f: client.put(f"/api/classes/{cls}", json=f)  # noqa: E731
    get = lambda name: next(c for c in client.get("/api/classes").json() if c["name"] == name)  # noqa: E731
    try:
        # đã có bên Offline, thêm bên Online
        put("k6.1", students="Bin", grammar_answer="off")
        c = add("K6.1", "online").json()
        assert (c["id"], c["label"], c["type"], c["students"], c["grammar_answer"]) == ("K6.1 (online)", "K6.1", "online", "", "")
        put(c["id"], students="Bin\nNa", grammar_answer="on")
        assert (get("k6.1")["students"], get("k6.1")["grammar_answer"]) == ("Bin", "off")
        assert (get(c["id"])["students"], get(c["id"])["grammar_answer"]) == ("Bin\nNa", "on")
        for name in ("k6.1", "k6.1 (online)"):
            assert add(name, "online").status_code == 400
        assert add("k6.1").status_code == 400 and add("moi (online)").status_code == 400
        assert put(c["id"], name="k6.1").json()["students"] == "Bin\nNa"          # đổi hoa thường, vẫn là lớp online
        assert get("k6.1 (online)")["grammar_answer"] == "on"

        # đã có bên Online, thêm bên Offline: lớp online nhường tên, dữ liệu đi theo
        add("z1", "online")
        put("z1", students="Tom", grammar_answer="1. on", speaking_answer="Hi")
        r = client.post("/api/grammar", files={"file": ("z1.jpg", _img((231, 240, 201)), "image/jpeg")}, data={"class_id": "z1", "student": "Tom"})
        assert r.status_code == 200, r.text
        c = add("z1").json()
        assert (c["type"], c["students"], c["grammar_answer"], c["speaking_answer"]) == ("offline", "", "", "")
        o = get("z1 (online)")
        assert (o["label"], o["type"], o["students"], o["grammar_answer"], o["speaking_answer"]) == ("z1", "online", "Tom", "1. on", "Hi")
        assert [x["class_name"] for x in client.get("/api/history?q=z1.jpg&group=online").json()] == ["z1 (online)"]
        assert "z1 (online)" in [x["class_name"] for x in client.get("/api/stats?group=online").json()["classes"]]
        with db._conn() as con:   # tên cũ còn dòng trống có dấu thời gian mới, để Drive không trả đáp án online về lớp offline
            old, new = (con.execute("SELECT * FROM class_answers WHERE name = ?", (n,)).fetchone() for n in ("z1", "z1 (online)"))
        assert old["grammar_answer"] == "" and old["grammar_at"] and new["grammar_at"]

        # đổi tên cũng theo quy tắc trên
        add("z2", "online")
        assert put("z1", name="z2").json()["type"] == "offline" and get("z2 (online)")["type"] == "online"
        assert put("z1 (online)", name="z2").status_code == 400
    finally:
        classes_store.write_all([{"name": n} for n in db.DEFAULT_CLASSES])


def test_lesson():
    """Buổi học dài: tách riêng với video ngắn (cache, prompt, số lỗi), mốc thời gian sai thì bỏ."""
    from app import classes_store, db, gemini, lesson, prompts, prompts_lesson, service, watcher

    out = Path(tempfile.mkdtemp()) / "lesson.mp3"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=4", str(out)], capture_output=True, check=True)
    data = out.read_bytes()
    send = lambda url, **f: client.post(url, files={"file": ("Bin.mp3", data, "audio/mpeg")}, data={"class_id": "onl", "student": "Bin", **f})  # noqa: E731
    try:
        client.post("/api/classes", json={"name": "onl", "type": "online"})
        r = send("/api/lesson")
        assert r.status_code == 200, r.text
        r = r.json()
        assert r["kind"] == "lesson" and [(i["time"], i["word"]) for i in r["issues"]] == [("00:01", "three"), ("", "cats")]
        assert r["usage"]["audio_seconds"] == 4 and r["provider"] == "gemini"
        assert send("/api/lesson").json()["cached"] is True
        s = send("/api/speaking").json()                                # cùng file, chấm kiểu video ngắn: không dùng chung kết quả
        assert s["cached"] is False and "transcript" in s and "issues" not in s
        h = client.get("/api/history?kind=lesson").json()
        assert [x["id"] for x in h] == [r["id"]] and h[0]["summary"] == r["summary"]
        assert client.get("/api/stats?kind=lesson").json()["total"]["count"] == 1
        assert client.post("/api/lesson", files={"file": ("x.mp4", b"rac", "video/mp4")}).status_code == 400
        assert client.post("/api/lesson", files={"file": ("x.mp4", b"", "video/mp4")}).status_code == 400
        for name in ("MAX_UPLOAD_MB", "MAX_MINUTES"):                   # quá dung lượng / quá dài
            old = getattr(lesson, name)
            setattr(lesson, name, 0 if name == "MAX_UPLOAD_MB" else 0.01)
            try:
                assert send("/api/lesson", force="1").status_code == (413 if name == "MAX_UPLOAD_MB" else 400)
            finally:
                setattr(lesson, name, old)
        assert not list(Path(tempfile.gettempdir()).glob("lesson-*"))   # không để lại file tạm

        assert [lesson._seconds(t) for t in ("07:32", "1:02:03", "72:10", "7", "", "ab:cd")] == [452, 3723, 4330, None, None, None]
        none = lesson.clean(lesson._mock().model_copy(update={"student_found": False}), 60)
        assert none.issues == [] and none.message == ""
        assert "HỌC SINH" in prompts_lesson.system(7) and "tối đa 7 từ" in prompts_lesson.system(7) and "<<" not in prompts_lesson.system(7)
        assert prompts_lesson.system(7) != prompts.speaking_system(7) and (lesson.MIN_ERRORS, lesson.MAX_ERRORS) == (5, 10)
        assert service.get_provider("lesson") == "gemini"
        from google.genai import types
        types.GenerateContentConfig(response_mime_type="application/json", response_schema=lesson.LessonResult)
        assert gemini.MOCK

        kind = lambda p: watcher.kind_of(Path(p), Path(p))  # noqa: E731
        assert kind("ONL/buoi-hoc/a.mp4") == "lesson" and kind("onl/buoi-hoc/a.jpg") == "grammar"
        assert {kind(p) for p in ("onl/a.mp4", "k1.1/buoi-hoc/a.mp4", "a.mp4", "buoi-hoc/a.mp4")} == {"speaking"}
    finally:
        classes_store.write_all([{"name": n} for n in db.DEFAULT_CLASSES])


def test_drive_sync():
    """Hai máy (hai DB) dùng chung một thư mục thay cho Google Drive. Cần rclone trong PATH."""
    import json
    import sqlite3

    from app import db, drive_sync as ds

    real = db.DATA_DIR, db.DB_PATH, ds.REMOTE
    drive = Path(tempfile.mkdtemp(prefix="grader-drive-")) / "zalo-grader"   # chưa tồn tại, như lần đầu dùng Drive
    dirs = {m: Path(tempfile.mkdtemp(prefix=f"grader-{m}-")) for m in "AB"}
    states = {}

    def use(m):
        db.DATA_DIR, db.DB_PATH = dirs[m], dirs[m] / "grader.db"
        if m not in states:
            db.init()
            ds.reset()
            states[m] = ds._st
        ds._st = states[m]

    def total():
        return client.get("/api/stats").json()["total"]

    def grade(name, content, force="0"):
        r = client.post("/api/grammar", files={"file": (name, content, "image/jpeg")},
                        data={"class_id": "k1.1", "student": "Bin", "force": force})
        assert r.status_code == 200, r.text
        return r.json()

    def ans(cls="k1.1"):
        c = db.get_class_by_name(cls)
        return c["speaking_answer"], c["grammar_answer"]

    assert client.get("/api/sync").json()["state"] == "off"            # MOCK: không bao giờ đụng Drive thật
    assert client.post("/api/sync").status_code == 400
    try:
        ds.REMOTE = str(drive)
        use("A")
        assert client.get("/api/sync").json()["state"] == "pending"
        client.put("/api/classes/k1.1", json={"speaking_answer": "This is my pen.", "grammar_answer": "1. A"})
        img = _img("white")
        r = grade("a.jpg", img)
        db.model_usage_add("2026-12-26", "gemini-x", ok=True)
        client.put("/api/settings/usd-vnd", json={"usd_vnd": 27000})
        client.put("/api/prices/gemini-3.6-flash", json={"input_per_m": 9, "output_per_m": 9})
        s = client.post("/api/sync").json()
        assert s["state"] == "ok" and s["last_ok"], s
        text = (drive / ds.STATS).read_text(encoding="utf-8") + (drive / ds.ANSWERS).read_text(encoding="utf-8")
        assert r["message"] not in text and "a.jpg" not in text        # không đưa nhận xét, tên file lên Drive

        use("B")                                                       # máy mới: nhận đủ, giá điền sẵn không đè giá đã sửa
        ds.sync(push=False)
        assert ans() == ("This is my pen.", "1. A")
        assert total()["calls"] == 1 and client.get("/api/stats").json()["usd_vnd"] == 27000
        assert {p["model"]: p for p in db.list_prices()}["gemini-3.6-flash"]["input_per_m"] == 9
        assert db.model_usage_since("2026-12-26", "2026-12-27")["gemini-x"]["ok"] == 1
        assert db.model_usage_get("2026-12-26") == {}                  # giới hạn trả phí chỉ tính máy này
        grade("a.jpg", img, "1")                                       # cùng bài chấm lại ở máy B: 1 bài, 2 lượt
        grade("b.jpg", _img("black"))
        assert (total()["count"], total()["calls"]) == (2, 3)
        client.put("/api/classes/k1.1", json={"grammar_answer": "1. B"})
        client.put("/api/classes/k2.1", json={"grammar_answer": "k2 cua B"})
        before = {f.name: f.read_bytes() for f in drive.iterdir()}
        ds.reset()                                                     # tắt app khi chưa đồng bộ, mở lại: chỉ tải về, vẫn nhớ còn dữ liệu chưa đẩy
        states["B"] = ds._st
        ds.sync(push=False)
        s = client.get("/api/sync").json()
        assert s["state"] == "pending" and s["unsynced"] is True, s
        assert before == {f.name: f.read_bytes() for f in drive.iterdir()} and ans()[1] == "1. B"
        s = client.post("/api/sync").json()
        assert s["state"] == "ok" and s["unsynced"] is False
        ds.reset()                                                     # mở lại khi đã đồng bộ hết: không báo nhầm
        states["B"] = ds._st
        ds.sync(push=False)
        assert client.get("/api/sync").json()["state"] == "ok"

        use("A")                                                       # A sửa ô video khi chưa tải bản của B: giữ cả hai bản sửa
        client.put("/api/classes/k1.1", json={"speaking_answer": "I have a ruler.", "grammar_answer": "1. A"})
        client.put(f"/api/results/{r['id']}", json={"student": "Na"})
        rev = client.get("/api/sync").json()["answers_rev"]
        s = client.post("/api/sync").json()
        assert s["state"] == "ok" and s["answers_rev"] > rev
        assert ans() == ("I have a ruler.", "1. B") and ans("k2.1")[1] == "k2 cua B"
        assert [p.read_text() for p in (dirs["A"] / "dap-an-cu").glob("*k1.1_ngu-phap.txt")] == ["1. A"]
        assert total()["calls"] == 3
        before = {f.name: f.stat().st_mtime_ns for f in drive.iterdir()}
        client.post("/api/sync")                                       # không có gì mới: không đẩy lại
        assert before == {f.name: f.stat().st_mtime_ns for f in drive.iterdir()}

        use("B")
        assert client.post("/api/sync").json()["state"] == "ok" and ans() == ("I have a ruler.", "1. B")
        assert "Na" in [x["student"] for c in client.get("/api/stats").json()["classes"] for x in c["students"]]
        assert before == {f.name: f.stat().st_mtime_ns for f in drive.iterdir()}   # hai máy giống nhau: không đẩy qua lại

        use("A")                                                       # thêm đáp án vào cuối bản đã đồng bộ
        client.put("/api/classes/k1.1", json={"grammar_answer": "1. C"})
        client.post("/api/sync")
        use("B")
        client.post("/api/sync")
        assert client.post("/api/classes/k1.1/grammar-answer", json={"text": "### Bai 2"}).json()["grammar_answer"] == "1. C\n\n### Bai 2"

        assert db._stamp("2099-01-01T00:00:00Z") > "2099-01-01T00:00:00.000000Z"   # đồng hồ chậm: bản sửa vẫn mới hơn bản đang có

        client.delete("/api/classes/k2.1")                             # xoá lớp: đáp án không tự quay lại từ Drive
        client.post("/api/sync")
        client.post("/api/classes", json={"name": "k2.1"})
        states["B"].seen.clear()
        client.post("/api/sync")
        assert ans("k2.1") == ("", "")

        # thư mục data/ chép sang máy khác từ bản cũ: cùng lượt chấm ra cùng mã, không tính hai lần
        with db._conn() as con:
            con.execute("DROP INDEX idx_stats_uid")
            con.execute("UPDATE grading_stats SET uid = NULL")
        copy = Path(tempfile.mkdtemp()) / "c.db"
        db.vacuum()
        copy.write_bytes(db.DB_PATH.read_bytes())
        db.init()
        mine = {x["uid"] for x in db.stats_rows("")}
        db.DB_PATH = copy
        db.init()
        assert mine == {x["uid"] for x in db.stats_rows("")} and None not in mine
        assert sqlite3.connect(copy).execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        use("A")                                                       # file trên Drive hỏng: giữ dữ liệu trong máy, không ghi đè
        for bad in (b'{"version":1,"classes":[{"name', b'{"version":99,"classes":[]}', b'[]', b'{"version":1,"classes":[{"name":"k1.1"}]}'):
            (drive / ds.ANSWERS).write_bytes(bad)
            old = ans()
            s = client.post("/api/sync").json()
            assert s["state"] == "error" and ds.ANSWERS in s["error"], s
            assert ans() == old and (drive / ds.ANSWERS).read_bytes() == bad
        good = json.dumps({"version": 1, "classes": []}).encode()
        (drive / ds.ANSWERS).write_bytes(good)
        assert client.post("/api/sync").json()["state"] == "ok" and json.loads((drive / ds.ANSWERS).read_text())["classes"]
    finally:
        db.DATA_DIR, db.DB_PATH, ds.REMOTE = real
        ds.reset()
        db.classes_store.write_all([{"name": n} for n in db.DEFAULT_CLASSES])


def test_drive_sync_schedule():
    """Chỉ tự tải về một lần khi mở app (lỗi thì thử lại sau 60 giây); sau đó không tự đồng bộ dù có thay đổi."""
    from app import drive_sync as ds

    try:
        ds.reset()
        st = ds._st
        assert ds.due(1000)                                    # vừa mở app
        st.error, st.retry_at = "lỗi", 1120.0
        assert not ds.due(1119) and ds.due(1120)
        st.synced_once = True
        ds.mark_changed()
        assert ds.unsynced() and not ds.due(1e9)
    finally:
        ds.reset()


def test_drive_token_renew():
    """Google từ chối khoá mà rclone tưởng còn hạn (đồng hồ chạy nhanh): đánh dấu hết hạn, thử lại đúng một lần."""
    import configparser
    import json
    import subprocess
    import time
    from types import SimpleNamespace

    from app import drive_sync as ds

    real = ds.CONFIG, ds.REMOTE, ds.subprocess
    conf = Path(tempfile.mkdtemp(prefix="grader-rclone-")) / "rclone.conf"
    calls = []

    def token():
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(conf)
        assert cp["gdrive"]["client_id"] == "id%1"             # các mục khác giữ nguyên
        return json.loads(cp["gdrive"]["token"])

    def setup(**extra):
        calls.clear()
        t = {"access_token": "cu", "expiry": "2099-01-01T00:00:00Z", **extra}
        conf.write_text("[gdrive]\ntype = drive\nclient_id = id%1\ntoken = " + json.dumps(t) + "\n", encoding="utf-8")

    def run(ok_after_renew, err=b"googleapi: Error 401\nReason: authError, Message: Invalid Credentials"):
        def fake(cmd, **kw):
            calls.append(cmd)
            ok = ok_after_renew and token()["expiry"].startswith("2000-")
            return SimpleNamespace(returncode=0 if ok else 1, stdout=b"[]", stderr=err)
        ds.subprocess = SimpleNamespace(run=fake, TimeoutExpired=subprocess.TimeoutExpired)
        try:
            return ds._rclone(time.monotonic() + 30, "lsjson", ds.REMOTE)
        except ds.DriveError as e:
            return str(e)

    try:
        ds.CONFIG, ds.REMOTE = conf, "gdrive:zalo-grader"
        setup(refresh_token="r")
        assert run(True) == b"[]" and len(calls) == 2
        assert token()["refresh_token"] == "r" and [p.name for p in conf.parent.iterdir()] == ["rclone.conf"]
        setup(refresh_token="r")
        assert "đăng nhập" in run(False) and len(calls) == 2   # xin khoá mới vẫn bị từ chối: báo đăng nhập lại, không lặp mãi
        setup()
        assert "đăng nhập" in run(True) and len(calls) == 1    # không có refresh token
        setup(refresh_token="r")
        assert "Không kết nối" in run(True, b"dial tcp: timeout") and len(calls) == 1
        assert token()["expiry"].startswith("2099-")           # lỗi khác: không đụng vào khoá
    finally:
        ds.CONFIG, ds.REMOTE, ds.subprocess = real


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
