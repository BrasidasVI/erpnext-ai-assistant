"""Small speech server with the OpenAI transcription endpoint, running faster-whisper."""

import io
import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from faster_whisper import WhisperModel, decode_audio

# Pinned so that every machine runs the same files.
MODELS = {
	"whisper-large-v3": ("Systran/faster-whisper-large-v3", "edaa852ec7e145841d8ffdb056a99866b5f0a478"),
	"whisper-large-v3-turbo": (
		"mobiuslabsgmbh/faster-whisper-large-v3-turbo",
		"0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
	),
}
NAME = os.environ.get("STT_MODEL", "whisper-large-v3")
DEVICE = os.environ.get("STT_DEVICE", "cpu")
COMPUTE = os.environ.get("STT_COMPUTE_TYPE", "int8")
MAX_BYTES = 15 * 1024 * 1024
MAX_SECONDS = 200  # the recorder stops at 180

log = logging.getLogger("uvicorn.error")
lock = threading.Lock()
state = {}


def load():
	repo, revision = MODELS[NAME]
	try:
		state["model"] = WhisperModel(repo, device=DEVICE, compute_type=COMPUTE, revision=revision)
		log.info("loaded %s on %s (%s)", NAME, DEVICE, COMPUTE)
	except Exception as error:
		log.exception("model failed to load")
		state["error"] = str(error)


@asynccontextmanager
async def lifespan(_app):
	if NAME not in MODELS:
		raise RuntimeError(f"STT_MODEL must be one of {sorted(MODELS)}")
	threading.Thread(target=load, daemon=True).start()
	yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health():
	if "model" not in state:
		raise HTTPException(503, "failed" if "error" in state else "loading")
	return {"status": "ok", "model": NAME, "device": DEVICE}


@app.post("/v1/audio/transcriptions")
def transcribe(
	file: UploadFile = File(),
	model: str = Form(),
	language: str = Form(""),
	prompt: str = Form(""),
	response_format: str = Form("json"),
):
	if "model" not in state:
		raise HTTPException(503, "model not loaded")
	if model != NAME:
		raise HTTPException(404, f"this server runs {NAME}")
	if response_format != "json":
		raise HTTPException(400, "only json is supported")
	data = file.file.read(MAX_BYTES + 1)
	if len(data) > MAX_BYTES:
		raise HTTPException(413, "file too large")
	try:
		audio = decode_audio(io.BytesIO(data))
	except Exception:
		raise HTTPException(400, "cannot read audio") from None
	if len(audio) > MAX_SECONDS * 16000:
		raise HTTPException(413, "recording too long")
	if len(audio) < 1600:
		return {"text": ""}
	# One at a time: a second run would not fit on a small GPU.
	if not lock.acquire(timeout=20):
		raise HTTPException(503, "busy")
	try:
		segments, _ = state["model"].transcribe(
			audio,
			language=language or None,
			initial_prompt=prompt or None,
			beam_size=5,
			vad_filter=True,
			condition_on_previous_text=False,
		)
		return {"text": " ".join(s.text.strip() for s in segments).strip()}
	finally:
		lock.release()
