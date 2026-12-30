"""Chấm phát âm: video -> tách audio (ffmpeg) -> Gemini."""
import logging
import os
import random
import subprocess
import tempfile
from pathlib import Path

from pydantic import BaseModel

from . import gemini, prompts, qwen


class EndingSound(BaseModel):
    word: str
    missing_sound: str


class PronunciationIssue(BaseModel):
    word: str
    heard_as: str
    tip: str


class SpeakingResult(BaseModel):
    transcript: str
    ending_sounds: list[EndingSound]
    pronunciation: list[PronunciationIssue]
    message: str


def error_range(prefix: str = "SPEAKING", low: int = 2, high: int = 5) -> tuple[int, int]:
    """Khoảng số lỗi tối đa (<prefix>_MIN_ERRORS, <prefix>_MAX_ERRORS trong .env). Điền sai thì cảnh báo, không làm hỏng app."""
    log = logging.getLogger("speaking")
    values = []
    for name, default in ((f"{prefix}_MIN_ERRORS", low), (f"{prefix}_MAX_ERRORS", high)):
        raw = os.getenv(name, "").strip()
        try:
            value = int(raw) if raw else default
        except ValueError:
            log.warning("%s=%r không phải số nguyên, dùng mặc định %d", name, raw, default)
            value = default
        if value < 1:
            log.warning("%s=%d nhỏ hơn 1, dùng 1", name, value)
            value = 1
        values.append(value)
    low, high = values
    if low > high:
        log.warning("%s_MIN_ERRORS=%d lớn hơn %s_MAX_ERRORS=%d, tự đổi chỗ", prefix, low, prefix, high)
        low, high = high, low
    return low, high


MIN_ERRORS, MAX_ERRORS = error_range()


def pick_max_errors() -> int:
    """Số lỗi tối đa của một bài, ngẫu nhiên mỗi lần chấm. Code tự chọn vì AI hay lặp lại một con số."""
    return random.randint(MIN_ERRORS, MAX_ERRORS)


AUDIO_CODECS = {
    "ogg": ["-c:a", "libopus", "-b:a", "24k"],   # Gemini: nhỏ nhất
    "mp3": ["-c:a", "libmp3lame", "-b:a", "32k"],  # Qwen-Omni nhận mp3/wav, không chắc nhận opus
}


def extract_audio(data: bytes, filename: str, fmt: str = "ogg") -> bytes:
    """Tách audio mono 16kHz (~32 token/giây với Gemini, rẻ hơn ~8 lần so với gửi video)."""
    suffix = Path(filename).suffix or ".mp4"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"input{suffix}"
        dst = Path(tmp) / f"audio.{fmt}"
        src.write_bytes(data)
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
             *AUDIO_CODECS[fmt], str(dst)],
            capture_output=True,
            timeout=120,
        )
        if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
            logging.getLogger("ffmpeg").warning(proc.stderr.decode(errors="ignore")[-500:])
            raise ValueError("Không tách được âm thanh: file bị lỗi hoặc video không có tiếng.")
        return dst.read_bytes()


def grade(data: bytes, filename: str, answer: str = "", provider: str = "gemini") -> tuple[SpeakingResult, dict]:
    if provider == qwen.PROVIDER:
        audio = extract_audio(data, filename, "mp3")
        if gemini.MOCK:
            return _mock(), gemini.mock_usage({"AUDIO": 300, "TEXT": 1000}, provider)
        parts = [qwen.audio_part(audio)]
        if answer.strip():
            parts.append(qwen.text_part(prompts.SPEAKING_ANSWER.format(answer=answer.strip())))
        parts.append(qwen.text_part("Hãy nghe và nhận xét bài nói này."))
        return qwen.generate_json("speaking", parts, SpeakingResult, prompts.speaking_system(pick_max_errors()))

    audio = extract_audio(data, filename)
    if gemini.MOCK:
        return _mock(), gemini.mock_usage({"AUDIO": 320, "TEXT": 900})

    from google.genai import types

    parts = [types.Part.from_bytes(data=audio, mime_type="audio/ogg")]
    if answer.strip():
        parts.append(prompts.SPEAKING_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy nghe và nhận xét bài nói này.")
    return gemini.generate_json(parts, SpeakingResult, prompts.speaking_system(pick_max_errors()),
                                thinking="minimal")


def _mock() -> SpeakingResult:
    return SpeakingResult(
        transcript="My name is Lan. I like cat and I play with my friend every day.",
        ending_sounds=[EndingSound(word="cats", missing_sound="/s/"),
                       EndingSound(word="friends", missing_sound="/z/")],
        pronunciation=[PronunciationIssue(word="every", heard_as="e-vơ-ri", tip="Đọc gọn 2 âm: EV-ry")],
        message=("Con nói khá trôi chảy nhưng còn hơi nhanh, con nhớ nói chậm lại một chút nhé.\n"
                 "Từ \"cats\": con nhớ bật nhẹ âm /s/ ở cuối từ để nghe ra là nhiều con mèo.\n"
                 "Từ \"friends\": con chú ý đọc rõ âm cuối /z/, rung nhẹ như tiếng ong.\n"
                 "Từ \"every\": con đọc gọn thành 2 âm EV-ry, không kéo dài ở giữa."),
    )
