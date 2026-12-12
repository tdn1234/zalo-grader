"""Gọi Gemini với đầu ra JSON có cấu trúc + tự thử lại khi bị giới hạn tốc độ."""
import logging
import os
import random
import time

from pydantic import BaseModel

log = logging.getLogger("gemini")

MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MOCK = os.getenv("MOCK_GEMINI", "0") == "1"
MAX_RETRIES = 5

_client = None


class GeminiError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code  # mã HTTP từ Gemini (429, 5xx...) nếu có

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


def _usage(res) -> dict:
    """Rút số token từ usage_metadata để hiển thị ở frontend."""
    u = res.usage_metadata
    if u is None:
        return {}
    by_mod = {str(getattr(d.modality, "value", d.modality)): d.token_count or 0
              for d in (u.prompt_tokens_details or [])}
    return {
        "input": u.prompt_token_count or 0,
        "output": u.candidates_token_count or 0,
        "thinking": u.thoughts_token_count or 0,
        "total": u.total_token_count or 0,
        "input_by_modality": by_mod,
        "model": MODEL,
    }


def mock_usage(input_by_modality: dict) -> dict:
    inp = sum(input_by_modality.values())
    return {"input": inp, "output": 250, "thinking": 400, "total": inp + 650,
            "input_by_modality": input_by_modality, "model": "mock"}


def generate_json(parts: list, schema: type[BaseModel], system: str) -> tuple[BaseModel, dict]:
    """parts: danh sách types.Part / str. Trả về (instance của schema, usage token)."""
    from google.genai import errors, types

    config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=0.2,
    )
    for attempt in range(MAX_RETRIES):
        try:
            res = _get_client().models.generate_content(model=MODEL, contents=parts, config=config)
            usage = _usage(res)
            log.info("Token: %s", usage)
            if isinstance(res.parsed, schema):
                return res.parsed, usage
            if not res.text:
                raise GeminiError("Gemini không trả về nội dung (có thể bị bộ lọc an toàn chặn).")
            return schema.model_validate_json(res.text), usage
        except errors.APIError as e:
            retryable = e.code in (429, 500, 502, 503, 504)
            if retryable and attempt < MAX_RETRIES - 1:
                wait = min(60, 5 * 2**attempt) + random.random() * 2
                log.warning("Gemini lỗi %s, thử lại sau %.0fs", e.code, wait)
                time.sleep(wait)
                continue
            if e.code == 429:
                raise GeminiError("Vượt giới hạn gói Gemini miễn phí, hãy đợi một lúc rồi chấm lại.", 429) from e
            raise GeminiError(f"Gemini lỗi {e.code}: {e.message}", e.code) from e
    raise GeminiError("Gemini không phản hồi sau nhiều lần thử.", 503)
