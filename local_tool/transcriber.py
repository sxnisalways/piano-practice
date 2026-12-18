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
from collections.abc import Callable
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


def clean_demucs_stem_ffmpeg(
    ffmpeg_exe: str,
    input_wav: Path,
    output_wav: Path,
    highpass_hz: int = 55,
    lowpass_hz: int = 4500,
) -> Path:
    """Apply gentle bandpass filter to Demucs stem to suppress drum/bass/cymbal bleed."""
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(input_wav),
        "-af",
        f"highpass=f={highpass_hz},lowpass=f={lowpass_hz}",
        "-acodec",
        "pcm_s16le",
        str(output_wav),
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
    if proc.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"FFmpeg กรองแทร็ก Demucs ไม่สำเร็จ: {proc.stderr[-400:]}")
    return output_wav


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


def separate_cover_demucs(wav_path: Path, demucs_out_dir: Path) -> tuple[Path, Path, Path]:
    cmd = [
        sys.executable,
        "-m",
        "demucs",
        "-n",
        "htdemucs",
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
        raise RuntimeError(f"Demucs แยกแทร็ก 4-stem ไม่สำเร็จ: {proc.stderr[-500:]}")

    stem_dir = demucs_out_dir / "htdemucs" / wav_path.stem
    vocals_wav = stem_dir / "vocals.wav"
    bass_wav = stem_dir / "bass.wav"
    other_wav = stem_dir / "other.wav"
    if not vocals_wav.exists() or not bass_wav.exists() or not other_wav.exists():
        raise FileNotFoundError("ไม่พบไฟล์ vocals.wav / bass.wav / other.wav จาก Demucs")
    return vocals_wav, bass_wav, other_wav


def extract_vocal_melody_notes(vocals_wav: Path, filter_level: str = "normal") -> list[pretty_midi.Note]:
    import librosa
    from scipy.ndimage import median_filter

    y, sr = librosa.load(str(vocals_wav), sr=22050, mono=True)
    if y.size == 0:
        return []

    hop_length = 512
    frame_length = 2048
    rms = librosa.feature.rms(y=y, frame_length=frame_length, hop_length=hop_length)[0]
    p95 = float(np.percentile(rms, 95)) if rms.size else 0.0
    rms_thresh = max(0.012, 0.12 * p95)

    f0, voiced_flag, voiced_probs = librosa.pyin(
        y,
        fmin=float(librosa.note_to_hz("C3")),
        fmax=float(librosa.note_to_hz("C6")),
        sr=sr,
        frame_length=frame_length,
        hop_length=hop_length,
    )

    n_frames = min(len(f0), len(rms))
    valid = np.zeros(n_frames, dtype=bool)
    midi_f = np.zeros(n_frames, dtype=float)
    for i in range(n_frames):
        if (
            bool(voiced_flag[i])
            and np.isfinite(f0[i])
            and f0[i] > 0
            and float(voiced_probs[i]) >= 0.30
            and float(rms[i]) >= rms_thresh
        ):
            valid[i] = True
            midi_f[i] = float(librosa.hz_to_midi(f0[i]))

    if not np.any(valid):
        return []

    # Median filter across contiguous voiced segments to remove vibrato
    smoothed = np.full(n_frames, -1, dtype=int)
    idx = 0
    while idx < n_frames:
        if not valid[idx]:
            idx += 1
            continue
        end_idx = idx
        while end_idx < n_frames and valid[end_idx]:
            end_idx += 1
        seg = midi_f[idx:end_idx]
        win = min(7, len(seg) if len(seg) % 2 == 1 else max(1, len(seg) - 1))
        if win >= 3:
            seg = median_filter(seg, size=win, mode="nearest")
        smoothed[idx:end_idx] = np.rint(seg).astype(int)
        idx = end_idx

    # Bridge tiny unvoiced gaps (<= 3 frames ~ 0.07s) between identical pitches
    i = 0
    while i < n_frames:
        if smoothed[i] == -1:
            j = i
            while j < n_frames and smoothed[j] == -1:
                j += 1
            if i > 0 and j < n_frames and (j - i) <= 3 and smoothed[i - 1] == smoothed[j]:
                smoothed[i:j] = smoothed[i - 1]
            i = j
        else:
            i += 1

    min_dur = 0.15 if filter_level == "strict" else 0.12
    frame_dur = hop_length / float(sr)
    notes: list[pretty_midi.Note] = []

    i = 0
    while i < n_frames:
        p = int(smoothed[i])
        if p < 0:
            i += 1
            continue
        j = i + 1
        while j < n_frames and int(smoothed[j]) == p:
            j += 1
        start_t = i * frame_dur
        end_t = j * frame_dur
        if (end_t - start_t) >= min_dur:
            seg_rms = float(np.mean(rms[i:j]))
            norm_vel = min(1.0, seg_rms / max(p95, 1e-4))
            vel = int(round(68 + norm_vel * 37))
            notes.append(
                pretty_midi.Note(
                    velocity=max(65, min(105, vel)),
                    pitch=p,
                    start=float(start_t),
                    end=float(end_t),
                )
            )
        i = j

    if not notes:
        return []

    # Keep melody comfortably in Right Hand above C3-B3 chords
    median_pitch = float(np.median([n.pitch for n in notes]))
    shift = 12 if median_pitch < 60 else 0
    cleaned: list[pretty_midi.Note] = []
    for n in notes:
        p = max(55, min(96, n.pitch + shift))
        n.pitch = p
        if cleaned and cleaned[-1].end > n.start - 0.02:
            cleaned[-1].end = n.start - 0.02
            if cleaned[-1].end - cleaned[-1].start < 0.08:
                cleaned.pop()
        cleaned.append(n)

    return cleaned


def extract_accomp_chord_notes(bass_wav: Path, other_wav: Path, filter_level: str = "normal") -> list[pretty_midi.Note]:
    import librosa

    sr = 22050
    y_b, _ = librosa.load(str(bass_wav), sr=sr, mono=True)
    y_o, _ = librosa.load(str(other_wav), sr=sr, mono=True)
    min_len = min(len(y_b), len(y_o))
    if min_len == 0:
        return []

    y_b = y_b[:min_len]
    y_o = y_o[:min_len]
    accomp = 0.65 * y_b + 0.65 * y_o
    peak = float(np.max(np.abs(accomp)))
    if peak > 0.95:
        accomp = accomp * (0.95 / peak)

    total_dur = min_len / float(sr)
    hop_length = 512

    chroma_full = librosa.feature.chroma_cqt(y=accomp, sr=sr, hop_length=hop_length)
    bass_rms = float(np.sqrt(np.mean(np.square(y_b))))
    if bass_rms > 0.004:
        chroma_bass = librosa.feature.chroma_cqt(
            y=y_b, sr=sr, hop_length=hop_length, fmin=float(librosa.note_to_hz("C2")), n_octaves=2
        )
        chroma = 0.65 * chroma_full + 0.35 * chroma_bass
    else:
        chroma = chroma_full

    rms = librosa.feature.rms(y=accomp, frame_length=2048, hop_length=hop_length)[0]

    # Build beat-aligned windows (2 beats normal, 4 beats strict)
    beats_per_chord = 4 if filter_level == "strict" else 2
    windows: list[tuple[float, float]] = []
    try:
        _, beat_frames = librosa.beat.beat_track(y=accomp, sr=sr, hop_length=hop_length)
        beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length)
        if len(beat_times) >= 4:
            grid = [0.0] + [float(t) for t in beat_times[::beats_per_chord] if t > 0.15]
            if total_dur - grid[-1] > 0.25:
                grid.append(total_dur)
            for idx in range(len(grid) - 1):
                if grid[idx + 1] - grid[idx] >= 0.25:
                    windows.append((grid[idx], grid[idx + 1]))
    except Exception:
        windows = []

    if len(windows) < 2:
        step = 2.0 if filter_level == "strict" else 1.5
        t_cur = 0.0
        windows = []
        while t_cur < total_dur - 0.15:
            t_next = min(total_dur, t_cur + step)
            windows.append((t_cur, t_next))
            t_cur = t_next

    # 24 Major / Minor chord templates
    maj_base = np.array([1.0, 0, 0, 0, 0.85, 0, 0, 0.9, 0, 0, 0, 0], dtype=float)
    min_base = np.array([1.0, 0, 0, 0.85, 0, 0, 0, 0.9, 0, 0, 0, 0], dtype=float)
    templates: list[tuple[int, tuple[int, int, int], np.ndarray]] = []
    for root in range(12):
        maj_t = np.roll(maj_base, root)
        min_t = np.roll(min_base, root)
        templates.append((root, (0, 4, 7), maj_t / np.linalg.norm(maj_t)))
        templates.append((root, (0, 3, 7), min_t / np.linalg.norm(min_t)))

    raw_chords: list[tuple[float, float, int, tuple[int, int, int]]] = []
    prev_idx: int | None = None
    frame_times = librosa.frames_to_time(np.arange(chroma.shape[1]), sr=sr, hop_length=hop_length)

    for t0, t1 in windows:
        mask = (frame_times >= t0) & (frame_times < t1)
        if not np.any(mask):
            continue
        win_rms = float(np.mean(rms[mask[: len(rms)]])) if len(rms) >= len(mask) else float(np.mean(rms))
        if win_rms < 0.008:
            prev_idx = None
            continue
        vec = np.mean(chroma[:, mask], axis=1)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-6:
            continue
        vec = vec / norm

        best_idx = 0
        best_score = -1.0
        for c_idx, (_, _, tmpl) in enumerate(templates):
            score = float(np.dot(vec, tmpl)) + (0.04 if c_idx == prev_idx else 0.0)
            if score > best_score:
                best_score = score
                best_idx = c_idx

        prev_idx = best_idx
        root_pc, intervals, _ = templates[best_idx]
        if (
            raw_chords
            and raw_chords[-1][2] == root_pc
            and raw_chords[-1][3] == intervals
            and abs(raw_chords[-1][1] - t0) < 0.05
            and (t1 - raw_chords[-1][0]) <= 4.0
        ):
            old_t0, _, _, _ = raw_chords[-1]
            raw_chords[-1] = (old_t0, t1, root_pc, intervals)
        else:
            raw_chords.append((t0, t1, root_pc, intervals))

    # Voice chords cleanly inside C3-B3 (MIDI 48-59)
    lh_notes: list[pretty_midi.Note] = []
    for t0, t1, root_pc, intervals in raw_chords:
        end_t = max(t0 + 0.15, t1 - 0.04)
        pitches = sorted(48 + ((root_pc + iv) % 12) for iv in intervals)
        for p in pitches:
            lh_notes.append(pretty_midi.Note(velocity=62, pitch=p, start=float(t0), end=float(end_t)))
    return lh_notes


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


