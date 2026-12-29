"""Chấm phát âm buổi học dài (lớp online): video có cả giọng giáo viên và học sinh, chỉ đánh giá học sinh.

Tách hẳn với video ngắn (speaking.py): prompt riêng (prompts_lesson.py), định dạng kết quả riêng, số lỗi riêng.
Luôn dùng Gemini. Video đọc từ đĩa (có thể vài trăm MB), chỉ gửi âm thanh cho AI (~4 MB cho 20 phút).
"""
import logging
import os
import random
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import gemini, prompts_lesson, speaking

log = logging.getLogger("lesson")
MAX_UPLOAD_MB = int(os.getenv("LESSON_MAX_UPLOAD_MB") or 1024)
MAX_MINUTES = 40        # âm thanh gửi kèm trong request (giới hạn 20 MB) và token tăng theo độ dài
FFMPEG_TIMEOUT = 600
AI_TIMEOUT = gemini.timeout_from_env("LESSON_TIMEOUT", 300)   # âm thanh dài nên chờ AI lâu hơn video ngắn
MIN_ERRORS, MAX_ERRORS = speaking.error_range("LESSON", 5, 10)


class LessonIssue(BaseModel):
    time: str
    word: str
    type: Literal["ending", "pronunciation"]
    heard_as: str
    tip: str


class LessonResult(BaseModel):
    student_found: bool
    summary: str
    issues: list[LessonIssue]
    message: str


def extract_audio(src: Path) -> tuple[bytes, float]:
    """Tách âm thanh mono 16kHz. Trả về (ogg, số giây)."""
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "audio.ogg"
        try:
            # dài hơn giới hạn thì dừng sớm, khỏi giải mã cả file
            p = subprocess.run(["ffmpeg", "-nostdin", "-y", "-i", str(src), "-vn", "-t", str(MAX_MINUTES * 60 + 5), "-ac", "1",
                                "-ar", "16000", *speaking.AUDIO_CODECS["ogg"], str(dst)], capture_output=True, timeout=FFMPEG_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise ValueError("Tách âm thanh quá lâu, video có thể bị lỗi.") from None
        if p.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
            log.warning(p.stderr.decode(errors="ignore")[-500:])
            raise ValueError("Không tách được âm thanh: file bị lỗi hoặc video không có tiếng.")
        q = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(dst)],
                           capture_output=True, text=True, timeout=30)
        try:
            seconds = float(q.stdout.strip())
        except ValueError:
            raise ValueError("Không đọc được độ dài âm thanh của video.") from None
        if seconds > MAX_MINUTES * 60 + 1:
            raise ValueError(f"Video dài hơn {MAX_MINUTES} phút, hãy cắt ngắn rồi chấm lại.")
        return dst.read_bytes(), seconds


def _seconds(time: str) -> int | None:
    """"07:32" -> 452, "1:02:03" -> 3723. Sai dạng -> None."""
    if not re.fullmatch(r"\s*\d{1,3}(:[0-5]?\d){1,2}\s*", time or ""):
        return None
    total = 0
    for part in time.split(":"):
        total = total * 60 + int(part)
    return total


def clean(r: LessonResult, duration: float) -> LessonResult:
    """Mốc thời gian sai dạng hoặc quá độ dài video thì bỏ mốc (vẫn giữ lỗi); xếp theo thời gian."""
    if not r.student_found:
        return LessonResult(student_found=False, summary=r.summary, issues=[], message="")
    rows = []
    for it in r.issues:
        s = _seconds(it.time)
        ok = s is not None and s <= duration
        rows.append((s if ok else float("inf"), it.model_copy(update={"time": f"{s // 60:02d}:{s % 60:02d}" if ok else ""})))
    return r.model_copy(update={"issues": [it for _s, it in sorted(rows, key=lambda x: x[0])]})


def grade(src: Path, answer: str = "") -> tuple[LessonResult, dict]:
    audio, seconds = extract_audio(src)
    if gemini.MOCK:
        result, usage = _mock(), gemini.mock_usage({"AUDIO": int(seconds * 32), "TEXT": 900})
    else:
        from google.genai import types

        parts = [types.Part.from_bytes(data=audio, mime_type="audio/ogg")]
        if answer.strip():
            parts.append(prompts_lesson.ANSWER.format(answer=answer.strip()))
        parts.append(prompts_lesson.REQUEST)
        result, usage = gemini.generate_json(parts, LessonResult,
                                             prompts_lesson.system(random.randint(MIN_ERRORS, MAX_ERRORS)), timeout=AI_TIMEOUT)
    return clean(result, seconds), {**usage, "audio_seconds": round(seconds)}


def _mock() -> LessonResult:
    return LessonResult(
        student_found=True, summary="Học sinh luyện đọc số đếm và tên con vật (bản giả lập).",
        issues=[LessonIssue(time="99:59", word="cats", type="ending", heard_as="/s/", tip="Bật nhẹ âm /s/ ở cuối từ."),
                LessonIssue(time="00:01", word="three", type="pronunciation", heard_as="tree", tip="Đặt lưỡi giữa hai hàm răng rồi thổi hơi.")],
        message='Con nói khá rõ nhưng còn hơi nhanh, con nhớ nói chậm lại nhé.\nTừ "three": con đặt lưỡi giữa hai hàm răng rồi thổi hơi nhẹ.\n'
                'Từ "cats": con nhớ bật nhẹ âm /s/ ở cuối từ.')
