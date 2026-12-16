import { isBlackKey, midiToNoteName } from './music-theory.js';

const RANGES = {
  49: { min: 48, max: 96 },  // C3 - C7
  61: { min: 36, max: 96 },  // C2 - C7
  88: { min: 21, max: 108 }, // A0 - C8
};

export class PianoKeyboard {
  constructor(containerEl, { onNoteOn, onNoteOff }) {
    this.container = containerEl;
    this.onNoteOn = onNoteOn;
    this.onNoteOff = onNoteOff;

    this.rangeKey = 61;
    this.minMidi = RANGES[61].min;
    this.maxMidi = RANGES[61].max;
    this.labelMode = 'en'; // 'off' | 'en' | 'th'

    this.keyElements = new Map();
    this.keyRects = new Map(); // normalized 0..1 { left, width, isBlack }
    this.pointerNotes = new Map(); // pointerId -> midi

    this.userPressed = new Set();
    this.songRH = new Set();
    this.songLH = new Set();
    this.waitTargets = new Set();
    this.chordTargets = new Set();
    this.chordCorrect = new Set();
    this.wrongNotes = new Set();
    this.fingerHints = new Map(); // midi -> { finger, hand }

    this._bindPointerEvents();
    this.setRange(61);
  }

  setRange(rangeCount) {
    const key = Number(rangeCount);
    const cfg = RANGES[key] || RANGES[61];
    this.rangeKey = key;
    this.minMidi = cfg.min;
    this.maxMidi = cfg.max;
    this._renderKeys();
  }

  setLabelMode(mode) {
    this.labelMode = mode;
    this._updateLabels();
  }

  _renderKeys() {
    this.container.innerHTML = '';
    this.keyElements.clear();
    this.keyRects.clear();

    const whiteMidis = [];
    for (let m = this.minMidi; m <= this.maxMidi; m += 1) {
      if (!isBlackKey(m)) whiteMidis.push(m);
    }
    const whiteCount = whiteMidis.length;
    const whiteWidthPct = 100 / whiteCount;

    let whiteIdx = 0;
    for (let m = this.minMidi; m <= this.maxMidi; m += 1) {
      const black = isBlackKey(m);
      const el = document.createElement('div');
      el.className = `piano-key ${black ? 'black' : 'white'}`;
      el.dataset.midi = String(m);

      let leftPct = 0;
      let widthPct = whiteWidthPct;
      if (!black) {
        leftPct = whiteIdx * whiteWidthPct;
        whiteIdx += 1;
      } else {
        widthPct = whiteWidthPct * 0.62;
        leftPct = whiteIdx * whiteWidthPct - widthPct / 2;
      }

      el.style.left = `${leftPct}%`;
      el.style.width = `${widthPct}%`;

      const labelEl = document.createElement('span');
      labelEl.className = 'key-label';
      el.appendChild(labelEl);

      this.container.appendChild(el);
      this.keyElements.set(m, el);
      this.keyRects.set(m, {
        leftFrac: leftPct / 100,
        widthFrac: widthPct / 100,
        isBlack: black,
      });
    }

    this._updateLabels();
    this._applyVisualStates();
  }

  _updateLabels() {
    for (const [midi, el] of this.keyElements.entries()) {
      const labelEl = el.querySelector('.key-label');
      if (!labelEl) continue;

      if (this.labelMode === 'off') {
        labelEl.textContent = '';
        continue;
      }

      const pc = ((midi % 12) + 12) % 12;
      if (isBlackKey(midi)) {
        labelEl.textContent = '';
      } else if (this.rangeKey === 88 && pc !== 0) {
        labelEl.textContent = '';
      } else {
        const showOctave = pc === 0;
        labelEl.textContent = midiToNoteName(midi, this.labelMode, showOctave);
      }
    }
  }

  getKeyRect(midi, canvasWidth) {
    const r = this.keyRects.get(midi);
    if (!r) return null;
    return {
      x: r.leftFrac * canvasWidth,
      width: r.widthFrac * canvasWidth,
      isBlack: r.isBlack,
    };
  }

  _findMidiFromPoint(clientX, clientY) {
    const el = document.elementFromPoint(clientX, clientY);
    const keyEl = el ? el.closest('.piano-key') : null;
    if (!keyEl || !this.container.contains(keyEl)) return null;
    return Number(keyEl.dataset.midi);
  }

