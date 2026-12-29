import asyncio
import base64
import json
import logging
import os
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, drive_sync, gemini, grammar, lesson, progress, qwen, service, stats, watcher

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "100"))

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
    db.inbox_reset_grading()  # bài đang chấm dở lúc app bị tắt -> quay lại hàng chờ
    db.ai_calls_interrupted()
    gemini.load_state()       # nhớ lại model đã hết lượt hôm nay
    tasks = [asyncio.create_task(_purge_loop()), asyncio.create_task(drive_sync.run_loop())]
    yield
    for t in tasks:
        t.cancel()
    watcher.stop()


app = FastAPI(title="Chấm bài tiếng Anh", lifespan=lifespan)


async def _read(file: UploadFile) -> bytes:
    data = await file.read()
    if not data:
        raise HTTPException(400, "File rỗng.")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File lớn hơn {MAX_UPLOAD_MB}MB.")
    return data


def _bad_request(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as e:
        raise HTTPException(400, str(e))


RETRY_SOON = 120  # giây: có lượt lại trong khoảng này thì trang web được tự thử lại


@app.exception_handler(gemini.GeminiError)
async def _ai_error(_request, e: gemini.GeminiError):
    """Lỗi AI -> 502. retryable: lỗi tạm thời, trang web tự thử lại (hết lượt cả ngày hay sai API key thì không)."""
    soon = e.retry_at is None or e.retry_at - time.time() <= RETRY_SOON
    return JSONResponse({"detail": str(e), "retryable": e.retryable and soon}, 502)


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
        "provider": row.get("provider") or "gemini",
        "latency_ms": row.get("latency_ms"),   # không tính lúc chờ đến lượt; None = bài cũ
    }
    out["paid"] = service.is_paid(out["provider"], out["usage"])
    out["cost"] = stats.usage_cost(out["usage"])
    if row["image"]:
        out["image"] = grammar.to_data_url(row["image"])
    return out


ROOT = Path(__file__).resolve().parent.parent   # Docker: /srv (Dockerfile chép VERSION, RELEASE_NOTES.md vào đây)


def _root_text(name: str, default: str = "") -> str:
    try:
        return (ROOT / name).read_text(encoding="utf-8").strip()
    except OSError:
        return default


@app.get("/api/version")
def version():
    return {"version": _root_text("VERSION", "dev"), "notes": _root_text("RELEASE_NOTES.md")}


@app.get("/api/health")
def health():
    return {"ok": True, "model": gemini.MODEL, "models": gemini.MODELS, "mock": gemini.MOCK,
            "retention_days": db.RETENTION_DAYS, "provider": service.get_provider()}


# ---------- chọn AI ----------
class ProviderIn(BaseModel):
    provider: str


@app.get("/api/providers")
def providers():
    return {"current": service.get_choice(), "providers": service.providers()}


@app.put("/api/settings/provider")
def set_provider(body: ProviderIn):
    return {"current": _bad_request(service.set_provider, body.provider), "providers": service.providers()}


def _iso(epoch: float | None) -> str | None:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if epoch else None


@app.get("/api/models")
def models(provider: str = ""):
    """Trạng thái model của AI đang chọn: sẵn sàng / hết lượt đến mấy giờ / không dùng được, số lần gọi hôm nay."""
    mix = not provider and service.get_choice() == service.MIX
    provider = provider or service.get_provider()
    s = qwen.models_status() if provider == qwen.PROVIDER else gemini.models_status()
    # lựa chọn "Video: Alibaba · Ảnh: Gemini": kèm thêm model Qwen chấm video
    s["video_models"] = [m for m in qwen.models_status()["models"] if m["kind"] == "speaking"] if mix else []
    for m in s["models"] + s["video_models"] + (s.get("paid") or {}).get("models", []):
        m["until"] = _iso(m["until"])
    s["reset_at"] = _iso(s.get("reset_at"))
    s["provider"] = provider
    return s


