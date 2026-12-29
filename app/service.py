"""Logic chấm bài dùng chung cho upload (main.py) và thư mục theo dõi (watcher.py).

Lựa chọn AI (dropdown "AI") lưu trong bộ nhớ, mở lại app luôn về mặc định:
- mix: video chấm bằng Alibaba Qwen, ảnh chấm bằng Gemini (như gemini-auto). Mặc định khi có DASHSCOPE_API_KEY.
- gemini-auto: Gemini miễn phí, hết lượt thì dùng key trả phí (GEMINI_API_KEY_PAID). Mặc định khi chỉ có key này.
- gemini-paid: gọi thẳng key trả phí cho nhanh (làn trả phí); key lỗi hoặc hết GEMINI_PAID_DAILY_LIMIT thì dùng key miễn phí.
- gemini: chỉ Gemini miễn phí.
- alibaba: ẩn, chỉ hiện khi ENABLE_ALIBABA=1 (qwen3-vl-plus chấm ảnh kém, 13/12/2026).
Các lựa chọn Gemini dùng chung provider "gemini" (cache, lịch sử, thống kê): kết quả như nhau, chỉ khác key.
Alibaba lỗi (hết tiền, quá tốc độ, key sai, mất mạng...) thì tự chấm bằng Gemini, ghi lý do vào usage.fallback.
"""
import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.concurrency import run_in_threadpool

from . import ai_log, db, gemini, grammar, lesson, progress, qwen, speaking, stats

log = logging.getLogger("service")
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

# Số bài chấm cùng lúc (upload + thư mục dùng chung), tính riêng cho 2 làn: gói miễn phí bị giới hạn số request/phút,
# còn Alibaba và Gemini trả phí chạy được nhiều bài hơn.
LIMITS = {"free": max(1, int(os.getenv("MAX_CONCURRENCY") or 2)),
          "paid": max(1, int(os.getenv("MAX_CONCURRENCY_PAID") or 6))}
_active = {"free": 0, "paid": 0}
_waiters: list[asyncio.Future] = []


@asynccontextmanager
async def _slot(lane_of):
    """Chờ đến lượt. lane_of() được hỏi lại mỗi khi có bài chấm xong, nên bài đang chờ ở làn miễn phí
    sẽ sang làn trả phí ngay khi Gemini hết lượt miễn phí."""
    while _active[lane := lane_of()] >= LIMITS[lane]:
        fut = asyncio.get_running_loop().create_future()
        _waiters.append(fut)
        await fut
    _active[lane] += 1
    try:
        yield
    finally:
        _active[lane] -= 1
        waiting, _waiters[:] = _waiters[:], []
        for f in waiting:
            if not f.done():
                f.set_result(None)


def _lane(provider: str) -> str:
    return "paid" if provider == qwen.PROVIDER or gemini.will_use_paid() else "free"


MIX = "mix"
AUTO = "gemini-auto"
PAID = "gemini-paid"
CHOICES = {  # id lựa chọn -> (tên hiển thị, provider chấm video, provider chấm ảnh)
    MIX: ("Video: Alibaba Qwen (trả phí) · Ảnh: Gemini", qwen.PROVIDER, "gemini"),
    AUTO: ("Gemini (miễn phí → trả phí khi hết lượt)", "gemini", "gemini"),
    PAID: ("Gemini (chỉ trả phí, nhanh)", "gemini", "gemini"),
    "gemini": ("Gemini (chỉ miễn phí)", "gemini", "gemini"),
    qwen.PROVIDER: ("Alibaba Qwen (trả phí)", qwen.PROVIDER, qwen.PROVIDER),
}


def _alibaba_enabled() -> bool:
    return os.getenv("ENABLE_ALIBABA", "0") == "1"


def _visible(c: str) -> bool:
    return c != qwen.PROVIDER or _alibaba_enabled()


def choice_available(c: str) -> bool:
    if c in (AUTO, PAID):
        return bool(gemini.PAID_KEY)
    if c in (MIX, qwen.PROVIDER):
        return qwen.available()
    return c == "gemini"


