"""Đăng nhập Google Drive cho máy này (làm một lần). Chạy trong Docker, xem README mục "Đồng bộ Google Drive":
docker compose run --rm -p 127.0.0.1:53682:53683 grader python -m app.drive_login

rclone chờ Google trả kết quả ở 127.0.0.1:53682 BÊN TRONG container, trình duyệt ngoài máy không tới được,
nên script chuyển tiếp cổng 53683 (mở ra ngoài) vào 53682.
"""
import getpass
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

from . import drive_sync

INSIDE, OUTSIDE = 53682, 53683


def _pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while chunk := src.recv(65536):
            dst.sendall(chunk)
        dst.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _serve(server: socket.socket) -> None:
    while True:
        client, _ = server.accept()
        try:
            inner = socket.create_connection(("127.0.0.1", INSIDE), timeout=5)
            inner.settimeout(None)
        except OSError:
            client.close()
            continue
        for a, b in ((client, inner), (inner, client)):
            threading.Thread(target=_pipe, args=(a, b), daemon=True).start()


def main() -> int:
    if drive_sync._is_local() or ":" not in drive_sync.REMOTE:
        print("DRIVE_REMOTE trong .env không phải Google Drive.")
        return 1
    name = drive_sync.REMOTE.split(":")[0]
    print("Dán Client ID và Client secret đã tạo trên Google Cloud (xem README).")
    client_id = input("Client ID: ").strip()
    secret = getpass.getpass("Client secret (không hiện khi gõ): ").strip()
    if not client_id.endswith(".apps.googleusercontent.com") or not secret:
        print("Client ID phải có đuôi .apps.googleusercontent.com và secret không được trống.")
        return 1
    conf = drive_sync.CONFIG
    conf.parent.mkdir(parents=True, exist_ok=True)
    server = socket.create_server(("0.0.0.0", OUTSIDE))
    threading.Thread(target=_serve, args=(server,), daemon=True).start()
    print("\nMở link http://127.0.0.1:53682/... hiện bên dưới bằng trình duyệt trên máy này rồi cho phép.\n")
    # ghi vào file tạm: đăng nhập dở hoặc lỗi thì kết nối cũ vẫn còn
    tmp = conf.with_name("rclone-dang-nhap.conf")
    tmp.unlink(missing_ok=True)
    try:
        if conf.exists():
            shutil.copy(conf, tmp)
            subprocess.run(["rclone", "--config", str(tmp), "config", "delete", name], check=False)
        env = {**os.environ, "RCLONE_CONFIG": str(tmp)}
        p = subprocess.run(["rclone", "config", "create", name, "drive", f"client_id={client_id}", f"client_secret={secret}",
                            "scope=drive.file"], env=env, stdout=subprocess.DEVNULL)
        if p.returncode or "token" not in (tmp.read_text(encoding="utf-8") if tmp.exists() else ""):
            print("\nChưa đăng nhập được. Kiểm tra lại Client ID, secret rồi chạy lại lệnh này.")
            return 1
        os.chmod(tmp, 0o600)
        os.replace(tmp, conf)
    except KeyboardInterrupt:
        print("\nĐã huỷ.")
        return 1
    finally:
        tmp.unlink(missing_ok=True)
    print("\n✓ Đã kết nối Google Drive. App đang chạy sẽ tự đồng bộ trong vài giây.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
