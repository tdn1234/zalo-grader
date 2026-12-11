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
    pass


def _get_client():
    global _client
    if _client is None:
        from google import genai

        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise GeminiError("Chưa cấu hình GEMINI_API_KEY trong file .env")
        _client = genai.Client(api_key=key)
    return _client


def generate_json(parts: list, schema: type[BaseModel], system: str) -> BaseModel:
    """parts: danh sách types.Part / str. Trả về instance của schema."""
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
            if isinstance(res.parsed, schema):
                return res.parsed
            if not res.text:
                raise GeminiError("Gemini không trả về nội dung (có thể bị bộ lọc an toàn chặn).")
            return schema.model_validate_json(res.text)
        except errors.APIError as e:
            retryable = e.code in (429, 500, 502, 503, 504)
            if retryable and attempt < MAX_RETRIES - 1:
                wait = min(60, 5 * 2**attempt) + random.random() * 2
                log.warning("Gemini lỗi %s, thử lại sau %.0fs", e.code, wait)
                time.sleep(wait)
                continue
            if e.code == 429:
                raise GeminiError("Vượt giới hạn gói Gemini miễn phí, hãy đợi một lúc rồi chấm lại.") from e
            raise GeminiError(f"Gemini lỗi {e.code}: {e.message}") from e
    raise GeminiError("Gemini không phản hồi sau nhiều lần thử.")
