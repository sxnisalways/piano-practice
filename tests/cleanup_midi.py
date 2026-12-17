"""Clean up an existing MIDI file through post-processing steps (b)-(d) for A/B listening."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pretty_midi

ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_TOOL_DIR = ROOT_DIR / "local_tool"
DOCS_SONGS_DIR = (ROOT_DIR / "docs" / "songs").resolve()

if str(LOCAL_TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(LOCAL_TOOL_DIR))

from transcriber import (  # noqa: E402
    _clone_note,
    filter_octave_ghosts,
    merge_same_pitch_fragments,
    snap_chord_onsets,
)

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _infer_hand(inst: pretty_midi.Instrument, track_index: int, total_tracks: int, split_pitch: int) -> str | None:
    name_lower = (inst.name or "").lower()
    if "right" in name_lower or "rh" in name_lower:
        return "R"
    if "left" in name_lower or "lh" in name_lower:
        return "L"
    if total_tracks == 2 and inst.notes:
        return None  # Caller can resolve by pitch or track order
    return None


def cleanup_midi_file(
    input_path: Path,
    output_path: Path,
    snap_ms: float = 35.0,
    enable_octave_ghost: bool = True,
    enable_merge: bool = True,
    enable_snap: bool = True,
    split_pitch: int = 60,
) -> tuple[int, int]:
    """Run steps (b)-(d) on an existing .mid file and write the cleaned MIDI to output_path."""
    resolved_out = output_path.resolve()
    if resolved_out == DOCS_SONGS_DIR or DOCS_SONGS_DIR in resolved_out.parents:
        raise ValueError(f"Refusing to write into protected docs/songs directory: {resolved_out}")

    pm = pretty_midi.PrettyMIDI(str(input_path))
    non_drum = [inst for inst in pm.instruments if not getattr(inst, "is_drum", False) and inst.notes]

    # Determine per-track hand assignment so original RH/LH split is preserved
    track_hands: list[str | None] = []
    if len(non_drum) >= 2:
        avgs = [sum(n.pitch for n in inst.notes) / len(inst.notes) for inst in non_drum]
        max_avg = max(avgs)
        max_idx = avgs.index(max_avg)
        for idx, inst in enumerate(non_drum):
            inferred = _infer_hand(inst, idx, len(non_drum), split_pitch)
            if inferred is None:
                inferred = "R" if idx == max_idx else "L"
            track_hands.append(inferred)
    else:
        track_hands = [None] * len(non_drum)

    notes: list[pretty_midi.Note] = []
    for inst, hand in zip(non_drum, track_hands):
        for n in inst.notes:
            cloned = _clone_note(n)
            cloned._hand = hand if hand is not None else ("R" if int(n.pitch) >= split_pitch else "L")  # type: ignore[attr-defined]
            notes.append(cloned)

    before_count = len(notes)

    # Step (b): Filter +1 Octave ghosts
    if enable_octave_ghost:
        notes = filter_octave_ghosts(notes)

    # Step (c): Merge same-pitch fragments & trim overlaps
    if enable_merge:
        notes = merge_same_pitch_fragments(notes, min_dur=0.05, dedup_gap=0.04)

    # Step (d): Snap staggered chord onsets to median (preserving arpeggios)
    if enable_snap:
        notes = snap_chord_onsets(notes, snap_ms=snap_ms, min_dur=0.05)

    _, tempo_bpms = pm.get_tempo_changes()
    init_tempo = float(tempo_bpms[0]) if len(tempo_bpms) > 0 else 120.0
    out = pretty_midi.PrettyMIDI(resolution=pm.resolution or 480, initial_tempo=init_tempo)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")

    for n in notes:
        hand = getattr(n, "_hand", "R" if int(n.pitch) >= split_pitch else "L")
        clean_n = pretty_midi.Note(
            velocity=int(n.velocity),
            pitch=int(n.pitch),
            start=float(n.start),
            end=float(n.end),
        )
        if hand == "R":
            rh.notes.append(clean_n)
        else:
            lh.notes.append(clean_n)

    rh.notes.sort(key=lambda x: (x.start, x.pitch))
    lh.notes.sort(key=lambda x: (x.start, x.pitch))
    out.instruments.extend([rh, lh])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.write(str(output_path))
    return before_count, len(notes)


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean an existing MIDI file via steps (b)-(d) for A/B listening.")
    parser.add_argument("input_mid", help="Path to source .mid file")
    parser.add_argument("output_mid", help="Path to output .mid file (e.g. local_tool/tmp/out.mid)")
    parser.add_argument("--snap-ms", type=float, default=35.0, help="Chord onset snap window in ms (default: 35.0)")
    parser.add_argument("--no-octave-ghost", action="store_true", help="Disable step (b) +1 octave ghost filter")
    parser.add_argument("--no-merge", action="store_true", help="Disable step (c) same-pitch fragment merge")
    parser.add_argument("--no-snap", action="store_true", help="Disable step (d) chord onset snap")
    parser.add_argument("--split-pitch", type=int, default=60, help="Fallback RH/LH split pitch (default: 60)")
    args = parser.parse_args()

    in_path = Path(args.input_mid)
    if not in_path.exists():
        print(f"Input file not found: {in_path}", file=sys.stderr)
        return 1

    before_n, after_n = cleanup_midi_file(
        input_path=in_path,
        output_path=Path(args.output_mid),
        snap_ms=args.snap_ms,
        enable_octave_ghost=not args.no_octave_ghost,
        enable_merge=not args.no_merge,
        enable_snap=not args.no_snap,
        split_pitch=args.split_pitch,
    )
    print(f"Cleaned {in_path} -> {args.output_mid}: {before_n} -> {after_n} notes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
