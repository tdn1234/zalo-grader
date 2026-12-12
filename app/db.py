"""SQLite: đáp án theo lớp (lưu lâu dài) + kết quả chấm (cache, tự xoá sau RETENTION_DAYS ngày)."""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DB_PATH = DATA_DIR / "grader.db"
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "30"))
DEFAULT_CLASSES = ["k1.1", "k2.1", "k2.2", "k3.1", "k3.2", "k4.1", "k4.2", "k5", "k6.1", "k6.2", "k7"]
ANSWER_FIELD = {"speaking": "speaking_answer", "grammar": "grammar_answer"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS classes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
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


def update_class(class_id: int, **fields) -> dict | None:
    allowed = {k: v for k, v in fields.items() if k in ("name", "speaking_answer", "grammar_answer") and v is not None}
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
def find_cached(kind: str, file_hash: str, ans_hash: str) -> dict | None:
    with _conn() as con:
        r = con.execute(
            "SELECT * FROM results WHERE kind = ? AND file_hash = ? AND answer_hash = ? AND created_at >= ? "
            "ORDER BY id DESC LIMIT 1",
            (kind, file_hash, ans_hash, _cutoff()),
        ).fetchone()
    return dict(r) if r else None


def save_result(*, kind: str, file_hash: str, answer: str, class_name: str, student: str, filename: str,
                result: dict, usage: dict, image: bytes | None = None) -> dict:
    with _conn() as con:
        cur = con.execute(
            "INSERT INTO results(kind, file_hash, answer_hash, class_name, student, filename, answer, result, "
            "image, usage, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, file_hash, answer_hash(answer), class_name, student.strip(), filename, (answer or "").strip(),
             json.dumps(result, ensure_ascii=False), image, json.dumps(usage), _iso(_now())),
        )
        new_id = cur.lastrowid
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
    sql = "SELECT id, kind, class_name, student, filename, answer != '' AS has_answer, result, created_at " \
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
        out.append(d)
    return out


def purge_expired() -> int:
    with _conn() as con:
        return con.execute("DELETE FROM results WHERE created_at < ?", (_cutoff(),)).rowcount
