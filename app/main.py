import asyncio
import logging
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from . import gemini, grammar, speaking

logging.basicConfig(level=logging.INFO)

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "100"))
# Gói Gemini miễn phí giới hạn số request/phút: xử lý tối đa N bài cùng lúc
_sem = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENCY", "2")))

app = FastAPI(title="Chấm bài tiếng Anh")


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


@app.get("/api/health")
def health():
    return {"ok": True, "model": gemini.MODEL, "mock": gemini.MOCK}


@app.post("/api/speaking")
async def grade_speaking(file: UploadFile = File(...), lesson: str = Form("")):
    data = await _read(file)
    result = await _run(speaking.grade, data, file.filename or "video.mp4", lesson)
    return result.model_dump()


@app.post("/api/grammar")
async def grade_grammar(file: UploadFile = File(...)):
    data = await _read(file)
    image, result = await _run(grammar.grade, data)
    return {"image": grammar.to_data_url(image), **result.model_dump()}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
