export const NOTE_NAMES_EN = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];
export const NOTE_NAMES_TH = ['โด', 'โด#', 'เร', 'เร#', 'มี', 'ฟา', 'ฟา#', 'ซอล', 'ซอล#', 'ลา', 'ลา#', 'ที'];

export function isBlackKey(midi) {
  const pc = ((midi % 12) + 12) % 12;
  return pc === 1 || pc === 3 || pc === 6 || pc === 8 || pc === 10;
}

export function midiToNoteName(midi, mode = 'en', withOctave = true) {
  const pc = ((midi % 12) + 12) % 12;
  const octave = Math.floor(midi / 12) - 1;
  const name = mode === 'th' ? NOTE_NAMES_TH[pc] : NOTE_NAMES_EN[pc];
  return withOctave ? `${name}${octave}` : name;
}

export const CHORD_QUALITIES = [
  { id: 'maj', label: 'Major', suffix: '', intervals: [0, 4, 7] },
  { id: 'min', label: 'Minor', suffix: 'm', intervals: [0, 3, 7] },
  { id: '7', label: '7', suffix: '7', intervals: [0, 4, 7, 10] },
  { id: 'maj7', label: 'Maj7', suffix: 'maj7', intervals: [0, 4, 7, 11] },
  { id: 'm7', label: 'm7', suffix: 'm7', intervals: [0, 3, 7, 10] },
  { id: 'dim', label: 'Dim', suffix: 'dim', intervals: [0, 3, 6] },
  { id: 'aug', label: 'Aug', suffix: 'aug', intervals: [0, 4, 8] },
  { id: 'sus2', label: 'Sus2', suffix: 'sus2', intervals: [0, 2, 7] },
  { id: 'sus4', label: 'Sus4', suffix: 'sus4', intervals: [0, 5, 7] },
  { id: 'add9', label: 'Add9', suffix: 'add9', intervals: [0, 4, 7, 14] },
  { id: '6', label: '6', suffix: '6', intervals: [0, 4, 7, 9] },
  { id: 'm6', label: 'm6', suffix: 'm6', intervals: [0, 3, 7, 9] },
];

export const DIATONIC_KEYS = [
  { id: 'C_maj', label: 'C Major', root: 0, mode: 'major' },
  { id: 'G_maj', label: 'G Major', root: 7, mode: 'major' },
  { id: 'D_maj', label: 'D Major', root: 2, mode: 'major' },
  { id: 'F_maj', label: 'F Major', root: 5, mode: 'major' },
  { id: 'Bb_maj', label: 'Bb Major', root: 10, mode: 'major' },
  { id: 'Eb_maj', label: 'Eb Major', root: 3, mode: 'major' },
  { id: 'A_min', label: 'A Minor', root: 9, mode: 'minor' },
  { id: 'E_min', label: 'E Minor', root: 4, mode: 'minor' },
  { id: 'D_min', label: 'D Minor', root: 2, mode: 'minor' },
];

export function getDiatonicChords(keyId) {
  const keyDef = DIATONIC_KEYS.find((k) => k.id === keyId) || DIATONIC_KEYS[0];
  const majorSteps = [
    { offset: 0, quality: 'maj', roman: 'I' },
    { offset: 2, quality: 'min', roman: 'ii' },
    { offset: 4, quality: 'min', roman: 'iii' },
    { offset: 5, quality: 'maj', roman: 'IV' },
    { offset: 7, quality: 'maj', roman: 'V' },
    { offset: 9, quality: 'min', roman: 'vi' },
    { offset: 11, quality: 'dim', roman: 'vii°' },
  ];
  const minorSteps = [
    { offset: 0, quality: 'min', roman: 'i' },
    { offset: 2, quality: 'dim', roman: 'ii°' },
    { offset: 3, quality: 'maj', roman: 'III' },
    { offset: 5, quality: 'min', roman: 'iv' },
    { offset: 7, quality: 'min', roman: 'v' },
    { offset: 8, quality: 'maj', roman: 'VI' },
    { offset: 10, quality: 'maj', roman: 'VII' },
  ];

  const steps = keyDef.mode === 'major' ? majorSteps : minorSteps;
  return steps.map((s) => {
    const rootPc = (keyDef.root + s.offset) % 12;
    const q = CHORD_QUALITIES.find((item) => item.id === s.quality);
    return {
      roman: s.roman,
      rootPc,
      qualityId: s.quality,
      name: `${NOTE_NAMES_EN[rootPc]}${q ? q.suffix : ''}`,
    };
  });
}

export function getInversionLabel(inv) {
  if (inv === 0) return 'Root Position';
  if (inv === 1) return '1st Inversion';
  if (inv === 2) return '2nd Inversion';
  return '3rd Inversion';
}

export function buildChordVoicing(rootPc, qualityId, inversion = 0, hand = 'R') {
  const quality = CHORD_QUALITIES.find((q) => q.id === qualityId) || CHORD_QUALITIES[0];
  const baseOctaveMidi = hand === 'L' ? 48 : 60; // C3 for LH, C4 for RH
  const rootMidi = baseOctaveMidi + rootPc;

  let notes = quality.intervals.map((iv) => rootMidi + iv);
  const clampedInv = Math.max(0, Math.min(inversion, notes.length - 1));

  for (let i = 0; i < clampedInv; i += 1) {
    const lowest = notes.shift();
    notes.push(lowest + 12);
  }

  // Keep comfortable middle register
  while (notes[0] > (hand === 'L' ? 58 : 70)) {
    notes = notes.map((n) => n - 12);
  }
  while (notes[notes.length - 1] < (hand === 'L' ? 40 : 55)) {
    notes = notes.map((n) => n + 12);
  }

  return notes;
}

export function getChordFingering(noteCount, inversion, hand) {
  if (noteCount <= 3) {
    if (hand === 'R') {
      if (inversion === 0) return [1, 3, 5];
      if (inversion === 1) return [1, 2, 5];
      return [1, 3, 5];
    }
    // Left Hand
    if (inversion === 0) return [5, 3, 1];
    if (inversion === 1) return [5, 3, 1];
    return [5, 2, 1];
  }

  // 4-note chords
  if (hand === 'R') {
    if (inversion === 0) return [1, 2, 3, 5];
    if (inversion === 1) return [1, 2, 4, 5];
    if (inversion === 2) return [1, 2, 3, 5];
    return [1, 2, 3, 5];
  }
  return [5, 3, 2, 1];
}
