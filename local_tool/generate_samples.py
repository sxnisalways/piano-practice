"""Generate sample 2-hand MIDI files, songs/index.json, and PNG PWA icons."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pretty_midi
from PIL import Image, ImageDraw

ROOT_DIR = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT_DIR / "docs"
SONGS_DIR = DOCS_DIR / "songs"
ICONS_DIR = DOCS_DIR / "icons"


def add_note(inst: pretty_midi.Instrument, pitch: int, start: float, dur: float, vel: int = 85) -> None:
    inst.notes.append(
        pretty_midi.Note(velocity=vel, pitch=pitch, start=start, end=start + dur)
    )


def create_twinkle_star(path: Path) -> tuple[float, int]:
    pm = pretty_midi.PrettyMIDI(initial_tempo=100)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")

    beat = 0.6  # 100 BPM
    melody = [
        (60, 1), (60, 1), (67, 1), (67, 1), (69, 1), (69, 1), (67, 2),
        (65, 1), (65, 1), (64, 1), (64, 1), (62, 1), (62, 1), (60, 2),
        (67, 1), (67, 1), (65, 1), (65, 1), (64, 1), (64, 1), (62, 2),
        (67, 1), (67, 1), (65, 1), (65, 1), (64, 1), (64, 1), (62, 2),
        (60, 1), (60, 1), (67, 1), (67, 1), (69, 1), (69, 1), (67, 2),
        (65, 1), (65, 1), (64, 1), (64, 1), (62, 1), (62, 1), (60, 2),
    ]
    t = 0.5
    for pitch, beats in melody:
        add_note(rh, pitch, t, beats * beat * 0.9, 90)
        t += beats * beat

    chords = [
        ([48, 55], 2), ([48, 55], 2), ([48, 57], 2), ([48, 55], 2),
        ([41, 53], 2), ([48, 52], 2), ([43, 55], 2), ([48, 52], 2),
        ([48, 55], 2), ([41, 53], 2), ([48, 52], 2), ([43, 55], 2),
        ([48, 55], 2), ([41, 53], 2), ([48, 52], 2), ([43, 55], 2),
        ([48, 55], 2), ([48, 55], 2), ([48, 57], 2), ([48, 55], 2),
        ([41, 53], 2), ([48, 52], 2), ([43, 55], 2), ([48, 52, 60], 2),
    ]
    lt = 0.5
    for pitches, beats in chords:
        for p in pitches:
            add_note(lh, p, lt, beats * beat * 0.92, 68)
        lt += beats * beat

    pm.instruments.extend([rh, lh])
    pm.write(str(path))
    return round(pm.get_end_time(), 2), len(rh.notes) + len(lh.notes)


def create_ode_to_joy(path: Path) -> tuple[float, int]:
    pm = pretty_midi.PrettyMIDI(initial_tempo=108)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")
    beat = 60.0 / 108.0

    melody = [
        (64, 1), (64, 1), (65, 1), (67, 1), (67, 1), (65, 1), (64, 1), (62, 1),
        (60, 1), (60, 1), (62, 1), (64, 1), (64, 1.5), (62, 0.5), (62, 2),
        (64, 1), (64, 1), (65, 1), (67, 1), (67, 1), (65, 1), (64, 1), (62, 1),
        (60, 1), (60, 1), (62, 1), (64, 1), (62, 1.5), (60, 0.5), (60, 2),
    ]
    t = 0.5
    for p, b in melody:
        add_note(rh, p, t, b * beat * 0.9, 92)
        t += b * beat

    bass = [
        (48, 2), (55, 2), (48, 2), (55, 2),
        (48, 2), (52, 2), (43, 2), (43, 2),
        (48, 2), (55, 2), (48, 2), (55, 2),
        (48, 2), (43, 2), (48, 4),
    ]
    lt = 0.5
    for p, b in bass:
        add_note(lh, p, lt, b * beat * 0.9, 70)
        add_note(lh, p + 7, lt, b * beat * 0.9, 60)
        lt += b * beat

    pm.instruments.extend([rh, lh])
    pm.write(str(path))
    return round(pm.get_end_time(), 2), len(rh.notes) + len(lh.notes)


def create_canon_in_c(path: Path) -> tuple[float, int]:
    pm = pretty_midi.PrettyMIDI(initial_tempo=84)
    rh = pretty_midi.Instrument(program=0, name="Right Hand")
    lh = pretty_midi.Instrument(program=0, name="Left Hand")
    beat = 60.0 / 84.0

    # Classic Canon progression in C: C - G - Am - Em - F - C - F - G
    prog = [
        (48, [64, 67, 72]),
        (43, [62, 67, 71]),
        (45, [60, 64, 69]),
        (40, [59, 64, 67]),
        (41, [60, 65, 69]),
        (36, [60, 64, 67]),
        (41, [60, 65, 69]),
        (43, [62, 67, 71]),
    ]
    t = 0.5
    for _repeat in range(2):
        for bass_note, arp in prog:
            add_note(lh, bass_note, t, 2 * beat * 0.95, 72)
            add_note(lh, bass_note + 7, t + 0.5 * beat, 1.5 * beat * 0.9, 62)
            for idx, rh_note in enumerate(arp + [arp[1]]):
                add_note(rh, rh_note, t + idx * 0.5 * beat, 0.48 * beat, 86)
            t += 2 * beat

    pm.instruments.extend([rh, lh])
    pm.write(str(path))
    return round(pm.get_end_time(), 2), len(rh.notes) + len(lh.notes)


def generate_icon(size: int, out_path: Path) -> None:
    img = Image.new("RGBA", (size, size), (11, 16, 32, 255))
    draw = ImageDraw.Draw(img)

    # Rounded background frame
    pad = int(size * 0.08)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=int(size * 0.16),
        fill=(19, 27, 49, 255),
        outline=(56, 189, 248, 255),
        width=max(2, size // 64),
    )

    # Falling bars
    bars = [
        (0.18, 0.16, 0.27, 0.42, (52, 211, 153, 255)),
        (0.32, 0.24, 0.41, 0.44, (52, 211, 153, 255)),
        (0.47, 0.14, 0.56, 0.42, (56, 189, 248, 255)),
        (0.61, 0.21, 0.70, 0.44, (56, 189, 248, 255)),
        (0.75, 0.17, 0.84, 0.41, (56, 189, 248, 255)),
    ]
    for x1, y1, x2, y2, color in bars:
        draw.rounded_rectangle(
            [int(x1 * size), int(y1 * size), int(x2 * size), int(y2 * size)],
            radius=max(3, size // 32),
            fill=color,
        )

    # Keyboard base
    kx1, ky1, kx2, ky2 = int(0.14 * size), int(0.50 * size), int(0.86 * size), int(0.84 * size)
    draw.rounded_rectangle([kx1, ky1, kx2, ky2], radius=max(4, size // 28), fill=(11, 16, 32, 255))

    white_n = 7
    kw = (kx2 - kx1 - 12) / white_n
    for i in range(white_n):
        wx1 = int(kx1 + 6 + i * kw)
        wx2 = int(wx1 + kw - max(2, size // 96))
        draw.rounded_rectangle(
            [wx1, ky1 + 4, wx2, ky2 - 4],
            radius=max(2, size // 64),
            fill=(248, 250, 252, 255),
        )

    for i in [0, 1, 3, 4, 5]:
        bx1 = int(kx1 + 6 + (i + 0.68) * kw)
        bx2 = int(bx1 + kw * 0.56)
        by2 = int(ky1 + (ky2 - ky1) * 0.62)
        draw.rounded_rectangle(
            [bx1, ky1 + 4, bx2, by2],
            radius=max(2, size // 80),
            fill=(15, 23, 42, 255),
        )

    img.save(out_path, format="PNG")


def main() -> None:
    SONGS_DIR.mkdir(parents=True, exist_ok=True)
    ICONS_DIR.mkdir(parents=True, exist_ok=True)

    generate_icon(192, ICONS_DIR / "icon-192.png")
    generate_icon(512, ICONS_DIR / "icon-512.png")

    now_iso = datetime.now().strftime("%Y-%m-%d")
    samples = [
        ("twinkle-star.mid", "Twinkle Twinkle Little Star", "เพลงตัวอย่าง (ฝึกพื้นฐาน)", "ง่าย", create_twinkle_star),
        ("ode-to-joy.mid", "Ode to Joy (Beethoven)", "เพลงตัวอย่าง", "ง่าย", create_ode_to_joy),
        ("canon-in-c.mid", "Canon in C (ฝึก Arpeggio)", "เพลงตัวอย่าง", "ปานกลาง", create_canon_in_c),
    ]

    entries = []
    for filename, title, artist, diff, fn in samples:
        dur, note_count = fn(SONGS_DIR / filename)
        entries.append(
            {
                "id": filename.replace(".mid", ""),
                "title": title,
                "artist": artist,
                "difficulty": diff,
                "file": f"songs/{filename}",
                "duration": dur,
                "noteCount": note_count,
                "mode": "sample",
                "addedAt": now_iso,
            }
        )

    index_path = SONGS_DIR / "index.json"
    if not index_path.exists():
        index_path.write_text(json.dumps({"songs": entries}, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        data = json.loads(index_path.read_text(encoding="utf-8"))
        existing_ids = {s.get("id") for s in data.get("songs", [])}
        for e in entries:
            if e["id"] not in existing_ids:
                data.setdefault("songs", []).append(e)
        index_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    print("Generated sample MIDI files, index.json, and PWA icons successfully.")


if __name__ == "__main__":
    main()
