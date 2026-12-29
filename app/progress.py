"""Bước đang chạy của từng bài chấm, để trang web biết bài đang chờ lượt hay đang chờ model nào trả lời.

Trang web tự đặt mã cho mỗi lần chấm (header X-Job-Id) rồi hỏi /api/progress. Mã nằm trong ContextVar nên gemini.py, qwen.py
(chạy trong threadpool, vẫn thấy ContextVar) báo bước mà không cần truyền tham số. Bài không có mã (thư mục theo dõi) thì bỏ qua.
Chỉ lưu trong bộ nhớ, chấm xong là xoá.
"""
import itertools
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

_job: ContextVar[str] = ContextVar("job", default="")
_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_seq = itertools.count(1)   # số thứ tự bước, chung mọi bài: gửi lại cùng mã (tự thử lại) vẫn nhận ra là bước mới


@contextmanager
def track(job: str):
    job = job[:64]
    if not job:
        yield
        return
    token = _job.set(job)
    with _lock:
        _jobs[job] = {"n": next(_seq), "step": "prepare", "model": "", "paid": False, "note": "", "at": time.monotonic()}
    try:
        yield
    finally:
        _job.reset(token)
        with _lock:
            _jobs.pop(job, None)


def step(name: str, model: str = "", paid: bool = False) -> None:
    """name: queue (chờ đến lượt), prepare (chuẩn bị file), ai (đã gửi, chờ model trả lời), retry (sắp gọi lại model)."""
    with _lock:
        if p := _jobs.get(_job.get()):
            p.update(n=next(_seq), step=name, model=model, paid=paid, at=time.monotonic())


def note(text: str) -> None:
    """Chuyện vừa xảy ra (model quá chậm, hết lượt...), giữ đến khi có ghi chú mới hoặc chấm xong."""
    with _lock:
        if p := _jobs.get(_job.get()):
            p["note"] = text


def get(ids: list[str]) -> dict[str, dict]:
    """seconds: số giây ở bước hiện tại; n tăng mỗi khi sang bước mới. Mã không có (chưa tới, đã xong) thì không trả về."""
    now = time.monotonic()
    with _lock:
        return {i: {**{k: v for k, v in p.items() if k != "at"}, "seconds": round(now - p["at"], 1)}
                for i in ids if (p := _jobs.get(i))}