def _reason(c: str) -> str:
    if choice_available(c):
        return ""
    return "Chưa có GEMINI_API_KEY_PAID trong .env" if c in (AUTO, PAID) else "Chưa có DASHSCOPE_API_KEY trong .env"


def providers() -> list[dict]:
    return [{"id": c, "name": name, "available": choice_available(c), "reason": _reason(c)}
            for c, (name, *_p) in CHOICES.items() if _visible(c)]


def default_choice() -> str:
    if qwen.api_key():
        return MIX
    return AUTO if choice_available(AUTO) else "gemini"


def _apply(c: str) -> None:
    global _choice
    _choice = c
    gemini.allow_paid = c != "gemini"
    gemini.paid_first = c == PAID


_apply(default_choice())


def get_choice() -> str:
    return _choice


def get_provider(kind: str = "grammar") -> str:
    """Provider thật (gemini / alibaba) dùng cho loại bài này."""
    if kind == "lesson":   # buổi học dài: luôn Gemini (Qwen chưa thử với audio dài, chỉ chờ 60 giây)
        return "gemini"
    return CHOICES[_choice][1 if kind == "speaking" else 2]


def set_provider(c: str) -> str:
    """Đổi lựa chọn AI. Trả về id lựa chọn."""
    if c not in CHOICES or not _visible(c):
        raise ValueError(f"Không có AI '{c}'.")
    if not choice_available(c):
        raise ValueError(_reason(c) + ", chưa dùng được lựa chọn này.")
    _apply(c)
    return _choice


async def _call(provider: str, kind: str, data: bytes | Path, filename: str, answer: str, rotate: int | None = None):
    """Chờ đến lượt rồi gọi AI. Trả về (ảnh hoặc None, kết quả, usage, thời gian chấm ms)."""
    image = None
    progress.step("queue")
    async with _slot(lambda: _lane(provider)):
        progress.step("prepare")
        started = time.monotonic()
        if kind == "speaking":
            result, usage = await run_in_threadpool(speaking.grade, data, filename, answer, provider)
        elif kind == "lesson":
            result, usage = await run_in_threadpool(lesson.grade, data, answer)
        else:
            image, result, usage = await run_in_threadpool(grammar.grade, data, answer, provider, rotate)
        return image, result, usage, int((time.monotonic() - started) * 1000)


def _both_failed(ali: gemini.GeminiError, gem: gemini.GeminiError) -> gemini.GeminiError:
    """Cả hai AI đều lỗi: hẹn thử lại theo AI nào có lượt sớm hơn."""
    waits = [e.retry_at for e in (ali, gem) if e.retry_at]
    code = 429 if waits else gem.code
    return gemini.GeminiError(f"{ali} Chuyển sang Gemini cũng lỗi: {gem}", code, min(waits, default=None))


