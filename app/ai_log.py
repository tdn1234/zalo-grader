"""Log từng lần gọi AI (bảng ai_calls, trang /log-ai.html): mỗi lần gửi request là một dòng, kể cả lần lỗi rồi đổi model.

gemini.py, qwen.py bọc lệnh gọi bằng call(); service.py, watcher.py cho biết đang chấm bài nào bằng context() (ContextVar, mỗi
request / mỗi bài thư mục là một task riêng nên không lẫn nhau). Không lưu prompt, bài làm hay kết quả AI trả về.
Ghi log lỗi thì chỉ cảnh báo, không bao giờ làm hỏng việc chấm bài.
"""
import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar

from . import db

log = logging.getLogger("ai_log")
_ctx: ContextVar[dict] = ContextVar("ai_log", default={})
_KEYS = ("GEMINI_API_KEY", "GEMINI_API_KEY_PAID", "DASHSCOPE_API_KEY")
MAX_ERROR = 2000


def context(**kw) -> None:
    """kind, class_name, student, filename, source ("inbox" = thư mục theo dõi) của bài đang chấm. Gọi nhiều lần thì gộp lại."""
    _ctx.set({**_ctx.get(), **kw})


def _clean(error: str) -> str:
    for name in _KEYS:
        if key := os.getenv(name, "").strip():
            error = error.replace(key, "***")
    return error.strip()[:MAX_ERROR]


class Call:
    def __init__(self, provider: str, model: str, paid: bool):
        self.usage: dict = {}
        self._t0 = time.monotonic()
        self._ms = None
        self._id = self._db(db.ai_call_start, provider=provider, model=model, paid=paid, **_ctx.get())

    @staticmethod
    def _db(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except Exception:
            log.exception("Không ghi được log AI")

    def finish(self, status: str, error: str = "") -> None:
        """Gọi lại được: AI trả lời xong nhưng nội dung không dùng được thì đổi trạng thái, thời gian giữ như lúc trả lời."""
        if self._ms is None:
            self._ms = int((time.monotonic() - self._t0) * 1000)
        if self._id:
            self._db(db.ai_call_finish, self._id, status, _clean(error), self._ms, self.usage)


@contextmanager
def call(provider: str, model: str, paid: bool = False, classify=None):
    """Bọc MỘT lần gọi AI. classify(lỗi) -> (trạng thái, nội dung lỗi)."""
    c = Call(provider, model, paid)
    try:
        yield c
    except BaseException as e:
        c.finish(*(classify(e) if classify else ("error", str(e) or type(e).__name__)))
        raise
    c.finish("ok")
