"""Audio/Video to 2-Hand Piano MIDI transcriber optimized for CPU & <= 8 GB RAM."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np
import pretty_midi
import soundfile as sf

ROOT_DIR = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT_DIR / "docs"
SONGS_DIR = DOCS_DIR / "songs"
INDEX_PATH = SONGS_DIR / "index.json"
TMP_DIR = Path(__file__).resolve().parent / "tmp"

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _utf8_env() -> dict[str, str]:
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


class _QuietYdlLogger:
    def __init__(self) -> None:
        self.last_error = ""

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        self.last_error = str(msg)


def emit(progress: int, stage: str, message: str, extra: dict | None = None) -> None:
    payload = {"progress": progress, "stage": stage, "message": message}
    if extra:
        payload.update(extra)
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    winget_pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.exists():
        for exe in winget_pkgs.rglob("ffmpeg.exe"):
            return str(exe)
    return None


def find_deno() -> str | None:
    found = shutil.which("deno")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "deno.exe",
        Path(os.environ.get("USERPROFILE", "")) / ".deno" / "bin" / "deno.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    winget_pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.exists():
        for exe in winget_pkgs.rglob("deno.exe"):
            return str(exe)
    return None


def find_onnx_model_path() -> Path:
    import basic_pitch

    pkg_dir = Path(basic_pitch.__file__).resolve().parent
    candidates = [
        pkg_dir / "saved_models" / "icassp_2022" / "nmp.onnx",
    ]
    for c in candidates:
        if c.exists():
            return c
    for found in pkg_dir.rglob("*.onnx"):
        return found
    raise FileNotFoundError("ไม่พบไฟล์โมเดล ONNX ของ basic-pitch")


def make_safe_slug(title: str) -> str:
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")
    short_id = uuid.uuid4().hex[:6]
    if ascii_part:
        return f"{ascii_part[:36]}-{short_id}"
    return f"song-{short_id}"


def parse_time_str(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) > 3:
        raise ValueError("รูปแบบเวลาไม่ถูกต้อง เช่น 0:30 หรือ 1:45")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError("รูปแบบเวลาไม่ถูกต้อง เช่น 0:30 หรือ 1:45") from exc
    if any(n < 0 for n in nums):
        raise ValueError("เวลาต้องไม่ติดลบ")
    if len(nums) == 1:
        return nums[0]
    if len(nums) == 2:
        return nums[0] * 60.0 + nums[1]
    return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]


def download_audio_ytdlp(url: str, job_tmp: Path, ffmpeg_exe: str) -> tuple[Path, str, str]:
    clean_url = url.strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        raise ValueError("ลิงก์ต้องขึ้นต้นด้วย http:// หรือ https://")

    import yt_dlp

    deno_exe = find_deno()
    if deno_exe:
        deno_dir = str(Path(deno_exe).parent)
        if deno_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = deno_dir + os.pathsep + os.environ.get("PATH", "")

    is_youtube = "youtube.com" in clean_url.lower() or "youtu.be" in clean_url.lower()
    client_profiles: list[list[str] | None] = (
        [None, ["android_vr"], ["android", "ios"], ["tv", "web"]] if is_youtube else [None]
    )

    last_err: Exception | None = None
    for idx, clients in enumerate(client_profiles):
        # Remove any partial files from previous attempt
        for partial in job_tmp.glob("downloaded.*"):
            partial.unlink(missing_ok=True)

        ydl_logger = _QuietYdlLogger()
        ydl_opts: dict = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": str(job_tmp / "downloaded.%(ext)s"),
            "noplaylist": True,
            "cachedir": False,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "color": "never",
            "restrictfilenames": True,
            "logger": ydl_logger,
            "ffmpeg_location": str(Path(ffmpeg_exe).parent),
        }
        if deno_exe:
            ydl_opts["js_runtimes"] = {"deno": {"path": deno_exe}}
        if clients is not None:
            ydl_opts["extractor_args"] = {"youtube": {"player_client": clients}}

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=True)
                if not info:
                    raise RuntimeError("ไม่พบข้อมูลวิดีโอ/เสียงจากลิงก์นี้")
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                vid_title = (info.get("title") or "").strip()
                vid_uploader = (info.get("uploader") or info.get("channel") or "").strip()
                downloaded_path = Path(ydl.prepare_filename(info))
                if not downloaded_path.exists():
                    candidates = [p for p in job_tmp.glob("downloaded.*") if p.stat().st_size > 0]
                    if not candidates:
                        raise RuntimeError("ดาวน์โหลดเสียงจากลิงก์ไม่สำเร็จ")
                    downloaded_path = candidates[0]
                if downloaded_path.stat().st_size == 0:
                    raise RuntimeError("ไฟล์เสียงที่โหลดได้มีขนาด 0 ไบต์")
                return downloaded_path, vid_title, vid_uploader
        except Exception as exc:
            last_err = exc
            if idx < len(client_profiles) - 1:
                emit(7, "download", f"กำลังลองดึงเสียงด้วยโหมดสำรอง ({idx + 2}/{len(client_profiles)})...")

    raise RuntimeError(f"โหลดเสียงจากลิงก์ไม่สำเร็จ: {last_err}") from last_err


def extract_audio_ffmpeg(
    ffmpeg_exe: str,
    input_path: Path,
    wav_path: Path,
    stereo: bool,
    sample_rate: int,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> None:
    if start_sec is not None and end_sec is not None and end_sec <= start_sec:
        raise ValueError("เวลาสิ้นสุดต้องมากกว่าเวลาเริ่มต้น")

    channels = "2" if stereo else "1"
    cmd = [ffmpeg_exe, "-y"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", str(start_sec)])
    cmd.extend(["-i", str(input_path)])
    if end_sec is not None:
        clip_dur = end_sec - (start_sec or 0.0)
        cmd.extend(["-t", str(clip_dur)])
    cmd.extend([
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ac",
        channels,
        "-ar",
        str(sample_rate),
        str(wav_path),
    ])
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if proc.returncode != 0 or not wav_path.exists():
        raise RuntimeError(f"FFmpeg แปลงเสียงไม่สำเร็จ: {proc.stderr[-400:]}")


def separate_piano_demucs(wav_path: Path, demucs_out_dir: Path, stem_mode: str = "piano") -> Path:
    cmd = [
        sys.executable,
        "-m",
        "demucs",
        "-n",
        "htdemucs_6s",
        "--device",
        "cpu",
        "--segment",
        "7",
        "--shifts",
        "1",
        "-j",
        "1",
        "-o",
        str(demucs_out_dir),
        str(wav_path),
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_utf8_env(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Demucs แยกแทร็กไม่สำเร็จ: {proc.stderr[-500:]}")

    stem_dir = demucs_out_dir / "htdemucs_6s" / wav_path.stem
    piano_wav = stem_dir / "piano.wav"
    other_wav = stem_dir / "other.wav"

    if not piano_wav.exists():
        raise FileNotFoundError("ไม่พบไฟล์ piano.wav จาก Demucs")

    data_p, sr = sf.read(str(piano_wav), dtype="float32")
    rms_p = float(np.sqrt(np.mean(np.square(data_p)))) if data_p.size else 0.0

    # Strictly exclude vocals.wav & drums.wav; mix only piano + other when requested or as silent-piano fallback
    if (stem_mode == "other_mix" or rms_p < 0.003) and other_wav.exists():
        if stem_mode == "other_mix":
            emit(58, "demucs", "กำลังรวมแทร็ก piano + other (ตัดเสียงร้องและกลองออกทั้งหมด)...")
        else:
            emit(58, "demucs", "แทร็ก piano เบามาก กำลังรวมแทร็ก other (ไร้ร้อง/ไร้กลอง) เพื่อเก็บเสียงคีย์บอร์ด...")
        data_o, _ = sf.read(str(other_wav), dtype="float32")
        min_len = min(len(data_p), len(data_o))
        mixed = 0.7 * data_p[:min_len] + 0.7 * data_o[:min_len]
        peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
        if peak > 0.95:
            mixed = mixed * (0.95 / peak)
        mixed_path = stem_dir / "no_vocals_other.wav"
        sf.write(str(mixed_path), mixed, sr)
        return mixed_path

    return piano_wav


def transcribe_with_transkun(wav_path: Path, raw_midi_path: Path, ffmpeg_exe: str) -> pretty_midi.PrettyMIDI:
    env = _utf8_env()
    ffmpeg_dir = str(Path(ffmpeg_exe).parent)
    if ffmpeg_dir not in env.get("PATH", ""):
        env["PATH"] = ffmpeg_dir + os.pathsep + env.get("PATH", "")

    cmd = [
        sys.executable,
        "-m",
        "transkun.transcribe",
        str(wav_path),
        str(raw_midi_path),
        "--device",
        "cpu",
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if proc.returncode != 0 or not raw_midi_path.exists():
        raise RuntimeError(f"Transkun แกะโน้ตไม่สำเร็จ: {proc.stderr[-500:]}")
    return pretty_midi.PrettyMIDI(str(raw_midi_path))


def split_two_hands_midi(
    raw_midi: pretty_midi.PrettyMIDI,
    split_pitch: int = 60,
    filter_level: str = "normal",
) -> tuple[pretty_midi.PrettyMIDI, float, int]:
    out = pretty_midi.PrettyMIDI(initial_tempo=120)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")

    if filter_level == "strict":
        min_dur, min_vel, dedup_gap, max_polyphony = 0.12, 45, 0.10, 6
    else:
        min_dur, min_vel, dedup_gap, max_polyphony = 0.08, 32, 0.05, 10

    # 1. Collect valid notes, filtering out ultra-short/ultra-quiet noise (ignore pitch bends)
    raw_notes: list[pretty_midi.Note] = []
    for inst in raw_midi.instruments:
        if getattr(inst, "is_drum", False):
            continue
        for n in inst.notes:
            dur = float(n.end) - float(n.start)
            vel = int(n.velocity)
            if dur < min_dur or vel < min_vel:
                continue
            pitch = max(21, min(108, int(n.pitch)))
            raw_notes.append(
                pretty_midi.Note(
                    velocity=max(min_vel, min(127, vel)),
                    pitch=pitch,
                    start=float(n.start),
                    end=float(n.end),
                )
            )

    # 2. Deduplicate and resolve overlapping notes on the same pitch
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in raw_notes:
        by_pitch.setdefault(n.pitch, []).append(n)

    deduped_all: list[pretty_midi.Note] = []
    for pitch_notes in by_pitch.values():
        pitch_notes.sort(key=lambda x: (x.start, -x.velocity))
        deduped: list[pretty_midi.Note] = []
        for n in pitch_notes:
            if deduped:
                prev = deduped[-1]
                if n.start - prev.start < dedup_gap:
                    if n.velocity > prev.velocity:
                        deduped[-1] = n
                    continue
                if n.start < prev.end:
                    prev.end = n.start - 0.015
                    if prev.end - prev.start < min_dur * 0.75:
                        deduped.pop()
            deduped.append(n)
        deduped_all.extend(deduped)

    # 3. Polyphony limiter: keep at most `max_polyphony` simultaneous notes (loudest survive)
    deduped_all.sort(key=lambda x: (x.start, -x.velocity))
    survived: list[pretty_midi.Note] = []
    active: list[pretty_midi.Note] = []

    for n in deduped_all:
        active = [a for a in active if a.end > n.start + 0.005]
        active.append(n)
        survived.append(n)

        while len(active) > max_polyphony:
            active.sort(key=lambda a: (a.velocity, a.end - a.start))
            victim = active.pop(0)
            if victim.start < n.start and (n.start - victim.start) >= min_dur:
                victim.end = n.start - 0.015
            else:
                if victim in survived:
                    survived.remove(victim)

    for note in survived:
        if note.pitch >= split_pitch:
            rh.notes.append(note)
        else:
            lh.notes.append(note)

    rh.notes.sort(key=lambda x: (x.start, x.pitch))
    lh.notes.sort(key=lambda x: (x.start, x.pitch))

    out.instruments.extend([rh, lh])
    duration = round(float(out.get_end_time()), 2) if (rh.notes or lh.notes) else 0.0
    total_notes = len(rh.notes) + len(lh.notes)
    return out, duration, total_notes


def update_songs_index(entry: dict) -> None:
    SONGS_DIR.mkdir(parents=True, exist_ok=True)
    if INDEX_PATH.exists():
        data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    else:
        data = {"songs": []}
    songs = [s for s in data.get("songs", []) if s.get("id") != entry["id"]]
    songs.insert(0, entry)
    data["songs"] = songs

    tmp_index = INDEX_PATH.with_suffix(".json.tmp")
    tmp_index.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_index.replace(INDEX_PATH)


def transcribe_file(
    input_path: Path | None = None,
    url: str | None = None,
    title: str = "",
    artist: str = "",
    difficulty: str = "ปานกลาง",
    mode: str = "solo",
    split_pitch: int = 60,
    start_time: str = "",
    end_time: str = "",
    engine: str = "basic_pitch",
    filter_level: str = "normal",
    stem_mode: str = "piano",
) -> dict:
    ffmpeg_exe = find_ffmpeg()
    if not ffmpeg_exe:
        raise RuntimeError("ไม่พบ FFmpeg ในเครื่อง กรุณารัน setup.bat เพื่อติดตั้ง")

    start_sec = parse_time_str(start_time)
    end_sec = parse_time_str(end_time)
    if start_sec is not None and end_sec is not None and end_sec <= start_sec:
        raise ValueError("เวลาสิ้นสุดต้องมากกว่าเวลาเริ่มต้น")

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    job_tmp = TMP_DIR / f"job_{uuid.uuid4().hex[:8]}"
    job_tmp.mkdir(parents=True, exist_ok=True)

    try:
        media_path = input_path
        final_title = title.strip()
        final_artist = artist.strip()

        if url and url.strip():
            emit(5, "download", "กำลังดึงข้อมูลและดาวน์โหลดเสียงจากลิงก์ (yt-dlp)...")
            media_path, vid_title, vid_uploader = download_audio_ytdlp(url, job_tmp, ffmpeg_exe)
            if not final_title:
                final_title = vid_title or "เพลงจากลิงก์"
            if not final_artist and vid_uploader:
                final_artist = vid_uploader
        elif media_path is not None:
            if not final_title:
                final_title = media_path.stem
        else:
            raise ValueError("กรุณาระบุไฟล์หรือลิงก์ที่ต้องการแกะโน้ต")

        emit(12, "ffmpeg", "กำลังดึงเสียงจากไฟล์ด้วย FFmpeg...")
        is_full = mode == "full"
        use_stereo = is_full or engine == "transkun"
        extracted_wav = job_tmp / "audio_input.wav"
        extract_audio_ffmpeg(
            ffmpeg_exe=ffmpeg_exe,
            input_path=media_path,
            wav_path=extracted_wav,
            stereo=use_stereo,
            sample_rate=44100 if use_stereo else 22050,
            start_sec=start_sec,
            end_sec=end_sec,
        )

        target_wav = extracted_wav
        if is_full:
            emit(25, "demucs", "กำลังแยกแทร็กเปียโนออกจากเสียงร้อง/กลองด้วย Demucs (CPU)...")
            demucs_out = job_tmp / "demucs_out"
            demucs_out.mkdir(parents=True, exist_ok=True)
            target_wav = separate_piano_demucs(extracted_wav, demucs_out, stem_mode=stem_mode)
            emit(65, "demucs", "แยกแทร็กเปียโนสำเร็จ กำลังเตรียมแกะโน้ต...")
        else:
            emit(35, "prepare", "เตรียมไฟล์เสียงเปียโนเดี่ยวเรียบร้อย กำลังโหลดโมเดลแกะโน้ต...")

        if engine == "transkun":
            emit(70, "transkun", "กำลังแกะโน้ตด้วย Transkun (เปียโนเฉพาะทาง CPU)...")
            midi_data = transcribe_with_transkun(target_wav, job_tmp / "transkun_raw.mid", ffmpeg_exe)
        else:
            emit(70, "basic_pitch", "กำลังแกะโน้ตเป็นไฟล์ MIDI ด้วย basic-pitch (ONNX CPU)...")
            from basic_pitch.inference import Model, predict

            onnx_path = find_onnx_model_path()
            model = Model(str(onnx_path))
            _, midi_data, _ = predict(
                str(target_wav),
                model_or_model_path=model,
                onset_threshold=0.60,
                frame_threshold=0.45,
                minimum_note_length=120.0,
                minimum_frequency=27.5,
                maximum_frequency=4186.0,
                multiple_pitch_bends=False,
            )

        emit(90, "postprocess", "กำลังกรองโน้ตขยะ จัดแยกมือซ้าย/ขวา และบันทึกไฟล์ MIDI...")
        clean_midi, duration, note_count = split_two_hands_midi(
            midi_data, split_pitch=split_pitch, filter_level=filter_level
        )
        if note_count == 0:
            raise RuntimeError("ไม่พบโน้ตเปียโนในไฟล์นี้ ลองเปลี่ยนโหมดหรือตรวจสอบระดับเสียงในคลิป")

        SONGS_DIR.mkdir(parents=True, exist_ok=True)
        slug = make_safe_slug(final_title)
        midi_filename = f"{slug}.mid"
        midi_out_path = SONGS_DIR / midi_filename
        clean_midi.write(str(midi_out_path))

        entry = {
            "id": slug,
            "title": final_title,
            "artist": final_artist,
            "difficulty": difficulty,
            "file": f"songs/{midi_filename}",
            "duration": duration,
            "noteCount": note_count,
            "mode": mode,
            "engine": engine,
            "filterLevel": filter_level,
            "addedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        update_songs_index(entry)
        emit(100, "done", f"แกะโน้ตสำเร็จ! พบ {note_count} โน้ต ({duration:.1f} วินาที)", {"song": entry})
        return entry
    finally:
        shutil.rmtree(job_tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Transcribe audio/video/URL to 2-hand piano MIDI")
    parser.add_argument("--input", default="", help="Input media file path")
    parser.add_argument("--url", default="", help="Video/audio URL for yt-dlp")
    parser.add_argument("--title", default="", help="Song title")
    parser.add_argument("--artist", default="", help="Artist or notes")
    parser.add_argument("--difficulty", default="ปานกลาง", help="Difficulty label")
    parser.add_argument("--mode", choices=["solo", "full"], default="solo")
    parser.add_argument("--split-pitch", type=int, default=60)
    parser.add_argument("--start-time", default="", help="Optional start time (e.g. 0:30)")
    parser.add_argument("--end-time", default="", help="Optional end time (e.g. 1:45)")
    parser.add_argument("--engine", choices=["basic_pitch", "transkun"], default="basic_pitch")
    parser.add_argument("--filter-level", choices=["normal", "strict"], default="normal")
    parser.add_argument("--stem-mode", choices=["piano", "other_mix"], default="piano")
    args = parser.parse_args()

    if not args.input and not args.url:
        emit(100, "error", "กรุณาระบุ --input หรือ --url")
        return 1

    try:
        transcribe_file(
            input_path=Path(args.input) if args.input else None,
            url=args.url or None,
            title=args.title,
            artist=args.artist,
            difficulty=args.difficulty,
            mode=args.mode,
            split_pitch=args.split_pitch,
            start_time=args.start_time,
            end_time=args.end_time,
            engine=args.engine,
            filter_level=args.filter_level,
            stem_mode=args.stem_mode,
        )
        return 0
    except Exception as exc:
        emit(100, "error", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
