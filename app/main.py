import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, gemini, grammar, speaking

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "100"))
# Gói Gemini miễn phí giới hạn số request/phút: xử lý tối đa N bài cùng lúc
_sem = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENCY", "2")))

db.init()


async def _purge_loop():
    """Xoá kết quả chấm quá RETENTION_DAYS ngày: lúc khởi động và mỗi ngày một lần."""
    while True:
        try:
            n = await run_in_threadpool(db.purge_expired)
            if n:
                log.info("Đã xoá %d kết quả chấm cũ hơn %d ngày", n, db.RETENTION_DAYS)
        except Exception:
            log.exception("Lỗi khi xoá kết quả cũ")
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(_purge_loop())
    yield
    task.cancel()


app = FastAPI(title="Chấm bài tiếng Anh", lifespan=lifespan)


async def _read(file: UploadFile) -> bytes:
    data = await file.read()
    if not data:
        raise HTTPException(400, "File rỗng.")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File lớn hơn {MAX_UPLOAD_MB}MB.")
    return data


async def _run(fn, *args):
    async with _sem:
        try:
            return await run_in_threadpool(fn, *args)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except gemini.GeminiError as e:
            raise HTTPException(502, str(e))


def _bad_request(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _response(row: dict, cached: bool) -> dict:
    """Chuyển một dòng results thành JSON cho frontend."""
    out = {
        **json.loads(row["result"]),
        "id": row["id"],
        "kind": row["kind"],
        "cached": cached,
        "created_at": row["created_at"],
        "class_name": row["class_name"],
        "student": row["student"],
        "filename": row["filename"],
        "answer": row["answer"],
        "edits": json.loads(row["edits"]) if row["edits"] else None,
        "usage": json.loads(row["usage"]) if row["usage"] else {},
    }
    if row["image"]:
        out["image"] = grammar.to_data_url(row["image"])
    return out


@app.get("/api/health")
def health():
    return {"ok": True, "model": gemini.MODEL, "mock": gemini.MOCK, "retention_days": db.RETENTION_DAYS}


# ---------- lớp + đáp án ----------
class ClassIn(BaseModel):
    name: str | None = None
    speaking_answer: str | None = None
    grammar_answer: str | None = None


@app.get("/api/classes")
def list_classes():
    return db.list_classes()


@app.post("/api/classes")
def create_class(body: ClassIn):
    return _bad_request(db.create_class, body.name or "")


@app.put("/api/classes/{class_id}")
def update_class(class_id: int, body: ClassIn):
    cls = _bad_request(db.update_class, class_id, **body.model_dump())
    if not cls:
        raise HTTPException(404, "Không tìm thấy lớp.")
    return cls


@app.delete("/api/classes/{class_id}")
def delete_class(class_id: int):
    if not db.delete_class(class_id):
        raise HTTPException(404, "Không tìm thấy lớp.")
    return {"ok": True}


# ---------- chấm bài ----------
async def _grade(kind: str, file: UploadFile, class_id: str, student: str, force: bool) -> dict:
    data = await _read(file)
    cls = db.get_class(int(class_id)) if class_id.strip().isdigit() else None
    answer = cls[db.ANSWER_FIELD[kind]].strip() if cls else ""
    class_name = cls["name"] if cls else ""
    file_hash = db.sha256(data)

    if not force:
        row = db.find_cached(kind, file_hash, db.answer_hash(answer))
        if row:
            changes = {"class_name": class_name}
            if student.strip():
                changes["student"] = student
            return _response(db.update_result(row["id"], **changes), cached=True)

    filename = file.filename or ("video.mp4" if kind == "speaking" else "anh.jpg")
    image = None
    if kind == "speaking":
        result, usage = await _run(speaking.grade, data, filename, answer)
    else:
        image, result, usage = await _run(grammar.grade, data, answer)
    row = db.save_result(kind=kind, file_hash=file_hash, answer=answer, class_name=class_name, student=student,
                         filename=filename, result=result.model_dump(), usage=usage, image=image)
    return _response(row, cached=False)


@app.post("/api/speaking")
async def grade_speaking(file: UploadFile = File(...), class_id: str = Form(""), student: str = Form(""),
                         force: bool = Form(False)):
    return await _grade("speaking", file, class_id, student, force)


@app.post("/api/grammar")
async def grade_grammar(file: UploadFile = File(...), class_id: str = Form(""), student: str = Form(""),
                        force: bool = Form(False)):
    return await _grade("grammar", file, class_id, student, force)


# ---------- lịch sử ----------
class ResultIn(BaseModel):
    edits: dict | None = None
    student: str | None = None


@app.get("/api/history")
def history(kind: str = "", class_name: str = "", q: str = "", limit: int = 200):
    return db.history(kind, class_name, q, min(max(limit, 1), 1000))


@app.get("/api/results/{result_id}")
def get_result(result_id: int):
    row = db.get_result(result_id)
    if not row:
        raise HTTPException(404, "Không tìm thấy kết quả (có thể đã quá hạn lưu).")
    return _response(row, cached=True)


@app.put("/api/results/{result_id}")
def update_result(result_id: int, body: ResultIn):
    if not db.get_result(result_id):
        raise HTTPException(404, "Không tìm thấy kết quả.")
    db.update_result(result_id, edits=body.edits, student=body.student)
    return {"ok": True}


@app.delete("/api/results/{result_id}")
def delete_result(result_id: int):
    if not db.delete_result(result_id):
        raise HTTPException(404, "Không tìm thấy kết quả.")
    return {"ok": True}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
