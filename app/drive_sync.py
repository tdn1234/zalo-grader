"""Đồng bộ thống kê và đáp án lớp giữa các máy qua một thư mục Google Drive (bằng rclone).

Trên Drive có 2 file: thong-ke.json (thống kê, bảng giá, tỷ giá) và dap-an.json (đáp án từng lớp).
KHÔNG đưa lên: ảnh bài làm, nhận xét, lịch sử chấm, API key.
- Mỗi lần đồng bộ: hỏi Drive file có đổi không -> tải file đã đổi -> GỘP vào DB (db.merge_*) -> nếu máy này còn dữ liệu
  mà Drive chưa có thì đẩy bản đã gộp lên. Luôn gộp trước khi đẩy nên không đè mất dữ liệu của máy khác.
- Đẩy lên PUSH_DELAY giây sau thay đổi cuối cùng (sửa liên tục thì chậm nhất PUSH_MAX_WAIT giây), tải về mỗi PULL_EVERY giây
  và trước mỗi lượt chấm (ensure_fresh). Lỗi thì thử lại sau RETRY_AFTER giây.
- File trên Drive hỏng: bỏ qua, báo lỗi, không đẩy đè lên.
- Chưa đăng nhập (python -m app.drive_login) hoặc đang MOCK thì tắt. DRIVE_REMOTE là đường dẫn trên máy thì dùng thư mục đó (test).
"""
import asyncio
import configparser
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from fastapi.concurrency import run_in_threadpool

from . import db, gemini

log = logging.getLogger("drive")

REMOTE = os.getenv("DRIVE_REMOTE") or "gdrive:zalo-grader"   # "off" = tắt
CONFIG = Path(os.getenv("RCLONE_CONFIG") or "rclone/rclone.conf")
PUSH_DELAY, PUSH_MAX_WAIT, PULL_EVERY, RETRY_AFTER = 10, 60, 300, 60
CHECK_TIMEOUT, SYNC_TIMEOUT = 15, 90   # giây: kiểm tra trước khi chấm / đồng bộ đầy đủ
MAX_SKEW = 120                         # đồng hồ máy lệch quá số giây này thì cảnh báo
BACKUP_DAYS = 90
ANSWERS, STATS = "dap-an.json", "thong-ke.json"
FIELD_LABEL = {"speaking_answer": "video", "grammar_answer": "ngu-phap"}


class DriveError(Exception):
    """Lỗi đồng bộ, nội dung hiện cho giáo viên."""


class _State:
    def __init__(self):
        self.seen: dict[str, str] = {}    # md5 của file trên Drive đã gộp vào DB
        self.checked = 0.0                # monotonic: lần cuối hỏi Drive thành công
        self.changes = self.pushed = 0    # số thứ tự thay đổi trong máy / đã đẩy lên
        self.first_change = self.last_change = 0.0
        self.synced_once = False          # đã so sánh đầy đủ với Drive từ khi mở app
        self.error = ""
        self.retry_at = 0.0
        self.busy = False
        self.answers_rev = self.stats_rev = 0   # tăng khi dữ liệu tải về làm đổi DB -> trang web nạp lại
        self.skew = 0.0
        self.skew_checked = 0.0


_st = _State()
_lock = threading.Lock()         # mỗi lúc một lần đồng bộ
_change_lock = threading.Lock()


def reset() -> None:
    """Quên trạng thái (test)."""
    global _st
    _st = _State()


def _is_local() -> bool:
    return REMOTE.startswith(("/", ".")) or bool(re.match(r"^[A-Za-z]:[\\/]", REMOTE))


def configured() -> bool:
    if REMOTE.lower() == "off" or not shutil.which("rclone"):
        return False
    if _is_local():
        return True
    if gemini.MOCK:                    # số liệu giả lập không được lẫn vào Drive thật
        return False
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read_string(CONFIG.read_text(encoding="utf-8"))
        return bool(cp.get(REMOTE.split(":")[0], "token", fallback=""))
    except (OSError, configparser.Error):
        return False


def mark_changed() -> None:
    with _change_lock:
        now = time.monotonic()
        if _st.changes == _st.pushed:
            _st.first_change = now
        _st.changes += 1
        _st.last_change = now


db.on_change = mark_changed


