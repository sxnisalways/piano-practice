import { midiToNoteName } from './music-theory.js';

const SALAMANDER_BASE_URL = 'https://tonejs.github.io/audio/salamander/';
const SALAMANDER_URLS = {
  A0: 'A0.mp3',
  C1: 'C1.mp3',
  'D#1': 'Ds1.mp3',
  'F#1': 'Fs1.mp3',
  A1: 'A1.mp3',
  C2: 'C2.mp3',
  'D#2': 'Ds2.mp3',
  'F#2': 'Fs2.mp3',
  A2: 'A2.mp3',
  C3: 'C3.mp3',
  'D#3': 'Ds3.mp3',
  'F#3': 'Fs3.mp3',
  A3: 'A3.mp3',
  C4: 'C4.mp3',
  'D#4': 'Ds4.mp3',
  'F#4': 'Fs4.mp3',
  A4: 'A4.mp3',
  C5: 'C5.mp3',
  'D#5': 'Ds5.mp3',
  'F#5': 'Fs5.mp3',
  A5: 'A5.mp3',
  C6: 'C6.mp3',
  'D#6': 'Ds6.mp3',
  'F#6': 'Fs6.mp3',
  A6: 'A6.mp3',
  C7: 'C7.mp3',
  'D#7': 'Ds7.mp3',
  'F#7': 'Fs7.mp3',
  A7: 'A7.mp3',
  C8: 'C8.mp3',
};

export class PianoAudio {
  constructor(onStatusChange) {
    this.onStatusChange = onStatusChange;
    this.unlocked = false;
    this.samplerLoaded = false;
    this.samplerLoading = false;
    this.samplerError = false;
    this._samplerLoadPromise = null;
    this._resolveSamplerLoad = null;
    this.songMuted = false;

    this.fallbackSynth = null;
    this.sampler = null;
    this.songBus = null;
    this.songSampler = null;
    this.songFallbackSynth = null;
    this._songInstForSession = null;
    this.compressor = null;
    this.limiter = null;

    this.activeSongNotes = new Set();
    this.activeUserNotes = new Set();
    this.sustainHeld = false;
    this.sustainedNotes = new Set();
  }

  initInstruments() {
    if (this.fallbackSynth || typeof window.Tone === 'undefined') return;
    const Tone = window.Tone;
    Tone.context.lookAhead = 0.015;

    this.limiter = new Tone.Limiter(-2).toDestination();
    this.compressor = new Tone.Compressor({
      threshold: -18,
      ratio: 3.5,
      attack: 0.005,
      release: 0.15,
    }).connect(this.limiter);

    this.fallbackSynth = new Tone.PolySynth(Tone.Synth, {
      maxPolyphony: 32,
      oscillator: { type: 'triangle' },
      envelope: { attack: 0.01, decay: 0.3, sustain: 0.2, release: 0.4 },
    }).connect(this.compressor);
    this.fallbackSynth.volume.value = -10;

    this.samplerLoading = true;
    this.samplerError = false;
    this._samplerLoadPromise = new Promise((resolve) => {
      this._resolveSamplerLoad = resolve;
    });

    this.sampler = new Tone.Sampler({
      urls: SALAMANDER_URLS,
      baseUrl: SALAMANDER_BASE_URL,
      release: 0.65,
      onload: () => {
        this.samplerLoaded = true;
        this.samplerLoading = false;
        this.samplerError = false;
        this._attachSongSampler();
        this._resolveSamplerLoad?.(true);
        this._emitStatus();
      },
      onerror: () => {
        this.samplerLoaded = false;
        this.samplerLoading = false;
        this.samplerError = true;
        this._resolveSamplerLoad?.(false);
        this._emitStatus();
      },
    }).connect(this.compressor);
    this.sampler.volume.value = -6;

    this._rebuildSongChain();
    this._emitStatus();
  }

  _attachSongSampler() {
    if (!this.sampler || !this.samplerLoaded || !this.songBus || typeof window.Tone === 'undefined') return;
    const s = new window.Tone.Sampler({ release: 0.65 }).connect(this.songBus);
    s.volume.value = -6;
    // Share already-decoded AudioBuffers without re-downloading; never call s.dispose()
    s._buffers = this.sampler._buffers;
    this.songSampler = s;
  }

