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

        if len(beat_times) < 4:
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


def transcribe_pop2piano(
    wav_path: Path | str,
    cover_style: str = "pop",
    progress_fn: Callable[[int, str, str], None] | None = None,
    batch_size: int = 2,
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
    finally:
        del model, tokenizer, inputs, input_features, batches
        gc.collect()

    return pm
