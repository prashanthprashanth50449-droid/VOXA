
import os
import uuid
import subprocess
import asyncio
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

BASE = Path(__file__).parent
DATA = BASE / "data"
UPLOADS = DATA / "uploads"
OUTPUTS = DATA / "outputs"

for folder in (UPLOADS, OUTPUTS):
    folder.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="VOXA API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

jobs = {}

ALLOWED_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"
}


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "VOXA", "version": "0.1.0"}


@app.post("/api/upload")
async def upload_video(
    file: UploadFile = File(...),
    source_language: str = Form("auto"),
    target_language: str = Form("te"),
    output_mode: str = Form("both"),
):
    suffix = Path(file.filename or "").suffix.lower()

    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, "Unsupported video format.")

    job_id = str(uuid.uuid4())
    saved = UPLOADS / f"{job_id}{suffix}"
    size = 0

    try:
        with saved.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)

                if size > 2 * 1024 * 1024 * 1024:
                    raise HTTPException(413, "Video exceeds 2 GB limit.")

                out.write(chunk)
    except Exception:
        saved.unlink(missing_ok=True)
        raise

    jobs[job_id] = {
        "id": job_id,
        "status": "uploaded",
        "filename": file.filename,
        "source_language": source_language,
        "target_language": target_language,
        "output_mode": output_mode,
        "message": "Video uploaded. Ready to process."
    }

    return jobs[job_id]


class ProcessRequest(BaseModel):
    job_id: str


def run_ffmpeg_extract(video: Path, audio: Path):
    cmd = [
        "ffmpeg", "-y", "-i", str(video),
        "-vn", "-ac", "1", "-ar", "16000", str(audio)
    ]

    subprocess.run(
        cmd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )


def transcribe(audio_path: Path, source_language: str):
    from faster_whisper import WhisperModel

    model = WhisperModel(
        "tiny",
        device="cpu",
        compute_type="int8"
    )

    lang = None if source_language == "auto" else source_language

    segments, info = model.transcribe(
        str(audio_path),
        language=lang,
        vad_filter=True
    )

    rows = []

    for seg in segments:
        rows.append({
            "start": float(seg.start),
            "end": float(seg.end),
            "text": seg.text.strip()
        })

    return rows, info.language


def translate_rows(rows, target_language):
    from deep_translator import GoogleTranslator

    translator = GoogleTranslator(
        source="auto",
        target=target_language
    )

    translated_rows = []
    separator = "VOXA_SPLIT_7F3A9C"

    for start in range(0, len(rows), 4):
        batch_rows = rows[start:start + 4]

        combined_text = f"\n{separator}\n".join(
            row["text"] for row in batch_rows
        )

        translated_text = translator.translate(combined_text)

        parts = translated_text.split(separator)

        if len(parts) != len(batch_rows):
            raise RuntimeError(
                "Translation formatting error. Please retry."
            )

        for row, translated in zip(batch_rows, parts):
            translated_rows.append({
                **row,
                "translated": translated.strip()
            })

        if start + 4 < len(rows):
            import time
            time.sleep(1.5)

    return translated_rows


def to_srt_time(seconds: float):
    ms = int(seconds * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)

    return f"{h:02}:{m:02}:{s:02},{ms:03}"


async def make_tts(text: str, target_language: str, out_path: Path):
    import edge_tts

    voices = {
        "en": "en-US-AriaNeural",
        "te": "te-IN-ShrutiNeural",
        "hi": "hi-IN-SwaraNeural",
        "ta": "ta-IN-PallaviNeural",
        "kn": "kn-IN-SapnaNeural",
        "ml": "ml-IN-SobhanaNeural",
        "es": "es-ES-ElviraNeural",
        "fr": "fr-FR-DeniseNeural",
        "de": "de-DE-KatjaNeural",
        "ja": "ja-JP-NanamiNeural",
        "ko": "ko-KR-SunHiNeural",
        "zh-CN": "zh-CN-XiaoxiaoNeural"
    }

    voice = voices.get(
        target_language,
        "en-US-AriaNeural"
    )

    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(str(out_path))


@app.post("/api/process")
async def process_video(req: ProcessRequest):
    job = jobs.get(req.job_id)

    if not job:
        raise HTTPException(404, "Job not found.")

    video_candidates = list(UPLOADS.glob(req.job_id + ".*"))

    if not video_candidates:
        raise HTTPException(404, "Uploaded video not found.")

    video = video_candidates[0]

    job["status"] = "processing"
    job["message"] = "Extracting audio and recognizing dialogue..."

    try:
        audio = OUTPUTS / f"{req.job_id}.wav"

        run_ffmpeg_extract(video, audio)

        rows, detected = transcribe(
            audio,
            job["source_language"]
        )

        job["detected_language"] = detected

        job["message"] = "Translating subtitles..."

        translated_rows = translate_rows(
            rows,
            job["target_language"]
        )

        srt_path = OUTPUTS / f"{req.job_id}.srt"

        with srt_path.open("w", encoding="utf-8") as f:
            for i, row in enumerate(translated_rows, 1):
                f.write(
                    f"{i}\n"
                    f"{to_srt_time(row['start'])} --> "
                    f"{to_srt_time(row['end'])}\n"
                    f"{row['translated']}\n\n"
                )

        result = {
            "subtitle_url": f"/api/files/{req.job_id}.srt"
        }

        if job["output_mode"] in ("both", "audio"):
            job["message"] = "Creating Telugu dubbed audio..."

            tts_files = []

            for i, row in enumerate(translated_rows):
                clip = OUTPUTS / f"{req.job_id}_{i}.mp3"

                await make_tts(
                    row["translated"],
                    job["target_language"],
                    clip
                )

                tts_files.append((clip, row["start"]))

            if tts_files:
                inputs = []
                filters = []

                for i, (clip, start) in enumerate(tts_files):
                    inputs += ["-i", str(clip)]
                    delay = max(0, int(start * 1000))

                    filters.append(
                        f"[{i}:a]adelay={delay}|{delay}[a{i}]"
                    )

                mix_inputs = "".join(
                    f"[a{i}]" for i in range(len(tts_files))
                )

                filters.append(
                    f"{mix_inputs}amix=inputs={len(tts_files)}:"
                    "normalize=0[dub]"
                )

                dub_path = OUTPUTS / f"{req.job_id}_dub.mp3"

                cmd = ["ffmpeg", "-y"]
                cmd += inputs
                cmd += [
                    "-filter_complex",
                    ";".join(filters),
                    "-map", "[dub]",
                    str(dub_path)
                ]

                subprocess.run(
                    cmd,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )

                result["dub_audio_url"] = (
                    f"/api/files/{dub_path.name}"
                )

        job.update({
            "status": "completed",
            "message": "Translation complete.",
            "result": result
        })

        return job

    except Exception as exc:
        job.update({
            "status": "error",
            "message": str(exc)
        })

        raise HTTPException(
            500,
            f"Processing failed: {exc}"
        )


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job not found.")

    return jobs[job_id]


@app.get("/api/files/{filename}")
def get_file(filename: str):
    path = (OUTPUTS / Path(filename).name).resolve()

    if not path.exists() or path.parent != OUTPUTS.resolve():
        raise HTTPException(404, "File not found.")

    return FileResponse(path, filename=path.name)


@app.get("/")
def home():
    return FileResponse(BASE / "index.html")


@app.get("/style.css")
def css():
    return FileResponse(
        BASE / "style.css",
        media_type="text/css"
    )


@app.get("/app.js")
def javascript():
    return FileResponse(
        BASE / "app.js",
        media_type="application/javascript"
    )
