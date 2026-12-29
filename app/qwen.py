"""Alibaba Cloud Model Studio (Qwen) qua API tương thích OpenAI.

- Phát âm: model Omni (nghe audio). Ngữ pháp: model VL (đọc ảnh), khung trả về dạng bbox_2d [x1, y1, x2, y2].
- Qwen-Omni chỉ hỗ trợ trả kết quả dạng streaming nên luôn gọi stream=True.
- Không dựa vào structured output (tài liệu không thống nhất cho model audio/ảnh): dặn trả JSON theo schema,
  tự kiểm tra bằng pydantic, sai thì nhắc lại 1 lần.
- Model lỗi/hết lượt thì thử model Qwen tiếp theo cùng loại. Không model nào chấm được thì ném GeminiError,
  service.grade() chuyển sang Gemini và báo cho giáo viên.
"""
import base64
import importlib
import json
import logging
import os
import random
import re
import threading
import time

from pydantic import BaseModel, ValidationError

from . import ai_log, db, progress, prompts
from .gemini import MOCK, GeminiError, quota_day

log = logging.getLogger("qwen")

PROVIDER = "alibaba"
BASE_URL = os.getenv("DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")


def _list(env: str, default: str) -> list[str]:
    return list(dict.fromkeys(m.strip() for m in (os.getenv(env, "").strip() or default).split(",") if m.strip()))


MODELS = {
    "speaking": _list("QWEN_SPEAKING_MODELS", "qwen3.8-omni-flash"),
    "grammar": _list("QWEN_GRAMMAR_MODELS", "qwen3-vl-plus,qwen3-vl-flash"),
}
RATE_COOLDOWN = 60
RATE_WAITS = (2, 5)  # giây chờ trước khi thử lại khi bị 429 mà không còn model cùng loại nào khác
SERVER_COOLDOWN = 30

_client = None
_lock = threading.Lock()
_state: dict[str, dict] = {}  # model -> {"status": rate|server|quota|unavailable, "until": epoch, "error": str}


def api_key() -> str:
    return os.getenv("DASHSCOPE_API_KEY", "").strip()


def available() -> bool:
    return bool(api_key()) or MOCK


def _get_client():
    global _client
    if _client is None:
        if not api_key():
            raise GeminiError("Chưa cấu hình DASHSCOPE_API_KEY (API key Alibaba) trong file .env", 400)
        from openai import OpenAI

        _client = OpenAI(api_key=api_key(), base_url=BASE_URL, timeout=60, max_retries=0)
    return _client


# ---------- nội dung gửi lên ----------
def audio_part(mp3: bytes) -> dict:
    return {"type": "input_audio",
            "input_audio": {"data": "data:;base64," + base64.b64encode(mp3).decode(), "format": "mp3"}}


def image_part(jpeg: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}


def text_part(text: str) -> dict:
    return {"type": "text", "text": text}


