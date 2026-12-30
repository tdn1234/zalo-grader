"""Gọi Gemini với đầu ra JSON có cấu trúc, xoay vòng nhiều model khi hết lượt.

Gói miễn phí tính hạn mức riêng cho từng model: model này hết lượt thì chuyển ngay sang model tiếp theo
trong GEMINI_MODELS. Hết lượt theo ngày -> bỏ qua model đến khi Google đặt lại hạn mức (nửa đêm giờ
Thái Bình Dương); hết lượt theo phút -> bỏ qua ~60 giây; model không dùng được -> bỏ qua đến khi khởi động lại.
"""
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from . import ai_log, db, progress

log = logging.getLogger("gemini")

DEFAULT_MODELS = "gemini-helium,gemini-4-hydrogen,gemini-3.8-flash"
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
# Key trả phí dự phòng (project riêng đã bật billing): chỉ dùng khi tất cả model miễn phí hết lượt / không dùng được,
# và chỉ khi giáo viên không chọn "Gemini (chỉ miễn phí)" (service đặt allow_paid).
PAID_KEY = os.getenv("GEMINI_API_KEY_PAID", "").strip()
PAID_MODELS = [m.strip() for m in os.getenv("GEMINI_PAID_MODELS", "gemini-helium").split(",") if m.strip()]
PAID_DAILY_LIMIT = int(os.getenv("GEMINI_PAID_DAILY_LIMIT", "150"))  # số bài trả phí tối đa mỗi ngày (giờ Thái Bình Dương)
PAID_TAG = "@paid"  # hậu tố tên model trong model_usage / _state cho lượt gọi bằng key trả phí
allow_paid = False
paid_first = False  # lựa chọn "Gemini (chỉ trả phí, nhanh)": gọi key trả phí trước, không được mới dùng key miễn phí
# Chỉ các model này nhận mức suy nghĩ "minimal"; model khác trả 400 nên dùng "low" (đã thử 30/12/2026)
MINIMAL_THINKING_MODELS = {"gemini-helium"}
QUOTA_TZ = ZoneInfo("America/Los_Angeles")  # Google đặt lại hạn mức ngày theo giờ Thái Bình Dương
MINUTE_COOLDOWN = 60
SERVER_COOLDOWN = 30
TIMEOUT_COOLDOWN = 120  # model bị treo: bỏ qua lâu hơn để các bài sau không phải chờ lại từ đầu