@app.get("/api/logs")
def ai_logs(status: str = "", model: str = "", q: str = "", before: int = 0, limit: int = 50):
    """Log từng lần gọi AI, mới nhất trước. running: request đang chờ AI (chỉ ở trang đầu); next: truyền vào before để tải tiếp, None = hết."""
    limit = min(max(limit, 1), 200)
    rows = db.ai_calls(status, model, q, before, limit + 1) if status != "running" else []
    more, rows = len(rows) > limit, rows[:limit]
    running = db.ai_calls("running", model, q, limit=200) if not before and status in ("", "running") else []
    prices, rate = {p["model"]: p for p in db.list_prices()}, stats.usd_vnd()
    for r in rows + running:
        r["paid"] = service.is_paid(r["provider"], r)
        usd = stats.cost_usd(r, prices.get(r["model"])) if r["input_tokens"] is not None else None
        r["vnd"] = usd * rate if usd is not None else None   # giá nếu trả phí; miễn phí thì trang tự ghi 0 đ
    for r in running:
        r["ms"] = max(0, int((time.time() - datetime.fromisoformat(r["started_at"]).timestamp()) * 1000))
    return {"rows": rows, "running": running, "next": rows[-1]["id"] if more else None,
            "models": db.ai_call_models(), "days": db.AI_LOG_DAYS}


# ---------- đồng bộ Google Drive ----------
@app.get("/api/sync")
def sync_status():
    return drive_sync.status()


@app.post("/api/sync")
def sync_now():
    """Đồng bộ ngay cả hai chiều. Lỗi nằm trong trường error của trạng thái trả về."""
    if not drive_sync.configured():
        raise HTTPException(400, "Chưa kết nối Google Drive trên máy này (xem README, mục Đồng bộ Google Drive).")
    try:
        drive_sync.sync()
    except drive_sync.DriveError:
        pass
    return drive_sync.status()


# ---------- thống kê + bảng giá ----------
class PriceIn(BaseModel):
    provider: str | None = None
    input_per_m: float
    output_per_m: float
    audio_per_m: float | None = None
    note: str = ""


def _group(v: str) -> str:
    return v if v in ("offline", "online") else ""


@app.get("/api/stats")
def get_stats(days: int = 30, kind: str = "", month: str = "", group: str = ""):
    """month ("2026-12", giờ Việt Nam) có thì dùng thay cho days."""
    return _bad_request(stats.compute, min(max(days, 1), db.STATS_DAYS), kind if kind in ("speaking", "lesson", "grammar") else "", month, _group(group))


@app.get("/api/stats/today")
def get_stats_today():
    return stats.today()


class RateIn(BaseModel):
    usd_vnd: float


@app.put("/api/settings/usd-vnd")
def put_rate(body: RateIn):
    if not 1000 <= body.usd_vnd <= 1_000_000:
        raise HTTPException(400, "Tỷ giá không hợp lệ (số đồng cho 1 USD, ví dụ 26000).")
    db.set_setting("usd_vnd", str(body.usd_vnd))
    return {"usd_vnd": body.usd_vnd}


@app.get("/api/prices")
def get_prices():
    configured = {m: "gemini" for m in gemini.MODELS}
    configured.update({m: qwen.PROVIDER for ms in qwen.MODELS.values() for m in ms})
    rows = db.list_prices()
    known = {p["model"] for p in rows}
    missing = [{"model": m, "provider": p} for m, p in configured.items() if m not in known]
    return {"prices": rows, "missing": missing, "configured": list(configured)}


@app.put("/api/prices/{model}")
def put_price(model: str, body: PriceIn):
    if min(body.input_per_m, body.output_per_m, body.audio_per_m or 0) < 0:
        raise HTTPException(400, "Giá không được âm.")
    provider = body.provider or ("alibaba" if model.startswith("qwen") else "gemini")
    return db.upsert_price(model, provider, body.input_per_m, body.output_per_m, body.audio_per_m, body.note)