def _clone_note(n: pretty_midi.Note, start: float | None = None, end: float | None = None, velocity: int | None = None) -> pretty_midi.Note:
    cloned = pretty_midi.Note(
        velocity=int(n.velocity if velocity is None else velocity),
        pitch=int(n.pitch),
        start=float(n.start if start is None else start),
        end=float(n.end if end is None else end),
    )
    if hasattr(n, "_hand"):
        cloned._hand = n._hand  # type: ignore[attr-defined]
    return cloned


def apply_sustain_pedal(raw_midi: pretty_midi.PrettyMIDI) -> pretty_midi.PrettyMIDI:
    """Extend note durations using CC64 (>=64 down, <64 up) without altering MIDI if no CC64 exists."""
    non_drum_cc64: list[pretty_midi.ControlChange] = []
    for inst in raw_midi.instruments:
        if getattr(inst, "is_drum", False):
            continue
        for cc in inst.control_changes:
            if cc.number == 64:
                non_drum_cc64.append(cc)

    if not non_drum_cc64:
        return raw_midi

    non_drum_cc64.sort(key=lambda c: c.time)
    tempo_times, tempo_bpms = raw_midi.get_tempo_changes()
    init_tempo = float(tempo_bpms[0]) if len(tempo_bpms) > 0 else 120.0
    out = pretty_midi.PrettyMIDI(resolution=raw_midi.resolution, initial_tempo=init_tempo)
    midi_end = float(raw_midi.get_end_time())

    def _build_intervals(cc_list: list[pretty_midi.ControlChange]) -> list[tuple[float, float]]:
        intervals: list[tuple[float, float]] = []
        down_t: float | None = None
        for cc in sorted(cc_list, key=lambda c: c.time):
            if cc.value >= 64:
                if down_t is None:
                    down_t = float(cc.time)
            else:
                if down_t is not None:
                    if float(cc.time) > down_t:
                        intervals.append((down_t, float(cc.time)))
                    down_t = None
        if down_t is not None and midi_end > down_t:
            intervals.append((down_t, midi_end))
        return intervals

    global_intervals = _build_intervals(non_drum_cc64)

    for inst in raw_midi.instruments:
        new_inst = pretty_midi.Instrument(
            program=inst.program,
            is_drum=inst.is_drum,
            name=inst.name,
        )
        if getattr(inst, "is_drum", False):
            new_inst.notes = [_clone_note(n) for n in inst.notes]
            new_inst.control_changes = list(inst.control_changes)
            out.instruments.append(new_inst)
            continue

        inst_cc64 = [cc for cc in inst.control_changes if cc.number == 64]
        intervals = _build_intervals(inst_cc64) if inst_cc64 else global_intervals

        by_pitch: dict[int, list[pretty_midi.Note]] = {}
        for n in inst.notes:
            by_pitch.setdefault(int(n.pitch), []).append(n)

        extended_notes: list[pretty_midi.Note] = []
        for pitch_notes in by_pitch.values():
            pitch_notes.sort(key=lambda x: (x.start, x.end))
            for idx, n in enumerate(pitch_notes):
                new_end = float(n.end)
                nxt = pitch_notes[idx + 1] if idx + 1 < len(pitch_notes) else None
                for p_start, p_end in intervals:
                    if p_start <= new_end < p_end:
                        extended = p_end
                        if nxt is not None:
                            extended = min(extended, float(nxt.start) - 0.025)
                        new_end = max(new_end, extended)
                        break
                extended_notes.append(_clone_note(n, end=new_end))

        extended_notes.sort(key=lambda x: (x.start, x.pitch))
        new_inst.notes = extended_notes
        out.instruments.append(new_inst)

    return out


