"""Chấm ngữ pháp qua ảnh: chuẩn hoá ảnh -> Gemini trả về lỗi + toạ độ khung."""
import base64
import io
import os
import re
import threading
from typing import Literal

from PIL import Image, ImageOps
from pydantic import BaseModel

from . import gemini, orient, prompts, qwen

try:  # ảnh HEIC từ iPhone
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass

MAX_SIDE = 1600  # đủ nét để đọc chữ viết tay, ít token hơn ảnh gốc
PDF_MAX_PAGES = int(os.getenv("PDF_MAX_PAGES", "10"))   # kéo nhầm file lớn thì báo lỗi, không tốn lượt chấm
_pdf_lock = threading.Lock()   # pdfium không an toàn khi nhiều luồng dùng cùng lúc


class Correction(BaseModel):
    type: Literal["box", "match", "choice", "arrow"]  # box: khoanh chữ sai; match: bài nối, vẽ đường nối box_2d -> target_2d;
    # choice: trắc nghiệm chọn sai/chưa chọn -> khung quanh lựa chọn đúng (box_2d), không ghi chữ đáp án;
    # arrow: trắc nghiệm mà các lựa chọn in sát nhau -> mũi tên chỉ vào lựa chọn đúng (box_2d) thay cho khung
    number: str  # số câu như in trên đề ("Question 3" -> "3", "b)" -> "b"), không có thì "". Bắt buộc (không để default) cho schema Gemini
    box_2d: list[int]  # [ymin, xmin, ymax, xmax] thang 0-1000 (match: câu bên trái)
    target_2d: list[int]  # match: câu đúng cần nối tới, cùng dạng box_2d; box: []
    wrong: str
    correct: str
    reason: str


class GrammarResult(BaseModel):
    task_summary: str
    corrections: list[Correction]
    message: str


class QwenCorrection(BaseModel):
    type: Literal["box", "match", "choice", "arrow"] = "box"
    number: str = ""
    bbox_2d: list[float]  # [x1, y1, x2, y2] thang 0-1000 (Qwen3-VL); model cũ có thể trả pixel
    target_bbox_2d: list[float] = []  # match: câu đúng cần nối tới
    wrong: str
    correct: str
    reason: str


class QwenGrammarResult(BaseModel):
    task_summary: str
    corrections: list[QwenCorrection]
    message: str


def from_qwen(res: QwenGrammarResult, width: int, height: int) -> GrammarResult:
    """Đổi bbox_2d [x1, y1, x2, y2] của Qwen sang box_2d [ymin, xmin, ymax, xmax] thang 0-1000 mà app dùng."""
    def conv(b: list[float], pixel: bool) -> list[int]:
        if len(b) != 4:
            return []
        x1, y1, x2, y2 = b
        if pixel:  # toạ độ pixel (Qwen2.5-VL) -> quy về 0-1000
            x1, x2 = x1 * 1000 / width, x2 * 1000 / width
            y1, y2 = y1 * 1000 / height, y2 * 1000 / height
        return [round(min(y1, y2)), round(min(x1, x2)), round(max(y1, y2)), round(max(x1, x2))]

    out = []
    for c in res.corrections:
        pixel = max([*c.bbox_2d, *c.target_bbox_2d] or [0]) > 1000
        box = conv(c.bbox_2d, pixel)
        if not box:
            continue
        out.append(Correction(number=c.number, type=c.type, box_2d=box, target_2d=conv(c.target_bbox_2d, pixel) if c.type == "match" else [],
                              wrong=c.wrong, correct=c.correct, reason=c.reason))
    return GrammarResult(task_summary=res.task_summary, corrections=out, message=res.message)


