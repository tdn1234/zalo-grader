"""SQLite: đáp án theo lớp (lưu lâu dài) + kết quả chấm (cache, tự xoá sau RETENTION_DAYS ngày)."""
import hashlib
import json
import os
import re
import unicodedata
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DB_PATH = DATA_DIR / "grader.db"
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "30"))
STATS_DAYS = int(os.getenv("STATS_DAYS", "365"))  # số liệu thống kê (không có dữ liệu học sinh) giữ lâu hơn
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
CREATE TABLE IF NOT EXISTS classes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    speaking_answer TEXT NOT NULL DEFAULT '',
    grammar_answer TEXT NOT NULL DEFAULT '',
    students TEXT NOT NULL DEFAULT '',       -- danh sách học sinh, mỗi dòng một tên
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
CREATE TABLE IF NOT EXISTS grading_stats (   -- số liệu so sánh model, giữ STATS_DAYS ngày, KHÔNG có dữ liệu học sinh
    id INTEGER PRIMARY KEY,
    result_id INTEGER,
    created_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    kind TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    audio_tokens INTEGER NOT NULL DEFAULT 0,
    n_corrections INTEGER NOT NULL DEFAULT 0,
    n_unchecked INTEGER NOT NULL DEFAULT 0,       -- lỗi giáo viên bỏ chọn (AI đánh dấu nhầm)
    n_answer_changed INTEGER NOT NULL DEFAULT 0,  -- đáp án đỏ giáo viên phải sửa
    message_edited INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_stats_created ON grading_stats(created_at);
CREATE INDEX IF NOT EXISTS idx_stats_result ON grading_stats(result_id);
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
        if "students" not in {r[1] for r in con.execute("PRAGMA table_info(classes)")}:
            con.execute("ALTER TABLE classes ADD COLUMN students TEXT NOT NULL DEFAULT ''")
        con.executemany("INSERT OR IGNORE INTO prices(model, provider, input_per_m, output_per_m, audio_per_m, note, "
                        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", [(*p, _iso(_now())) for p in DEFAULT_PRICES])
        if con.execute("SELECT COUNT(*) FROM classes").fetchone()[0] == 0:
            con.executemany("INSERT INTO classes(name, updated_at) VALUES (?, ?)",
                            [(n, _iso(_now())) for n in DEFAULT_CLASSES])


def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def answer_hash(answer: str) -> str:
    answer = (answer or "").strip()
    return sha256(answer) if answer else ""


# ---------- lớp + đáp án ----------
def list_classes() -> list[dict]:
    with _conn() as con:
        rows = con.execute("SELECT * FROM classes").fetchall()
    # sắp xếp tự nhiên: k2.1 < k10
    def key(r):
        return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", r["name"].lower())]
    return [dict(r) for r in sorted(rows, key=key)]


def get_class_by_name(name: str) -> dict | None:
    with _conn() as con:
        r = con.execute("SELECT * FROM classes WHERE lower(name) = lower(?)", (name.strip(),)).fetchone()
    return dict(r) if r else None


def get_class(class_id: int) -> dict | None:
    with _conn() as con:
        r = con.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    return dict(r) if r else None


def create_class(name: str) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Tên lớp không được để trống.")
    try:
        with _conn() as con:
            cur = con.execute("INSERT INTO classes(name, updated_at) VALUES (?, ?)", (name, _iso(_now())))
            new_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise ValueError(f"Lớp {name} đã tồn tại.")
    return get_class(new_id)


def fold(s: str) -> str:
    """Bỏ dấu, chữ thường, gộp khoảng trắng: "Nguyễn  Bảo Anh" -> "nguyen bao anh"."""
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()
    return " ".join(re.sub(r"[\W_]+", " ", s).split())


def normalize_students(text: str) -> str:
    """Mỗi dòng một tên: bỏ dòng trống, khoảng trắng thừa, tên trùng (không phân biệt hoa thường)."""
    out, seen = [], set()
    for line in (text or "").splitlines():
        name = " ".join(line.split())
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return "\n".join(out)


def match_student(name: str, class_name: str) -> str:
    """Đổi tên lấy từ tên file ("bao_anh" -> "Bảo Anh") nếu khớp đúng MỘT học sinh của lớp khi bỏ dấu."""
    if not name or not class_name:
        return name
    cls = get_class_by_name(class_name)
    if not cls:
        return name
    hits = [s for s in cls.get("students", "").splitlines() if s and fold(s) == fold(name)]
    return hits[0] if len(hits) == 1 else name


def update_class(class_id: int, **fields) -> dict | None:
    allowed = {k: v for k, v in fields.items()
               if k in ("name", "speaking_answer", "grammar_answer", "students") and v is not None}
    if "students" in allowed:
        allowed["students"] = normalize_students(allowed["students"])
    if "name" in allowed:
        allowed["name"] = allowed["name"].strip()
        if not allowed["name"]:
            raise ValueError("Tên lớp không được để trống.")
    if allowed:
        sets = ", ".join(f"{k} = ?" for k in allowed)
        try:
            with _conn() as con:
                con.execute(f"UPDATE classes SET {sets}, updated_at = ? WHERE id = ?",
                            (*allowed.values(), _iso(_now()), class_id))
        except sqlite3.IntegrityError:
            raise ValueError(f"Lớp {allowed['name']} đã tồn tại.")
    return get_class(class_id)


def delete_class(class_id: int) -> bool:
    with _conn() as con:
        return con.execute("DELETE FROM classes WHERE id = ?", (class_id,)).rowcount > 0


# ---------- kết quả chấm ----------
def find_cached(kind: str, file_hash: str, ans_hash: str, provider: str = "gemini") -> dict | None:
    with _conn() as con:
        r = con.execute(
            "SELECT * FROM results WHERE kind = ? AND file_hash = ? AND answer_hash = ? AND provider = ? "
            "AND created_at >= ? ORDER BY id DESC LIMIT 1",
            (kind, file_hash, ans_hash, provider, _cutoff()),
        ).fetchone()
    return dict(r) if r else None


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
            mods = usage.get("input_by_modality") or {}
            con.execute(
                "INSERT INTO grading_stats(result_id, created_at, provider, model, kind, latency_ms, input_tokens, "
                "output_tokens, thinking_tokens, audio_tokens, n_corrections) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id, now, provider, usage.get("model", ""), kind, latency_ms, usage.get("input", 0),
                 usage.get("output", 0), usage.get("thinking", 0), mods.get("AUDIO", 0),
                 len(result.get("corrections", []))),
            )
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
    return get_result(result_id)


def delete_result(result_id: int) -> bool:
    with _conn() as con:
        return con.execute("DELETE FROM results WHERE id = ?", (result_id,)).rowcount > 0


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
                        else f"{res.get('task_summary', '')} · {len(res.get('corrections', []))} lỗi")
        d["has_answer"] = bool(d["has_answer"])
        d["model"] = (json.loads(d.pop("usage") or "{}") or {}).get("model", "")
        out.append(d)
    return out


def purge_expired() -> int:
    with _conn() as con:
        stats_cut = _now() - timedelta(days=STATS_DAYS)
        con.execute("DELETE FROM model_usage WHERE day < ?", (stats_cut.strftime("%Y-%m-%d"),))
        con.execute("DELETE FROM grading_stats WHERE created_at < ?", (_iso(stats_cut),))
        con.execute("DELETE FROM inbox WHERE created_at < ? AND status != 'grading'", (_cutoff(),))
        return con.execute("DELETE FROM results WHERE created_at < ?", (_cutoff(),)).rowcount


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


def stats_rows(since_iso: str, kind: str = "") -> list[dict]:
    sql, args = "SELECT * FROM grading_stats WHERE created_at >= ?", [since_iso]
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    with _conn() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def model_usage_since(day: str) -> dict[str, dict]:
    with _conn() as con:
        rows = con.execute("SELECT model, SUM(ok) AS ok, SUM(fail) AS fail FROM model_usage WHERE day >= ? "
                           "GROUP BY model", (day,)).fetchall()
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
