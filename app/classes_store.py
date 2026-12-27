"""Danh sách lớp + học sinh trong file JSON, quản lý bằng git để dùng chung giữa nhiều máy.

- Tên lớp là ID (không phân biệt hoa thường). Không lưu đáp án ở đây (đáp án ở DB, bảng class_answers).
- Học sinh lưu bằng nickname: mỗi dòng chỉ giữ TỪ ĐẦU TIÊN ("Bin Nguyễn" -> "Bin"), không có tên trùng trong một lớp.
- Lớp online có thêm "type": "online" (tab Online trên giao diện), lớp offline không ghi gì. 
  Tên lưu trong file luôn khác nhau vì là ID; hai tab muốn cùng tên thì lớp online lưu thêm đuôi: "k6.1 (online)",
  tab Online vẫn hiện "k6.1" (label()).
- Mỗi lần đọc đều so mtime/kích thước file: file đổi (git pull, sửa tay) thì nạp lại toàn bộ, thay hẳn dữ liệu cũ.
- Ghi file tạm rồi đổi tên (không bao giờ để file ghi dở), sắp xếp lớp tự nhiên để diff git gọn.
"""
import json
import os
import re
import tempfile
import threading
from pathlib import Path

CLASSES_FILE = Path(os.getenv("CLASSES_FILE") or Path(__file__).resolve().parent.parent / "lop-hoc" / "classes.json")
VERSION = 1
OFFLINE, ONLINE = "offline", "online"
ONLINE_SUFFIX = " (online)"

_lock = threading.RLock()
_cache: dict = {"sig": None, "path": None, "classes": []}


class ClassesFileError(ValueError):
    """File JSON hỏng (ví dụ còn dấu xung đột git): không đọc được, không cho ghi đè."""


def natural_key(name: str) -> list:
    """k2.1 < k10"""
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]


def _clean_word(line: str) -> str:
    """"1. Bin Nguyễn" -> "Bin": bỏ số thứ tự / gạch đầu dòng, lấy từ đầu tiên, bỏ dấu câu dính ở hai đầu."""
    line = re.sub(r"^\s*(?:\d+[.)]|[-•*+])\s+", "", line)
    words = line.split()
    return re.sub(r"^[\W_]+|[\W_]+$", "", words[0]) if words else ""


def normalize_students(students: str | list[str], strict: bool = True) -> list[str]:
    """Mỗi dòng một học sinh -> chỉ giữ từ đầu tiên (nickname), bỏ dòng trống, số thứ tự "1." / gạch đầu dòng.
    Trùng tên (không phân biệt hoa thường) -> ValueError khi strict, còn không thì giữ tên đầu tiên."""
    lines = students.splitlines() if isinstance(students, str) else list(students)
    out, seen = [], {}
    for line in lines:
        name = _clean_word(str(line))
        if not name:
            continue
        key = name.lower()
        if key in seen:
            if strict and seen[key] != " ".join(str(line).split()).lower():
                raise ValueError(f'Trùng tên học sinh "{name}" (chỉ lưu từ đầu tiên của mỗi dòng). Sửa lại cho khác nhau, ví dụ "{name}2".')
            continue
        seen[key] = " ".join(str(line).split()).lower()
        out.append(name)
    return out


def check_class_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Tên lớp không được để trống.")
    if re.search(r'[\\/:*?"<>|]', name) or name.startswith("."):
        raise ValueError('Tên lớp không được chứa \\ / : * ? " < > | hoặc bắt đầu bằng dấu chấm (tên lớp cũng là tên thư mục).')
    return name


