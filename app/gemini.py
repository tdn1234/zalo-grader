"""Gọi Gemini với đầu ra JSON có cấu trúc, xoay vòng nhiều model khi hết lượt.

Gói miễn phí tính hạn mức riêng cho từng model: model này hết lượt thì chuyển ngay sang model tiếp theo
trong GEMINI_MODELS. Hết lượt theo ngày -> bỏ qua model đến khi Google đặt lại hạn mức (nửa đêm giờ
Thái Bình Dương); hết lượt theo phút -> bỏ qua ~60 giây; model không dùng được -> bỏ qua đến khi khởi động lại.
"""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from . import db

log = logging.getLogger("gemini")

DEFAULT_MODELS = "gemini-3.8-flash,gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash"
# không dùng bản lite (chấm ảnh kém); 2.5-flash: Google báo 404 "no longer available to new users" (13/12/2026)
LEGACY_DEFAULT = "gemini-flash-latest"  # alias trỏ vào một model đã có trong danh sách -> dùng chung hạn mức


def _models_from_env() -> list[str]:
    raw = os.getenv("GEMINI_MODELS", "").strip()
    models = [m.strip() for m in (raw or DEFAULT_MODELS).split(",") if m.strip()]
    legacy = os.getenv("GEMINI_MODEL", "").strip()
    if not raw and legacy and legacy != LEGACY_DEFAULT:
        models.insert(0, legacy)  # .env cũ đặt GEMINI_MODEL riêng: dùng model đó trước
    return list(dict.fromkeys(models))  # bỏ trùng, giữ thứ tự


MODELS = _models_from_env()
MODEL = MODELS[0]
MOCK = os.getenv("MOCK_GEMINI", "0") == "1"
QUOTA_TZ = ZoneInfo("America/Los_Angeles")  # Google đặt lại hạn mức ngày theo giờ Thái Bình Dương
MINUTE_COOLDOWN = 60
SERVER_COOLDOWN = 30

_client = None
_lock = threading.Lock()
_state: dict[str, dict] = {}  # model -> {"status": minute|day|server|unavailable, "until": epoch, "error": str}


class GeminiError(Exception):
    def __init__(self, message: str, code: int | None = None, retry_at: float | None = None):
        super().__init__(message)
        self.code = code          # mã HTTP từ Gemini (429, 5xx...) nếu có
        self.retry_at = retry_at  # epoch có lượt lại (khi tất cả model đều hết lượt)

    @property
    def retryable(self) -> bool:
        """Lỗi tạm thời (hết lượt, server bận): đợi một lúc chấm lại sẽ được."""
        return self.code in (429, 500, 502, 503, 504)


def _get_client():
    global _client
    if _client is None:
        from google import genai

        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise GeminiError("Chưa cấu hình GEMINI_API_KEY trong file .env")
        # SDK mới mặc định gọi API v1, nhưng alias kiểu "gemini-flash-latest" chỉ có trên v1beta.
        api_version = os.getenv("GEMINI_API_VERSION", "v1beta")
        _client = genai.Client(api_key=key, http_options={"api_version": api_version})
    return _client


def quota_day() -> str:
    return datetime.now(QUOTA_TZ).strftime("%Y-%m-%d")


def next_reset() -> float:
    """Epoch của lần Google đặt lại hạn mức ngày tiếp theo (nửa đêm giờ Thái Bình Dương)."""
    now = datetime.now(QUOTA_TZ)
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), QUOTA_TZ)
    return midnight.timestamp()


def _usage(res, model: str) -> dict:
    """Rút số token từ usage_metadata để hiển thị ở frontend."""
    u = getattr(res, "usage_metadata", None)
    if u is None:
        return {"model": model, "provider": "gemini"}
    by_mod = {str(getattr(d.modality, "value", d.modality)): d.token_count or 0
              for d in (u.prompt_tokens_details or [])}
    return {
        "input": u.prompt_token_count or 0,
        "output": u.candidates_token_count or 0,
        "thinking": u.thoughts_token_count or 0,
        "total": u.total_token_count or 0,
        "input_by_modality": by_mod,
        "model": model,
        "provider": "gemini",
    }


def mock_usage(input_by_modality: dict, provider: str = "gemini") -> dict:
    inp = sum(input_by_modality.values())
    return {"input": inp, "output": 250, "thinking": 400, "total": inp + 650,
            "input_by_modality": input_by_modality, "model": "mock" if provider == "gemini" else "mock-qwen",
            "provider": provider}


# ---------- trạng thái model ----------
def _available(model: str, now: float) -> bool:
    st = _state.get(model)
    if not st:
        return True
    if st["status"] == "unavailable":
        return False
    if st["until"] <= now:
        _state.pop(model, None)
        return True
    return False