def filter_octave_ghosts(
    notes: list[pretty_midi.Note],
    max_dur: float = 0.180,
    onset_tol: float = 0.035,
    vel_ratio: float = 0.70,
) -> list[pretty_midi.Note]:
    """Remove short, quiet +1 octave harmonic ghosts triggered alongside a louder lower note."""
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in notes:
        by_pitch.setdefault(int(n.pitch), []).append(n)

    kept: list[pretty_midi.Note] = []
    for n in notes:
        dur = float(n.end) - float(n.start)
        is_ghost = False
        if dur < max_dur:
            for base in by_pitch.get(int(n.pitch) - 12, []):
                if abs(float(n.start) - float(base.start)) <= onset_tol and n.velocity < vel_ratio * base.velocity:
                    is_ghost = True
                    break
        if not is_ghost:
            kept.append(_clone_note(n))
    return kept


def merge_same_pitch_fragments(
    notes: list[pretty_midi.Note],
    min_dur: float = 0.05,
    dedup_gap: float = 0.04,
    short_gap_sec: float = 0.015,
    soft_gap_sec: float = 0.045,
    soft_vel_ratio: float = 0.85,
    soft_max_dur: float = 0.140,
    overlap_trim_sec: float = 0.020,
) -> list[pretty_midi.Note]:
    """Merge fragmented same-pitch notes and trim overlaps cleanly."""
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in notes:
        by_pitch.setdefault(int(n.pitch), []).append(_clone_note(n))

    merged_all: list[pretty_midi.Note] = []
    for pitch_notes in by_pitch.values():
        pitch_notes.sort(key=lambda x: (x.start, -x.velocity))
        merged: list[pretty_midi.Note] = []
        for n in pitch_notes:
            if not merged:
                merged.append(n)
                continue
            prev = merged[-1]
            if dedup_gap > 0.0 and (n.start - prev.start) < dedup_gap:
                prev.velocity = max(prev.velocity, n.velocity)
                prev.end = max(prev.end, n.end)
                continue

            gap = float(n.start) - float(prev.end)
            if gap < 0.0:
                prev.end = float(n.start) - overlap_trim_sec
                if (prev.end - prev.start) < min_dur * 0.75:
                    merged.pop()
                merged.append(n)
            elif gap < short_gap_sec:
                prev.end = max(float(prev.end), float(n.end))
                prev.velocity = max(prev.velocity, n.velocity)
            elif gap <= soft_gap_sec:
                dur = float(n.end) - float(n.start)
                if n.velocity <= prev.velocity * soft_vel_ratio and dur < soft_max_dur:
                    prev.end = max(float(prev.end), float(n.end))
                else:
                    merged.append(n)
            else:
                merged.append(n)
        merged_all.extend(merged)

    merged_all.sort(key=lambda x: (x.start, x.pitch))
    return merged_all