async def grade(kind: str, data: bytes | Path, filename: str, cls: dict | None, student: str | None = None,
                force: bool = False, provider: str | None = None, rotate: int | None = None) -> tuple[dict, bool]:
    """Chấm một file bằng AI đang chọn. Trả về (dòng results, cached). Ném ValueError / gemini.GeminiError.
    data: nội dung file; bài "lesson" là đường dẫn file trên đĩa.
    student: None = không rõ (giữ tên đã lưu khi lấy từ cache), "" = giáo viên chọn "Không tên".
    rotate: số độ xoay ảnh do giáo viên chọn, None = tự nhận ra (chỉ bài ngữ pháp)."""
    provider = provider or get_provider(kind)
    answer = cls[db.ANSWER_FIELD[kind]].strip() if cls else ""
    class_name = cls["name"] if cls else ""
    ai_log.context(kind=kind, class_name=class_name, student=student or "", filename=filename)
    file_hash = await run_in_threadpool(db.sha256, data)

    def cached(p: str) -> dict | None:  # cache riêng theo AI: đổi AI thì chấm mới để so sánh được
        row = None if force else db.find_cached(kind, file_hash, db.answer_hash(answer), p)
        if not row or (rotate is not None and json.loads(row["usage"] or "{}").get("rotate", 0) != rotate):
            return None   # chưa chấm, hoặc đã chấm ở chiều ảnh khác
        changes = {"class_name": class_name}
        if student is not None:
            changes["student"] = student
        return db.update_result(row["id"], **changes)

    if row := cached(provider):
        return row, True

    try:
        image, result, usage, latency_ms = await _call(provider, kind, data, filename, answer, rotate)
    except gemini.GeminiError as e:
        if provider != qwen.PROVIDER:
            raise
        # Alibaba lỗi -> chấm bằng Gemini và báo cho giáo viên. Lưu dưới provider gemini để lần sau vẫn thử lại Alibaba.
        log.warning("Alibaba lỗi, chuyển sang Gemini: %s", e)
        progress.note("Alibaba lỗi, chuyển sang Gemini")
        provider, fallback = "gemini", {"from": qwen.PROVIDER, "reason": str(e)}
        if row := cached(provider):
            return {**row, "usage": json.dumps({**json.loads(row["usage"] or "{}"), "fallback": fallback})}, True
        try:
            image, result, usage, latency_ms = await _call(provider, kind, data, filename, answer, rotate)
        except gemini.GeminiError as e2:
            raise _both_failed(e, e2) from e2
        usage = {**usage, "fallback": fallback}
    row = db.save_result(kind=kind, file_hash=file_hash, answer=answer, class_name=class_name, student=student or "",
                         filename=filename, result=result.model_dump(), usage=usage, image=image,
                         provider=provider, latency_ms=latency_ms)
    return row, False


def is_paid(provider: str, usage: dict) -> bool:
    """Bài này chấm bằng AI trả phí? Alibaba luôn trả phí; Gemini tuỳ key đã dùng (usage.paid) hoặc GEMINI_PAID=1."""
    return provider == qwen.PROVIDER or bool(usage.get("paid")) or stats.GEMINI_PAID


async def read_answer_key(row: dict, edits: list[dict], class_name: str) -> dict:
    """Đọc đáp án đầy đủ từ ảnh của một bài ngữ pháp đã chấm (chưa lưu vào lớp, giáo viên xem và sửa trước)."""
    corrections = json.loads(row["result"]).get("corrections", [])
    for c, ed in zip(corrections, edits):
        c["on"] = bool(ed.get("on", True))
        c["correct"] = str(ed.get("correct") or c["correct"])
    ai_log.context(kind="answer", class_name=class_name, student=row["student"], filename=row["filename"])
    progress.step("queue")
    async with _slot(lambda: _lane("gemini")):
        progress.step("prepare")
        started = time.monotonic()
        key, usage = await run_in_threadpool(grammar.read_answer_key, row["image"], corrections, row["answer"])
        latency_ms = int((time.monotonic() - started) * 1000)
    db.add_answer_stat(usage=usage, latency_ms=latency_ms, class_name=class_name, file_hash=row["file_hash"])
    return {"title": key.title, "text": grammar.format_answer_key(key, datetime.now(VN_TZ).strftime("%d/%m/%Y")),
            "skipped": [s for s in key.skipped if s.strip()], "usage": usage}


def edit_metrics(result: dict, edits: dict) -> tuple[int, int, bool]:
    """So bản sửa của giáo viên với kết quả gốc: (số lỗi bỏ chọn, số đáp án đỏ bị sửa, nhận xét có bị sửa)."""
    unchecked = changed = 0
    for orig, ed in zip(result.get("corrections", []), edits.get("corrections") or []):
        if not ed.get("on", True):
            unchecked += 1
        elif (ed.get("correct") or "").strip() != (orig.get("correct") or "").strip():
            changed += 1
    msg = edits.get("message")
    msg_edited = msg is not None and msg.strip() != (result.get("message") or "").strip()
    return unchecked, changed, msg_edited