# ---------- đọc kết quả ----------
def parse_json(text: str, schema: type[BaseModel]) -> BaseModel:
    """Lấy đối tượng JSON trong câu trả lời (bỏ ```json ... ``` nếu có) rồi kiểm tra theo schema."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("không tìm thấy JSON trong câu trả lời")
    return schema.model_validate(json.loads(t[start:end + 1]))


def _usage(u, model: str) -> dict:
    d = u.model_dump() if hasattr(u, "model_dump") else dict(u or {})
    pt, ct = d.get("prompt_tokens") or 0, d.get("completion_tokens") or 0
    ptd = d.get("prompt_tokens_details") or {}
    ctd = d.get("completion_tokens_details") or {}
    think = ctd.get("reasoning_tokens") or 0
    mods = {k[:-7].upper(): v for k, v in ptd.items()
            if k.endswith("_tokens") and k != "cached_tokens" and isinstance(v, int) and v}
    return {"input": pt, "output": max(0, ct - think), "thinking": think, "total": d.get("total_tokens") or pt + ct,
            "input_by_modality": mods, "model": model, "provider": PROVIDER}


def _stream(model: str, messages: list) -> tuple[str, object]:
    """Gọi API dạng streaming, trả về (toàn bộ text, usage)."""
    kw = dict(model=model, messages=messages, stream=True, stream_options={"include_usage": True}, temperature=0.2)
    if "omni" in model:
        kw["modalities"] = ["text"]
    chunks, usage = [], None
    for ch in _get_client().chat.completions.create(**kw):
        if ch.choices and ch.choices[0].delta and ch.choices[0].delta.content:
            chunks.append(ch.choices[0].delta.content)
        if getattr(ch, "usage", None):
            usage = ch.usage
    return "".join(chunks), usage


# ---------- trạng thái model ----------
def _available(model: str, now: float) -> bool:
    st = _state.get(model)
    if not st:
        return True
    if st["status"] in ("unavailable", "quota"):
        return False
    if st["until"] <= now:
        _state.pop(model, None)
        return True
    return False


def _mark(model: str, status: str, until: float, error: str) -> None:
    with _lock:
        _state[model] = {"status": status, "until": until, "error": error[:300]}


def models_status() -> dict:
    now = time.time()
    usage = db.model_usage_get(quota_day())
    out = []
    with _lock:
        for kind, models in MODELS.items():
            for m in models:
                st = _state.get(m) if not _available(m, now) else None
                out.append({
                    "model": m, "kind": kind,
                    "status": st["status"] if st else "ready",
                    "until": st["until"] if st and st["status"] in ("rate", "server") else None,
                    "error": st["error"] if st else "",
                    "ok_today": usage.get(m, {}).get("ok", 0),
                    "fail_today": usage.get(m, {}).get("fail", 0),
                })
    return {"models": out, "available": available(), "mock": MOCK}


def _err_text(e) -> str:
    body = getattr(e, "body", None)
    return (json.dumps(body, ensure_ascii=False) if body else "") + " " + str(getattr(e, "message", "") or e)


def _transport_errors() -> tuple:
    """Lớp lỗi mạng của thư viện HTTP mà openai SDK dùng (bản mới: httpx2, bản cũ: httpx). Mất kết nối giữa chừng
    khi đang stream thì SDK ném thẳng lỗi này, không bọc thành openai.APIError."""
    out = []
    for name in ("httpx2", "httpx"):
        try:
            out.append(importlib.import_module(name).HTTPError)
        except ImportError:
            pass
    return tuple(out)


# ---------- gọi API ----------
def _log_status(e: Exception) -> tuple[str, str]:
    """(trạng thái, nội dung lỗi) cho trang Log AI. Cùng cách phân loại với generate_json."""
    import openai

    if isinstance(e, openai.APITimeoutError):
        return "timeout", str(e)
    if not isinstance(e, openai.APIStatusError):
        return ("server" if isinstance(e, (openai.APIError, *_transport_errors())) else "error"), str(e) or type(e).__name__
    code, txt = e.status_code, _err_text(e)
    status = "quota" if re.search(r"FreeTierOnly|free tier.*(exhaust|used up)", txt, re.I) \
        else "minute" if code == 429 or "Throttling" in txt else "server" if code >= 500 \
        else "unavailable" if code == 404 or re.search(r"ModelNotFound|model_not_found", txt, re.I) else "error"
    return status, f"{code}: {txt}"


def generate_json(kind: str, parts: list, schema: type[BaseModel], system: str) -> tuple[BaseModel, dict]:
    """parts: nội dung user (audio/ảnh/text). Trả về (instance của schema, usage có tên model đã chấm)."""
    import openai

    transport_errors = _transport_errors()
    sys_prompt = system + "\n\n" + prompts.JSON_ONLY.format(
        schema=json.dumps(schema.model_json_schema(), ensure_ascii=False))
    base_messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": parts}]
    day = quota_day()
    last_error = ""
    for i, model in enumerate(MODELS[kind]):
        with _lock:
            if not _available(model, time.time()):
                continue
            has_next = any(_available(m, time.time()) for m in MODELS[kind][i + 1:])
        messages = list(base_messages)
        rate_waits = [] if has_next else list(RATE_WAITS)
        attempt = -1
        while attempt < 1:  # lỗi mạng/5xx hoặc JSON sai: thử lại cùng model 1 lần (chờ 429 không tính vào số lần này)
            attempt += 1
            try:
                progress.step("ai", model, paid=True)
                with ai_log.call(PROVIDER, model, True, _log_status) as rec:
                    text, u = _stream(model, messages)
                    rec.usage = _usage(u, model)
            except openai.APIStatusError as e:
                db.model_usage_add(day, model, ok=False)
                code, txt = e.status_code, _err_text(e)
                if code == 401 or "InvalidApiKey" in txt:
                    raise GeminiError("API key Alibaba không hợp lệ, kiểm tra DASHSCOPE_API_KEY trong .env.", 401) from e
                if re.search(r"Arrearage|overdue|insufficient.?balance", txt, re.I):
                    raise GeminiError("Tài khoản Alibaba hết tiền (Arrearage). Cần nạp tiền.",
                                      402) from e
                if "Unpurchased" in txt:
                    raise GeminiError("Tài khoản Alibaba chưa được dùng model (AccessDenied.Unpurchased). Vào Model Studio "
                                      "(Singapore) kích hoạt dịch vụ và kiểm tra thanh toán.", 403) from e
                if re.search(r"FreeTierOnly|free tier.*(exhaust|used up)", txt, re.I):
                    _mark(model, "quota", 0, txt)  # hết gói miễn phí của model này, model khác còn quota riêng
                    log.warning("%s hết gói miễn phí, thử model tiếp theo", model)
                    last_error = f"{model}: hết gói miễn phí"
                    break
                if code == 429 or "Throttling" in txt:
                    if rate_waits:  # nhiều bài gửi cùng lúc: chờ một chút (lệch nhau) rồi thử lại
                        progress.note(f"{model} đang giới hạn tốc độ, chờ vài giây rồi gọi lại")
                        progress.step("retry", model, paid=True)
                        time.sleep(rate_waits.pop(0) + random.random() * 2)
                        attempt -= 1
                        continue
                    _mark(model, "rate", time.time() + RATE_COOLDOWN, txt)
                    log.warning("%s bị giới hạn tốc độ, thử model tiếp theo", model)
                    last_error = f"{model}: giới hạn tốc độ"
                    break
                if code == 404 or re.search(r"model.{0,40}(not found|not exist|does not exist|unsupported)"
                                            r"|ModelNotFound|model_not_found", txt, re.I):
                    _mark(model, "unavailable", 0, txt)
                    log.warning("%s không dùng được: %s", model, txt[:200])
                    last_error = f"{model}: không dùng được"
                    break
                if code >= 500 and attempt == 0:
                    time.sleep(2)
                    continue
                if code >= 500:
                    _mark(model, "server", time.time() + SERVER_COOLDOWN, txt)
                    last_error = f"{model}: lỗi server {code}"
                    break
                raise GeminiError(f"Alibaba lỗi {code}: {txt.strip()[:300]}", code) from e
            except (openai.APIError, *transport_errors) as e:  # gồm cả mất kết nối giữa chừng khi đang stream
                db.model_usage_add(day, model, ok=False)
                if attempt == 0:
                    time.sleep(2)
                    continue
                _mark(model, "server", time.time() + SERVER_COOLDOWN, str(e))
                last_error = f"{model}: không kết nối được"
                break
            try:
                result = parse_json(text, schema)
            except (ValueError, ValidationError) as e:
                db.model_usage_add(day, model, ok=False)
                rec.finish("bad_output", "Kết quả trả về không đúng định dạng JSON đã yêu cầu.")
                last_error = f"{model}: trả về JSON không hợp lệ"
                if attempt == 0:
                    log.warning("%s trả JSON không hợp lệ, nhắc lại: %s", model, str(e)[:200])
                    messages = base_messages + [
                        {"role": "assistant", "content": text[:4000]},
                        {"role": "user", "content": f"JSON chưa hợp lệ ({str(e)[:300]}). Trả lại ĐÚNG một JSON theo schema."},
                    ]
                    continue
                break
            db.model_usage_add(day, model, ok=True)
            usage = _usage(u, model)
            log.info("Token: %s", usage)
            return result, usage
    with _lock:
        waits = [s["until"] for m, s in _state.items() if m in MODELS[kind] and s["status"] in ("rate", "server")]
    if waits:
        raise GeminiError("Alibaba đang giới hạn tốc độ hoặc server bận, thử lại sau ít phút.", 429, min(waits))
    raise GeminiError("Không model Alibaba nào chấm được" + (f" ({last_error})" if last_error else "") +
                      ". Kiểm tra key/model trong .env.", 502)