def pdf_pages(data: bytes) -> list[bytes]:
    """Vẽ từng trang PDF thành ảnh JPEG cạnh dài MAX_SIDE. Mỗi trang chấm như một ảnh riêng (qua prepare_image),
    nên khung lỗi, canvas, cache, lịch sử dùng chung luồng ảnh. Không gửi PDF gốc cho AI."""
    import pypdfium2 as pdfium

    with _pdf_lock:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise ValueError("Không đọc được file PDF (file hỏng hoặc có mật khẩu).") from e
        try:
            n = len(pdf)
            if not n:
                raise ValueError("File PDF không có trang nào.")
            if n > PDF_MAX_PAGES:
                raise ValueError(f"File PDF có {n} trang, tối đa {PDF_MAX_PAGES} trang mỗi file. Hãy tách bớt trang.")
            out = []
            for i in range(n):
                page = pdf[i]
                w, h = page.get_size()   # đơn vị point (1/72 inch)
                im = page.render(scale=MAX_SIDE / max(w, h, 1), may_draw_forms=True).to_pil().convert("RGB")
                page.close()
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=95)   # prepare_image nén lại lần nữa khi chấm
                out.append(buf.getvalue())
            return out
        finally:
            pdf.close()


def prepare_image(data: bytes) -> bytes:
    """Xoay đúng chiều theo EXIF, bỏ alpha, thu nhỏ, xuất JPEG.
    Ảnh này vừa gửi Gemini vừa dùng để vẽ, nên toạ độ khung luôn khớp."""
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception as e:
        raise ValueError("Không đọc được ảnh (hỗ trợ JPG, PNG, WEBP, HEIC; PDF thì kéo thả vào trang để tách từng trang).") from e
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    return _jpeg(im)


