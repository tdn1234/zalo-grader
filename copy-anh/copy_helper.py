#!/usr/bin/env python3
"""Đưa nhiều ảnh vào clipboard của máy (Linux) dưới dạng danh sách FILE, để dán một lần vào Zalo Web ra các ảnh rời.

Trình duyệt chỉ cho trang web copy 1 ảnh mỗi lần, còn app chạy trong Docker không với tới clipboard của máy,
nên chương trình này chạy NGOÀI Docker (cài một lần bằng copy-anh/install.sh). Chỉ dùng Python + GTK3 có sẵn trên Ubuntu.
"""
import base64
import json
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("GDK_BACKEND", "x11")   # Wayland không cho chương trình chạy nền ghi clipboard; qua XWayland thì được

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

PORT = int(os.getenv("COPY_PORT", "8765"))   # đổi thì sửa cả COPY_HELPER trong app/static/index.html
ORIGINS = set(os.getenv("COPY_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(","))
CACHE = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "zalo-grader-copy"
MAX_IMAGES, MAX_BYTES = 100, 300 * 1024 * 1024
KEEP = 3   # giữ vài lần copy gần nhất: Zalo có thể còn đang đọc file của lần trước


class Clipboard:
    """Giữ clipboard bằng một widget ẩn. Mọi hàm chạy trong luồng chính của GTK."""

    def __init__(self):
        self.uris = []
        self.widget = Gtk.Invisible()
        self.widget.realize()
        for info, target in enumerate(("text/uri-list", "x-special/gnome-copied-files")):
            Gtk.selection_add_target(self.widget, Gdk.SELECTION_CLIPBOARD, Gdk.Atom.intern(target, False), info)
        self.widget.connect("selection-get", self._on_get)

    def _on_get(self, _widget, data, info, _time):
        text = "\r\n".join(self.uris) + "\r\n" if info == 0 else "copy\n" + "\n".join(self.uris)
        data.set(data.get_target(), 8, text.encode())

    def set_files(self, paths):
        self.uris = [p.as_uri() for p in paths]
        return Gtk.selection_owner_set(self.widget, Gdk.SELECTION_CLIPBOARD, Gdk.CURRENT_TIME)


def safe_name(name) -> str:
    """Tên file chỉ gồm chữ không dấu, số, gạch: không trỏ ra ngoài thư mục tạm, và Chrome có thể sập khi dán file tên có dấu."""
    s = unicodedata.normalize("NFKD", str(name or "").replace("đ", "d").replace("Đ", "D"))
    s = s.encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9-]+", "_", s).strip("_")[:40] or "bai"


def save_images(images) -> list:
    if not isinstance(images, list) or not 0 < len(images) <= MAX_IMAGES:
        raise ValueError("Số ảnh không hợp lệ.")
    blobs = []
    for im in images:
        blob = base64.b64decode(im["data"], validate=True)
        if not blob.startswith(b"\xff\xd8\xff"):
            raise ValueError("Chỉ nhận ảnh JPEG.")
        blobs.append((safe_name(im.get("name")), blob))
    folder = CACHE / str(time.time_ns())
    folder.mkdir(parents=True, mode=0o700)
    paths = []
    for i, (name, blob) in enumerate(blobs, 1):
        path = folder / f"{i:02d}_{name}.jpg"
        path.write_bytes(blob)
        paths.append(path)
    return paths


def clean(keep: int):
    old = sorted((p for p in CACHE.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name), reverse=True)
    for folder in old[keep:]:
        shutil.rmtree(folder, ignore_errors=True)


def make_handler(clipboard):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code, body=None):
            data = json.dumps(body or {}, ensure_ascii=False).encode()
            self.send_response(code)
            if self.headers.get("Origin") in ORIGINS:
                self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self._reply(200 if self.headers.get("Origin") in ORIGINS else 403)

        def do_POST(self):
            # chỉ trang chấm bài được gọi; trang web khác không ghi được clipboard của máy
            if self.headers.get("Origin") not in ORIGINS:
                return self._reply(403, {"detail": "Trang này không được phép."})
            if self.path != "/copy":
                return self._reply(404, {"detail": "Không có địa chỉ này."})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= MAX_BYTES:
                    raise ValueError("Dữ liệu ảnh quá lớn hoặc rỗng.")
                with lock:
                    paths = save_images(json.loads(self.rfile.read(size))["images"])
                    done, result = threading.Event(), []

                    def run():
                        result.append(clipboard.set_files(paths))
                        done.set()
                        return False
                    GLib.idle_add(run)
                    if not done.wait(5) or not result[0]:
                        raise OSError("Không ghi được clipboard.")
                    clean(KEEP)
                self._reply(200, {"count": len(paths)})
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                self._reply(400, {"detail": str(e)})
            except OSError as e:
                self._reply(500, {"detail": str(e)})

        def log_message(self, *args):
            pass

    return Handler


def main():
    if not Gtk.init_check(None)[0]:
        sys.exit("Không mở được màn hình (DISPLAY).")
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    clean(0)   # vừa mở máy: clipboard cũ đã mất, xoá hết ảnh bài làm còn sót
    server = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(Clipboard()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Sẵn sàng tại http://127.0.0.1:{PORT}", flush=True)
    Gtk.main()


if __name__ == "__main__":
    main()
