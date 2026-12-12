"""Chấm ngữ pháp qua ảnh: chuẩn hoá ảnh -> Gemini trả về lỗi + toạ độ khung."""
import base64
import io

from PIL import Image, ImageOps
from pydantic import BaseModel

from . import gemini, prompts

try:  # ảnh HEIC từ iPhone
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass

MAX_SIDE = 1600  # đủ nét để đọc chữ viết tay, ít token hơn ảnh gốc


class Correction(BaseModel):
    box_2d: list[int]  # [ymin, xmin, ymax, xmax] thang 0-1000
    wrong: str
    correct: str
    reason: str


class GrammarResult(BaseModel):
    task_summary: str
    corrections: list[Correction]
    message: str


def prepare_image(data: bytes) -> bytes:
    """Xoay đúng chiều theo EXIF, bỏ alpha, thu nhỏ, xuất JPEG.
    Ảnh này vừa gửi Gemini vừa dùng để vẽ, nên toạ độ khung luôn khớp."""
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception as e:
        raise ValueError("Không đọc được ảnh (hỗ trợ JPG, PNG, WEBP, HEIC).") from e
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def _clean(result: GrammarResult) -> GrammarResult:
    """Bỏ khung lỗi có toạ độ không hợp lệ, kẹp về 0-1000."""
    ok = []
    for c in result.corrections:
        if len(c.box_2d) != 4:
            continue
        y0, x0, y1, x1 = (max(0, min(1000, int(v))) for v in c.box_2d)
        if y1 <= y0 or x1 <= x0:
            continue
        c.box_2d = [y0, x0, y1, x1]
        ok.append(c)
    result.corrections = ok
    return result


def grade(data: bytes, answer: str = "") -> tuple[bytes, GrammarResult, dict]:
    image = prepare_image(data)
    if gemini.MOCK:
        return image, _mock(), gemini.mock_usage({"IMAGE": 1100, "TEXT": 700})

    from google.genai import types

    parts = [types.Part.from_bytes(data=image, mime_type="image/jpeg")]
    if answer.strip():
        parts.append(prompts.GRAMMAR_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy chấm bài làm trong ảnh này.")
    result, usage = gemini.generate_json(parts, GrammarResult, prompts.GRAMMAR_SYSTEM)
    return image, _clean(result), usage


def to_data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def _mock() -> GrammarResult:
    return GrammarResult(
        task_summary="Chia động từ thì hiện tại đơn (bản giả lập)",
        corrections=[
            Correction(box_2d=[200, 300, 260, 420], wrong="go", correct="goes", reason="Ngôi thứ 3 số ít thêm -es"),
            Correction(box_2d=[480, 150, 540, 230], wrong="a", correct="an", reason="Trước nguyên âm dùng an"),
        ],
        message="Con làm bài rất cẩn thận! Con nhớ với he/she/it thì động từ thêm s/es nhé. Cố lên con!",
    )