def _jpeg(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def straighten(image: bytes, rotate: int | None) -> tuple[bytes, int]:
    """Xoay ảnh cho chữ thẳng trước khi gửi AI. rotate: số độ theo chiều kim đồng hồ do giáo viên chọn, None = tự nhận ra.
    Trả về (ảnh, số độ đã xoay). Ảnh đã xoay cũng là ảnh để vẽ, nên toạ độ khung vẫn khớp."""
    deg = orient.detect(image) if rotate is None else rotate
    return (_jpeg(orient.rotate(Image.open(io.BytesIO(image)), deg)), deg) if deg else (image, 0)


def _box(b: list) -> list[int] | None:
    """Kẹp khung về 0-1000; None nếu không hợp lệ."""
    if len(b) != 4:
        return None
    y0, x0, y1, x1 = (max(0, min(1000, int(v))) for v in b)
    return [y0, x0, y1, x1] if y1 > y0 and x1 > x0 else None


def _norm(s: str) -> str:
    """So sánh chữ học sinh với đáp án: bỏ hoa thường, khoảng trắng, dấu câu."""
    return re.sub(r"[\W_]+", "", (s or "").lower())


def _merge_near(items: list[Correction], width: int, height: int) -> list[Correction]:
    """Gộp các lỗi giống nhau (cùng đáp án) trên CÙNG MỘT DÒNG, vd bài chép từ lặp lại, thành một khung bao hết,
    chỉ ghi đáp án một lần. Khác dòng hoặc cách nhau quá xa thì khoanh riêng từng chỗ."""
    sx, sy = width / 1000, height / 1000
    # Ảnh chụp xoay ngang: chữ chạy dọc, khung cao hơn rộng -> dòng chữ theo trục y
    vertical = sum((c.box_2d[2] - c.box_2d[0]) * sy for c in items) > sum((c.box_2d[3] - c.box_2d[1]) * sx for c in items)

    def span(b: list[int]) -> tuple[float, float, float, float]:
        """(đầu, cuối) dọc theo dòng chữ, (đầu, cuối) theo bề dày dòng, tính bằng pixel."""
        x, y = (b[1] * sx, b[3] * sx), (b[0] * sy, b[2] * sy)
        return (*y, *x) if vertical else (*x, *y)

    def near(a: list[int], b: list[int]) -> bool:
        a0, a1, at0, at1 = span(a)
        b0, b1, bt0, bt1 = span(b)
        overlap = min(at1, bt1) - max(at0, bt0)
        size = min(at1 - at0, bt1 - bt0)  # cỡ chữ
        return overlap >= size * 0.4 and max(a0, b0) - min(a1, b1) <= size * 6

    groups: list[list[Correction]] = []
    for c in items:
        key = _norm(c.correct)
        # wrong rỗng = câu trắc nghiệm bỏ trống: mỗi câu một khung, không gộp dù cùng đáp án (vd 2 câu cùng hàng đều đáp án "B")
        hit = [g for g in groups if g[0].type == "box" == c.type and key and _norm(c.wrong) and _norm(g[0].wrong)
               and _norm(g[0].correct) == key
               and any(near(c.box_2d, o.box_2d) for o in g)]
        if not hit:
            groups.append([c])
            continue
        first = hit[0]
        for g in hit[1:]:  # c nối nhiều nhóm lại với nhau
            first.extend(g)
            groups.remove(g)
        first.append(c)
    out = []
    for g in groups:
        c = g[0]
        if len(g) > 1:
            c.box_2d = [min(o.box_2d[0] for o in g), min(o.box_2d[1] for o in g),
                        max(o.box_2d[2] for o in g), max(o.box_2d[3] for o in g)]
            wrongs = list(dict.fromkeys(o.wrong for o in g))
            c.wrong = " / ".join(wrongs[:3]) + (" ..." if len(wrongs) > 3 else "")
        out.append(c)
    return out


def _clean(result: GrammarResult, size: tuple[int, int] = (1000, 1000)) -> GrammarResult:
    """Bỏ khung lỗi không hợp lệ (kẹp về 0-1000), bỏ "lỗi" mà đáp án giống chữ học sinh,
    gộp lỗi giống nhau trên cùng một dòng. size = (rộng, cao) ảnh để đo khoảng cách."""
    ok = []
    for c in result.corrections:
        box = _box(c.box_2d)
        if not box:
            continue
        c.box_2d = box
        target = _box(c.target_2d or []) if c.type == "match" else None
        if c.type == "match" and not target:
            c.type = "box"  # bài nối mà thiếu toạ độ câu đúng: khoanh như lỗi thường
        c.target_2d = target or []
        if _norm(c.wrong) and _norm(c.wrong) == _norm(c.correct):
            continue  # model "sửa" một từ đã đúng (vd garden -> garden)
        ok.append(c)
    ok = _merge_near(ok, *size)
    result.corrections = ok
    if not ok:  # bài không có lỗi: không cần tóm tắt hay nhận xét (giao diện chỉ hiện ảnh + "Không có lỗi")
        result.task_summary = result.message = ""
    return result


def grade(data: bytes, answer: str = "", provider: str = "gemini", rotate: int | None = None) -> tuple[bytes, GrammarResult, dict]:
    image, deg = straighten(prepare_image(data), rotate)
    result, usage = _grade_image(image, answer, provider)
    return image, result, {**usage, "rotate": deg, "auto_rotated": bool(deg) and rotate is None}


def _grade_image(image: bytes, answer: str, provider: str) -> tuple[GrammarResult, dict]:
    if provider == qwen.PROVIDER:
        if gemini.MOCK:
            return _clean(_mock(image)), gemini.mock_usage({"IMAGE": 1200, "TEXT": 800}, provider)
        parts = [qwen.image_part(image)]
        if answer.strip():
            parts.append(qwen.text_part(prompts.GRAMMAR_ANSWER.format(answer=answer.strip())))
        parts.append(qwen.text_part("Hãy chấm bài làm trong ảnh này."))
        res, usage = qwen.generate_json("grammar", parts, QwenGrammarResult, prompts.GRAMMAR_SYSTEM_QWEN)
        w, h = Image.open(io.BytesIO(image)).size
        return _clean(from_qwen(res, w, h), (w, h)), usage

    if gemini.MOCK:
        return _clean(_mock(image)), gemini.mock_usage({"IMAGE": 1100, "TEXT": 700})

    from google.genai import types

    parts = [types.Part.from_bytes(data=image, mime_type="image/jpeg")]
    if answer.strip():
        parts.append(prompts.GRAMMAR_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy chấm bài làm trong ảnh này.")
    result, usage = gemini.generate_json(parts, GrammarResult, prompts.GRAMMAR_SYSTEM, thinking="low")
    return _clean(result, Image.open(io.BytesIO(image)).size), usage


# ---------- đọc đáp án đầy đủ từ ảnh đã chấm (nút "Lưu vào đáp án") ----------
class AnswerItem(BaseModel):
    section: str
    number: str
    answer: str
    context: str


class AnswerKey(BaseModel):
    title: str
    items: list[AnswerItem]
    skipped: list[str]


def format_answer_key(key: AnswerKey, date: str) -> str:
    """"### Tên bài (ngày)" rồi mỗi câu một dòng; tên phần ("Bài 1:") chỉ ghi khi đổi phần."""
    one = lambda s: " ".join((s or "").split())  # noqa: E731 - bỏ xuống dòng để "###" chỉ có ở dòng tên bài
    lines, section = [f"### {one(key.title).lstrip('# ') or 'Bài tập'} ({date})"], ""
    for it in key.items:
        if not one(it.answer):
            continue
        if one(it.section) != section:
            section = one(it.section)
            if section:
                lines.append(section.rstrip(":") + ":")
        num, ctx = one(it.number).rstrip("."), one(it.context)
        lines.append((f"{num}. " if num else "- ") + one(it.answer) + (f" ({ctx})" if ctx else ""))
    return "\n".join(lines) if len(lines) > 1 else ""


def read_answer_key(image: bytes, corrections: list[dict], answer: str = "") -> tuple[AnswerKey, dict]:
    """image: ảnh JPEG đã lưu; corrections: lỗi đã qua giáo viên duyệt (wrong, correct, on). Luôn dùng Gemini."""
    if gemini.MOCK:
        fixed = [AnswerItem(section="Bài 1", number=str(i + 1), answer=c["correct"], context="")
                 for i, c in enumerate(c for c in corrections if c.get("on", True))]
        ok = AnswerItem(section="Bài 1", number=str(len(fixed) + 1), answer="reads", context="She ... books")
        return AnswerKey(title="Bài giả lập", items=[*fixed, ok], skipped=["Bài 2 câu 3: ảnh mờ"]), \
            gemini.mock_usage({"IMAGE": 1100, "TEXT": 500})

    from google.genai import types

    wrong = [f'- "{c["wrong"]}" -> "{c["correct"]}"' for c in corrections if c.get("on", True)]
    right = [f'- "{c["wrong"]}"' for c in corrections if not c.get("on", True)]
    parts = [types.Part.from_bytes(data=image, mime_type="image/jpeg")]
    if corrections:
        parts.append(prompts.ANSWER_KEY_REVIEW.format(wrong="\n".join(wrong) or "(không có)", right="\n".join(right) or "(không có)"))
    if answer.strip():
        parts.append(prompts.GRAMMAR_ANSWER.format(answer=answer.strip()))
    parts.append("Hãy lập đáp án đầy đủ cho bài tập trong ảnh này.")
    return gemini.generate_json(parts, AnswerKey, prompts.ANSWER_KEY_SYSTEM)


def to_data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def _mock(image: bytes = b"") -> GrammarResult:
    # MOCK: ảnh gần như toàn màu xanh lá -> bài không có lỗi (để test giao diện "Không có lỗi")
    if image:
        r, g, b = Image.open(io.BytesIO(image)).convert("RGB").resize((1, 1)).getpixel((0, 0))
        if g > 180 and r < 90 and b < 90:
            return GrammarResult(task_summary="Bài giả lập không có lỗi", corrections=[], message="Con làm đúng hết.")
        # MOCK: ảnh gần như toàn vàng -> bài nối (1 lỗi nối sai), 3 lỗi giống nhau sát nhau trên một dòng (gộp làm 1),
        # 1 "lỗi" đáp án giống chữ học sinh (bị bỏ)
        if r > 200 and g > 200 and b < 100:
            same = lambda x: Correction(number="", type="box", target_2d=[], box_2d=[100, x, 140, x + 90], wrong="Rgu", correct="Rug",
                                        reason="Sai chính tả")
            return GrammarResult(task_summary="Bài giả lập nối câu", message="Con xem lại phần nối câu nhé.", corrections=[
                same(100), same(220), same(340),
                Correction(number="", type="box", target_2d=[], box_2d=[300, 100, 340, 220], wrong="garden", correct="Garden.",
                           reason="Không phải lỗi"),
                Correction(number="", type="match", box_2d=[600, 80, 640, 380], target_2d=[700, 600, 740, 920],
                           wrong="It's on the mat.", correct="It's on the chair.", reason="Nối sai câu trả lời"),
            ])
        # MOCK: ảnh gần như toàn hồng tím -> trắc nghiệm (type choice: chỉ khung quanh lựa chọn đúng, không chữ): 2 câu bỏ trống
        # cùng hàng cùng đáp án "B" (không gộp), 1 câu chọn sai A -> C, 1 câu các lựa chọn sát nhau (mũi tên chỉ vào lựa chọn đúng)
        if r > 200 and b > 200 and g < 120:
            blank = lambda x: Correction(number="", type="choice", target_2d=[], box_2d=[200, x, 240, x + 60], wrong="", correct="B",
                                         reason="Chưa chọn đáp án")
            return GrammarResult(task_summary="Bài giả lập trắc nghiệm", message="Con nhớ chọn đáp án cho mọi câu nhé.", corrections=[
                blank(150), blank(450),
                Correction(number="4", type="choice", target_2d=[], box_2d=[350, 600, 390, 660], wrong="A", correct="C",
                           reason="Chọn sai đáp án"),
                Correction(number="6", type="arrow", target_2d=[], box_2d=[500, 400, 530, 450], wrong="", correct="an",
                           reason="Chưa chọn, các lựa chọn sát nhau"),
            ])
        # MOCK: ảnh gần như toàn xanh dương nhạt -> 5 lỗi sát nhau hình chữ thập (test mũi tên chỉ lỗi)
        if b > 200 and r < 130 and g < 170 and b - r > 80:
            box = lambda y, x: [y, x, y + 40, x + 80]
            return GrammarResult(task_summary="Bài giả lập lỗi sát nhau", message="Con chú ý chia động từ nhé.", corrections=[
                Correction(number="3", type="box", target_2d=[], box_2d=box(400, 460), wrong="go", correct="goes", reason="Ngôi thứ 3 số ít"),
                Correction(number="1", type="box", target_2d=[], box_2d=box(340, 460), wrong="play", correct="plays", reason="Ngôi thứ 3 số ít"),
                Correction(number="5", type="box", target_2d=[], box_2d=box(460, 460), wrong="have", correct="has", reason="Ngôi thứ 3 số ít"),
                Correction(number="2", type="box", target_2d=[], box_2d=box(400, 350), wrong="do", correct="does", reason="Ngôi thứ 3 số ít"),
                Correction(number="4", type="box", target_2d=[], box_2d=box(400, 570), wrong="watch", correct="watches", reason="Ngôi thứ 3 số ít"),
            ])
    return GrammarResult(
        task_summary="Chia động từ thì hiện tại đơn (bản giả lập)",
        corrections=[
            Correction(number="", type="box", target_2d=[], box_2d=[200, 300, 260, 420], wrong="go", correct="goes", reason="Ngôi thứ 3 số ít thêm -es"),
            Correction(number="", type="box", target_2d=[], box_2d=[480, 150, 540, 230], wrong="a", correct="an", reason="Trước nguyên âm dùng an"),
        ],
        message="Con làm bài rất cẩn thận! Con nhớ với he/she/it thì động từ thêm s/es nhé. Cố lên con!",
    )
