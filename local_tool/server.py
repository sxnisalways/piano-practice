"""Local FastAPI server for the Thai Video/Audio-to-MIDI Transcriber UI."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from transcriber import DOCS_DIR, INDEX_PATH, ROOT_DIR, SONGS_DIR, TMP_DIR, find_ffmpeg, parse_time_str

LOCAL_WEB_DIR = Path(__file__).resolve().parent / "web"
TRANSCRIBER_SCRIPT = Path(__file__).resolve().parent / "transcriber.py"

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _utf8_env() -> dict[str, str]:
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

app = FastAPI(title="Piano Practice Local Transcriber")

# Serve the iPad static web app at /preview/ so users can test locally before pushing
if DOCS_DIR.exists():
    app.mount("/preview", StaticFiles(directory=str(DOCS_DIR), html=True), name="preview")

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
WORKER_LOCK = threading.Lock()


def find_git() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    win_git = Path("C:/Program Files/Git/cmd/git.exe")
    if win_git.exists():
        return str(win_git)
    return None


def get_git_status() -> dict:
    git_exe = find_git()
    if not git_exe:
        return {"installed": False, "repo": False, "remote": False, "remoteUrl": ""}

    in_repo = subprocess.run(
        [git_exe, "rev-parse", "--is-inside-work-tree"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if in_repo.returncode != 0:
        return {"installed": True, "repo": False, "remote": False, "remoteUrl": ""}

    remote_proc = subprocess.run(
        [git_exe, "remote", "get-url", "origin"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    has_remote = remote_proc.returncode == 0
    return {
        "installed": True,
        "repo": True,
        "remote": has_remote,
        "remoteUrl": remote_proc.stdout.strip() if has_remote else "",
    }


def read_songs_index() -> list[dict]:
    if not INDEX_PATH.exists():
        return []
    try:
        data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        return data.get("songs", [])
    except Exception:
        return []


def run_transcription_job(
    job_id: str,
    upload_path: Path | None,
    url: str,
    title: str,
    artist: str,
    difficulty: str,
    mode: str,
    split_pitch: int,
    start_time: str,
    end_time: str,
    engine: str,
    filter_level: str,
    stem_mode: str,
    snap_ms: float = 35.0,
    quantize_strength: float = 0.0,
    quantize_grid: str = "1/16",
    filter_octave_ghosts: bool = False,
    cover_style: str = "pop",
) -> None:
    with WORKER_LOCK:
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "running"
            JOBS[job_id]["message"] = "กำลังเริ่มประมวลผล..."

        cmd = [
            sys.executable,
            str(TRANSCRIBER_SCRIPT),
            "--title",
            title,
            "--artist",
            artist,
            "--difficulty",
            difficulty,
            "--mode",
            mode,
            "--split-pitch",
            str(split_pitch),
            "--start-time",
            start_time,
            "--end-time",
            end_time,
            "--engine",
            engine,
            "--filter-level",
            filter_level,
            "--stem-mode",
            stem_mode,
            "--snap-ms",
            str(snap_ms),
            "--quantize-strength",
            str(quantize_strength),
            "--quantize-grid",
            quantize_grid,
            "--cover-style",
            cover_style,
        ]
        if filter_octave_ghosts:
            cmd.append("--filter-octave-ghosts")
        if url:
            cmd.extend(["--url", url])
        elif upload_path is not None:
            cmd.extend(["--input", str(upload_path)])

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_utf8_env(),
                bufsize=1,
            )

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                parsed = None
                if line.startswith("{") and line.endswith("}"):
                    try:
                        parsed = json.loads(line)
                    except Exception:
                        parsed = None

                with JOBS_LOCK:
                    job = JOBS[job_id]
                    if parsed and "progress" in parsed:
                        job["progress"] = parsed["progress"]
                        job["stage"] = parsed.get("stage", "")
                        job["message"] = parsed.get("message", "")
                        if "song" in parsed:
                            job["song"] = parsed["song"]
                        job["logs"].append(job["message"])
                    else:
                        job["logs"].append(line)
                        if len(job["logs"]) > 80:
                            job["logs"] = job["logs"][-80:]

            rc = proc.wait()
            with JOBS_LOCK:
                job = JOBS[job_id]
                if rc == 0:
                    job["status"] = "done"
                    job["progress"] = 100
                else:
                    job["status"] = "error"
                    if not job["message"] or job["stage"] != "error":
                        job["message"] = "เกิดข้อผิดพลาดระหว่างแกะโน้ต กรุณาดูรายละเอียดในบันทึก"
        except Exception as exc:
            with JOBS_LOCK:
                JOBS[job_id]["status"] = "error"
                JOBS[job_id]["message"] = str(exc)
        finally:
            try:
                if upload_path is not None and upload_path.exists():
                    upload_path.unlink()
            except Exception:
                pass


@app.get("/")
def serve_home():
    return FileResponse(str(LOCAL_WEB_DIR / "index.html"))


@app.get("/api/status")
def api_status():
    return {
        "ffmpeg": find_ffmpeg() is not None,
        "ytdlp": importlib.util.find_spec("yt_dlp") is not None,
        "transkun": importlib.util.find_spec("transkun") is not None,
        "pop2piano": importlib.util.find_spec("transformers") is not None,
        "git": get_git_status(),
        "songCount": len(read_songs_index()),
    }


@app.get("/api/songs")
def api_songs():
    return {"songs": read_songs_index()}


@app.delete("/api/songs/{song_id}")
def api_delete_song(song_id: str):
    songs = read_songs_index()
    target = next((s for s in songs if s.get("id") == song_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="ไม่พบเพลงนี้ในคลัง")

    rel_file = target.get("file", "")
    midi_path = (DOCS_DIR / rel_file).resolve()
    if midi_path.exists() and SONGS_DIR.resolve() in midi_path.parents:
        midi_path.unlink()

    remaining = [s for s in songs if s.get("id") != song_id]
    INDEX_PATH.write_text(json.dumps({"songs": remaining}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "songs": remaining}


@app.post("/api/transcribe")
async def api_transcribe(
    file: UploadFile | None = File(None),
    url: str = Form(""),
    title: str = Form(""),
    artist: str = Form(""),
    difficulty: str = Form("ปานกลาง"),
    mode: str = Form("solo"),
    split_pitch: int = Form(60),
    start_time: str = Form(""),
    end_time: str = Form(""),
    engine: str = Form("basic_pitch"),
    filter_level: str = Form("normal"),
    stem_mode: str = Form("piano"),
    snap_ms: float = Form(35.0),
    quantize_strength: float = Form(0.0),
    quantize_grid: str = Form("1/16"),
    filter_octave_ghosts: bool = Form(False),
    cover_style: str = Form("pop"),
):
    if mode not in {"solo", "full", "piano_cover"}:
        raise HTTPException(status_code=400, detail="โหมดการแกะโน้ตไม่ถูกต้อง")
    if cover_style not in {"ballad", "pop", "rhythmic"}:
        raise HTTPException(status_code=400, detail="สไตล์ Piano Cover ไม่ถูกต้อง")
    if engine not in {"basic_pitch", "transkun"}:
        raise HTTPException(status_code=400, detail="เอนจินแกะโน้ตไม่ถูกต้อง")
    if filter_level not in {"normal", "strict"}:
        raise HTTPException(status_code=400, detail="ระดับการกรองโน้ตไม่ถูกต้อง")
    if stem_mode not in {"piano", "other_mix"}:
        raise HTTPException(status_code=400, detail="โหมดแทร็กแยกเสียงไม่ถูกต้อง")
    if not (0.0 <= snap_ms <= 100.0):
        raise HTTPException(status_code=400, detail="ค่ารวบคอร์ด (snap_ms) ต้องอยู่ระหว่าง 0 ถึง 100")
    if not (0.0 <= quantize_strength <= 1.0):
        raise HTTPException(status_code=400, detail="ค่าดึงโน้ตเข้าจังหวะต้องอยู่ระหว่าง 0.0 ถึง 1.0")
    if quantize_grid not in {"1/8", "1/16"}:
        raise HTTPException(status_code=400, detail="กริดจังหวะต้องเป็น 1/8 หรือ 1/16")
    clean_start = start_time.strip()
    clean_end = end_time.strip()
    try:
        start_sec = parse_time_str(clean_start)
        end_sec = parse_time_str(clean_end)
        if start_sec is not None and end_sec is not None and end_sec <= start_sec:
            raise ValueError("เวลาสิ้นสุดต้องมากกว่าเวลาเริ่มต้น")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_url = url.strip()
    upload_path: Path | None = None
    job_id = uuid.uuid4().hex[:10]

    if clean_url:
        if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
            raise HTTPException(status_code=400, detail="ลิงก์ต้องขึ้นต้นด้วย http:// หรือ https://")
        final_title = title.strip()
    else:
        if file is None or not file.filename:
            raise HTTPException(status_code=400, detail="กรุณาเลือกไฟล์หรือวางลิงก์วิดีโอ")
        ext = Path(file.filename).suffix.lower()
        if ext not in {".mp4", ".mov", ".mp3", ".wav", ".m4a"}:
            raise HTTPException(status_code=400, detail="รองรับเฉพาะไฟล์ .mp4, .mov, .mp3, .wav, .m4a")

        TMP_DIR.mkdir(parents=True, exist_ok=True)
        upload_path = TMP_DIR / f"upload_{job_id}{ext}"

        # Stream upload in 1MB chunks to keep RAM usage minimal
        with upload_path.open("wb") as out_f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)

        final_title = title.strip() or Path(file.filename).stem

    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "status": "queued",
            "progress": 2,
            "stage": "queued",
            "message": "เข้าคิวรอประมวลผล...",
            "logs": [],
            "song": None,
        }

    t = threading.Thread(
        target=run_transcription_job,
        args=(
            job_id,
            upload_path,
            clean_url,
            final_title,
            artist,
            difficulty,
            mode,
            split_pitch,
            clean_start,
            clean_end,
            engine,
            filter_level,
            stem_mode,
            snap_ms,
            quantize_strength,
            quantize_grid,
            filter_octave_ghosts,
            cover_style,
        ),
        daemon=True,
    )
    t.start()
    return {"jobId": job_id}


@app.get("/api/jobs/{job_id}")
def api_job_status(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="ไม่พบงานนี้")
        return dict(job)


@app.post("/api/publish")
def api_publish():
    git_exe = find_git()
    if not git_exe:
        return JSONResponse(status_code=400, content={"ok": False, "message": "ไม่พบ Git ในเครื่อง"})

    git_info = get_git_status()
    if not git_info["repo"] or not git_info["remote"]:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "message": "ยังไม่ได้ผูก GitHub Repository (origin) กรุณาทำตามคู่มือใน README.md หรือใช้ publish.bat เพื่อดูขั้นตอนตั้งค่าครั้งแรก",
            },
        )

    add_proc = subprocess.run(
        [git_exe, "add", "docs"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if add_proc.returncode != 0:
        return JSONResponse(status_code=500, content={"ok": False, "message": add_proc.stderr})

    diff_proc = subprocess.run(
        [git_exe, "diff", "--cached", "--quiet"],
        cwd=str(ROOT_DIR),
        env=_utf8_env(),
    )
    if diff_proc.returncode == 0:
        return {"ok": True, "message": "คลังเพลงเป็นเวอร์ชันล่าสุดบน GitHub อยู่แล้ว ไม่มีไฟล์ใหม่ให้ส่ง"}

    msg = f"Update piano songs {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    commit_proc = subprocess.run(
        [git_exe, "commit", "-m", msg],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if commit_proc.returncode != 0:
        return JSONResponse(
            status_code=500,
            content={"ok": False, "message": f"Commit ไม่สำเร็จ: {commit_proc.stderr or commit_proc.stdout}"},
        )

    push_proc = subprocess.run(
        [git_exe, "push"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if push_proc.returncode != 0:
        return JSONResponse(
            status_code=500,
            content={"ok": False, "message": f"Push ไม่สำเร็จ: {push_proc.stderr or push_proc.stdout}"},
        )

    return {"ok": True, "message": "ส่งเพลงขึ้น GitHub Pages เรียบร้อย! รอ ~1 นาทีแล้วเปิด/รีเฟรชบน iPad ได้เลย"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")
