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
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grader-test-")  # DB riêng cho test
os.environ["INBOX_DIR"] = tempfile.mkdtemp(prefix="grader-inbox-")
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


def test_speaking():
    r = client.post("/api/speaking", files={"file": ("hs.mp4", make_video(), "video/mp4")}, )
    assert r.status_code == 200, r.text
    assert r.json()["message"]
    assert r.json()["usage"]["total"] > 0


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


def test_grammar_resizes():
    from app.grammar import MAX_SIDE, prepare_image

    im = Image.open(io.BytesIO(prepare_image(make_image())))
    assert max(im.size) <= MAX_SIDE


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
    cid = r.json()["id"]
    assert client.put(f"/api/classes/{cid}", json={"name": "k9.1"}).json()["name"] == "k9.1"
    assert client.delete(f"/api/classes/{cid}").status_code == 200
    assert client.delete(f"/api/classes/{cid}").status_code == 404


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

    def fake(model, parts, config):
        calls.append(model)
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


def test_models_env_and_api():
    from app import gemini

    os.environ.pop("GEMINI_MODELS", None)
    os.environ["GEMINI_MODEL"] = "gemini-flash-latest"            # .env cũ: không được chặn xoay vòng
    assert gemini._models_from_env()[0] == "gemini-3.8-flash" and len(gemini._models_from_env()) == 7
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


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