def _is_arpeggio_chain(chain: list[pretty_midi.Note], snap_sec: float) -> bool:
    """Detect whether a close-onset chain represents a continuous arpeggio/run rather than chord jitter."""
    slices_map: dict[float, list[int]] = {}
    for n in chain:
        key = round(float(n.start), 4)
        slices_map.setdefault(key, []).append(int(n.pitch))

    if len(slices_map) < 3:
        return False

    ordered = sorted(slices_map.items(), key=lambda kv: kv[0])
    span = ordered[-1][0] - ordered[0][0]
    step_gaps = [ordered[i + 1][0] - ordered[i][0] for i in range(len(ordered) - 1)]
    rep_pitches = [sum(ps) / len(ps) for _, ps in ordered]

    ascending = all(rep_pitches[i] < rep_pitches[i + 1] for i in range(len(rep_pitches) - 1))
    descending = all(rep_pitches[i] > rep_pitches[i + 1] for i in range(len(rep_pitches) - 1))
    is_monotonic = ascending or descending

    if len(ordered) >= 4 and span > snap_sec:
        return True
    if is_monotonic and (span > snap_sec or (span >= 0.75 * snap_sec and min(step_gaps) >= 0.015)):
        return True
    return False


def _split_chord_subclusters(chain: list[pretty_midi.Note], snap_sec: float) -> list[list[pretty_midi.Note]]:
    """Split a non-arpeggio chain into sub-clusters with unique pitches and span <= snap_sec."""
    if not chain:
        return []
    pitches = [n.pitch for n in chain]
    has_dup = len(set(pitches)) < len(pitches)
    span = float(chain[-1].start) - float(chain[0].start)

    if not has_dup and span <= snap_sec:
        return [chain]
    if len(chain) == 1:
        return [chain]

    # Prefer splitting at the largest time gap; if all gaps are 0, split at first duplicate pitch
    gaps = [float(chain[i + 1].start) - float(chain[i].start) for i in range(len(chain) - 1)]
    max_gap = max(gaps)
    if max_gap > 1e-6:
        split_idx = gaps.index(max_gap) + 1
    else:
        seen: set[int] = set()
        split_idx = len(chain) // 2
        for i, n in enumerate(chain):
            if n.pitch in seen:
                split_idx = max(1, i)
                break
            seen.add(n.pitch)

    left = _split_chord_subclusters(chain[:split_idx], snap_sec)
    right = _split_chord_subclusters(chain[split_idx:], snap_sec)
    return left + right


def snap_chord_onsets(
    notes: list[pretty_midi.Note],
    snap_ms: float = 35.0,
    min_dur: float = 0.05,
) -> list[pretty_midi.Note]:
    """Snap staggered cross-pitch chord onsets to cluster median while preserving arpeggios and min duration."""
    if not notes:
        return []

    cloned = [_clone_note(n) for n in notes]
    cloned.sort(key=lambda x: (x.start, x.pitch))
    if len(cloned) < 2:
        cloned[0].end = max(float(cloned[0].end), float(cloned[0].start) + min_dur)
        return cloned

    snap_sec = snap_ms / 1000.0
    chains: list[list[pretty_midi.Note]] = []
    cur: list[pretty_midi.Note] = [cloned[0]]
    for n in cloned[1:]:
        if float(n.start) - float(cur[-1].start) <= snap_sec:
            cur.append(n)
        else:
            chains.append(cur)
            cur = [n]
    chains.append(cur)

    for chain in chains:
        if _is_arpeggio_chain(chain, snap_sec):
            continue
        for sub in _split_chord_subclusters(chain, snap_sec):
            distinct_t = {round(float(n.start), 4) for n in sub}
            if len(sub) >= 2 and len(distinct_t) >= 2:
                median_start = max(0.0, float(np.median([n.start for n in sub])))
                for n in sub:
                    n.start = median_start
                    if float(n.end) < median_start + min_dur:
                        n.end = median_start + min_dur

    # Guarantee end >= start + min_dur and no same-pitch overlap introduced by snapping
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in cloned:
        n.end = max(float(n.end), float(n.start) + min_dur)
        by_pitch.setdefault(int(n.pitch), []).append(n)

    final_notes: list[pretty_midi.Note] = []
    for pitch_notes in by_pitch.values():
        pitch_notes.sort(key=lambda x: (x.start, x.end))
        for i in range(len(pitch_notes) - 1):
            prev = pitch_notes[i]
            curr = pitch_notes[i + 1]
            if prev.end > curr.start - 0.015:
                if curr.start - 0.015 >= prev.start + min_dur:
                    prev.end = curr.start - 0.015
                else:
                    curr.start = prev.end + 0.015
                    curr.end = max(float(curr.end), float(curr.start) + min_dur)
        final_notes.extend(pitch_notes)

    final_notes.sort(key=lambda x: (x.start, x.pitch))
    return final_notes


