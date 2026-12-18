"""Windows-safe Pop2Piano engine (no essentia dependency; librosa beat tracking + CPU batching)."""
from __future__ import annotations

import gc
import json
import os
from collections.abc import Callable
from pathlib import Path

import librosa
import numpy as np
import pretty_midi
import scipy.interpolate
from scipy.ndimage import uniform_filter1d
import torch
from huggingface_hub import hf_hub_download
from transformers import (
    BatchFeature,
    GenerationConfig,
    Pop2PianoConfig,
    Pop2PianoForConditionalGeneration,
    Pop2PianoTokenizer,
)
from transformers.audio_utils import mel_filter_bank, spectrogram

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

MODEL_ID = "sweetcocoa/pop2piano"

COVER_STYLE_CHOICES = ("ballad", "pop", "rhythmic")
COVER_STYLE_LABELS = {
    "ballad": "นุ่ม/ช้า (Ballad)",
    "pop": "ป๊อปมาตรฐาน (Pop)",
    "rhythmic": "จังหวะแน่น (Rhythmic)",
}
COVER_STYLE_TO_COMPOSER = {
    "ballad": "composer1",
    "pop": "composer4",
    "rhythmic": "composer13",
}


def stabilize_beat_times(beat_times: np.ndarray, duration: float | None = None) -> np.ndarray:
    """Prune double beats (<0.55*dt_med) and interpolate wide gaps (>1.7*dt_med) for steady 4-beat bars."""
    bt = np.asarray(beat_times, dtype=np.float64).ravel()
    bt = bt[np.isfinite(bt) & (bt >= 0.0)]
    if bt.size < 2:
        return bt
    bt = np.sort(bt)

    diffs = np.diff(bt)
    pos_diffs = diffs[diffs > 1e-6]
    if pos_diffs.size == 0:
        return bt
    dt_med = float(np.median(pos_diffs))
    if dt_med <= 1e-3:
        return bt

    # Pass 1: Remove double/too-close beats (< 0.55 * dt_med)
    pruned: list[float] = [float(bt[0])]
    for t in bt[1:]:
        tf = float(t)
        if tf - pruned[-1] < 0.55 * dt_med:
            continue
        pruned.append(tf)

    # Pass 2: Interpolate wide gaps (> 1.7 * dt_med)
    filled: list[float] = [pruned[0]]
    for t in pruned[1:]:
        prev = filled[-1]
        gap = t - prev
        if gap > 1.7 * dt_med:
            n_slots = max(2, int(round(gap / dt_med)))
            step = gap / n_slots
            for k in range(1, n_slots):
                filled.append(prev + k * step)
        filled.append(t)

    # Pass 3: Cover quiet leading/trailing sections if beats were missed at start or end
    while filled[0] > 1.7 * dt_med and (filled[0] - dt_med) >= 0.0:
        filled.insert(0, filled[0] - dt_med)

    if duration is not None and duration > 0.0 and (duration - filled[-1]) > 1.7 * dt_med:
        while (filled[-1] + dt_med) <= duration:
            filled.append(filled[-1] + dt_med)

    return np.asarray(filled, dtype=np.float64)