  _bindPointerEvents() {
    this.container.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      const midi = this._findMidiFromPoint(e.clientX, e.clientY);
      if (midi == null) return;
      try {
        this.container.setPointerCapture(e.pointerId);
      } catch (_) {}
      this._pressPointer(e.pointerId, midi);
    });

    this.container.addEventListener('pointermove', (e) => {
      if (!this.pointerNotes.has(e.pointerId)) return;
      const prevMidi = this.pointerNotes.get(e.pointerId);
      const nextMidi = this._findMidiFromPoint(e.clientX, e.clientY);
      if (nextMidi !== prevMidi) {
        this._releasePointer(e.pointerId);
        if (nextMidi != null) {
          this._pressPointer(e.pointerId, nextMidi);
        }
      }
    });

    const releaseHandler = (e) => {
      this._releasePointer(e.pointerId);
    };
    this.container.addEventListener('pointerup', releaseHandler);
    this.container.addEventListener('pointercancel', releaseHandler);
  }

  _pressPointer(pointerId, midi) {
    this.pointerNotes.set(pointerId, midi);
    if (!this.userPressed.has(midi)) {
      this.userPressed.add(midi);
      this._applyVisualStates();
      this.onNoteOn?.(midi, 0.85);
    }
  }

  _releasePointer(pointerId) {
    if (!this.pointerNotes.has(pointerId)) return;
    const midi = this.pointerNotes.get(pointerId);
    this.pointerNotes.delete(pointerId);

    // Release only if no other pointer holds this key
    const stillHeld = Array.from(this.pointerNotes.values()).includes(midi);
    if (!stillHeld && this.userPressed.has(midi)) {
      this.userPressed.delete(midi);
      this._applyVisualStates();
      this.onNoteOff?.(midi);
    }
  }

  setExternalUserNote(midi, active) {
    if (active) {
      this.userPressed.add(midi);
    } else {
      this.userPressed.delete(midi);
    }
    this._applyVisualStates();
  }

  setSongHighlights(rhSet, lhSet) {
    this.songRH = new Set(rhSet);
    this.songLH = new Set(lhSet);
    this._applyVisualStates();
  }

  setWaitTargets(targets) {
    this.waitTargets = new Set(targets);
    this._applyVisualStates();
  }

  setChordDisplay(targetMidis, fingerMap, correctMidis = [], wrongMidis = []) {
    this.chordTargets = new Set(targetMidis);
    this.fingerHints = new Map(fingerMap);
    this.chordCorrect = new Set(correctMidis);
    this.wrongNotes = new Set(wrongMidis);
    this._applyVisualStates();
  }

  clearAllHighlights() {
    this.songRH.clear();
    this.songLH.clear();
    this.waitTargets.clear();
    this.chordTargets.clear();
    this.chordCorrect.clear();
    this.wrongNotes.clear();
    this.fingerHints.clear();
    this._applyVisualStates();
  }

  _applyVisualStates() {
    for (const [midi, el] of this.keyElements.entries()) {
      el.classList.remove(
        'user-active',
        'song-rh',
        'song-lh',
        'wait-target',
        'chord-target',
        'chord-correct',
        'wrong'
      );

      if (this.wrongNotes.has(midi)) {
        el.classList.add('wrong');
      } else if (this.chordCorrect.has(midi)) {
        el.classList.add('chord-correct');
      } else if (this.userPressed.has(midi)) {
        el.classList.add('user-active');
      } else if (this.waitTargets.has(midi)) {
        el.classList.add('wait-target');
      } else if (this.chordTargets.has(midi)) {
        el.classList.add('chord-target');
      } else if (this.songRH.has(midi)) {
        el.classList.add('song-rh');
      } else if (this.songLH.has(midi)) {
        el.classList.add('song-lh');
      }

      const oldBadge = el.querySelector('.finger-badge');
      if (oldBadge) oldBadge.remove();

      const hint = this.fingerHints.get(midi);
      if (hint) {
        const badge = document.createElement('span');
        badge.className = `finger-badge ${hint.hand === 'L' ? 'lh' : 'rh'}`;
        badge.textContent = String(hint.finger);
        el.appendChild(badge);
      }
    }
  }
}