def limit_polyphony(
    notes: list[pretty_midi.Note],
    max_polyphony: int = 14,
    min_dur: float = 0.05,
) -> list[pretty_midi.Note]:
    """Keep at most `max_polyphony` simultaneous notes, protecting the highest and lowest active pitches."""
    ordered = sorted(notes, key=lambda x: (x.start, -x.velocity))
    survived: list[pretty_midi.Note] = []
    active: list[pretty_midi.Note] = []

    for n in ordered:
        active = [a for a in active if a.end > n.start + 0.005]
        active.append(n)
        survived.append(n)

        while len(active) > max_polyphony:
            highest = max(active, key=lambda a: (a.pitch, a.velocity))
            lowest = min(active, key=lambda a: (a.pitch, -a.velocity))
            protected_ids = {id(highest), id(lowest)}
            candidates = [a for a in active if id(a) not in protected_ids]
            if not candidates:
                candidates = list(active)
            victim = min(candidates, key=lambda a: (a.velocity, a.end - a.start))
            active.remove(victim)
            if victim.start < n.start and (n.start - 0.015 - victim.start) >= min_dur:
                victim.end = n.start - 0.015
            else:
                if victim in survived:
                    survived.remove(victim)

    return survived


def estimate_beats_from_audio(audio_wav_path: Path | str) -> tuple[np.ndarray, float | None, str]:
    """Estimate real beat timestamps and average BPM from an audio WAV file."""
    import librosa

    y, sr = librosa.load(str(audio_wav_path), sr=22050, mono=True)
    if y.size == 0 or len(y) / float(sr) < 2.0:
        return (
            np.array([], dtype=float),
            None,
            "ไฟล์เสียงสั้นเกินไป (< 2 วินาที) ข้ามการจับบีตอัตโนมัติ",
        )

    hop_length = 512
    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop_length)
    if onset_env.size == 0 or float(np.percentile(onset_env, 95)) < 0.5:
        return (
            np.array([], dtype=float),
            None,
            "ไม่พบจุดเริ่มจังหวะที่ชัดเจนในเสียง ข้ามการจับบีตอัตโนมัติ",
        )

    _, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=hop_length)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length).astype(float)

    if len(beat_times) < 6:
        return (
            np.array([], dtype=float),
            None,
            f"พบตำแหน่งบีตน้อยเกินไป ({len(beat_times)} บีต) ข้ามการดึงเข้าจังหวะอัตโนมัติ",
        )

    ibis = np.diff(beat_times)
    median_ibi = float(np.median(ibis))
    mean_ibi = float(np.mean(ibis))
    if median_ibi <= 0 or not (40.0 <= 60.0 / median_ibi <= 220.0):
        return (
            np.array([], dtype=float),
            None,
            "ค่าความเร็วบีตอยู่นอกช่วงเปียโนปกติ (40–220 BPM) ข้ามการดึงเข้าจังหวะอัตโนมัติ",
        )

    ibi_cv = float(np.std(ibis) / mean_ibi) if mean_ibi > 0 else 1.0
    if ibi_cv > 0.35:
        return (
            np.array([], dtype=float),
            None,
            f"จังหวะบีตไม่สม่ำเสมอพอ (CV={ibi_cv:.2f}) ข้ามการดึงเข้าจังหวะอัตโนมัติ",
        )

    beat_peaks = [
        float(np.max(onset_env[max(0, int(bf) - 1) : min(len(onset_env), int(bf) + 2)]))
        for bf in beat_frames
    ]
    beat_peak_mean = float(np.mean(beat_peaks)) if beat_peaks else 0.0
    env_mean = float(np.mean(onset_env))
    if env_mean > 0 and beat_peak_mean < 0.75 * env_mean:
        return (
            np.array([], dtype=float),
            None,
            "ตำแหน่งบีตไม่สอดคล้องกับพลังงานเสียง ข้ามการดึงเข้าจังหวะอัตโนมัติ",
        )

    estimated_bpm = round(60.0 / mean_ibi, 2)
    return (
        beat_times,
        estimated_bpm,
        f"จับบีตจริงได้ {len(beat_times)} บีต (เฉลี่ย {estimated_bpm:.1f} BPM)",
    )


