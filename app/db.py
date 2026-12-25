"""SQLite: đáp án theo lớp (lưu lâu dài; danh sách lớp + học sinh ở classes_store/JSON) + kết quả chấm (cache, tự xoá sau RETENTION_DAYS ngày)."""
import hashlib
import json
import os
import re
import unicodedata
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import classes_store

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DB_PATH = DATA_DIR / "grader.db"
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "3"))
STATS_DAYS = int(os.getenv("STATS_DAYS", "365"))  # số liệu thống kê (có tên lớp + nickname, không có bài làm) giữ lâu hơn
# Giá tham khảo (USD/1 triệu token) tìm được 12/2026, CẦN KIỂM TRA lại trên trang giá chính thức
DEFAULT_PRICES = [
    # model, provider, input, output, audio, ghi chú
    ("gemini-3.8-flash", "gemini", 0.75, 3.75, 0.75, "Giá khuyến mãi đến 31/12/2026; sau đó khoảng 1,50 / 7,50"),
    ("gemini-3.7-flash", "gemini", 0.75, 3.75, 0.75, "Chưa xác minh, tạm lấy như 3.8-flash"),
    ("gemini-3.6-flash", "gemini", 0.75, 3.75, 0.75, "Chưa xác minh, tạm lấy như 3.8-flash"),
    ("gemini-3.5-flash", "gemini", 0.75, 3.75, 0.75, "Chưa xác minh, tạm lấy như 3.8-flash"),
    ("gemini-2.5-flash", "gemini", 0.30, 2.50, 1.00, "Giá cũ của 2.5 Flash, chưa xác minh lại"),
    ("gemini-3.5-flash-lite", "gemini", 0.10, 0.40, 0.30, "Chưa xác minh, tạm lấy như 2.5-flash-lite"),
    ("gemini-2.5-flash-lite", "gemini", 0.10, 0.40, 0.30, "Giá cũ của 2.5 Flash-Lite, chưa xác minh lại"),
    ("qwen3.8-omni-flash", "alibaba", 0.15, 0.47, 0.15, "Nguồn mâu thuẫn: có nơi ghi audio vào 3,81"),
    ("qwen3-vl-plus", "alibaba", 0.20, 1.60, None, "Singapore, yêu cầu dưới 32K token"),
    ("qwen3-vl-flash", "alibaba", 0.05, 0.40, None, "Singapore, yêu cầu dưới 32K token"),
]
DEFAULT_CLASSES = ["k1.1", "k2.1", "k2.2", "k3.1", "k3.2", "k4.1", "k4.2", "k5", "k6.1", "k6.2", "k7"]
ANSWER_FIELD = {"speaking": "speaking_answer", "grammar": "grammar_answer"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS class_answers (  -- đáp án mới nhất của mỗi lớp (chỉ máy này); lớp + học sinh ở classes_store (JSON)
    name TEXT PRIMARY KEY COLLATE NOCASE,     -- tên lớp
    speaking_answer TEXT NOT NULL DEFAULT '',
    grammar_answer TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,              -- speaking | grammar
    file_hash TEXT NOT NULL,         -- sha256 file gốc
    answer_hash TEXT NOT NULL,       -- sha256 đáp án đã dùng ('' nếu không có)
    class_name TEXT NOT NULL DEFAULT '',
    student TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '', -- bản sao đáp án lúc chấm
    result TEXT NOT NULL,            -- JSON kết quả Gemini
    edits TEXT,                      -- JSON bản sửa của giáo viên
    image BLOB,                      -- JPEG đã chuẩn hoá (chỉ bài ngữ pháp)
    usage TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_results_key ON results(kind, file_hash, answer_hash);
CREATE INDEX IF NOT EXISTS idx_results_created ON results(created_at);
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,              -- đường dẫn tương đối trong thư mục theo dõi (đổi sang da-cham/ khi chấm xong)
    kind TEXT NOT NULL,
    class_name TEXT NOT NULL DEFAULT '',   -- tên thư mục con
    student TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    status TEXT NOT NULL,            -- pending | grading | graded | error | old | skipped | done
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try_at TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    result_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_status ON inbox(status);
CREATE TABLE IF NOT EXISTS grading_stats (   -- số liệu so sánh model, giữ STATS_DAYS ngày (chỉ có tên lớp + nickname, không có bài làm)
    id INTEGER PRIMARY KEY,
    result_id INTEGER,
    created_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    kind TEXT NOT NULL,                           -- speaking | grammar | answer (đọc đáp án từ ảnh để lưu cho lớp)
    latency_ms INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    audio_tokens INTEGER NOT NULL DEFAULT 0,
    n_corrections INTEGER NOT NULL DEFAULT 0,
    n_unchecked INTEGER NOT NULL DEFAULT 0,       -- lỗi giáo viên bỏ chọn (AI đánh dấu nhầm)
    n_answer_changed INTEGER NOT NULL DEFAULT 0,  -- đáp án đỏ giáo viên phải sửa
    message_edited INTEGER NOT NULL DEFAULT 0,
    paid INTEGER NOT NULL DEFAULT 0,             -- 1 = chấm bằng key Gemini trả phí (GEMINI_API_KEY_PAID)
    class_name TEXT,                             -- NULL = số liệu cũ, không rõ lớp; '' = không chọn lớp
    student TEXT,                                -- NULL = không rõ / không tính cho học sinh nào; '' = không tên
    file_hash TEXT                               -- để đếm số bài (chấm lại cùng file vẫn là 1 bài)
);
CREATE INDEX IF NOT EXISTS idx_stats_created ON grading_stats(created_at);
CREATE INDEX IF NOT EXISTS idx_stats_result ON grading_stats(result_id);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prices (           -- USD / 1 triệu token, giáo viên sửa được trên trang thống kê
    model TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    input_per_m REAL NOT NULL,
    output_per_m REAL NOT NULL,                 -- gồm cả token suy nghĩ
    audio_per_m REAL,                           -- NULL = như input_per_m
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_usage (   -- số lần gọi mỗi model theo ngày hạn mức (giờ Thái Bình Dương)
    day TEXT NOT NULL,
    model TEXT NOT NULL,
    ok INTEGER NOT NULL DEFAULT 0,
    fail INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, model)
);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _cutoff() -> str:
    return _iso(_now() - timedelta(days=RETENTION_DAYS))


@contextmanager
def _conn():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:  # commit / rollback
            yield con
    finally:
        con.close()


def init() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _conn() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(results)")}
        if "provider" not in cols:  # DB cũ: thêm cột, kết quả cũ đều do Gemini chấm
            con.execute("ALTER TABLE results ADD COLUMN provider TEXT NOT NULL DEFAULT 'gemini'")
        if "latency_ms" not in cols:
            con.execute("ALTER TABLE results ADD COLUMN latency_ms INTEGER")
        cols = {r[1] for r in con.execute("PRAGMA table_info(grading_stats)")}
        if "paid" not in cols:
            con.execute("ALTER TABLE grading_stats ADD COLUMN paid INTEGER NOT NULL DEFAULT 0")
        if "class_name" not in cols:  # DB cũ: lấy lớp, học sinh từ những bài còn trong lịch sử; không còn thì để NULL
            for c in ("class_name", "student", "file_hash"):
                con.execute(f"ALTER TABLE grading_stats ADD COLUMN {c} TEXT")
            # so cả created_at vì SQLite có thể dùng lại id của kết quả đã xoá
            con.execute("UPDATE grading_stats SET (class_name, student, file_hash) = (SELECT class_name, student, file_hash "
                        "FROM results r WHERE r.id = result_id AND r.created_at = grading_stats.created_at)")
        con.executemany("INSERT OR IGNORE INTO prices(model, provider, input_per_m, output_per_m, audio_per_m, note, "
                        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", [(*p, _iso(_now())) for p in DEFAULT_PRICES])
        _migrate_classes(con)


def _migrate_classes(con) -> None:
    """DB cũ có bảng classes: xuất lớp + học sinh ra JSON (nếu chưa có file), chép đáp án sang class_answers,
    lưu thêm một bản sao đầy đủ trong DATA_DIR, rồi xoá bảng. Chưa có gì cả thì tạo file JSON với các lớp mặc định."""
    has_table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='classes'").fetchone()
    if not has_table:
        if not classes_store.exists():
            classes_store.write_all([{"name": n} for n in DEFAULT_CLASSES])
        return
    rows = [dict(r) for r in con.execute("SELECT * FROM classes")]
    backup = DATA_DIR / f"classes-backup-{_now().strftime('%Y%m%d-%H%M%S')}.json"
    backup.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    if not classes_store.exists():
        classes_store.write_all([{"name": r["name"], "students": r.get("students") or ""} for r in rows]
                                or [{"name": n} for n in DEFAULT_CLASSES])
    con.executemany(
        "INSERT OR IGNORE INTO class_answers(name, speaking_answer, grammar_answer, updated_at) VALUES (?, ?, ?, ?)",
        [(r["name"], r["speaking_answer"], r["grammar_answer"], r["updated_at"]) for r in rows
         if (r["speaking_answer"] or "").strip() or (r["grammar_answer"] or "").strip()])
    con.execute("DROP TABLE classes")


def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def answer_hash(answer: str) -> str:
    answer = (answer or "").strip()
    return sha256(answer) if answer else ""


# ---------- lớp (JSON, classes_store) + đáp án (DB) ----------
# Lớp trả về cho API/service: {"id": tên lớp, "name", "students": "mỗi dòng một tên", "speaking_answer", "grammar_answer", "updated_at"}
def _answers() -> dict[str, dict]:
    with _conn() as con:
        return {r["name"].lower(): dict(r) for r in con.execute("SELECT * FROM class_answers")}


def _merge(c: dict, ans: dict | None) -> dict:
    ans = ans or {}
    return {"id": c["name"], "name": c["name"], "students": "\n".join(c["students"]),
            "speaking_answer": ans.get("speaking_answer", ""), "grammar_answer": ans.get("grammar_answer", ""),
            "updated_at": ans.get("updated_at", "")}


def list_classes() -> list[dict]:
    ans = _answers()
    return [_merge(c, ans.get(c["name"].lower())) for c in classes_store.list_classes()]


def get_class_by_name(name: str) -> dict | None:
    c = classes_store.get(name or "")
    if not c:
        return None
    with _conn() as con:
        r = con.execute("SELECT * FROM class_answers WHERE name = ?", (c["name"],)).fetchone()
    return _merge(c, dict(r) if r else None)


get_class = get_class_by_name   # tên lớp chính là ID


def create_class(name: str) -> dict:
    c = classes_store.create(name)
    return get_class_by_name(c["name"])


def fold(s: str) -> str:
    """Bỏ dấu, chữ thường, gộp khoảng trắng: "Nguyễn  Bảo Anh" -> "nguyen bao anh"."""
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()
    return " ".join(re.sub(r"[\W_]+", " ", s).split())


def match_student(name: str, class_name: str) -> str:
    """Đổi tên lấy từ tên file sang nickname trong danh sách lớp nếu khớp đúng MỘT học sinh khi bỏ dấu:
    "bin" hoặc "bin_nguyen" (từ đầu tiên) -> "Bin"."""
    if not name or not class_name:
        return name
    cls = classes_store.get(class_name)
    if not cls:
        return name
    f = fold(name)
    first = f.split(" ")[0] if f else ""
    hits = [s for s in cls["students"] if fold(s) == f] or [s for s in cls["students"] if fold(s) == first]
    return hits[0] if len(hits) == 1 else name


def update_class(class_name: str, **fields) -> dict | None:
    """Sửa lớp theo tên. name (tên mới) / students -> file JSON; speaking_answer / grammar_answer -> DB."""
    cur = classes_store.get(class_name or "")
    if not cur:
        return None
    if fields.get("students") is not None:
        classes_store.set_students(cur["name"], fields["students"])
    new_name = fields.get("name")
    if new_name is not None and " ".join(new_name.split()) != cur["name"]:
        renamed = classes_store.rename(cur["name"], new_name)
        with _conn() as con:
            con.execute("DELETE FROM class_answers WHERE name = ? AND name != ?", (renamed["name"], cur["name"]))
            con.execute("UPDATE class_answers SET name = ? WHERE name = ?", (renamed["name"], cur["name"]))
            con.execute("UPDATE grading_stats SET class_name = ? WHERE class_name = ? COLLATE NOCASE",
                        (renamed["name"], cur["name"]))
        cur = renamed
    answers = {k: fields[k] for k in ("speaking_answer", "grammar_answer") if fields.get(k) is not None}
    if answers:
        with _conn() as con:
            con.execute("INSERT OR IGNORE INTO class_answers(name, updated_at) VALUES (?, ?)", (cur["name"], _iso(_now())))
            sets = ", ".join(f"{k} = ?" for k in answers)
            con.execute(f"UPDATE class_answers SET {sets}, updated_at = ? WHERE name = ?",
                        (*answers.values(), _iso(_now()), cur["name"]))
    return get_class_by_name(cur["name"])


def append_grammar_answer(class_name: str, text: str) -> dict | None:
    """Thêm đáp án một bài vào CUỐI đáp án ngữ pháp của lớp (không đụng đáp án cũ)."""
    c = classes_store.get(class_name or "")
    if not c:
        return None
    text = (text or "").strip()
    if not text:
        raise ValueError("Đáp án đang trống.")
    with _conn() as con:
        con.execute("INSERT OR IGNORE INTO class_answers(name, updated_at) VALUES (?, ?)", (c["name"], _iso(_now())))
        old = con.execute("SELECT grammar_answer FROM class_answers WHERE name = ?", (c["name"],)).fetchone()[0].rstrip()
        con.execute("UPDATE class_answers SET grammar_answer = ?, updated_at = ? WHERE name = ?",
                    (f"{old}\n\n{text}" if old.strip() else text, _iso(_now()), c["name"]))
    return get_class_by_name(c["name"])


def delete_class(name: str) -> bool:
    if not classes_store.delete(name or ""):
        return False
    with _conn() as con:
        con.execute("DELETE FROM class_answers WHERE name = ?", (name.strip(),))
    return True


# ---------- kết quả chấm ----------
def find_cached(kind: str, file_hash: str, ans_hash: str, provider: str = "gemini") -> dict | None:
    with _conn() as con:
        r = con.execute(
            "SELECT * FROM results WHERE kind = ? AND file_hash = ? AND answer_hash = ? AND provider = ? "
            "AND created_at >= ? ORDER BY id DESC LIMIT 1",
            (kind, file_hash, ans_hash, provider, _cutoff()),
        ).fetchone()
    return dict(r) if r else None


def _insert_stat(con, *, kind: str, usage: dict, provider: str, latency_ms: int, class_name: str, student: str | None,
                 file_hash: str, now: str, result_id: int | None = None, n_corrections: int = 0) -> None:
    mods = usage.get("input_by_modality") or {}
    con.execute(
        "INSERT INTO grading_stats(result_id, created_at, provider, model, kind, latency_ms, input_tokens, output_tokens, "
        "thinking_tokens, audio_tokens, n_corrections, paid, class_name, student, file_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (result_id, now, provider, usage.get("model", ""), kind, latency_ms, usage.get("input", 0), usage.get("output", 0),
         usage.get("thinking", 0), mods.get("AUDIO", 0), n_corrections, 1 if usage.get("paid") else 0,
         class_name, student, file_hash))


def add_answer_stat(*, usage: dict, latency_ms: int, class_name: str, file_hash: str) -> None:
    """Một lượt gọi AI để đọc đáp án từ ảnh: tính cho lớp, không tính cho học sinh nào."""
    with _conn() as con:
        _insert_stat(con, kind="answer", usage=usage, provider="gemini", latency_ms=latency_ms, class_name=class_name,
                     student=None, file_hash=file_hash, now=_iso(_now()))


def save_result(*, kind: str, file_hash: str, answer: str, class_name: str, student: str, filename: str,
                result: dict, usage: dict, image: bytes | None = None, provider: str = "gemini",
                latency_ms: int | None = None) -> dict:
    now = _iso(_now())
    with _conn() as con:
        cur = con.execute(
            "INSERT INTO results(kind, file_hash, answer_hash, class_name, student, filename, answer, result, "
            "image, usage, provider, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, file_hash, answer_hash(answer), class_name, student.strip(), filename, (answer or "").strip(),
             json.dumps(result, ensure_ascii=False), image, json.dumps(usage), provider, latency_ms, now),
        )
        new_id = cur.lastrowid
        if latency_ms is not None:  # số liệu so sánh model (chỉ khi thật sự gọi AI)
            _insert_stat(con, kind=kind, usage=usage, provider=provider, latency_ms=latency_ms, class_name=class_name,
                         student=student.strip(), file_hash=file_hash, now=now, result_id=new_id,
                         n_corrections=len(result.get("corrections", [])))
    return get_result(new_id)


def get_result(result_id: int) -> dict | None:
    with _conn() as con:
        r = con.execute("SELECT * FROM results WHERE id = ?", (result_id,)).fetchone()
    return dict(r) if r else None


def update_result(result_id: int, *, edits: dict | None = None, student: str | None = None,
                  class_name: str | None = None) -> dict | None:
    sets, vals = [], []
    if edits is not None:
        sets.append("edits = ?"); vals.append(json.dumps(edits, ensure_ascii=False))
    if student is not None:
        sets.append("student = ?"); vals.append(student.strip())
    if class_name is not None:
        sets.append("class_name = ?"); vals.append(class_name)
    if sets:
        with _conn() as con:
            con.execute(f"UPDATE results SET {', '.join(sets)} WHERE id = ?", (*vals, result_id))
            _sync_stats_owner(con, result_id, student, class_name)
    return get_result(result_id)


def _sync_stats_owner(con, result_id: int, student: str | None, class_name: str | None) -> None:
    """Sửa tên học sinh / lớp của một bài -> thống kê đổi theo, kể cả các lần "Chấm lại" trước của cùng file đó."""
    s = con.execute("SELECT * FROM grading_stats WHERE result_id = ?", (result_id,)).fetchone()
    if not s or (student is None and class_name is None):
        return
    con.execute("UPDATE grading_stats SET student = ?, class_name = ? WHERE result_id = ? OR "
                "(kind = ? AND file_hash = ? AND student = ? AND class_name = ?)",
                (s["student"] if student is None else student.strip(), s["class_name"] if class_name is None else class_name,
                 result_id, s["kind"], s["file_hash"], s["student"], s["class_name"]))


def _detach_stats(con) -> None:
    """Số liệu của kết quả đã xoá vẫn giữ, nhưng bỏ result_id vì SQLite có thể cấp lại id đó cho bài khác."""
    con.execute("UPDATE grading_stats SET result_id = NULL WHERE result_id IS NOT NULL "
                "AND result_id NOT IN (SELECT id FROM results)")


def delete_result(result_id: int) -> bool:
    with _conn() as con:
        ok = con.execute("DELETE FROM results WHERE id = ?", (result_id,)).rowcount > 0
        _detach_stats(con)
        return ok


def history(kind: str = "", class_name: str = "", q: str = "", limit: int = 200) -> list[dict]:
    sql = "SELECT id, kind, class_name, student, filename, answer != '' AS has_answer, result, usage, provider, " \
          "created_at " \
          "FROM results WHERE created_at >= ?"
    args: list = [_cutoff()]
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    if class_name:
        sql += " AND class_name = ?"; args.append(class_name)
    if q.strip():
        sql += " AND (student LIKE ? OR filename LIKE ?)"; args += [f"%{q.strip()}%"] * 2
    sql += " ORDER BY id DESC LIMIT ?"; args.append(limit)
    with _conn() as con:
        rows = con.execute(sql, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        res = json.loads(d.pop("result"))
        d["summary"] = (res.get("transcript") if d["kind"] == "speaking"
                        else (f"{res.get('task_summary', '')} · {len(res['corrections'])} lỗi" if res.get("corrections") else "✓ Không có lỗi"))
        d["has_answer"] = bool(d["has_answer"])
        usage = json.loads(d.pop("usage") or "{}") or {}
        d["model"], d["paid"] = usage.get("model", ""), bool(usage.get("paid"))
        out.append(d)
    return out


def purge_expired() -> int:
    with _conn() as con:
        stats_cut = _now() - timedelta(days=STATS_DAYS)
        con.execute("DELETE FROM model_usage WHERE day < ?", (stats_cut.strftime("%Y-%m-%d"),))
        con.execute("DELETE FROM grading_stats WHERE created_at < ?", (_iso(stats_cut),))
        # chỉ xoá bản ghi bài đã chấm; bài bỏ qua / file cũ / lỗi (file còn nguyên chỗ) giữ lại để không hiện lại là bài mới
        con.execute("DELETE FROM inbox WHERE created_at < ? AND status IN ('graded', 'done')", (_cutoff(),))
        n = con.execute("DELETE FROM results WHERE created_at < ?", (_cutoff(),)).rowcount
        _detach_stats(con)
    if n:
        vacuum()
    return n


# ---------- dung lượng cache (bảng results) ----------
def _file_bytes() -> int:
    """Kích thước file DB, cộng cả file -wal/-shm của chế độ WAL."""
    return sum(p.stat().st_size for p in (DB_PATH, Path(f"{DB_PATH}-wal"), Path(f"{DB_PATH}-shm")) if p.exists())


def cache_info() -> dict:
    with _conn() as con:
        r = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(COALESCE(length(image), 0)), 0), COALESCE(SUM(length(result) + length(answer) "
            "+ COALESCE(length(edits), 0) + COALESCE(length(usage), 0) + length(filename) + length(student)), 0) FROM results"
        ).fetchone()
    return {"count": r[0], "image_bytes": r[1], "bytes": r[1] + r[2], "file_bytes": _file_bytes(),
            "retention_days": RETENTION_DAYS}


def clear_cache() -> int:
    """Xoá toàn bộ kết quả chấm (cache + lịch sử + ảnh). Giữ đáp án lớp, thống kê (bỏ result_id), hàng chờ thư mục theo dõi.
    Bài thư mục đã chấm (graded) chuyển sang done vì kết quả của nó không còn."""
    with _conn() as con:
        n = con.execute("DELETE FROM results").rowcount
        con.execute("UPDATE inbox SET status = 'done', result_id = NULL WHERE status = 'graded'")
        _detach_stats(con)
    vacuum()
    return n


def vacuum() -> None:
    """SQLite không tự thu nhỏ file sau khi xoá: VACUUM rồi cắt file WAL. Phải chạy ngoài transaction."""
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    try:
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()


# ---------- thư mục theo dõi ----------
INBOX_OPEN = ("pending", "grading", "error", "old", "skipped")  # file còn ở chỗ cũ, chưa chuyển vào da-cham/
INBOX_VISIBLE = ("pending", "grading", "graded", "error", "old")


def inbox_find_open(path: str) -> dict | None:
    q = ",".join("?" * len(INBOX_OPEN))
    with _conn() as con:
        r = con.execute(f"SELECT * FROM inbox WHERE path = ? AND status IN ({q}) ORDER BY id DESC LIMIT 1",
                        (path, *INBOX_OPEN)).fetchone()
    return dict(r) if r else None


def inbox_add(*, path: str, kind: str, class_name: str, student: str, size: int, mtime: float, status: str) -> int:
    now = _iso(_now())
    with _conn() as con:
        return con.execute(
            "INSERT INTO inbox(path, kind, class_name, student, size, mtime, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (path, kind, class_name, student, size, mtime, status, now, now),
        ).lastrowid


def inbox_get(item_id: int) -> dict | None:
    with _conn() as con:
        r = con.execute("SELECT * FROM inbox WHERE id = ?", (item_id,)).fetchone()
    return dict(r) if r else None


def inbox_update(item_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = _iso(_now())
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _conn() as con:
        con.execute(f"UPDATE inbox SET {sets} WHERE id = ?", (*fields.values(), item_id))


def inbox_delete(item_id: int) -> None:
    with _conn() as con:
        con.execute("DELETE FROM inbox WHERE id = ?", (item_id,))


def inbox_list(statuses: tuple[str, ...] = INBOX_VISIBLE) -> list[dict]:
    q = ",".join("?" * len(statuses))
    with _conn() as con:
        rows = con.execute(f"SELECT * FROM inbox WHERE status IN ({q}) ORDER BY id", statuses).fetchall()
    return [dict(r) for r in rows]


def inbox_due(now_iso: str | None = None) -> list[dict]:
    """Các bài đang chờ chấm và đã đến lượt (next_try_at đã qua)."""
    now_iso = now_iso or _iso(_now())
    with _conn() as con:
        rows = con.execute("SELECT * FROM inbox WHERE status = 'pending' AND next_try_at <= ? ORDER BY id",
                           (now_iso,)).fetchall()
    return [dict(r) for r in rows]


def inbox_reset_grading() -> None:
    """Khi khởi động: bài đang chấm dở (app bị tắt giữa chừng) quay lại hàng chờ."""
    with _conn() as con:
        con.execute("UPDATE inbox SET status = 'pending' WHERE status = 'grading'")


def model_usage_add(day: str, model: str, ok: bool) -> None:
    col = "ok" if ok else "fail"
    with _conn() as con:
        con.execute(f"INSERT INTO model_usage(day, model, {col}) VALUES (?, ?, 1) "
                    f"ON CONFLICT(day, model) DO UPDATE SET {col} = {col} + 1", (day, model))


def model_usage_get(day: str) -> dict[str, dict]:
    with _conn() as con:
        rows = con.execute("SELECT model, ok, fail FROM model_usage WHERE day = ?", (day,)).fetchall()
    return {r["model"]: {"ok": r["ok"], "fail": r["fail"]} for r in rows}


# ---------- thống kê + bảng giá ----------
def stats_set_edits(result_id: int, n_unchecked: int, n_answer_changed: int, message_edited: bool) -> None:
    with _conn() as con:
        con.execute("UPDATE grading_stats SET n_unchecked = ?, n_answer_changed = ?, message_edited = ? "
                    "WHERE result_id = ?", (n_unchecked, n_answer_changed, int(message_edited), result_id))


def stats_rows(since_iso: str, kind: str = "", until_iso: str = "") -> list[dict]:
    sql, args = "SELECT * FROM grading_stats WHERE created_at >= ?", [since_iso]
    if until_iso:
        sql += " AND created_at < ?"; args.append(until_iso)
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    with _conn() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def get_setting(key: str, default: str = "") -> str:
    with _conn() as con:
        r = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(key: str, value: str) -> None:
    with _conn() as con:
        con.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value))


def model_usage_since(day: str, until: str = "9999") -> dict[str, dict]:
    with _conn() as con:
        rows = con.execute("SELECT model, SUM(ok) AS ok, SUM(fail) AS fail FROM model_usage WHERE day >= ? "
                           "AND day < ? GROUP BY model", (day, until)).fetchall()
    return {r["model"]: {"ok": r["ok"], "fail": r["fail"]} for r in rows}


def list_prices() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM prices ORDER BY provider, model").fetchall()]


def upsert_price(model: str, provider: str, input_per_m: float, output_per_m: float, audio_per_m: float | None,
                 note: str) -> dict:
    with _conn() as con:
        con.execute(
            "INSERT INTO prices(model, provider, input_per_m, output_per_m, audio_per_m, note, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(model) DO UPDATE SET provider = excluded.provider, "
            "input_per_m = excluded.input_per_m, output_per_m = excluded.output_per_m, "
            "audio_per_m = excluded.audio_per_m, note = excluded.note, updated_at = excluded.updated_at",
            (model.strip(), provider, input_per_m, output_per_m, audio_per_m, note.strip(), _iso(_now())))
        return dict(con.execute("SELECT * FROM prices WHERE model = ?", (model.strip(),)).fetchone())


def iso_at(epoch: float) -> str:
    return _iso(datetime.fromtimestamp(epoch, timezone.utc))


def iso_after(minutes: float) -> str:
    return _iso(_now() + timedelta(minutes=minutes))