def _mark(model: str, status: str, until: float, error: str) -> None:
    with _lock:
        _state[model] = {"status": status, "until": until, "error": error[:300]}


def _retry_delay(text: str) -> float | None:
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return float(m.group(1)) if m else None


def classify_429(details) -> str:
    """'day' nếu hết hạn mức theo ngày, ngược lại 'minute'."""
    text = details if isinstance(details, str) else json.dumps(details, ensure_ascii=False)
    if re.search(r"PerDay|per_day|per day|daily", text, re.I):
        return "day"
    return "minute"


def _is_model_problem(code: int, text: str) -> bool:
    """Lỗi do model (không tồn tại, không hỗ trợ, không có ở gói này) -> thử model khác được."""
    if code in (403, 404):
        return not re.search(r"api[_ ]key", text, re.I)
    if code == 400:
        return bool(re.search(r"(model|models/)[^.]*(not found|not supported|is not available|unsupported)"
                              r"|not supported for generateContent|does not support", text, re.I))
    return False


def models_status() -> dict:
    now = time.time()
    usage = db.model_usage_get(quota_day())
    out = []
    with _lock:
        for m in MODELS:
            st = _state.get(m) if not _available(m, now) else None
            out.append({
                "model": m,
                "status": st["status"] if st else "ready",
                "until": st["until"] if st and st["status"] != "unavailable" else None,
                "error": st["error"] if st else "",
                "ok_today": usage.get(m, {}).get("ok", 0),
                "fail_today": usage.get(m, {}).get("fail", 0),
            })
    return {"models": out, "reset_at": next_reset(), "mock": MOCK}


def _all_exhausted_error(now: float) -> GeminiError:
    with _lock:
        waits = [st["until"] for st in _state.values() if st["status"] != "unavailable" and st["until"] > now]
    if not waits:
        return GeminiError("Không model Gemini nào dùng được. Kiểm tra GEMINI_MODELS và API key trong .env.", 400)
    retry_at = min(waits)
    hhmm = datetime.fromtimestamp(retry_at, ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M")
    return GeminiError(f"Hết lượt tất cả model Gemini, có lượt lại khoảng {hhmm}.", 429, retry_at)


# ---------- gọi API ----------
def _call_model(model: str, parts: list, config):
    return _get_client().models.generate_content(model=model, contents=parts, config=config)


def generate_json(parts: list, schema: type[BaseModel], system: str) -> tuple[BaseModel, dict]:
    """parts: danh sách types.Part / str. Trả về (instance của schema, usage token có tên model đã chấm)."""
    from google.genai import errors, types

    config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=0.2,
    )
    day = quota_day()
    for model in MODELS:
        with _lock:
            if not _available(model, time.time()):
                continue
        for attempt in range(2):  # lỗi 5xx: thử lại cùng model 1 lần
            try:
                res = _call_model(model, parts, config)
            except errors.APIError as e:
                db.model_usage_add(day, model, ok=False)
                text = json.dumps(e.details, ensure_ascii=False) if e.details else str(e)
                if e.code == 429:
                    kind = classify_429(text)
                    until = next_reset() if kind == "day" else time.time() + (_retry_delay(text) or MINUTE_COOLDOWN)
                    _mark(model, kind, until, e.message or text)
                    log.warning("%s hết lượt (%s), chuyển model tiếp theo", model, "ngày" if kind == "day" else "phút")
                    break
                if e.code and e.code >= 500:
                    if attempt == 0:
                        log.warning("%s lỗi %s, thử lại sau 3 giây", model, e.code)
                        time.sleep(3)
                        continue
                    _mark(model, "server", time.time() + SERVER_COOLDOWN, e.message or text)
                    log.warning("%s lỗi %s, chuyển model tiếp theo", model, e.code)
                    break
                if _is_model_problem(e.code or 0, text):
                    _mark(model, "unavailable", 0, e.message or text)
                    log.warning("%s không dùng được (%s), bỏ qua: %s", model, e.code, e.message)
                    break
                # lỗi do dữ liệu gửi lên hoặc API key: model khác cũng sẽ lỗi như vậy
                raise GeminiError(f"Gemini lỗi {e.code}: {e.message}", e.code) from e
            db.model_usage_add(day, model, ok=True)
            usage = _usage(res, model)
            log.info("Token: %s", usage)
            if isinstance(res.parsed, schema):
                return res.parsed, usage
            if not res.text:
                raise GeminiError("Gemini không trả về nội dung (có thể bị bộ lọc an toàn chặn).")
            return schema.model_validate_json(res.text), usage
    raise _all_exhausted_error(time.time())