def quantize_notes_to_beats(
    notes: list[pretty_midi.Note],
    audio_wav_path: Path | str,
    grid: str = "1/16",
    strength: float = 0.0,
    tolerance_sec: float = 0.06,
    min_dur: float = 0.05,
) -> tuple[list[pretty_midi.Note], float | None, str]:
    """Softly pull note onsets toward an adaptive per-beat 1/8 or 1/16 grid derived from real audio beats."""
    if grid not in ("1/8", "1/16"):
        raise ValueError(f"Unsupported quantize grid: {grid} (expected '1/8' or '1/16')")

    cloned = [_clone_note(n) for n in notes]
    beat_times, estimated_bpm, beat_msg = estimate_beats_from_audio(audio_wav_path)
    if estimated_bpm is None or len(beat_times) < 6:
        return cloned, None, beat_msg

    strength = max(0.0, min(1.0, float(strength)))
    if strength <= 0.0 or not cloned:
        return (
            cloned,
            estimated_bpm,
            f"{beat_msg} (ปิดการดึงเข้าจังหวะ 0% — บันทึก Tempo {estimated_bpm:.1f} BPM ลง MIDI)",
        )

    subdivs = 2 if grid == "1/8" else 4
    grid_pts: list[float] = []

    first_step = float(beat_times[1] - beat_times[0]) / subdivs
    if first_step > 1e-4:
        t = float(beat_times[0]) - first_step
        while t >= 0.0:
            grid_pts.append(t)
            t -= first_step

    for b0, b1 in zip(beat_times[:-1], beat_times[1:]):
        step = float(b1 - b0) / subdivs
        for k in range(subdivs):
            grid_pts.append(float(b0) + k * step)

    grid_pts.append(float(beat_times[-1]))

    max_note_end = max(float(n.end) for n in cloned)
    last_step = float(beat_times[-1] - beat_times[-2]) / subdivs
    if last_step > 1e-4:
        t = float(beat_times[-1]) + last_step
        limit_t = max_note_end + 1.0
        while t <= limit_t:
            grid_pts.append(t)
            t += last_step

    grid_times = np.array(sorted(grid_pts), dtype=float)
    moved = 0
    for n in cloned:
        idx = int(np.searchsorted(grid_times, float(n.start)))
        candidates: list[float] = []
        if idx > 0:
            candidates.append(float(grid_times[idx - 1]))
        if idx < len(grid_times):
            candidates.append(float(grid_times[idx]))
        if not candidates:
            continue
        nearest = min(candidates, key=lambda g: abs(g - float(n.start)))
        if abs(nearest - float(n.start)) <= tolerance_sec:
            shift = (nearest - float(n.start)) * strength
            new_start = max(0.0, float(n.start) + shift)
            if abs(new_start - float(n.start)) > 1e-6:
                moved += 1
            n.start = new_start
            n.end = max(float(n.end), new_start + min_dur)

    # Guarantee end >= start + min_dur and no same-pitch overlap introduced by quantization
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in cloned:
        n.end = max(float(n.end), float(n.start) + min_dur)
        by_pitch.setdefault(int(n.pitch), []).append(n)

    final_notes: list[pretty_midi.Note] = []
    for pitch_notes in by_pitch.values():
        pitch_notes.sort(key=lambda x: (x.start, x.end))
        for i in range(len(pitch_notes) - 1):
            prev = pitch_notes[i]
            curr = pitch_notes[i + 1]
            if prev.end > curr.start - 0.015:
                if curr.start - 0.015 >= prev.start + min_dur:
                    prev.end = curr.start - 0.015
                else:
                    curr.start = prev.end + 0.015
                    curr.end = max(float(curr.end), float(curr.start) + min_dur)
        final_notes.extend(pitch_notes)

    final_notes.sort(key=lambda x: (x.start, x.pitch))
    return (
        final_notes,
        estimated_bpm,
        f"{beat_msg} | ดึงโน้ตเข้ากริด {grid} ({int(round(strength * 100))}%) จำนวน {moved}/{len(final_notes)} โน้ต",
    )