  _rebuildSongChain() {
    if (typeof window.Tone === 'undefined' || !this.compressor) return;
    const Tone = window.Tone;
    this.songBus = new Tone.Gain(1).connect(this.compressor);
    this.songFallbackSynth = new Tone.PolySynth(Tone.Synth, {
      maxPolyphony: 32,
      oscillator: { type: 'triangle' },
      envelope: { attack: 0.01, decay: 0.3, sustain: 0.2, release: 0.4 },
    }).connect(this.songBus);
    this.songFallbackSynth.volume.value = -10;
    this.songSampler = null;
    if (this.samplerLoaded) {
      this._attachSongSampler();
    }
  }

  _getSongInstrument() {
    if (this._songInstForSession) return this._songInstForSession;
    const inst = this.songSampler && this.samplerLoaded ? this.songSampler : this.songFallbackSynth;
    if (inst) {
      this._songInstForSession = inst;
    }
    return inst;
  }

  async unlock() {
    if (typeof window.Tone === 'undefined') return false;
    const Tone = window.Tone;
    this.initInstruments();
    try {
      if (Tone.context.state !== 'running') {
        await Tone.start();
      }
      this.unlocked = Tone.context.state === 'running';
    } catch (_) {
      this.unlocked = false;
    }
    this._emitStatus();
    if (this.unlocked && !this.samplerLoaded && this.samplerLoading && this._samplerLoadPromise) {
      await Promise.race([
        this._samplerLoadPromise,
        new Promise((r) => setTimeout(() => r(false), 3000)),
      ]);
      this._emitStatus();
    }
    return this.unlocked;
  }

  setSongMuted(muted) {
    this.songMuted = Boolean(muted);
    if (this.songMuted) {
      this.releaseAllSongNotes();
    }
  }

  _getInstrument() {
    if (this.sampler && this.samplerLoaded) return this.sampler;
    return this.fallbackSynth;
  }

  noteOn(midi, velocity = 0.8, source = 'user') {
    if (!this.unlocked) {
      this.unlock();
    }
    if (source === 'song' && this.songMuted) {
      return;
    }

    const inst = source === 'song' ? this._getSongInstrument() : this._getInstrument();
    if (!inst) return;

    const noteName = midiToNoteName(midi, 'en', true);
    const vel =
      source === 'song'
        ? Math.max(0.12, Math.min(0.75, velocity * 0.78))
        : Math.max(0.08, Math.min(1, velocity));

    try {
      if (source === 'song' && this.activeSongNotes.has(midi)) {
        inst.triggerRelease(noteName);
      }
      inst.triggerAttack(noteName, undefined, vel);
      if (source === 'song') {
        this.activeSongNotes.add(midi);
      } else {
        this.activeUserNotes.add(midi);
        this.sustainedNotes.delete(midi);
      }
    } catch (_) {
      // Ignore out-of-polyphony transient errors
    }
  }

  isAudioClockRunning() {
    return Boolean(window.Tone && window.Tone.context && window.Tone.context.state === 'running');
  }

  getNow() {
    if (this.isAudioClockRunning()) {
      return window.Tone.immediate();
    }
    return performance.now() / 1000;
  }

  scheduleSongNote(midi, velocity = 0.8, audioStartTime = null, durationSec = 0.25) {
    if (this.songMuted) return;
    if (!this.isAudioClockRunning()) return;
    const inst = this._getSongInstrument();
    if (!inst) return;
    const now = this.getNow();
    let start = now + 0.005;
    let dur = Math.max(0.05, durationSec);
    if (audioStartTime !== null) {
      const lateness = now - audioStartTime;
      if (lateness > 0.060) return;
      start = lateness > 0 ? now + 0.005 : Math.max(now + 0.005, audioStartTime);
      dur = Math.max(0.05, lateness > 0 ? durationSec - lateness : durationSec);
    }
    const vel = Math.max(0.12, Math.min(0.75, velocity * 0.78));
    const noteName = midiToNoteName(midi, 'en', true);
    try {
      inst.triggerAttackRelease(noteName, dur, start, vel);
    } catch (_) {}
  }

  triggerShortSongNote(midi, velocity = 0.8, durationSec = 0.08) {
    if (!this.unlocked) {
      this.unlock();
    }
    if (this.songMuted) return;
    const inst = this._getSongInstrument();
    if (!inst) return;
    const noteName = midiToNoteName(midi, 'en', true);
    const vel = Math.max(0.12, Math.min(0.75, velocity * 0.78));
    try {
      inst.triggerAttackRelease(noteName, Math.max(0.05, durationSec), undefined, vel);
    } catch (_) {}
  }