# ---------- lớp + đáp án ----------
class ClassIn(BaseModel):
    name: str | None = None
    speaking_answer: str | None = None
    grammar_answer: str | None = None
    students: str | None = None
    type: str | None = None   # "offline" (mặc định) / "online", chỉ dùng khi tạo lớp


@app.get("/api/classes")
def list_classes():
    return _bad_request(db.list_classes)


@app.post("/api/classes")
def create_class(body: ClassIn):
    return _bad_request(db.create_class, body.name or "", body.type or "offline")


@app.put("/api/classes/{class_name}")
def update_class(class_name: str, body: ClassIn):
    cls = _bad_request(db.update_class, class_name, **body.model_dump(exclude={"type"}))
    if not cls:
        raise HTTPException(404, "Không tìm thấy lớp.")
    return cls


class AppendAnswerIn(BaseModel):
    text: str


@app.post("/api/classes/{class_name}/grammar-answer")
def append_grammar_answer(class_name: str, body: AppendAnswerIn):
    """Thêm đáp án một bài vào cuối đáp án ngữ pháp của lớp."""
    cls = _bad_request(db.append_grammar_answer, class_name, body.text)
    if not cls:
        raise HTTPException(404, "Không tìm thấy lớp.")
    return cls


@app.delete("/api/classes/{class_name}")
def delete_class(class_name: str):
    if not _bad_request(db.delete_class, class_name):
        raise HTTPException(404, "Không tìm thấy lớp.")
    return {"ok": True}


# ---------- chấm bài ----------
@app.get("/api/progress")
async def get_progress(ids: str = ""):
    """Các bài đang chấm (mã trong header X-Job-Id của lệnh chấm, cách nhau dấu phẩy) đang ở bước nào, bao nhiêu giây."""
    out = progress.get([i for i in ids.split(",") if i][:50])
    for p in out.values():
        p["paid"] = p["paid"] or stats.GEMINI_PAID
    return out


NO_NAME = "khong ten"  # giáo viên chọn "Không tên" ở ô học sinh


def _student(s: str | None) -> str | None:
    """None = không gửi tên, "" = chọn "Không tên", còn lại là tên học sinh."""
    s = (s or "").strip()
    return None if not s else "" if db.fold(s) == NO_NAME else s


async def _grade(kind: str, file: UploadFile, class_id: str, student: str, force: bool,
                 rotate: int | None = None, job: str = "") -> dict:
    data = await _read(file)
    cls = _bad_request(db.get_class_by_name, class_id) if class_id.strip() else None   # class_id = tên lớp
    filename = file.filename or ("video.mp4" if kind == "speaking" else "anh.jpg")
    try:
        with progress.track(job):
            row, cached = await service.grade(kind, data, filename, cls, _student(student), force, rotate=rotate)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _response(row, cached)


@app.post("/api/pdf-pages")
async def pdf_pages(file: UploadFile = File(...)):
    """Tách PDF thành ảnh từng trang. Trình duyệt tạo mỗi trang một card ảnh rồi chấm như ảnh bình thường."""
    data = await _read(file)
    try:
        pages = await run_in_threadpool(grammar.pdf_pages, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"pages": ["data:image/jpeg;base64," + base64.b64encode(p).decode() for p in pages]}


@app.post("/api/preview")
async def preview_image(file: UploadFile = File(...)):
    """Đổi ảnh trình duyệt không mở được (HEIC) sang JPEG để xem trước khi chấm. Không gọi AI, không lưu."""
    data = await _read(file)
    try:
        image = await run_in_threadpool(grammar.prepare_image, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"image": grammar.to_data_url(image)}


@app.post("/api/speaking")
async def grade_speaking(file: UploadFile = File(...), class_id: str = Form(""), student: str = Form(""),
                         force: bool = Form(False), x_job_id: str = Header("")):
    return await _grade("speaking", file, class_id, student, force, job=x_job_id)


def _save_temp(file: UploadFile) -> Path:
    with tempfile.NamedTemporaryFile(delete=False, prefix="lesson-", suffix=Path(file.filename or "").suffix or ".mp4") as f:
        shutil.copyfileobj(file.file, f, 1024 * 1024)
        return Path(f.name)


