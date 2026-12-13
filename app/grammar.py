"""Chấm ngữ pháp qua ảnh: chuẩn hoá ảnh -> Gemini trả về lỗi + toạ độ khung."""
import base64
import io

from PIL import Image, ImageOps
from pydantic import BaseModel

from . import gemini, prompts, qwen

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


class QwenCorrection(BaseModel):
    bbox_2d: list[float]  # [x1, y1, x2, y2] thang 0-1000 (Qwen3-VL); model cũ có thể trả pixel
    wrong: str
    correct: str
    reason: str


class QwenGrammarResult(BaseModel):
    task_summary: str
    corrections: list[QwenCorrection]
    message: str


def from_qwen(res: QwenGrammarResult, width: int, height: int) -> GrammarResult:
    """Đổi bbox_2d [x1, y1, x2, y2] của Qwen sang box_2d [ymin, xmin, ymax, xmax] thang 0-1000 mà app dùng."""
    out = []
    for c in res.corrections:
        if len(c.bbox_2d) != 4:
            continue
        x1, y1, x2, y2 = c.bbox_2d
        if max(c.bbox_2d) > 1000:  # toạ độ pixel (Qwen2.5-VL) -> quy về 0-1000
            x1, x2 = x1 * 1000 / width, x2 * 1000 / width
            y1, y2 = y1 * 1000 / height, y2 * 1000 / height
        out.append(Correction(box_2d=[round(min(y1, y2)), round(min(x1, x2)), round(max(y1, y2)), round(max(x1, x2))],
                              wrong=c.wrong, correct=c.correct, reason=c.reason))
    return GrammarResult(task_summary=res.task_summary, corrections=out, message=res.message)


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
    if not ok:  # bài không có lỗi: không cần tóm tắt hay nhận xét (giao diện chỉ hiện ảnh + "Không có lỗi")
        result.task_summary = result.message = ""
    return result


def grade(data: bytes, answer: str = "", provider: str = "gemini") -> tuple[bytes, GrammarResult, dict]:
    image = prepare_image(data)
    if provider == qwen.PROVIDER:
        if gemini.MOCK:
            return image, _clean(_mock(image)), gemini.mock_usage({"IMAGE": 1200, "TEXT": 800}, provider)
        parts = [qwen.image_part(image)]
        if answer.strip():
            parts.append(qwen.text_part(prompts.GRAMMAR_ANSWER.format(answer=answer.strip())))
        parts.append(qwen.text_part("Hãy chấm bài làm trong ảnh này."))
        res, usage = qwen.generate_json("grammar", parts, QwenGrammarResult, prompts.GRAMMAR_SYSTEM_QWEN)
        w, h = Image.open(io.BytesIO(image)).size
        return image, _clean(from_qwen(res, w, h)), usage

    if gemini.MOCK:
        return image, _clean(_mock(image)), gemini.mock_usage({"IMAGE": 1100, "TEXT": 700})

    from google.genai import types

    parts = [types.Part.from_bytes(data=image, mime_type="image/jpeg")]
    if answer.strip():
        parts.append(prompts.GRAMMAR_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy chấm bài làm trong ảnh này.")
    result, usage = gemini.generate_json(parts, GrammarResult, prompts.GRAMMAR_SYSTEM)
    return image, _clean(result), usage


def to_data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def _mock(image: bytes = b"") -> GrammarResult:
    # MOCK: ảnh gần như toàn màu xanh lá -> bài không có lỗi (để test giao diện "Không có lỗi")
    if image:
        r, g, b = Image.open(io.BytesIO(image)).convert("RGB").resize((1, 1)).getpixel((0, 0))
        if g > 180 and r < 90 and b < 90:
            return GrammarResult(task_summary="Bài giả lập không có lỗi", corrections=[], message="Con làm đúng hết.")
        # MOCK: ảnh gần như toàn xanh dương nhạt -> 5 lỗi sát nhau hình chữ thập (test mũi tên chỉ lỗi)
        if b > 200 and r < 130 and g < 170 and b - r > 80:
            box = lambda y, x: [y, x, y + 40, x + 80]
            return GrammarResult(task_summary="Bài giả lập lỗi sát nhau", message="Con chú ý chia động từ nhé.", corrections=[
                Correction(box_2d=box(400, 460), wrong="go", correct="goes", reason="Ngôi thứ 3 số ít"),
                Correction(box_2d=box(340, 460), wrong="play", correct="plays", reason="Ngôi thứ 3 số ít"),
                Correction(box_2d=box(460, 460), wrong="have", correct="has", reason="Ngôi thứ 3 số ít"),
                Correction(box_2d=box(400, 350), wrong="do", correct="does", reason="Ngôi thứ 3 số ít"),
                Correction(box_2d=box(400, 570), wrong="watch", correct="watches", reason="Ngôi thứ 3 số ít"),
            ])
    return GrammarResult(
        task_summary="Chia động từ thì hiện tại đơn (bản giả lập)",
        corrections=[
            Correction(box_2d=[200, 300, 260, 420], wrong="go", correct="goes", reason="Ngôi thứ 3 số ít thêm -es"),
            Correction(box_2d=[480, 150, 540, 230], wrong="a", correct="an", reason="Trước nguyên âm dùng an"),
        ],
        message="Con làm bài rất cẩn thận! Con nhớ với he/she/it thì động từ thêm s/es nhé. Cố lên con!",
    )
