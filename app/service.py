"""Logic chấm bài dùng chung cho upload (main.py) và thư mục theo dõi (watcher.py).

Lựa chọn AI (dropdown "AI") lưu trong bộ nhớ, mở lại app luôn về mặc định:
- gemini-auto: Gemini miễn phí, hết lượt thì dùng key trả phí (GEMINI_API_KEY_PAID). Mặc định khi có key trả phí.
- gemini: chỉ Gemini miễn phí.
- alibaba: ẩn, chỉ hiện khi ENABLE_ALIBABA=1 (qwen3-vl-plus chấm ảnh kém, 13/12/2026).
Hai lựa chọn Gemini dùng chung provider "gemini" (cache, lịch sử, thống kê): kết quả như nhau, chỉ khác key.
"""
import asyncio
import os
import time

from fastapi.concurrency import run_in_threadpool

from . import db, gemini, grammar, qwen, speaking

# Gói Gemini miễn phí giới hạn số request/phút: xử lý tối đa N bài cùng lúc (upload + thư mục dùng chung)
_sem = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENCY", "2")))

AUTO = "gemini-auto"
CHOICES = {  # id lựa chọn -> (tên hiển thị, provider thật)
    AUTO: ("Gemini (miễn phí → trả phí khi hết lượt)", "gemini"),
    "gemini": ("Gemini (chỉ miễn phí)", "gemini"),
    qwen.PROVIDER: ("Alibaba Qwen (trả phí)", qwen.PROVIDER),
}


def _alibaba_enabled() -> bool:
    return os.getenv("ENABLE_ALIBABA", "0") == "1"


def _visible(c: str) -> bool:
    return c != qwen.PROVIDER or _alibaba_enabled()


def choice_available(c: str) -> bool:
    if c == AUTO:
        return bool(gemini.PAID_KEY)
    if c == qwen.PROVIDER:
        return qwen.available()
    return c == "gemini"


def _reason(c: str) -> str:
    if choice_available(c):
        return ""
    return "Chưa có GEMINI_API_KEY_PAID trong .env" if c == AUTO else "Chưa có DASHSCOPE_API_KEY trong .env"


def providers() -> list[dict]:
    return [{"id": c, "name": name, "available": choice_available(c), "reason": _reason(c)}
            for c, (name, _p) in CHOICES.items() if _visible(c)]


_choice = AUTO if choice_available(AUTO) else "gemini"
gemini.allow_paid = _choice == AUTO


def get_choice() -> str:
    return _choice


def get_provider() -> str:
    """Provider thật đang dùng (gemini / alibaba), dùng cho cache và trạng thái model."""
    return CHOICES[_choice][1]


def set_provider(c: str) -> str:
    """Đổi lựa chọn AI. Trả về id lựa chọn."""
    global _choice
    if c not in CHOICES or not _visible(c):
        raise ValueError(f"Không có AI '{c}'.")
    if not choice_available(c):
        raise ValueError(_reason(c) + ", chưa dùng được lựa chọn này.")
    _choice = c
    gemini.allow_paid = c == AUTO
    return _choice


async def grade(kind: str, data: bytes, filename: str, cls: dict | None, student: str = "",
                force: bool = False, provider: str | None = None) -> tuple[dict, bool]:
    """Chấm một file bằng AI đang chọn. Trả về (dòng results, cached). Ném ValueError / gemini.GeminiError."""
    provider = provider or get_provider()
    answer = cls[db.ANSWER_FIELD[kind]].strip() if cls else ""
    class_name = cls["name"] if cls else ""
    file_hash = db.sha256(data)

    if not force:  # cache riêng theo AI: đổi AI thì chấm mới để so sánh được
        row = db.find_cached(kind, file_hash, db.answer_hash(answer), provider)
        if row:
            changes = {"class_name": class_name}
            if student.strip():
                changes["student"] = student
            return db.update_result(row["id"], **changes), True

    image = None
    async with _sem:
        started = time.monotonic()
        if kind == "speaking":
            result, usage = await run_in_threadpool(speaking.grade, data, filename, answer, provider)
        else:
            image, result, usage = await run_in_threadpool(grammar.grade, data, answer, provider)
        latency_ms = int((time.monotonic() - started) * 1000)
    row = db.save_result(kind=kind, file_hash=file_hash, answer=answer, class_name=class_name, student=student,
                         filename=filename, result=result.model_dump(), usage=usage, image=image,
                         provider=provider, latency_ms=latency_ms)
    return row, False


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