@app.post("/api/lesson")
async def grade_lesson(file: UploadFile = File(...), class_id: str = Form(""), student: str = Form(""),
                       force: bool = Form(False), x_job_id: str = Header("")):
    """Buổi học dài của lớp online: có giọng giáo viên và học sinh, chỉ đánh giá học sinh."""
    if not file.size:
        raise HTTPException(400, "File rỗng.")
    if file.size > lesson.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File lớn hơn {lesson.MAX_UPLOAD_MB}MB.")
    cls = _bad_request(db.get_class_by_name, class_id) if class_id.strip() else None
    path = await run_in_threadpool(_save_temp, file)
    try:
        with progress.track(x_job_id):
            row, cached = await service.grade("lesson", path, file.filename or "video.mp4", cls, _student(student), force)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        path.unlink(missing_ok=True)
    return _response(row, cached)


@app.post("/api/grammar")
async def grade_grammar(file: UploadFile = File(...), class_id: str = Form(""), student: str = Form(""),
                        force: bool = Form(False), rotate: int | None = Form(None), x_job_id: str = Header("")):
    """rotate: xoay ảnh theo chiều kim đồng hồ bao nhiêu độ (giáo viên chọn); không gửi = app tự nhận ra."""
    if rotate not in (None, 0, 90, 180, 270):
        raise HTTPException(400, "Chỉ xoay được 0, 90, 180 hoặc 270 độ.")
    return await _grade("grammar", file, class_id, student, force, rotate, x_job_id)


# ---------- lịch sử ----------
class ResultIn(BaseModel):
    edits: dict | None = None
    student: str | None = None


@app.get("/api/history")
def history(kind: str = "", class_name: str = "", q: str = "", limit: int = 200, group: str = ""):
    rows = _bad_request(db.history, kind, class_name, q, min(max(limit, 1), 1000), _group(group))
    for r in rows:
        r["paid"] = service.is_paid(r["provider"], r)
    return rows


@app.get("/api/results/{result_id}")
def get_result(result_id: int):
    row = db.get_result(result_id)
    if not row:
        raise HTTPException(404, "Không tìm thấy kết quả (có thể đã quá hạn lưu).")
    return _response(row, cached=True)


@app.put("/api/results/{result_id}")
def update_result(result_id: int, body: ResultIn):
    row = db.get_result(result_id)
    if not row:
        raise HTTPException(404, "Không tìm thấy kết quả.")
    db.update_result(result_id, edits=body.edits, student=_student(body.student))
    if body.edits is not None:  # số chỗ giáo viên phải sửa -> thước đo chất lượng trên trang thống kê
        db.stats_set_edits(result_id, *service.edit_metrics(json.loads(row["result"]), body.edits))
    return {"ok": True}


class AnswerKeyIn(BaseModel):
    class_name: str
    corrections: list[dict] = []   # trạng thái lỗi trên card: [{on, correct}], cùng thứ tự với kết quả chấm


@app.post("/api/results/{result_id}/answer-key")
async def answer_key(result_id: int, body: AnswerKeyIn, x_job_id: str = Header("")):
    """Gọi AI đọc đáp án đầy đủ từ ảnh đã chấm. Chỉ trả về để xem trước, chưa lưu."""
    row = db.get_result(result_id)
    if not row:
        raise HTTPException(404, "Không tìm thấy kết quả (có thể đã quá hạn lưu).")
    if row["kind"] != "grammar" or not row["image"]:
        raise HTTPException(400, "Chỉ lưu được đáp án từ bài ngữ pháp có ảnh.")
    cls = _bad_request(db.get_class_by_name, body.class_name)
    if not cls:
        raise HTTPException(404, "Chọn lớp trước khi lưu đáp án.")
    with progress.track(x_job_id):
        return await service.read_answer_key(row, body.corrections, cls["name"])


@app.get("/api/cache")
def cache_info():
    return db.cache_info()