def _sig(path: Path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _parse(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ClassesFileError(f"File {CLASSES_FILE.name} không phải JSON hợp lệ (dòng {e.lineno}): {e.msg}. "
                               "Nếu vừa git pull bị xung đột, hãy sửa file rồi tải lại trang.")
    items = data.get("classes") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ClassesFileError(f'File {CLASSES_FILE.name} phải có dạng {{"classes": [...]}}.')
    out, seen = [], set()
    for it in items:
        if isinstance(it, str):
            it = {"name": it}
        if not isinstance(it, dict) or not str(it.get("name", "")).strip():
            raise ClassesFileError(f"File {CLASSES_FILE.name}: mỗi lớp cần có \"name\".")
        name = " ".join(str(it["name"]).split())
        if name.lower() in seen:
            raise ClassesFileError(f"File {CLASSES_FILE.name}: lớp {name} bị lặp.")
        seen.add(name.lower())
        st = it.get("students") or []
        st = st.splitlines() if isinstance(st, str) else [str(s) for s in st]
        out.append({"name": name, "type": ONLINE if it.get("type") == ONLINE else OFFLINE,
                    "students": [" ".join(s.split()) for s in st if s.strip()]})
    return sorted(out, key=lambda c: natural_key(c["name"]))


def exists() -> bool:
    return CLASSES_FILE.is_file()


def _load() -> list[dict]:
    """Danh sách lớp hiện tại (đọc lại nếu file đổi). File chưa có -> danh sách rỗng."""
    with _lock:
        sig = _sig(CLASSES_FILE)
        if sig is None:
            _cache.update(sig=None, path=CLASSES_FILE, classes=[])
        elif sig != _cache["sig"] or _cache["path"] != CLASSES_FILE:
            classes = _parse(CLASSES_FILE.read_text(encoding="utf-8-sig"))
            _cache.update(sig=sig, path=CLASSES_FILE, classes=classes)
        return _cache["classes"]


def _write(classes: list[dict]) -> None:
    classes = sorted(classes, key=lambda c: natural_key(c["name"]))
    data = {"version": VERSION, "classes": [
        {"name": c["name"], **({"type": ONLINE} if c["type"] == ONLINE else {}), "students": list(c["students"])} for c in classes]}
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    folder = CLASSES_FILE.parent
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".classes-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            # Container chạy bằng root: trả file về chủ của thư mục để git trên máy vẫn sửa/commit được
            try:
                st = folder.stat()
                os.chown(tmp, st.st_uid, st.st_gid)
            except OSError:
                pass
        os.replace(tmp, CLASSES_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _cache.update(sig=_sig(CLASSES_FILE), path=CLASSES_FILE, classes=classes)


def _copy(c: dict) -> dict:
    return {"name": c["name"], "type": c["type"], "students": list(c["students"])}


def _strip_suffix(name: str) -> str:
    return re.sub(r"\s*\(online\)$", "", name, flags=re.IGNORECASE) or name


def label(c: dict) -> str:
    """Tên hiện trong tab của lớp: lớp online bỏ đuôi "(online)"."""
    return _strip_suffix(c["name"]) if c["type"] == ONLINE else c["name"]


def _resolve(name: str, type: str, others: list[dict]) -> str:
    """Tên sẽ lưu cho lớp mới / lớp đổi tên. Trùng tên trong cùng một tab -> ValueError.
    Lớp online trùng tên lớp offline -> thêm đuôi "(online)"."""
    name = check_class_name(name)
    if type == OFFLINE and _strip_suffix(name) != name:
        raise ValueError('Đuôi "(online)" chỉ dùng cho lớp ở tab Online. Hãy đặt tên khác.')
    shown = label({"name": name, "type": type})
    same = next((c for c in others if c["type"] == type and label(c).lower() == shown.lower()), None)
    if same:
        raise ValueError(f"Lớp {label(same)} đã có ở tab {'Online' if type == ONLINE else 'Offline'}. Hãy đặt tên khác.")
    if any(c["name"].lower() == name.lower() for c in others):
        name = shown + ONLINE_SUFFIX
    return name


def online_blocking(name: str) -> dict | None:
    """Lớp online đang giữ đúng tên này: phải đổi sang tên có đuôi trước khi tạo lớp offline cùng tên."""
    c = get(check_class_name(name))
    return c if c and c["type"] == ONLINE else None


def list_classes() -> list[dict]:
    return [_copy(c) for c in _load()]


def online_names() -> list[str]:
    return [c["name"] for c in _load() if c["type"] == ONLINE]


def get(name: str) -> dict | None:
    key = " ".join((name or "").split()).lower()
    return next((_copy(c) for c in _load() if c["name"].lower() == key), None)


def write_all(classes: list[dict]) -> None:
    """Ghi đè toàn bộ (dùng khi chuyển dữ liệu từ DB cũ hoặc tạo file lần đầu)."""
    with _lock:
        _write([{"name": check_class_name(c["name"]), "type": c.get("type") or OFFLINE, "students": normalize_students(c.get("students") or [], strict=False)}
                for c in classes])


def create(name: str, type: str = OFFLINE) -> dict:
    if type not in (OFFLINE, ONLINE):
        raise ValueError("Loại lớp không hợp lệ.")
    with _lock:
        classes = _load()
        name = _resolve(name, type, classes)
        _write([*classes, {"name": name, "type": type, "students": []}])
    return get(name)


def rename(old: str, new: str) -> dict:
    with _lock:
        classes = [_copy(c) for c in _load()]
        cur = next((c for c in classes if c["name"].lower() == old.strip().lower()), None)
        if cur is None:
            raise KeyError(old)
        new = cur["name"] = _resolve(new, cur["type"], [c for c in classes if c is not cur])
        _write(classes)
    return get(new)


def set_students(name: str, students: str | list[str]) -> dict:
    names = normalize_students(students)
    with _lock:
        classes = [_copy(c) for c in _load()]
        cur = next((c for c in classes if c["name"].lower() == name.strip().lower()), None)
        if cur is None:
            raise KeyError(name)
        cur["students"] = names
        _write(classes)
    return get(cur["name"])


def delete(name: str) -> bool:
    with _lock:
        classes = _load()
        rest = [c for c in classes if c["name"].lower() != name.strip().lower()]
        if len(rest) == len(classes):
            return False
        _write(rest)
    return True
