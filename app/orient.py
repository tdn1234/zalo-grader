"""Nhận ra ảnh bài làm bị xoay ngang / ngược (Zalo hay làm mất EXIF) bằng Tesseract, chạy trên máy, không tốn lượt AI.
AI khoanh lỗi rất kém khi chữ chạy dọc (đã thử 26/12/2026: cùng model, xoay thẳng thì khung đúng và tìm đủ lỗi hơn).

Cách làm: đọc thử ảnh ở các chiều, chiều nào ra nhiều từ rõ ràng nhất thì đó là chiều đúng. Không dùng chức năng đoán chiều
có sẵn (--psm 0): thử trên 55 bài thật, nó hay báo ảnh thẳng thành ảnh ngược 180 độ."""
import functools
import io
import logging
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

log = logging.getLogger("orient")
MIN_WORDS = 4      # ít từ hơn thì không đủ căn cứ (vd ảnh toàn chữ viết tay): giữ nguyên
RATIO = 3          # chiều đúng phải ra nhiều từ gấp chừng này lần mọi chiều khác
TIMEOUT = 20       # giây cho mỗi lần đọc
_lock = threading.Lock()   # mỗi lúc chỉ đọc một ảnh, không chiếm hết CPU khi chấm nhiều bài cùng lúc

# số độ cần xoay THEO chiều kim đồng hồ -> phép xoay của Pillow (Pillow đếm ngược chiều kim đồng hồ)
_TRANSPOSE = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def rotate(im: Image.Image, deg: int) -> Image.Image:
    """Xoay theo chiều kim đồng hồ 0/90/180/270 độ."""
    return im.transpose(_TRANSPOSE[deg]) if deg else im


def _count_words(im: Image.Image) -> int:
    buf = io.BytesIO()
    im.save(buf, format="PNG", compress_level=1)
    out = subprocess.run(["tesseract", "-", "-", "-l", "eng", "--psm", "11", "tsv"], input=buf.getvalue(),
                         capture_output=True, timeout=TIMEOUT, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    n = 0
    for line in out.stdout.decode(errors="ignore").splitlines()[1:]:
        f = line.split("\t")
        if len(f) > 11 and float(f[10]) >= 70:
            word = f[11].strip(".,?!:;()")
            n += len(word) >= 3 and word.isalpha()
    return n


def pick(words: dict[int, int]) -> int:
    """words: số độ xoay -> số từ đọc được. Chỉ xoay khi chênh lệch rõ."""
    best = max(words, key=lambda d: (words[d], d == 0))
    others = max((n for d, n in words.items() if d != best), default=0)
    return best if words[best] >= MIN_WORDS and words[best] >= RATIO * others else 0


@functools.lru_cache(maxsize=16)   # tự thử lại khi AI lỗi: không phải đọc lại
def detect(jpeg: bytes) -> int:
    """Số độ cần xoay theo chiều kim đồng hồ để chữ thẳng. 0 nếu đã thẳng, không chắc, hoặc máy không có Tesseract."""
    try:
        color = Image.open(io.BytesIO(jpeg)).convert("RGB")
        words = dict.fromkeys((0, 90, 180, 270), 0)
        with _lock, ThreadPoolExecutor(2) as pool:
            for im in (color.convert("L"), color):   # ảnh ít chữ in: bản đen trắng chưa đủ căn cứ thì đọc thêm bản màu, cộng lại
                for pair in ((0, 180), (90, 270)):   # đa số ảnh đã thẳng: hai lần đọc đầu là đủ
                    for d, n in zip(pair, pool.map(lambda d: _count_words(rotate(im, d)), pair)):
                        words[d] += n
                    if max(words.values()) >= MIN_WORDS * 2:
                        return pick(words)
        return pick(words)
    except FileNotFoundError:
        log.warning("Không có Tesseract, bỏ qua bước tự xoay ảnh")
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        log.warning("Không nhận ra được chiều ảnh: %s", e)
    return 0