class WindowsPop2PianoFeatureExtractor:
    """Replicates Pop2PianoFeatureExtractor using librosa.beat.beat_track instead of essentia."""

    def __init__(self, config_dict: dict) -> None:
        self.sampling_rate = int(config_dict.get("sampling_rate", 22050))
        self.padding_value = int(config_dict.get("padding_value", 0))
        self.window_size = int(config_dict.get("window_size", 4096))
        self.hop_length = int(config_dict.get("hop_length", 1024))
        self.min_frequency = float(config_dict.get("min_frequency", 10.0))
        self.feature_size = int(config_dict.get("feature_size", 512))
        self.num_bars = int(config_dict.get("num_bars", 2))
        self.mel_filters = mel_filter_bank(
            num_frequency_bins=(self.window_size // 2) + 1,
            num_mel_filters=self.feature_size,
            min_frequency=self.min_frequency,
            max_frequency=float(self.sampling_rate // 2),
            sampling_rate=self.sampling_rate,
            norm=None,
            mel_scale="htk",
        )

    @classmethod
    def from_pretrained(cls, model_id: str = MODEL_ID) -> WindowsPop2PianoFeatureExtractor:
        cfg_path = hf_hub_download(model_id, "preprocessor_config.json")
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        return cls(cfg)

    def extract_rhythm(self, audio: np.ndarray, sampling_rate: int) -> np.ndarray:
        """Estimate beat timestamps in seconds using librosa instead of essentia."""
        y = np.asarray(audio, dtype=np.float32)
        if y.ndim > 1:
            y = np.mean(y, axis=0)
        duration = len(y) / float(sampling_rate) if sampling_rate > 0 else 0.0

        hop = 512
        beat_times = np.array([], dtype=np.float64)
        if duration >= 1.5:
            onset_env = librosa.onset.onset_strength(y=y, sr=sampling_rate, hop_length=hop)
            if onset_env.size > 0 and float(np.max(onset_env)) > 0.0:
                _, beat_frames = librosa.beat.beat_track(
                    onset_envelope=onset_env,
                    sr=sampling_rate,
                    hop_length=hop,
                )
                beat_times = librosa.frames_to_time(beat_frames, sr=sampling_rate, hop_length=hop).astype(np.float64)

        if len(beat_times) >= 4:
            beat_times = stabilize_beat_times(beat_times, duration=duration)
        else:
            beat_times = np.arange(0.0, max(2.0, duration), 0.5, dtype=np.float64)
        return beat_times

    def interpolate_beat_times(self, beat_times: np.ndarray, steps_per_beat: int, n_extend: int) -> np.ndarray:
        beat_times_fn = scipy.interpolate.interp1d(
            np.arange(beat_times.size),
            beat_times,
            bounds_error=False,
            fill_value="extrapolate",
        )
        return beat_times_fn(
            np.linspace(0, beat_times.size + n_extend - 1, beat_times.size * steps_per_beat + n_extend)
        )

    def preprocess_mel(self, audio: np.ndarray, beatstep: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if audio.ndim != 1:
            raise ValueError(f"Expected mono audio of shape (n,), got {audio.shape}.")
        if beatstep[0] > 0.0:
            beatstep = beatstep - beatstep[0]

        num_steps = self.num_bars * 4
        num_target_steps = len(beatstep)
        extrapolated_beatstep = self.interpolate_beat_times(
            beat_times=beatstep,
            steps_per_beat=1,
            n_extend=(self.num_bars + 1) * 4 + 1,
        )

        sample_indices: list[tuple[int, int]] = []
        max_feature_length = 0
        for i in range(0, num_target_steps, num_steps):
            start_idx = i
            end_idx = min(i + num_steps, num_target_steps)
            start_sample = max(0, int(extrapolated_beatstep[start_idx] * self.sampling_rate))
            end_sample = max(start_sample, int(extrapolated_beatstep[end_idx] * self.sampling_rate))
            sample_indices.append((start_sample, end_sample))
            max_feature_length = max(max_feature_length, end_sample - start_sample)

        padded_batch = []
        for start_sample, end_sample in sample_indices:
            feature = audio[start_sample:end_sample]
            pad_len = max(0, max_feature_length - feature.shape[0])
            padded_feature = np.pad(feature, ((0, pad_len),), "constant", constant_values=0)
            padded_batch.append(padded_feature)

        return np.asarray(padded_batch), extrapolated_beatstep

    def mel_spectrogram(self, sequence: np.ndarray) -> np.ndarray:
        window = np.hanning(self.window_size + 1)[:-1]
        mel_specs = [
            spectrogram(
                waveform=seq,
                window=window,
                frame_length=self.window_size,
                hop_length=self.hop_length,
                power=2.0,
                mel_filters=self.mel_filters,
            )
            for seq in sequence
        ]
        return np.array(mel_specs)

    def __call__(
        self,
        audio: np.ndarray,
        sampling_rate: int,
        steps_per_beat: int = 2,
        return_tensors: str = "pt",
    ) -> BatchFeature:
        beat_times = self.extract_rhythm(audio, sampling_rate)
        beatsteps = self.interpolate_beat_times(beat_times=beat_times, steps_per_beat=steps_per_beat, n_extend=1)

        if self.sampling_rate != sampling_rate:
            audio_rs = librosa.resample(
                audio,
                orig_sr=sampling_rate,
                target_sr=self.sampling_rate,
                res_type="soxr_hq",
            )
        else:
            audio_rs = audio

        start_sample = max(0, int(beatsteps[0] * self.sampling_rate))
        end_sample = min(len(audio_rs), int(beatsteps[-1] * self.sampling_rate))
        if end_sample <= start_sample:
            end_sample = len(audio_rs)

        input_audio_segments, extrapolated_beatstep = self.preprocess_mel(
            audio_rs[start_sample:end_sample],
            beatsteps - beatsteps[0],
        )
        mel_specs = self.mel_spectrogram(input_audio_segments.astype(np.float32))
        log_mel_specs = np.log(np.clip(mel_specs, a_min=1e-6, a_max=None))
        input_features = np.transpose(log_mel_specs, (0, -1, -2)).astype(np.float32)

        return BatchFeature(
            {
                "input_features": input_features,
                "beatsteps": beatsteps.reshape(1, -1).astype(np.float64),
                "extrapolated_beatstep": extrapolated_beatstep.reshape(1, -1).astype(np.float64),
            },
            tensor_type=return_tensors,
        )


def load_pop2piano_model_and_tokenizer(
    model_id: str = MODEL_ID,
) -> tuple[Pop2PianoForConditionalGeneration, Pop2PianoTokenizer]:
    """Load Pop2Piano model and tokenizer on CPU with torch<2.6 weights_only fallback."""
    torch.set_num_threads(min(4, os.cpu_count() or 2))
    tokenizer = Pop2PianoTokenizer.from_pretrained(model_id)

    try:
        model = Pop2PianoForConditionalGeneration.from_pretrained(model_id)
    except ValueError as exc:
        msg = str(exc)
        if "2.6" not in msg and "torch.load" not in msg and "CVE" not in msg:
            raise
        cfg_path = hf_hub_download(model_id, "config.json")
        gen_cfg_path = hf_hub_download(model_id, "generation_config.json")
        bin_path = hf_hub_download(model_id, "pytorch_model.bin")

        config = Pop2PianoConfig.from_json_file(cfg_path)
        model = Pop2PianoForConditionalGeneration(config)
        state_dict = torch.load(bin_path, map_location="cpu", weights_only=True)
        missing, unexpected = model.load_state_dict(state_dict, strict=False)
        critical_missing = [k for k in missing if not k.endswith("inv_freq")]
        if critical_missing:
            raise RuntimeError(f"Pop2Piano weights missing critical keys: {critical_missing[:5]}")
        if unexpected:
            pass  # non-fatal extra keys in checkpoint
        with open(gen_cfg_path, encoding="utf-8") as f:
            model.generation_config = GenerationConfig.from_dict(json.load(f))
        del state_dict
        gc.collect()

    model.eval()
    return model, tokenizer


def _to_mono_audio(audio: np.ndarray) -> np.ndarray:
    y = np.asarray(audio, dtype=np.float32)
    if y.ndim == 2:
        if y.shape[0] <= 8 and y.shape[1] > y.shape[0]:
            y = np.mean(y, axis=0)
        else:
            y = np.mean(y, axis=1)
    elif y.ndim > 2:
        y = y.reshape(-1)
    return y


def _group_notes_by_onset(notes: list[pretty_midi.Note], tol: float = 0.050) -> list[list[pretty_midi.Note]]:
    ordered = sorted(notes, key=lambda n: (float(n.start), int(n.pitch)))
    groups: list[list[pretty_midi.Note]] = []
    for n in ordered:
        if not groups or (float(n.start) - float(groups[-1][0].start)) > tol:
            groups.append([n])
        else:
            groups[-1].append(n)
    return groups


def apply_audio_dynamics(
    pm: pretty_midi.PrettyMIDI,
    audio: np.ndarray,
    sr: int,
    split_pitch: int = 60,
) -> pretty_midi.PrettyMIDI:
    """Apply smoothed RMS energy dynamics and RH/LH voicing separation to Pop2Piano notes."""
    y = _to_mono_audio(audio)
    if y.size == 0 or sr <= 0:
        return pm

    hop_length = 512
    frame_length = 2048
    rms = librosa.feature.rms(y=y, frame_length=frame_length, hop_length=hop_length, center=True)[0].astype(np.float64)
    if rms.size == 0:
        return pm

    win_frames = max(1, int(round(0.35 * sr / hop_length)))
    if win_frames % 2 == 0:
        win_frames += 1
    rms_smooth = uniform_filter1d(rms, size=win_frames, mode="nearest")
    rms_times = librosa.frames_to_time(np.arange(rms_smooth.size), sr=sr, hop_length=hop_length)

    active = rms_smooth[rms_smooth > 1e-5]
    ref = active if active.size >= max(4, int(0.2 * rms_smooth.size)) else rms_smooth
    p10 = float(np.percentile(ref, 10))
    p95 = float(np.percentile(ref, 95))
    denom = p95 - p10

    all_notes: list[pretty_midi.Note] = []
    for inst in pm.instruments:
        if getattr(inst, "is_drum", False):
            continue
        all_notes.extend(inst.notes)

    if not all_notes:
        return pm

    for group in _group_notes_by_onset(all_notes, tol=0.050):
        max_pitch = max(int(n.pitch) for n in group)
        for n in group:
            if denom > 1e-6:
                e = float(np.interp(float(n.start), rms_times, rms_smooth))
                ratio = (e - p10) / denom
                base_vel = float(np.clip(44.0 + ratio * 54.0, 40.0, 102.0))
            else:
                base_vel = 72.0

            pitch = int(n.pitch)
            if pitch < split_pitch:
                vel = int(round(base_vel - 10.0))
            elif pitch == max_pitch:
                vel = int(round(base_vel + 10.0))
            else:
                vel = int(round(base_vel))

            n.velocity = max(36, min(112, vel))

    return pm


def apply_musical_legato(pm: pretty_midi.PrettyMIDI, split_pitch: int = 60) -> pretty_midi.PrettyMIDI:
    """Extend LH accompaniment across bar boundaries and gently bridge RH melody phrases without same-pitch overlap."""
    all_notes: list[pretty_midi.Note] = []
    for inst in pm.instruments:
        if getattr(inst, "is_drum", False):
            continue
        all_notes.extend(inst.notes)

    if not all_notes:
        return pm

    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in all_notes:
        by_pitch.setdefault(int(n.pitch), []).append(n)

    next_same_pitch: dict[int, float | None] = {}
    for pitch_notes in by_pitch.values():
        pitch_notes.sort(key=lambda x: (float(x.start), float(x.end)))
        for idx, n in enumerate(pitch_notes):
            next_same_pitch[id(n)] = float(pitch_notes[idx + 1].start) if idx + 1 < len(pitch_notes) else None

    lh_notes = [n for n in all_notes if int(n.pitch) < split_pitch]
    rh_notes = [n for n in all_notes if int(n.pitch) >= split_pitch]

    lh_groups = _group_notes_by_onset(lh_notes, tol=0.050)
    for g_idx in range(len(lh_groups) - 1):
        next_lh_start = min(float(m.start) for m in lh_groups[g_idx + 1])
        for n in lh_groups[g_idx]:
            gap = next_lh_start - float(n.end)
            if 0.030 < gap < 1.8:
                target_end = min(next_lh_start - 0.030, float(n.start) + 2.0)
                nsp = next_same_pitch.get(id(n))
                if nsp is not None:
                    target_end = min(target_end, nsp - 0.030)
                if target_end > float(n.end):
                    n.end = float(target_end)

    rh_groups = _group_notes_by_onset(rh_notes, tol=0.050)
    for g_idx in range(len(rh_groups) - 1):
        next_rh_start = min(float(m.start) for m in rh_groups[g_idx + 1])
        for n in rh_groups[g_idx]:
            gap = next_rh_start - float(n.end)
            if 0.025 < gap <= 0.35:
                target_end = next_rh_start - 0.025
                nsp = next_same_pitch.get(id(n))
                if nsp is not None:
                    target_end = min(target_end, nsp - 0.025)
                if target_end > float(n.end):
                    n.end = float(target_end)

    return pm


def transcribe_pop2piano(
    wav_path: Path | str,
    cover_style: str = "pop",
    progress_fn: Callable[[int, str, str], None] | None = None,
    batch_size: int = 2,
    split_pitch: int = 60,
) -> pretty_midi.PrettyMIDI:
    """Generate a 2-hand piano cover PrettyMIDI from an audio file using Pop2Piano on CPU."""
    if cover_style not in COVER_STYLE_TO_COMPOSER:
        cover_style = "pop"
    composer_id = COVER_STYLE_TO_COMPOSER[cover_style]

    def _emit(pct: int, stage: str, msg: str) -> None:
        if progress_fn is not None:
            progress_fn(pct, stage, msg)

    _emit(22, "pop2piano", "กำลังโหลดไฟล์เสียงและวิเคราะห์จังหวะบีต...")
    audio, sr = librosa.load(str(wav_path), sr=44100, mono=True)
    if audio.size == 0:
        raise RuntimeError("ไฟล์เสียงว่างเปล่า ไม่สามารถสร้าง Piano Cover ได้")

    _emit(30, "pop2piano", "กำลังสร้างสเปกโตรแกรมสำหรับ Pop2Piano...")
    feature_extractor = WindowsPop2PianoFeatureExtractor.from_pretrained(MODEL_ID)
    inputs = feature_extractor(audio=audio, sampling_rate=int(sr), return_tensors="pt")
    input_features = inputs["input_features"]
    total_segs = int(input_features.shape[0])
    if total_segs == 0:
        raise RuntimeError("ไม่พบท่อนเสียงสำหรับสร้าง Piano Cover")

    _emit(40, "pop2piano", f"กำลังโหลดโมเดล Pop2Piano บน CPU (สไตล์ {cover_style})...")
    model, tokenizer = load_pop2piano_model_and_tokenizer(MODEL_ID)

    pad_id = int(model.config.pad_token_id or 0)
    eos_id = int(model.config.eos_token_id or 1)
    batches: list[torch.Tensor] = []

    try:
        with torch.no_grad():
            for start_idx in range(0, total_segs, max(1, batch_size)):
                end_idx = min(total_segs, start_idx + max(1, batch_size))
                pct = 45 + int(round((end_idx / total_segs) * 38))
                _emit(pct, "pop2piano", f"กำลังเรียบเรียงโน้ตเปียโนท่อน {end_idx}/{total_segs}...")
                batch_feats = input_features[start_idx:end_idx]
                out_ids = model.generate(
                    input_features=batch_feats,
                    composer=composer_id,
                )
                # Ensure each row contains at least one eos_token for tokenizer.batch_decode
                for row_i in range(out_ids.shape[0]):
                    if not torch.any(out_ids[row_i] == eos_id):
                        out_ids[row_i, -1] = eos_id
                batches.append(out_ids.cpu())

        max_len = max(b.shape[1] for b in batches)
        padded_batches: list[torch.Tensor] = []
        for b in batches:
            if b.shape[1] < max_len:
                pad_t = torch.full((b.shape[0], max_len - b.shape[1]), pad_id, dtype=b.dtype)
                b = torch.cat([b, pad_t], dim=1)
            padded_batches.append(b)
        all_token_ids = torch.cat(padded_batches, dim=0)

        _emit(85, "pop2piano", "กำลังแปลงโทเคนเป็นไฟล์ MIDI...")
        decoded = tokenizer.batch_decode(
            token_ids=all_token_ids,
            feature_extractor_output=inputs,
        )
        pm = decoded["pretty_midi_objects"][0]
        _emit(86, "pop2piano", "กำลังปรับ Dynamic ตามเสียงต้นฉบับและเชื่อมหางโน้ต...")
        pm = apply_audio_dynamics(pm, audio=audio, sr=int(sr), split_pitch=split_pitch)
        pm = apply_musical_legato(pm, split_pitch=split_pitch)
    finally:
        del model, tokenizer, inputs, input_features, batches
        gc.collect()

    return pm