# ---------- rclone ----------
def _friendly(err: str) -> str:
    low = err.lower()
    if any(s in low for s in ("invalid_grant", "token expired", "empty token", "couldn't fetch token", "unauthorized", "invalid_client")):
        return "Google Drive đã hết quyền truy cập, hãy chạy lại lệnh đăng nhập (xem README, mục Đồng bộ Google Drive)."
    if any(s in low for s in ("no such host", "dial tcp", "timeout", "connection", "network", "temporary failure")):
        return "Không kết nối được Google Drive."
    if "quota" in low or "ratelimit" in low:
        return "Google Drive báo hết dung lượng hoặc gọi quá nhiều lần."
    lines = [ln for ln in err.strip().splitlines() if ln.strip()]
    return "Lỗi Google Drive: " + (lines[-1][:200] if lines else "không rõ")


def _rclone(deadline: float, *args: str, missing_ok: bool = False) -> bytes | None:
    """Chạy rclone. missing_ok: thư mục chưa có trên Drive (mã 3) -> None."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise DriveError("Google Drive phản hồi quá chậm.")
    cmd = ["rclone", "--config", str(CONFIG), "--contimeout", "8s", "--timeout", "20s", "--retries", "1",
           "--low-level-retries", "2", *args]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=left)
    except subprocess.TimeoutExpired:
        raise DriveError("Google Drive phản hồi quá chậm.") from None
    if p.returncode == 3 and missing_ok:
        return None
    if p.returncode:
        err = p.stderr.decode(errors="replace")
        log.warning("rclone %s lỗi (%d): %s", args[0], p.returncode, err.strip()[-500:])
        raise DriveError(_friendly(err))
    return p.stdout


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _list(deadline: float) -> dict[str, str]:
    """{tên file: md5} của các file dữ liệu đang có trên Drive."""
    out = _rclone(deadline, "lsjson", "--files-only", "--hash", "--hash-type", "md5", REMOTE, missing_ok=True)
    found = {}
    for f in json.loads(out or b"[]") or []:
        if f["Name"] in (ANSWERS, STATS):
            found[f["Name"]] = {k.lower(): v for k, v in (f.get("Hashes") or {}).items()}.get("md5", "")
    return found


def _download(name: str, md5: str, deadline: float) -> bytes:
    data = _rclone(deadline, "cat", f"{REMOTE}/{name}")
    if _md5(data) != md5:
        raise DriveError("File tải từ Google Drive bị thiếu, sẽ thử lại.")
    return data


def _upload(name: str, data: bytes, deadline: float) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(data)
        _rclone(deadline, "copyto", "--ignore-times", str(path), f"{REMOTE}/{name}")


# ---------- gộp ----------
def _backup(changes: list[dict]) -> None:
    """Đáp án trong máy bị bản mới hơn từ Drive thay: chép bản cũ vào data/dap-an-cu/."""
    old = [c for c in changes if c["old"].strip()]
    folder = db.DATA_DIR / "dap-an-cu"
    if not old:
        return
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    for c in old:
        cls = re.sub(r'[\\/:*?"<>|\s]+', "_", c["class_name"])[:60]
        (folder / f"{now:%Y%m%d-%H%M%S-%f}_{cls}_{FIELD_LABEL[c['field']]}.txt").write_text(c["old"], encoding="utf-8")
    limit = (now - timedelta(days=BACKUP_DAYS)).timestamp()
    for f in folder.glob("*.txt"):
        if f.stat().st_mtime < limit:
            f.unlink(missing_ok=True)


def _merge(name: str, data: bytes) -> None:
    try:
        if name == ANSWERS:
            changes = db.merge_answers(data)
            _backup(changes)
            _st.answers_rev += bool(changes)
        else:
            _st.stats_rev += db.merge_stats(data)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("File %s trên Drive không đọc được: %r", name, e)
        raise DriveError(f"File {name} trên Google Drive không đọc được ({e}). Dữ liệu trong máy vẫn giữ nguyên. "
                         "Vào Google Drive, khôi phục phiên bản trước của file này.") from e


def _check_clock() -> None:
    """So giờ máy với giờ của Google (mỗi giờ một lần): bản đáp án mới nhất được chọn theo giờ sửa."""
    if _is_local() or (_st.skew_checked and time.monotonic() - _st.skew_checked < 3600):
        return
    try:
        req = urllib.request.Request("https://www.googleapis.com/generate_204", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as r:
            _st.skew = time.time() - parsedate_to_datetime(r.headers["Date"]).timestamp()
        _st.skew_checked = time.monotonic()
    except Exception as e:
        log.info("Không so được giờ máy với Google: %s", e)


def sync(push: bool = True, timeout: float = SYNC_TIMEOUT) -> None:
    """Tải bản mới từ Drive và gộp; push: đẩy phần máy này có mà Drive chưa có. Lỗi -> DriveError."""
    asked = time.monotonic()
    deadline = asked + timeout
    if not _lock.acquire(timeout=timeout):
        raise DriveError("Đang đồng bộ dở với Google Drive, thử lại sau.")
    try:
        if not push and _st.checked >= asked:   # trong lúc chờ, lần đồng bộ khác vừa kiểm tra xong
            return
        _st.busy = True
        seq = _st.changes
        remote = _list(deadline)
        for name, md5 in remote.items():
            if _st.seen.get(name) != md5:
                _merge(name, _download(name, md5, deadline))
                _st.seen[name] = md5
        _st.checked = time.monotonic()
        if push:
            for name, export in ((ANSWERS, db.export_answers), (STATS, db.export_stats)):
                data = export()
                if _md5(data) != remote.get(name):
                    _upload(name, data, deadline)
                    _st.seen[name] = _md5(data)
            with _change_lock:
                _st.pushed = seq
                _st.first_change = _st.last_change   # thay đổi đến trong lúc đẩy: tính giờ chờ lại từ đó
            _st.synced_once = True
            _check_clock()
        _st.error, _st.retry_at = "", 0.0
        db.set_setting("drive_last_ok", db.iso_at(time.time()))
    except DriveError as e:
        _st.error, _st.retry_at = str(e), time.monotonic() + RETRY_AFTER
        raise
    except Exception as e:
        log.exception("Lỗi khi đồng bộ Google Drive")
        _st.error, _st.retry_at = f"Lỗi khi đồng bộ: {e}", time.monotonic() + RETRY_AFTER
        raise DriveError(_st.error) from e
    finally:
        _st.busy = False
        _lock.release()


def ensure_fresh(max_age: float = 0) -> None:
    """Bảo đảm đáp án trong máy là bản mới nhất trên Drive (đã kiểm tra trong max_age giây thì thôi). Lỗi -> DriveError."""
    if configured() and not (max_age and _st.checked and not _st.error and time.monotonic() - _st.checked < max_age):
        sync(push=False, timeout=CHECK_TIMEOUT)


def pending() -> bool:
    return _st.changes != _st.pushed or not _st.synced_once


def status() -> dict:
    on = configured()
    state = "off" if not on else "syncing" if _st.busy else "error" if _st.error else "pending" if pending() else "ok"
    return {"state": state, "error": _st.error if on else "", "last_ok": db.get_setting("drive_last_ok") or None,
            "answers_rev": _st.answers_rev, "stats_rev": _st.stats_rev,
            "clock_skew": round(_st.skew) if on and abs(_st.skew) > MAX_SKEW else 0}


# ---------- chạy nền ----------
def due(now: float) -> bool:
    """Đến lúc đồng bộ chưa (theo time.monotonic())."""
    if now < _st.retry_at:
        return False
    if _st.error or not _st.synced_once or now - _st.checked >= PULL_EVERY:
        return True
    return _st.changes != _st.pushed and (now - _st.last_change >= PUSH_DELAY or now - _st.first_change >= PUSH_MAX_WAIT)


async def run_loop() -> None:
    while True:
        try:
            if due(time.monotonic()) and configured():
                await run_in_threadpool(sync)
        except DriveError as e:
            log.warning("Chưa đồng bộ được: %s", e)
        except Exception:
            log.exception("Lỗi vòng đồng bộ Google Drive")
        await asyncio.sleep(1)


async def flush() -> None:
    """Tắt app: cố đẩy nốt thay đổi (Docker chỉ chờ 10 giây)."""
    if _st.changes != _st.pushed and configured():
        try:
            await run_in_threadpool(sync, True, 7)
        except DriveError as e:
            log.warning("Tắt app khi chưa đẩy xong lên Google Drive (%s), lần mở sau sẽ đẩy.", e)