  noteOff(midi, source = 'user') {
    const inst = source === 'song' ? this._getSongInstrument() : this._getInstrument();
    if (!inst) return;

    if (source === 'song') {
      this.activeSongNotes.delete(midi);
      if (this.activeUserNotes.has(midi)) return;
    } else {
      this.activeUserNotes.delete(midi);
      if (this.sustainHeld) {
        this.sustainedNotes.add(midi);
        return;
      }
      if (this.activeSongNotes.has(midi)) return;
    }

    const noteName = midiToNoteName(midi, 'en', true);
    try {
      inst.triggerRelease(noteName);
    } catch (_) {
      // Ignore release errors
    }
  }

  setSustain(isDown) {
    this.sustainHeld = Boolean(isDown);
    if (!this.sustainHeld && this.sustainedNotes.size > 0) {
      const toRelease = Array.from(this.sustainedNotes);
      this.sustainedNotes.clear();
      toRelease.forEach((midi) => {
        if (!this.activeUserNotes.has(midi) && !this.activeSongNotes.has(midi)) {
          const inst = this._getInstrument();
          if (inst) {
            try {
              inst.triggerRelease(midiToNoteName(midi, 'en', true));
            } catch (_) {}
          }
        }
      });
    }
  }

  releaseAll() {
    this.releaseAllSongNotes();
    this.activeUserNotes.clear();
    this.sustainedNotes.clear();
    const now = this.isAudioClockRunning() ? window.Tone.immediate() : undefined;
    try {
      this.sampler?.releaseAll(now);
    } catch (_) {}
    try {
      this.fallbackSynth?.releaseAll(now);
    } catch (_) {}
  }

  releaseAllSongNotes() {
    this.activeSongNotes.clear();
    this._songInstForSession = null;
    if (!this.songBus) return;

    const oldBus = this.songBus;
    const oldSongSampler = this.songSampler;
    const oldSongSynth = this.songFallbackSynth;

    if (this.isAudioClockRunning()) {
      const now = window.Tone.immediate();
      try {
        oldBus.gain.cancelScheduledValues(now);
        oldBus.gain.setValueAtTime(oldBus.gain.value, now);
        oldBus.gain.linearRampToValueAtTime(0, now + 0.015);
      } catch (_) {}
      try {
        oldSongSampler?.releaseAll(now);
      } catch (_) {}
      try {
        oldSongSynth?.releaseAll(now);
      } catch (_) {}
      setTimeout(() => {
        try {
          oldSongSampler?.disconnect();
        } catch (_) {}
        try {
          oldSongSynth?.dispose();
        } catch (_) {}
        try {
          oldBus?.dispose();
        } catch (_) {}
      }, 50);
    } else {
      try {
        oldSongSampler?.disconnect();
      } catch (_) {}
      try {
        oldSongSynth?.dispose();
      } catch (_) {}
      try {
        oldBus?.dispose();
      } catch (_) {}
    }

    this._rebuildSongChain();
  }

  playChord(notes, arpeggio = false) {
    this.unlock();
    const inst = this._getInstrument();
    if (!inst || !notes.length) return;

    const Tone = window.Tone;
    const now = Tone.now();
    notes.forEach((midi, idx) => {
      const noteName = midiToNoteName(midi, 'en', true);
      const offset = arpeggio ? idx * 0.14 : 0;
      const duration = arpeggio ? 1.1 : 1.3;
      try {
        inst.triggerAttackRelease(noteName, duration, now + offset, 0.82);
      } catch (_) {}
    });
  }

  _emitStatus() {
    if (!this.onStatusChange) return;
    let label = 'แตะเปิดเสียง';
    let ready = false;
    if (this.unlocked && this.samplerLoaded) {
      label = 'Grand Piano พร้อม';
      ready = true;
    } else if (this.samplerLoading) {
      label = 'กำลังโหลดเสียงเปียโน...';
      ready = false;
    } else if (this.unlocked && this.samplerError) {
      label = 'เสียงสำรองพร้อม (Synth)';
      ready = true;
    } else if (this.unlocked) {
      label = 'กำลังโหลดเสียงเปียโน...';
      ready = false;
    }
    this.onStatusChange({ unlocked: this.unlocked, samplerLoaded: this.samplerLoaded, label, ready });
  }
}
