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
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def make_video() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "v.mp4"
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=5",
             "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-shortest", str(out)],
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
    r = client.post("/api/speaking", files={"file": ("hs.mp4", make_video(), "video/mp4")}, data={"lesson": "Hi"})
    assert r.status_code == 200, r.text
    assert r.json()["message"]


def test_speaking_bad_file():
    r = client.post("/api/speaking", files={"file": ("bad.mp4", b"not a video", "video/mp4")})
    assert r.status_code == 400


def test_grammar():
    r = client.post("/api/grammar", files={"file": ("bai.jpg", make_image(), "image/jpeg")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["image"].startswith("data:image/jpeg;base64,")
    assert all(len(c["box_2d"]) == 4 for c in d["corrections"])


def test_grammar_resizes():
    from app.grammar import MAX_SIDE, prepare_image

    im = Image.open(io.BytesIO(prepare_image(make_image())))
    assert max(im.size) <= MAX_SIDE


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