def timeout_from_env(name: str, default: int) -> int:
    """Số giây chờ AI trả lời. Điền sai hoặc quá nhỏ (0 sẽ thành chờ mãi) thì cảnh báo và dùng mặc định."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    if raw.isdecimal() and int(raw) >= 10:
        return int(raw)
    log.warning("%s=%r không hợp lệ (số giây, từ 10 trở lên), dùng mặc định %d", name, raw, default)
    return default


# SDK mặc định chờ vô hạn: Gemini treo thì bài chấm treo theo và giữ luôn chỗ trong hàng đợi (28/12/2026)
TIMEOUT = timeout_from_env("GEMINI_TIMEOUT", 90)

_clients: dict[bool, object] = {}  # paid -> client
_client_lock = threading.Lock()
_lock = threading.Lock()
_paid_lock = threading.Lock()
_paid_inflight = 0  # bài trả phí đang gọi dở: giữ chỗ để nhiều bài cùng lúc không vượt PAID_DAILY_LIMIT
_state: dict[str, dict] = {}  # model -> {"status": minute|day|server|timeout|unavailable, "until": epoch, "error": str}


class GeminiError(Exception):
    def __init__(self, message: str, code: int | None = None, retry_at: float | None = None):
        super().__init__(message)
        self.code = code          # mã HTTP từ Gemini (429, 5xx...) nếu có
        self.retry_at = retry_at  # epoch có lượt lại (khi tất cả model đều hết lượt)

    @property
    def retryable(self) -> bool:
        """Lỗi tạm thời (hết lượt, server bận): đợi một lúc chấm lại sẽ được."""
        return self.code in (429, 500, 502, 503, 504)


def _get_client(paid: bool = False):
    # Khoá: hai bài đầu tiên cùng tạo client thì client bị thay thế sẽ tự đóng khi đang dùng ("client has been closed")
    with _client_lock:
        if paid not in _clients:
            from google import genai

            key = PAID_KEY if paid else os.getenv("GEMINI_API_KEY", "").strip()
            if not key:
                raise GeminiError("Chưa cấu hình " + ("GEMINI_API_KEY_PAID" if paid else "GEMINI_API_KEY") + " trong file .env")
            # SDK mới mặc định gọi API v1, nhưng alias kiểu "gemini-flash-latest" chỉ có trên v1beta.
            api_version = os.getenv("GEMINI_API_VERSION", "v1beta")
            _clients[paid] = genai.Client(api_key=key, http_options={"api_version": api_version})
        return _clients[paid]


def paid_used_today() -> int:
    """Số bài đã chấm thành công bằng key trả phí hôm nay."""
    return sum(v.get("ok", 0) for m, v in db.model_usage_get(quota_day()).items() if m.endswith(PAID_TAG))


def will_use_paid() -> bool:
    """Bài tiếp theo sẽ chấm bằng key trả phí: còn lượt trả phí và (đang chọn "chỉ trả phí" hoặc hết lượt miễn phí)."""
    if not (allow_paid and PAID_KEY):
        return False
    now = time.time()
    with _lock:
        if paid_first:
            if not any(_available(m + PAID_TAG, now) for m in PAID_MODELS):
                return False
        elif any(_available(m, now) for m in MODELS):
            return False
    return paid_used_today() < PAID_DAILY_LIMIT


def _reserve_paid() -> int:
    """Giữ chỗ một bài trả phí. Trả về số thứ tự bài hôm nay, 0 nếu đã đủ PAID_DAILY_LIMIT."""
    global _paid_inflight
    with _paid_lock:
        n = paid_used_today() + _paid_inflight + 1
        if n > PAID_DAILY_LIMIT:
            return 0
        _paid_inflight += 1
        return n


def _release_paid() -> None:
    global _paid_inflight
    with _paid_lock:
        _paid_inflight -= 1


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
    usage = {"input": inp, "output": 250, "thinking": 400, "total": inp + 650,
            "input_by_modality": input_by_modality, "model": "mock" if provider == "gemini" else "mock-qwen",
            "provider": provider}
    with ai_log.call(provider, usage["model"]) as rec:   # để trang Log AI có dữ liệu khi chạy giả lập
        rec.usage = usage
    return usage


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
        if status == "day":
            _save_day_state()


DAY_STATE = "gemini_day_state"  # bảng settings: model hết lượt ngày, để khởi động lại app không quên (không đồng bộ lên Drive)


def _key_id(model: str) -> str:
    """Dấu nhận biết API key (không phải key): đổi key thì hạn mức khác, bỏ trạng thái cũ."""
    key = PAID_KEY if model.endswith(PAID_TAG) else os.getenv("GEMINI_API_KEY", "").strip()
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _save_day_state() -> None:
    now = time.time()
    db.set_setting(DAY_STATE, json.dumps({m: {"until": st["until"], "error": st["error"], "key": _key_id(m)}
                                          for m, st in _state.items() if st["status"] == "day" and st["until"] > now}))


def load_state() -> None:
    """Gọi khi mở app: nhớ lại model nào đã hết lượt ngày. Lỗi theo phút, server bận, model không dùng được thì thử lại từ đầu."""
    try:
        saved, now = json.loads(db.get_setting(DAY_STATE, "{}")), time.time()
        with _lock:
            for m, st in saved.items():
                if now < st["until"] <= next_reset() + 60 and st["key"] == _key_id(m):
                    _state[m] = {"status": "day", "until": st["until"], "error": st["error"]}
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("Không đọc được trạng thái model đã lưu: %s", e)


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

    def rows(models: list[str], tag: str = "") -> list[dict]:
        out = []
        for m in models:
            key = m + tag
            st = _state.get(key) if not _available(key, now) else None
            out.append({
                "model": m,
                "status": st["status"] if st else "ready",
                "until": st["until"] if st and st["status"] != "unavailable" else None,
                "error": st["error"] if st else "",
                "ok_today": usage.get(key, {}).get("ok", 0),
                "fail_today": usage.get(key, {}).get("fail", 0),
            })
        return out

    with _lock:
        free, paid = rows(MODELS), rows(PAID_MODELS, PAID_TAG)
    return {"models": free, "reset_at": next_reset(), "mock": MOCK,
            "paid": {"configured": bool(PAID_KEY), "enabled": allow_paid and bool(PAID_KEY),
                     "first": paid_first and allow_paid and bool(PAID_KEY), "models": paid,
                     "used_today": sum(m["ok_today"] for m in paid), "limit": PAID_DAILY_LIMIT}}


def _all_exhausted_error(now: float, note: str = "") -> GeminiError:
    with _lock:
        active = [st for st in _state.values() if st["status"] != "unavailable" and st["until"] > now]
    waits = [st["until"] for st in active]
    if not waits:
        return GeminiError("Không model Gemini nào dùng được. Kiểm tra GEMINI_MODELS và API key trong .env." + note, 400)
    retry_at = min(waits)
    hhmm = datetime.fromtimestamp(retry_at, ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M")
    if any(st["status"] == "timeout" for st in active):
        return GeminiError(f"Gemini đang quá tải, trả lời quá chậm. Thử lại sau {hhmm}.{note}", 429, retry_at)
    return GeminiError(f"Hết lượt tất cả model Gemini, có lượt lại khoảng {hhmm}.{note}", 429, retry_at)


# ---------- gọi API ----------
def _call_model(model: str, parts: list, config, paid: bool = False):
    return _get_client(paid).models.generate_content(model=model, contents=parts, config=config)


def _is_timeout(e: Exception) -> bool:
    """Hết giờ chờ. SDK dùng httpx hoặc httpx2 tuỳ phiên bản nên so theo tên lớp, khỏi phụ thuộc thư viện nào."""
    return any(c.__name__ == "TimeoutException" for c in type(e).__mro__)


def _log_status(e: Exception) -> tuple[str, str]:
    """(trạng thái, nội dung lỗi) cho trang Log AI. Cùng cách phân loại với _try_models."""
    from google.genai import errors

    if _is_timeout(e):
        return "timeout", "Không trả lời kịp thời gian chờ"
    if not isinstance(e, errors.APIError):
        return "error", str(e) or type(e).__name__
    text = json.dumps(e.details, ensure_ascii=False) if e.details else str(e)
    code = e.code or 0
    status = classify_429(text) if code == 429 else "timeout" if code == 504 else "server" if code >= 500 \
        else "unavailable" if _is_model_problem(code, text) else "error"
    return status, f"{code}: {e.message or ''}\n\n{text}"


def _thinking_config(model: str, config, level: str | None):
    """config kèm mức suy nghĩ hợp với model. level None hoặc model 2.x (không có thinking_level): giữ mặc định."""
    if not level or model.startswith("gemini-2"):
        return config
    from google.genai import types

    if level == "minimal" and model not in MINIMAL_THINKING_MODELS:
        level = "low"
    return config.model_copy(update={"thinking_config": types.ThinkingConfig(thinking_level=level)})


def generate_json(parts: list, schema: type[BaseModel], system: str, timeout: int | None = None,
                  thinking: str | None = None) -> tuple[BaseModel, dict]:
    """parts: danh sách types.Part / str. Trả về (instance của schema, usage token có tên model đã chấm).
    timeout: số giây chờ mỗi lần gọi (mặc định TIMEOUT). thinking: "minimal" | "low" | None (mặc định của model)."""
    from google.genai import types

    config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=0.2,
        http_options=types.HttpOptions(timeout=int((timeout or TIMEOUT) * 1000)),  # mili giây
    )
    day = quota_day()
    use_paid = allow_paid and bool(PAID_KEY)
    note = ""
    for paid in ((True, False) if use_paid and paid_first else (False, True) if use_paid else (False,)):
        if not paid:
            got = _try_models(MODELS, parts, config, schema, day, paid=False, thinking=thinking)
        elif n := _reserve_paid():
            log.info("Chấm bằng key trả phí (%d/%d bài hôm nay)", n, PAID_DAILY_LIMIT)
            try:
                got = _try_models(PAID_MODELS, parts, config, schema, day, paid=True, thinking=thinking)
            except GeminiError as e:
                if not paid_first or e.code is None:  # code None: bị bộ lọc chặn..., key miễn phí cũng sẽ vậy
                    raise
                log.warning("Key trả phí lỗi, chuyển sang key miễn phí: %s", e)
                note, got = f" {e}", None
                if re.search(r"api[_ ]key", str(e), re.I):  # key sai: khỏi thử lại ở mọi bài sau
                    for m in PAID_MODELS:
                        _mark(m + PAID_TAG, "unavailable", 0, str(e))
            finally:
                _release_paid()
        else:
            note, got = f" Đã dùng hết {PAID_DAILY_LIMIT} bài trả phí hôm nay (GEMINI_PAID_DAILY_LIMIT).", None
        if got:
            return got
    raise _all_exhausted_error(time.time(), note)


def _mark_timeout(key: str, error: str) -> None:
    _mark(key, "timeout", time.time() + TIMEOUT_COOLDOWN, error)
    progress.note(f"{key.removesuffix(PAID_TAG)} trả lời quá chậm, đã đổi model")
    log.warning("%s trả lời quá chậm, chuyển model tiếp theo", key)


def _try_models(models: list[str], parts: list, config, schema: type[BaseModel], day: str, paid: bool,
                thinking: str | None = None):
    """Thử lần lượt các model; trả (kết quả, usage) hoặc None nếu tất cả hết lượt / không dùng được."""
    from google.genai import errors

    tag = PAID_TAG if paid else ""
    for model in models:
        key = model + tag  # trạng thái và số lần gọi tính riêng cho key trả phí
        with _lock:
            if not _available(key, time.time()):
                continue
        cfg = _thinking_config(model, config, thinking)
        for attempt in range(2):  # lỗi 5xx: thử lại cùng model 1 lần (hết giờ chờ thì không)
            try:
                progress.step("ai", model, paid)
                with ai_log.call("gemini", model, paid, _log_status) as rec:
                    res = _call_model(model, parts, cfg, paid=True) if paid else _call_model(model, parts, cfg)
                    rec.usage = _usage(res, model)
            except errors.APIError as e:
                db.model_usage_add(day, key, ok=False)
                text = json.dumps(e.details, ensure_ascii=False) if e.details else str(e)
                if e.code == 429:
                    kind = classify_429(text)
                    until = next_reset() if kind == "day" else time.time() + (_retry_delay(text) or MINUTE_COOLDOWN)
                    _mark(key, kind, until, e.message or text)
                    progress.note(f"{model} hết lượt, đã đổi model")
                    log.warning("%s hết lượt (%s), chuyển model tiếp theo", key, "ngày" if kind == "day" else "phút")
                    break
                if e.code == 504:  # Google tự ngắt vì quá giờ (SDK gửi kèm thời gian chờ của mình)
                    _mark_timeout(key, e.message or text)
                    break
                if e.code and e.code >= 500:
                    if attempt == 0:
                        log.warning("%s lỗi %s, thử lại sau 3 giây", key, e.code)
                        progress.note(f"{model} đang bận, thử lại sau 3 giây")
                        progress.step("retry", model, paid)
                        time.sleep(3)
                        continue
                    progress.note(f"{model} đang bận, đã đổi model")
                    _mark(key, "server", time.time() + SERVER_COOLDOWN, e.message or text)
                    log.warning("%s lỗi %s, chuyển model tiếp theo", key, e.code)
                    break
                if _is_model_problem(e.code or 0, text):
                    _mark(key, "unavailable", 0, e.message or text)
                    progress.note(f"{model} không dùng được, đã đổi model")
                    log.warning("%s không dùng được (%s), bỏ qua: %s", key, e.code, e.message)
                    break
                # lỗi do dữ liệu gửi lên hoặc API key: model khác cũng sẽ lỗi như vậy
                raise GeminiError(f"Gemini{' (key trả phí)' if paid else ''} lỗi {e.code}: {e.message}", e.code) from e
            except Exception as e:
                if not _is_timeout(e):
                    raise
                db.model_usage_add(day, key, ok=False)
                _mark_timeout(key, "Không trả lời kịp thời gian chờ")
                break
            db.model_usage_add(day, key, ok=True)
            usage = rec.usage
            if paid:
                usage["paid"] = True
            log.info("Token: %s", usage)
            if isinstance(res.parsed, schema):
                return res.parsed, usage
            if not res.text:
                rec.finish("bad_output", "Gemini không trả về nội dung (có thể bị bộ lọc an toàn chặn).")
                raise GeminiError("Gemini không trả về nội dung (có thể bị bộ lọc an toàn chặn).")
            try:
                return schema.model_validate_json(res.text), usage
            except ValueError:
                rec.finish("bad_output", "Kết quả trả về không đúng định dạng JSON đã yêu cầu.")
                raise
    return None