def split_two_hands_midi(
    raw_midi: pretty_midi.PrettyMIDI,
    split_pitch: int = 60,
    filter_level: str = "normal",
    use_sustain_pedal: bool = True,
    filter_octave_ghosts_enabled: bool = False,
    merge_fragments: bool = True,
    snap_chords: bool = True,
    snap_ms: float = 35.0,
    limit_polyphony_enabled: bool = True,
    audio_wav_path: Path | str | None = None,
    quantize_strength: float = 0.0,
    quantize_grid: str = "1/16",
    quantize_tolerance_sec: float = 0.06,
    log_fn: Callable[[str], None] | None = None,
    min_vel_override: int | None = None,
) -> tuple[pretty_midi.PrettyMIDI, float, int]:
    _, tempo_bpms = raw_midi.get_tempo_changes()
    init_tempo = float(tempo_bpms[0]) if len(tempo_bpms) > 0 else 120.0

    if filter_level == "strict":
        min_dur, min_vel, dedup_gap, max_polyphony = 0.12, 45, 0.10, 6
    else:
        min_dur, min_vel, dedup_gap, max_polyphony = 0.05, 20, 0.04, 14

    if min_vel_override is not None:
        min_vel = max(min_vel, int(min_vel_override))

    # (a) Apply CC64 sustain pedal extension if present
    working_midi = apply_sustain_pedal(raw_midi) if use_sustain_pedal else raw_midi

    # 1. Collect valid notes, filtering out ultra-short/ultra-quiet noise (ignore pitch bends)
    notes: list[pretty_midi.Note] = []
    for inst in working_midi.instruments:
        if getattr(inst, "is_drum", False):
            continue
        for n in inst.notes:
            dur = float(n.end) - float(n.start)
            vel = int(n.velocity)
            if dur < min_dur or vel < min_vel:
                continue
            pitch = max(21, min(108, int(n.pitch)))
            notes.append(
                pretty_midi.Note(
                    velocity=max(min_vel, min(127, vel)),
                    pitch=pitch,
                    start=float(n.start),
                    end=float(n.end),
                )
            )

    # (b) Filter +1 octave harmonic ghost notes (opt-in via parameter)
    if filter_octave_ghosts_enabled:
        notes = filter_octave_ghosts(notes)

    # (c) Merge same-pitch fragments & resolve overlaps
    if merge_fragments:
        notes = merge_same_pitch_fragments(notes, min_dur=min_dur, dedup_gap=dedup_gap)
    else:
        by_pitch: dict[int, list[pretty_midi.Note]] = {}
        for n in notes:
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
                        prev.end = n.start - 0.020
                        if prev.end - prev.start < min_dur * 0.75:
                            deduped.pop()
                deduped.append(n)
            deduped_all.extend(deduped)
        notes = deduped_all

    # (d) Snap staggered chord onsets to cluster median (preserving arpeggios)
    if snap_chords and snap_ms > 0.0:
        notes = snap_chord_onsets(notes, snap_ms=snap_ms, min_dur=min_dur)

    # Optional per-beat adaptive quantization & real tempo estimation
    if audio_wav_path is not None:
        notes, estimated_bpm, q_msg = quantize_notes_to_beats(
            notes,
            audio_wav_path=audio_wav_path,
            grid=quantize_grid,
            strength=quantize_strength,
            tolerance_sec=quantize_tolerance_sec,
            min_dur=min_dur,
        )
        if log_fn is not None:
            log_fn(q_msg)
        if estimated_bpm is not None:
            init_tempo = estimated_bpm

    # (e) Polyphony limiter: keep at most max_polyphony simultaneous notes (protecting highest & lowest)
    if limit_polyphony_enabled:
        notes = limit_polyphony(notes, max_polyphony=max_polyphony, min_dur=min_dur)

    out = pretty_midi.PrettyMIDI(resolution=480, initial_tempo=init_tempo)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")

    for note in notes:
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
    snap_ms: float = 35.0,
    quantize_strength: float = 0.0,
    quantize_grid: str = "1/16",
    filter_octave_ghosts: bool = False,
    cover_style: str = "pop",
) -> dict:
    if snap_ms < 0.0:
        raise ValueError("ค่า snap_ms ต้องไม่ติดลบ")
    if not (0.0 <= quantize_strength <= 1.0):
        raise ValueError("ค่า quantize_strength ต้องอยู่ระหว่าง 0.0 ถึง 1.0")
    if quantize_grid not in ("1/8", "1/16"):
        raise ValueError("ค่า quantize_grid ต้องเป็น '1/8' หรือ '1/16'")
    if cover_style not in ("ballad", "pop", "rhythmic"):
        raise ValueError("ค่า cover_style ต้องเป็น 'ballad', 'pop' หรือ 'rhythmic'")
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

        emit(12, "ffmpeg", "กำลังดึงเสียงเป็น WAV 44100 Hz ด้วย FFmpeg...")
        is_full = mode in ("full", "piano_cover")
        use_stereo = is_full or engine == "transkun"
        extracted_wav = job_tmp / "audio_input.wav"
        extract_audio_ffmpeg(
            ffmpeg_exe=ffmpeg_exe,
            input_path=media_path,
            wav_path=extracted_wav,
            stereo=use_stereo,
            sample_rate=44100,
            start_sec=start_sec,
            end_sec=end_sec,
        )

        if mode == "piano_cover":
            try:
                from pop2piano_engine import transcribe_pop2piano

                emit(18, "pop2piano", f"กำลังเริ่ม AI Pop2Piano (สไตล์ {cover_style}) เรียบเรียงเปียโน 2 มือ...")
                raw_cover_midi = transcribe_pop2piano(
                    extracted_wav,
                    cover_style=cover_style,
                    progress_fn=lambda pct, stage, msg: emit(pct, stage, msg),
                    split_pitch=split_pitch,
                )
                emit(88, "postprocess", "กำลังจัดระเบียบโน้ต รวบคอร์ด และแยกมือซ้าย/ขวาสำหรับ Falling Notes...")
                clean_midi, duration, note_count = split_two_hands_midi(
                    raw_cover_midi,
                    split_pitch=split_pitch,
                    filter_level=filter_level,
                    filter_octave_ghosts_enabled=filter_octave_ghosts,
                    merge_fragments=True,
                    snap_chords=snap_ms > 0.0,
                    snap_ms=snap_ms,
                    limit_polyphony_enabled=True,
                    audio_wav_path=extracted_wav,
                    quantize_strength=quantize_strength,
                    quantize_grid=quantize_grid,
                    log_fn=lambda msg: emit(94, "quantize", msg),
                )
                final_engine = "pop2piano"
            except Exception as exc:
                emit(20, "fallback", f"โหลด/รัน Pop2Piano ไม่สำเร็จ ({exc}) กำลังสลับใช้โหมดสำรอง (Demucs + เมโลดี้/คอร์ด)...")
                demucs_out = job_tmp / "demucs_out"
                demucs_out.mkdir(parents=True, exist_ok=True)
                vocals_wav, bass_wav, other_wav = separate_cover_demucs(extracted_wav, demucs_out)

                emit(60, "melody", "กำลังแกะเมโลดี้เสียงร้องเป็นมือขวา (ทีละ 1 โน้ต)...")
                rh_notes = extract_vocal_melody_notes(vocals_wav, filter_level=filter_level)

                emit(80, "chords", "กำลังวิเคราะห์คอร์ดดนตรีประกอบเป็นมือซ้าย (C3–B3)...")
                lh_notes = extract_accomp_chord_notes(bass_wav, other_wav, filter_level=filter_level)

                clean_midi = pretty_midi.PrettyMIDI(initial_tempo=120)
                rh_inst = pretty_midi.Instrument(program=0, name="Right Hand")
                lh_inst = pretty_midi.Instrument(program=0, name="Left Hand")
                rh_inst.notes = rh_notes
                lh_inst.notes = lh_notes
                clean_midi.instruments.extend([rh_inst, lh_inst])
                note_count = len(rh_notes) + len(lh_notes)
                duration = round(float(clean_midi.get_end_time()), 2) if note_count > 0 else 0.0
                final_engine = "piano_cover"
        else:
            target_wav = extracted_wav
            if mode == "full":
                emit(25, "demucs", "กำลังแยกแทร็กเปียโนออกจากเสียงร้อง/กลองด้วย Demucs (CPU)...")
                demucs_out = job_tmp / "demucs_out"
                demucs_out.mkdir(parents=True, exist_ok=True)
                raw_stem_wav = separate_piano_demucs(extracted_wav, demucs_out, stem_mode=stem_mode)
                emit(64, "filter", "กำลังกรองเสียงเบสต่ำ/ฉาบรั่วจากแทร็กแยก (highpass 55Hz, lowpass 4500Hz)...")
                target_wav = clean_demucs_stem_ffmpeg(ffmpeg_exe, raw_stem_wav, job_tmp / "piano_cleaned.wav")
                emit(66, "demucs", "แยกและกรองแทร็กเปียโนสำเร็จ กำลังเตรียมแกะโน้ต...")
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
                onset_th = 0.60 if filter_level == "strict" else 0.50
                frame_th = 0.45 if filter_level == "strict" else 0.30
                min_len_ms = 120.0 if filter_level == "strict" else 50.0
                _, midi_data, _ = predict(
                    str(target_wav),
                    model_or_model_path=model,
                    onset_threshold=onset_th,
                    frame_threshold=frame_th,
                    minimum_note_length=min_len_ms,
                    minimum_frequency=27.5,
                    maximum_frequency=4186.0,
                    multiple_pitch_bends=False,
                )

            emit(90, "postprocess", "กำลังกรองโน้ตขยะ จัดแยกมือซ้าย/ขวา และบันทึกไฟล์ MIDI...")
            clean_midi, duration, note_count = split_two_hands_midi(
                midi_data,
                split_pitch=split_pitch,
                filter_level=filter_level,
                filter_octave_ghosts_enabled=filter_octave_ghosts,
                snap_chords=snap_ms > 0.0,
                snap_ms=snap_ms,
                audio_wav_path=extracted_wav,
                quantize_strength=quantize_strength,
                quantize_grid=quantize_grid,
                log_fn=lambda msg: emit(94, "quantize", msg),
                min_vel_override=28 if mode == "full" else None,
            )
            final_engine = engine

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
            "engine": final_engine,
            "filterLevel": filter_level,
            "addedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        if mode == "piano_cover":
            entry["coverStyle"] = cover_style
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
    parser.add_argument("--mode", choices=["solo", "full", "piano_cover"], default="solo")
    parser.add_argument("--split-pitch", type=int, default=60)
    parser.add_argument("--start-time", default="", help="Optional start time (e.g. 0:30)")
    parser.add_argument("--end-time", default="", help="Optional end time (e.g. 1:45)")
    parser.add_argument("--engine", choices=["basic_pitch", "transkun"], default="basic_pitch")
    parser.add_argument("--filter-level", choices=["normal", "strict"], default="normal")
    parser.add_argument("--stem-mode", choices=["piano", "other_mix"], default="piano")
    parser.add_argument("--snap-ms", type=float, default=35.0, help="Chord onset snap window in ms (0 to disable)")
    parser.add_argument("--quantize-strength", type=float, default=0.0, help="Beat quantization strength 0.0-1.0")
    parser.add_argument("--quantize-grid", choices=["1/8", "1/16"], default="1/16", help="Beat quantization grid")
    parser.add_argument("--filter-octave-ghosts", action="store_true", default=False, help="Enable +1 octave ghost filter")
    parser.add_argument("--cover-style", choices=["ballad", "pop", "rhythmic"], default="pop", help="Pop2Piano arrangement style")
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
            snap_ms=args.snap_ms,
            quantize_strength=args.quantize_strength,
            quantize_grid=args.quantize_grid,
            filter_octave_ghosts=args.filter_octave_ghosts,
            cover_style=args.cover_style,
        )
        return 0
    except Exception as exc:
        emit(100, "error", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
