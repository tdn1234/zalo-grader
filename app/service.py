"""Logic chấm bài dùng chung cho upload (main.py) và thư mục theo dõi (watcher.py)."""
import asyncio
import os

from fastapi.concurrency import run_in_threadpool

from . import db, grammar, speaking

# Gói Gemini miễn phí giới hạn số request/phút: xử lý tối đa N bài cùng lúc (upload + thư mục dùng chung)
_sem = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENCY", "2")))


async def grade(kind: str, data: bytes, filename: str, cls: dict | None, student: str = "",
                force: bool = False) -> tuple[dict, bool]:
    """Chấm một file. Trả về (dòng results, cached). Ném ValueError / gemini.GeminiError."""
    answer = cls[db.ANSWER_FIELD[kind]].strip() if cls else ""
    class_name = cls["name"] if cls else ""
    file_hash = db.sha256(data)

    if not force:
        row = db.find_cached(kind, file_hash, db.answer_hash(answer))
        if row:
            changes = {"class_name": class_name}
            if student.strip():
                changes["student"] = student
            return db.update_result(row["id"], **changes), True

    image = None
    async with _sem:
        if kind == "speaking":
            result, usage = await run_in_threadpool(speaking.grade, data, filename, answer)
        else:
            image, result, usage = await run_in_threadpool(grammar.grade, data, answer)
    row = db.save_result(kind=kind, file_hash=file_hash, answer=answer, class_name=class_name, student=student,
                         filename=filename, result=result.model_dump(), usage=usage, image=image)
    return row, False
