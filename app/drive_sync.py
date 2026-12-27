"""Đồng bộ thống kê và đáp án lớp giữa các máy qua một thư mục Google Drive (bằng rclone).

Trên Drive có 2 file: thong-ke.json (thống kê, bảng giá, tỷ giá) và dap-an.json (đáp án từng lớp).
KHÔNG đưa lên: ảnh bài làm, nhận xét, lịch sử chấm, API key.
- Giáo viên TỰ BẤM đồng bộ (sync). App chỉ tự tải về một lần lúc khởi động (run_loop, mất mạng thì thử lại sau RETRY_AFTER giây
  đến khi được), không tự đẩy lên. Trang web nhắc và hỏi lại khi đóng mà máy này còn dữ liệu chưa đẩy (status()["unsynced"]).
- Mỗi lần bấm đồng bộ: hỏi Drive file có đổi không -> tải file đã đổi -> GỘP vào DB (db.merge_*) -> nếu máy này còn dữ liệu
  mà Drive chưa có thì đẩy bản đã gộp lên. Luôn gộp trước khi đẩy nên không đè mất dữ liệu của máy khác.
- File trên Drive hỏng: bỏ qua, báo lỗi, không đẩy đè lên.
- Google từ chối khoá tạm mà rclone tưởng còn hạn (đồng hồ máy chạy nhanh lúc lấy khoá, hay gặp ở máy cài song song Windows):
  đánh dấu khoá hết hạn để rclone xin khoá mới, thử lại một lần (_expire_token).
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
RETRY_AFTER = 60     # giây: thử lại lần tải về lúc khởi động
SYNC_TIMEOUT = 90
MAX_SKEW = 120                         # đồng hồ máy lệch quá số giây này thì cảnh báo
BACKUP_DAYS = 90
ANSWERS, STATS = "dap-an.json", "thong-ke.json"
FIELD_LABEL = {"speaking_answer": "video", "grammar_answer": "ngu-phap"}


class DriveError(Exception):
    """Lỗi đồng bộ, nội dung hiện cho giáo viên."""


class _State:
    def __init__(self):
        self.seen: dict[str, str] = {}    # md5 của file trên Drive đã gộp vào DB
        self.changes = self.pushed = 0    # số thứ tự thay đổi trong máy / đã đẩy lên
        self.synced_once = False          # đã tải về từ Drive từ khi mở app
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
        _st.changes += 1


db.on_change = mark_changed


# ---------- rclone ----------
def _rejected(err: str) -> bool:
    """Google trả 401: khoá tạm (access token) không dùng được nữa."""
    low = err.lower()
    return "invalid credentials" in low or "autherror" in low or "invalid authentication credentials" in low


def _expire_token() -> bool:
    """Ghi hạn khoá tạm về quá khứ để lần gọi sau rclone dùng refresh token xin khoá mới. False: không sửa được."""
    cp = configparser.ConfigParser(interpolation=None)
    name, tmp = REMOTE.split(":")[0], None
    try:
        cp.read_string(CONFIG.read_text(encoding="utf-8"))
        token = json.loads(cp.get(name, "token"))
        if not token.get("refresh_token"):
            return False
        token["expiry"] = "2000-01-01T00:00:00Z"
        cp.set(name, "token", json.dumps(token))
        fd, tmp = tempfile.mkstemp(dir=CONFIG.parent, prefix="rclone-")   # quyền 600; ghi xong mới thay để không hỏng file
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            cp.write(f)
        os.replace(tmp, CONFIG)
        return True
    except (OSError, ValueError, AttributeError, configparser.Error) as e:
        log.warning("Không sửa được hạn khoá Google Drive: %s", type(e).__name__)   # không ghi nội dung: có thể lẫn token
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        return False


def _friendly(err: str) -> str:
    low = err.lower()
    if _rejected(err) or any(s in low for s in ("invalid_grant", "token expired", "empty token", "couldn't fetch token", "unauthorized", "invalid_client")):
        return "Google Drive đã hết quyền truy cập, hãy chạy lại lệnh đăng nhập (xem README, mục Đồng bộ Google Drive)."
    if any(s in low for s in ("no such host", "dial tcp", "timeout", "connection", "network", "temporary failure")):
        return "Không kết nối được Google Drive."
    if "quota" in low or "ratelimit" in low:
        return "Google Drive báo hết dung lượng hoặc gọi quá nhiều lần."
    lines = [ln for ln in err.strip().splitlines() if ln.strip()]
    return "Lỗi Google Drive: " + (lines[-1][:200] if lines else "không rõ")


def _rclone(deadline: float, *args: str, missing_ok: bool = False, renew: bool = True) -> bytes | None:
    """Chạy rclone. missing_ok: thư mục chưa có trên Drive (mã 3) -> None. renew: bị từ chối khoá thì xin khoá mới, thử lại 1 lần."""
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
        if renew and _rejected(err) and not _is_local() and _expire_token():
            log.info("Khoá Google Drive bị từ chối, xin khoá mới rồi thử lại")
            return _rclone(deadline, *args, missing_ok=missing_ok, renew=False)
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
    deadline = time.monotonic() + timeout
    if not _lock.acquire(timeout=timeout):
        raise DriveError("Đang đồng bộ dở với Google Drive, thử lại sau.")
    try:
        _st.busy = True
        seq = _st.changes
        remote = _list(deadline)
        for name, md5 in remote.items():
            if _st.seen.get(name) != md5:
                _merge(name, _download(name, md5, deadline))
                _st.seen[name] = md5
        left = False   # máy này còn dữ liệu mà Drive chưa có (vd lần trước tắt app khi chưa đồng bộ)
        for name, export in ((ANSWERS, db.export_answers), (STATS, db.export_stats)):
            data = export()
            if _md5(data) != remote.get(name):
                if push:
                    _upload(name, data, deadline)
                    _st.seen[name] = _md5(data)
                else:
                    left = True
        with _change_lock:
            if not left:
                _st.pushed = seq
            elif _st.changes == _st.pushed:
                _st.changes += 1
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


def unsynced() -> bool:
    """Máy này có dữ liệu chưa đẩy lên Drive."""
    return _st.changes != _st.pushed


def status() -> dict:
    on = configured()
    state = "off" if not on else "syncing" if _st.busy else "error" if _st.error else "pending" if unsynced() or not _st.synced_once else "ok"
    return {"state": state, "error": _st.error if on else "", "last_ok": db.get_setting("drive_last_ok") or None,
            "unsynced": on and unsynced(), "answers_rev": _st.answers_rev, "stats_rev": _st.stats_rev,
            "clock_skew": round(_st.skew) if on and abs(_st.skew) > MAX_SKEW else 0}


# ---------- chạy nền ----------
def due(now: float) -> bool:
    """Cần tự tải về không (theo time.monotonic()): chỉ khi từ lúc mở app chưa tải được lần nào."""
    return not _st.synced_once and now >= _st.retry_at


async def run_loop() -> None:
    """Tải về một lần sau khi mở app (hoặc sau khi vừa đăng nhập Google), rồi thôi."""
    while not _st.synced_once:
        try:
            if due(time.monotonic()) and configured():
                await run_in_threadpool(sync, False)
        except DriveError as e:
            log.warning("Chưa đồng bộ được: %s", e)
        except Exception:
            log.exception("Lỗi vòng đồng bộ Google Drive")
        await asyncio.sleep(1)
