"""Analyze MIDI files for transcription quality, timing gaps, and pedal metadata."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pretty_midi

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def analyze_midi(path: Path) -> dict:
    """Compute baseline/quality metrics for a MIDI file."""
    pm = pretty_midi.PrettyMIDI(str(path))
    notes: list[pretty_midi.Note] = []
    instruments_info: list[dict] = []
    cc64_total = 0
    cc64_down = 0
    cc64_up = 0

    for inst in pm.instruments:
        is_drum = bool(getattr(inst, "is_drum", False))
        for cc in inst.control_changes:
            if cc.number == 64:
                cc64_total += 1
                if cc.value >= 64:
                    cc64_down += 1
                else:
                    cc64_up += 1
        if is_drum:
            continue
        instruments_info.append({"name": inst.name or "(unnamed)", "notes": len(inst.notes)})
        notes.extend(inst.notes)

    notes.sort(key=lambda n: (n.start, n.pitch))
    duration = float(pm.get_end_time()) if notes else 0.0

    tempo_times, tempo_bpms = pm.get_tempo_changes()
    tempos = [
        {"time": round(float(t), 4), "bpm": round(float(b), 2)}
        for t, b in zip(tempo_times, tempo_bpms)
    ]

    # Cross-pitch onset gaps
    distinct_onsets = sorted(set(round(float(n.start), 4) for n in notes))
    gaps = [
        distinct_onsets[i + 1] - distinct_onsets[i]
        for i in range(len(distinct_onsets) - 1)
    ]
    total_gaps = len(gaps)
    gaps_lt_30 = sum(1 for g in gaps if g < 0.030)
    gaps_lt_50 = sum(1 for g in gaps if g < 0.050)
    gaps_lt_80 = sum(1 for g in gaps if g < 0.080)

    def _pct(count: int) -> float:
        return round((count / total_gaps) * 100.0, 2) if total_gaps > 0 else 0.0

    # Same-pitch & quality
    by_pitch: dict[int, list[pretty_midi.Note]] = {}
    for n in notes:
        by_pitch.setdefault(int(n.pitch), []).append(n)

    sp_overlaps = 0
    sp_lt_10 = 0
    sp_10_45 = 0
    for lst in by_pitch.values():
        lst.sort(key=lambda n: (n.start, n.end))
        for i in range(len(lst) - 1):
            gap = float(lst[i + 1].start) - float(lst[i].end)
            if gap < -0.001:
                sp_overlaps += 1
            elif gap < 0.010:
                sp_lt_10 += 1
            elif gap <= 0.045:
                sp_10_45 += 1

    short_lt_100 = sum(1 for n in notes if (float(n.end) - float(n.start)) < 0.100)

    octave_ghosts = 0
    for n in notes:
        dur = float(n.end) - float(n.start)
        if dur >= 0.180:
            continue
        bases = by_pitch.get(int(n.pitch) - 12, [])
        for base in bases:
            if abs(float(n.start) - float(base.start)) <= 0.035 and n.velocity < 0.70 * base.velocity:
                octave_ghosts += 1
                break

    return {
        "file": str(path),
        "total_notes": len(notes),
        "instruments": instruments_info,
        "duration_sec": round(duration, 3),
        "tempo_count": len(tempos),
        "tempos": tempos,
        "cc64_total": cc64_total,
        "cc64_down": cc64_down,
        "cc64_up": cc64_up,
        "distinct_onsets": len(distinct_onsets),
        "total_onset_gaps": total_gaps,
        "onset_gaps_lt_30ms": gaps_lt_30,
        "onset_gaps_lt_30ms_pct": _pct(gaps_lt_30),
        "onset_gaps_lt_50ms": gaps_lt_50,
        "onset_gaps_lt_50ms_pct": _pct(gaps_lt_50),
        "onset_gaps_lt_80ms": gaps_lt_80,
        "onset_gaps_lt_80ms_pct": _pct(gaps_lt_80),
        "same_pitch_overlaps": sp_overlaps,
        "same_pitch_lt_10ms": sp_lt_10,
        "same_pitch_10_45ms": sp_10_45,
        "short_notes_lt_100ms": short_lt_100,
        "octave_ghosts_plus_1oct": octave_ghosts,
    }


def format_report(m: dict) -> str:
    inst_str = ", ".join(f"{i['name']}:{i['notes']}" for i in m["instruments"]) or "none"
    tempo_str = ", ".join(f"{t['bpm']} BPM @ {t['time']}s" for t in m["tempos"][:5])
    if m["tempo_count"] > 5:
        tempo_str += f" ... (+{m['tempo_count'] - 5} more)"
    lines = [
        f"=== {m['file']} ===",
        f"  Notes         : {m['total_notes']} ({inst_str})",
        f"  Duration      : {m['duration_sec']:.3f} s",
        f"  Tempo         : {m['tempo_count']} change(s) [{tempo_str}]",
        f"  CC64 (Pedal)  : {m['cc64_total']} (down>=64: {m['cc64_down']}, up<64: {m['cc64_up']})",
        f"  Distinct Onset: {m['distinct_onsets']} (consecutive gaps: {m['total_onset_gaps']})",
        f"  Onset < 30ms  : {m['onset_gaps_lt_30ms']} ({m['onset_gaps_lt_30ms_pct']:.2f}%)",
        f"  Onset < 50ms  : {m['onset_gaps_lt_50ms']} ({m['onset_gaps_lt_50ms_pct']:.2f}%)",
        f"  Onset < 80ms  : {m['onset_gaps_lt_80ms']} ({m['onset_gaps_lt_80ms_pct']:.2f}%)",
        f"  Same-Pitch    : overlaps={m['same_pitch_overlaps']}, <10ms={m['same_pitch_lt_10ms']}, 10-45ms={m['same_pitch_10_45ms']}",
        f"  Short < 100ms : {m['short_notes_lt_100ms']}",
        f"  Octave Ghosts : {m['octave_ghosts_plus_1oct']} (+1 oct, <180ms, +-35ms, <70% vel)",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze MIDI files for quality and timing metrics.")
    parser.add_argument("files", nargs="+", help="Path(s) to .mid file(s)")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of text")
    args = parser.parse_args()

    results: list[dict] = []
    for f in args.files:
        p = Path(f)
        if not p.exists():
            print(f"File not found: {p}", file=sys.stderr)
            return 1
        results.append(analyze_midi(p))

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for res in results:
            print(format_report(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
