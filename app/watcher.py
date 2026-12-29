"""Thư mục theo dõi: file mới trong INBOX_DIR/<lớp>/ được tự chấm rồi chuyển vào <lớp>/da-cham/.

Chỉ quét khi giáo viên bấm "Bắt đầu quét" (start), dừng khi bấm "Dừng quét" (stop) hoặc sau
IDLE_MINUTES phút không có file mới. Mặc định khi mở app: đang dừng.
Quét định kỳ (không dùng sự kiện file vì trên Docker Desktop Windows/Mac sự kiện qua thư mục mount không ổn định).
"""
import asyncio
import logging
import os
import re
import shutil
import time
from pathlib import Path

from fastapi.concurrency import run_in_threadpool

from . import ai_log, classes_store, db, gemini, service

log = logging.getLogger("watcher")

INBOX_DIR = Path(os.getenv("INBOX_DIR", "bai-nop"))
INTERVAL = float(os.getenv("WATCH_INTERVAL", "5"))
MAX_AGE_DAYS = float(os.getenv("WATCH_MAX_AGE_DAYS", "3"))  # file cũ hơn: chờ giáo viên quyết định
IDLE_MINUTES = float(os.getenv("WATCH_IDLE_MINUTES", "30"))  # tự dừng quét khi không có file mới; 0 = không tự dừng
DONE_DIR = "da-cham"
LESSON_DIR = "buoi-hoc"   # <lớp online>/buoi-hoc/: video buổi học dài, các chỗ khác là video ngắn
RETRY_MINUTES = 5
MAX_ATTEMPTS = 3

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".gif"}
MEDIA_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".webm", ".mkv", ".avi", ".mp3", ".m4a", ".aac", ".wav", ".ogg",
             ".opus", ".amr", ".flac"}
TEMP_EXT = {".crdownload", ".part", ".partial", ".tmp", ".download"}
# Tên file máy tự đặt, không phải tên học sinh
AUTO_NAME = re.compile(r"^(img|vid|pxl|mvimg|dsc|screenshot|screen ?shot|image|video|photo|zalo|received|"
                       r"capture|snapshot|z\d+)[\W_]", re.I)

_seen: dict[str, tuple[int, float]] = {}   # lần quét trước: path -> (size, mtime), để biết file đã tải xong
_inflight: set[int] = set()
_tasks: set[asyncio.Task] = set()
_loop_task: asyncio.Task | None = None
_last_activity = 0.0  # lần cuối có file mới / đang chấm (để tự dừng)


def kind_of(path: Path, rel: Path | None = None) -> str | None:
    """rel: đường dẫn tính từ thư mục theo dõi. Video, audio trong <lớp online>/buoi-hoc/ là buổi học dài ("lesson")."""
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "grammar"
    if ext not in MEDIA_EXT:
        return None
    in_lesson_dir = rel is not None and len(rel.parts) > 2 and rel.parts[1].lower() == LESSON_DIR
    cls = classes_store.get(rel.parts[0]) if in_lesson_dir else None
    return "lesson" if cls and cls["type"] == classes_store.ONLINE else "speaking"


def student_from_filename(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"\s*\(\d+\)$", "", stem).strip()          # "An (1)" -> "An"
    if not stem or AUTO_NAME.match(stem + "_") or re.fullmatch(r"[\d\W_]+", stem):
        return ""
    if re.fullmatch(r"[0-9a-f-]{16,}", stem, re.I):             # mã băm / uuid
        return ""
    return re.sub(r"[_\s]+", " ", stem).strip()


def _iter_files():
    if not INBOX_DIR.is_dir():
        return
    for p in INBOX_DIR.rglob("*"):
        rel = p.relative_to(INBOX_DIR)
        if any(part == DONE_DIR or part.startswith(".") for part in rel.parts):
            continue
        if p.suffix.lower() in TEMP_EXT or p.name.startswith("~") or not p.is_file():
            continue
        if kind_of(p):
            yield p, rel


def scan_once() -> dict:
    """Quét thư mục, thêm file mới (đã tải xong) vào hàng chờ, dọn bản ghi của file đã bị xoá."""
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    current: dict[str, tuple[int, float]] = {}
    added = 0
    for p, rel in _iter_files():
        try:
            st = p.stat()
        except OSError:
            continue
        key = rel.as_posix()
        sig = (st.st_size, st.st_mtime)
        current[key] = sig
        if st.st_size == 0 or _seen.get(key) != sig:
            continue  # còn đang tải (kích thước/thời gian vừa đổi) -> đợi lần quét sau
        status = "old" if now - st.st_mtime > MAX_AGE_DAYS * 86400 else "pending"
        existing = db.inbox_find_open(key)
        if existing:
            # file bị thay bằng file khác cùng tên -> chấm lại
            if (existing["size"], existing["mtime"]) != sig and existing["status"] in ("error", "skipped", "old"):
                db.inbox_update(existing["id"], size=st.st_size, mtime=st.st_mtime, status=status,
                                attempts=0, error="", next_try_at="")
            continue
        class_name = rel.parts[0] if len(rel.parts) > 1 else ""
        db.inbox_add(path=key, kind=kind_of(p, rel), class_name=class_name, student=db.match_student(student_from_filename(p.name), class_name),
                     size=st.st_size, mtime=st.st_mtime, status=status)
        added += 1
    _seen.clear()
    _seen.update(current)
    if added or _inflight:
        _mark_active()
    # file người dùng đã tự xoá/di chuyển
    for item in db.inbox_list(("pending", "error", "old", "skipped")):
        if item["path"] not in current and item["id"] not in _inflight:
            db.inbox_delete(item["id"])
    return {"added": added}


