"""Chấm phát âm: video -> tách audio (ffmpeg) -> Gemini."""
import logging
import subprocess
import tempfile
from pathlib import Path

from pydantic import BaseModel

from . import gemini, prompts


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


def extract_audio(data: bytes, filename: str) -> bytes:
    """Tách audio mono 16kHz opus 24kbps (~32 token/giây với Gemini, rẻ hơn ~8 lần so với gửi video)."""
    suffix = Path(filename).suffix or ".mp4"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"input{suffix}"
        dst = Path(tmp) / "audio.ogg"
        src.write_bytes(data)
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
             "-c:a", "libopus", "-b:a", "24k", str(dst)],
            capture_output=True,
            timeout=120,
        )
        if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
            logging.getLogger("ffmpeg").warning(proc.stderr.decode(errors="ignore")[-500:])
            raise ValueError("Không tách được âm thanh: file bị lỗi hoặc video không có tiếng.")
        return dst.read_bytes()


def grade(data: bytes, filename: str, answer: str = "") -> tuple[SpeakingResult, dict]:
    audio = extract_audio(data, filename)
    if gemini.MOCK:
        return _mock(), gemini.mock_usage({"AUDIO": 320, "TEXT": 900})

    from google.genai import types

    parts = [types.Part.from_bytes(data=audio, mime_type="audio/ogg")]
    if answer.strip():
        parts.append(prompts.SPEAKING_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy nghe và nhận xét bài nói này.")
    return gemini.generate_json(parts, SpeakingResult, prompts.SPEAKING_SYSTEM)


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
