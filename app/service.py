"""Logic chấm bài dùng chung cho upload (main.py) và thư mục theo dõi (watcher.py).

AI đang chọn (Gemini / Alibaba) lưu trong bộ nhớ: mở lại app luôn về Gemini miễn phí, tránh quên để Alibaba bị tính tiền.
"""
import asyncio
import os
import time

from fastapi.concurrency import run_in_threadpool

from . import db, grammar, qwen, speaking

# Gói Gemini miễn phí giới hạn số request/phút: xử lý tối đa N bài cùng lúc (upload + thư mục dùng chung)
_sem = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENCY", "2")))

PROVIDERS = {
    "gemini": "Gemini (miễn phí)",
    qwen.PROVIDER: "Alibaba Qwen (trả phí)",
}
DEFAULT_PROVIDER = "gemini"
_provider = DEFAULT_PROVIDER


def provider_available(p: str) -> bool:
    return p == "gemini" or (p == qwen.PROVIDER and qwen.available())


def providers() -> list[dict]:
    return [{"id": p, "name": name, "available": provider_available(p),
             "reason": "" if provider_available(p) else "Chưa có DASHSCOPE_API_KEY trong .env"}
            for p, name in PROVIDERS.items()]


def get_provider() -> str:
    return _provider


def set_provider(p: str) -> str:
    global _provider
    if p not in PROVIDERS:
        raise ValueError(f"Không có AI '{p}'.")
    if not provider_available(p):
        raise ValueError("Chưa có API key Alibaba (DASHSCOPE_API_KEY trong .env), chưa dùng được Alibaba.")
    _provider = p
    return _provider


async def grade(kind: str, data: bytes, filename: str, cls: dict | None, student: str = "",
                force: bool = False, provider: str | None = None) -> tuple[dict, bool]:
    """Chấm một file bằng AI đang chọn. Trả về (dòng results, cached). Ném ValueError / gemini.GeminiError."""
    provider = provider or _provider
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