def _move_to_done(rel_path: str) -> str:
    src = INBOX_DIR / rel_path
    rel = Path(rel_path)
    dest_dir = INBOX_DIR / (rel.parent if len(rel.parts) > 1 else Path()) / DONE_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / rel.name
    n = 2
    while dest.exists():
        dest = dest_dir / f"{rel.stem}_{n}{rel.suffix}"
        n += 1
    shutil.move(str(src), str(dest))
    return dest.relative_to(INBOX_DIR).as_posix()


async def process(item_id: int) -> None:
    item = db.inbox_get(item_id)
    if not item or item["status"] != "pending":
        return
    db.inbox_update(item_id, status="grading", error="")
    try:
        path = INBOX_DIR / item["path"]
        data = path if item["kind"] == "lesson" else await run_in_threadpool(path.read_bytes)
        cls = db.get_class_by_name(item["class_name"]) if item["class_name"] else None
        ai_log.context(source="inbox")
        row, _cached = await service.grade(item["kind"], data, path.name, cls, item["student"] or None)
        new_path = await run_in_threadpool(_move_to_done, item["path"])
        db.inbox_update(item_id, status="graded", result_id=row["id"], path=new_path)
    except gemini.GeminiError as e:
        attempts = item["attempts"] + 1
        if e.code == 429 and e.retry_at:
            # tất cả model đều hết lượt: hẹn chấm lại lúc có lượt, không tính vào số lần thử
            log.warning("Hết lượt tất cả model, hẹn chấm lại %s lúc có lượt", item["path"])
            db.inbox_update(item_id, status="pending", error=str(e), next_try_at=db.iso_at(e.retry_at + 30))
        elif e.retryable and attempts < MAX_ATTEMPTS:
            log.warning("Gemini lỗi %s với %s, thử lại sau %d phút", e.code, item["path"], RETRY_MINUTES)
            db.inbox_update(item_id, status="pending", attempts=attempts, error=str(e),
                            next_try_at=db.iso_after(RETRY_MINUTES))
        else:
            db.inbox_update(item_id, status="error", attempts=attempts, error=str(e))
    except FileNotFoundError:
        db.inbox_delete(item_id)
    except Exception as e:  # file hỏng (ValueError) hoặc lỗi khác: để nguyên file, chờ giáo viên
        log.warning("Không chấm được %s: %s", item["path"], e)
        db.inbox_update(item_id, status="error", attempts=item["attempts"] + 1, error=str(e) or type(e).__name__)


async def _run(item_id: int) -> None:
    try:
        await process(item_id)
    finally:
        _inflight.discard(item_id)


def launch_due() -> list[asyncio.Task]:
    """Tạo task chấm cho các bài đến lượt. Semaphore trong service giới hạn số bài chấm cùng lúc."""
    started = []
    for item in db.inbox_due():
        if item["id"] in _inflight:
            continue
        _inflight.add(item["id"])
        t = asyncio.create_task(_run(item["id"]))
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
        started.append(t)
    return started


async def tick() -> list[asyncio.Task]:
    await run_in_threadpool(scan_once)
    return launch_due()


def _mark_active() -> None:
    global _last_activity
    _last_activity = time.time()


def is_running() -> bool:
    return _loop_task is not None and not _loop_task.done()


def stop_at() -> float | None:
    """Thời điểm (epoch) sẽ tự dừng nếu không có file mới."""
    if not is_running() or IDLE_MINUTES <= 0:
        return None
    return _last_activity + IDLE_MINUTES * 60


async def run_loop() -> None:
    log.info("Bắt đầu quét thư mục %s (mỗi %.0f giây)", INBOX_DIR.resolve(), INTERVAL)
    try:
        while True:
            try:
                await tick()
            except Exception:
                log.exception("Lỗi khi quét thư mục theo dõi")
            limit = stop_at()
            if limit is not None and time.time() >= limit and not _inflight:
                log.info("Không có file mới trong %.0f phút, tự dừng quét", IDLE_MINUTES)
                return
            await asyncio.sleep(INTERVAL)
    finally:
        _seen.clear()


def start() -> None:
    """Bắt đầu quét (gọi trong event loop). Quét ngay lần đầu."""
    global _loop_task
    if is_running():
        return
    _mark_active()
    _loop_task = asyncio.create_task(run_loop())


def stop() -> None:
    """Dừng quét. Bài đang chấm dở vẫn chấm cho xong, bài đang chờ để lần Start sau."""
    global _loop_task
    if _loop_task is not None:
        _loop_task.cancel()
    _loop_task = None