@app.delete("/api/cache")
def clear_cache():
    """Xoá toàn bộ kết quả chấm (cache + lịch sử). Thư mục theo dõi đang chấm dở thì không cho xoá."""
    if any(i["status"] == "grading" for i in db.inbox_list(("grading",))):
        raise HTTPException(409, "Thư mục theo dõi đang chấm bài, đợi chấm xong rồi xoá.")
    n = db.clear_cache()
    log.info("Đã xoá cache: %d kết quả chấm", n)
    return {"deleted": n, **db.cache_info()}


@app.delete("/api/results/{result_id}")
def delete_result(result_id: int):
    if not db.delete_result(result_id):
        raise HTTPException(404, "Không tìm thấy kết quả.")
    return {"ok": True}


# ---------- thư mục theo dõi ----------
def _inbox_item(item_id: int) -> dict:
    item = db.inbox_get(item_id)
    if not item:
        raise HTTPException(404, "Không tìm thấy bài trong thư mục theo dõi.")
    return item


@app.get("/api/inbox")
def inbox():
    items = db.inbox_list()
    try:
        known = {c["name"].lower() for c in db.list_classes()}
    except ValueError:      # classes.json hỏng: không cảnh báo nhầm "lớp không có"
        known = None
    for it in items:
        it["class_known"] = not it["class_name"] or known is None or it["class_name"].lower() in known
    counts = {}
    for it in items:
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    return {
        "running": watcher.is_running(),
        "stop_at": (datetime.fromtimestamp(watcher.stop_at(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if watcher.stop_at() else None),
        "idle_minutes": watcher.IDLE_MINUTES,
        "dir": os.getenv("WATCH_DIR") or str(watcher.INBOX_DIR),
        "max_age_days": watcher.MAX_AGE_DAYS,
        "counts": counts,
        "items": items,
    }


# async def: chạy trong event loop nên tạo/huỷ được vòng quét
@app.post("/api/inbox/start")
async def inbox_start():
    watcher.start()
    return {"running": True}


@app.post("/api/inbox/stop")
async def inbox_stop():
    watcher.stop()
    return {"running": False}


@app.post("/api/inbox/old/{action}")
def inbox_old_all(action: str):
    if action not in ("grade", "skip"):
        raise HTTPException(404)
    items = db.inbox_list(("old",))
    for it in items:
        db.inbox_update(it["id"], status="pending" if action == "grade" else "skipped", attempts=0, error="")
    return {"count": len(items)}


@app.post("/api/inbox/{item_id}/done")
def inbox_done(item_id: int):
    if _inbox_item(item_id)["status"] != "graded":
        raise HTTPException(400, "Bài này chưa chấm xong.")
    db.inbox_update(item_id, status="done")
    return {"ok": True}


@app.post("/api/inbox/{item_id}/retry")
def inbox_retry(item_id: int):
    """Chấm bài bị lỗi hoặc bài cũ đang chờ quyết định (vòng quét sẽ nhặt ở lần kế tiếp)."""
    if _inbox_item(item_id)["status"] not in ("error", "old", "skipped"):
        raise HTTPException(400, "Bài này không ở trạng thái chờ chấm lại.")
    db.inbox_update(item_id, status="pending", attempts=0, error="", next_try_at="")
    return {"ok": True}


@app.post("/api/inbox/{item_id}/skip")
def inbox_skip(item_id: int):
    if _inbox_item(item_id)["status"] not in ("error", "old"):
        raise HTTPException(400, "Chỉ bỏ qua được bài cũ hoặc bài lỗi.")
    db.inbox_update(item_id, status="skipped")
    return {"ok": True}


@app.get("/api/inbox/{item_id}/file")
def inbox_file(item_id: int):
    """File gốc (để nghe lại video). Chỉ phục vụ file nằm trong thư mục theo dõi."""
    root = watcher.INBOX_DIR.resolve()
    path = (root / _inbox_item(item_id)["path"]).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "File không còn trong thư mục.")
    return FileResponse(path)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
