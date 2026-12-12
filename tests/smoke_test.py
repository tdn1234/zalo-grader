"""Smoke test ở chế độ MOCK (không gọi Gemini). Cần ffmpeg trong PATH.
Chạy: python tests/smoke_test.py
"""
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["MOCK_GEMINI"] = "1"
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grader-test-")  # DB riêng cho test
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


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
