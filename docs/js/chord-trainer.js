import {
  CHORD_QUALITIES,
  DIATONIC_KEYS,
  NOTE_NAMES_EN,
  buildChordVoicing,
  getChordFingering,
  getDiatonicChords,
  getInversionLabel,
  midiToNoteName,
} from './music-theory.js';

export class ChordTrainerController {
  constructor({ audio, keyboard }) {
    this.audio = audio;
    this.keyboard = keyboard;

    this.rootButtonsEl = document.getElementById('rootButtons');
    this.qualityButtonsEl = document.getElementById('qualityButtons');
    this.diatonicKeySelect = document.getElementById('diatonicKeySelect');
    this.diatonicChordsEl = document.getElementById('diatonicChords');
    this.inversionButtonsEl = document.getElementById('inversionButtons');
    this.handButtonsEl = document.getElementById('chordHandButtons');
    this.labelModeSelect = document.getElementById('chordLabelMode');

    this.titleEl = document.getElementById('chordDisplayTitle');
    this.subEl = document.getElementById('chordDisplaySub');
    this.notesEl = document.getElementById('chordNotesDisplay');
    this.fingersEl = document.getElementById('chordFingersDisplay');
    this.feedbackEl = document.getElementById('chordFeedback');

    this.btnPractice = document.getElementById('btnChordPractice');
    this.btnQuiz = document.getElementById('btnChordQuiz');
    this.btnPlayChord = document.getElementById('btnPlayChord');
    this.btnPlayArp = document.getElementById('btnPlayArp');
    this.btnNextQuiz = document.getElementById('btnNextQuiz');
    this.quizScoreBadge = document.getElementById('quizScoreBadge');

    this.rootPc = 0; // C
    this.qualityId = 'maj';
    this.inversion = 0;
    this.hand = 'R'; // 'R' | 'L' | 'both'
    this.labelMode = 'en';
    this.quizMode = false;
    this.quizScore = 0;
    this.quizSolvedCurrent = false;

    this.targetMidis = [];
    this.fingerMap = new Map();
    this.isActive = false;
    this.quizNextTimer = null;

    this._buildUI();
    this._bindEvents();
    this.refresh();
  }

  _clearQuizTimer() {
    if (this.quizNextTimer !== null) {
      clearTimeout(this.quizNextTimer);
      this.quizNextTimer = null;
    }
  }

  setActive(active) {
    this.isActive = Boolean(active);
    if (this.isActive) {
      this.refresh();
    } else {
      this._clearQuizTimer();
      this.keyboard.clearAllHighlights();
    }
  }

  _buildUI() {
    // Root buttons
    this.rootButtonsEl.innerHTML = '';
    NOTE_NAMES_EN.forEach((name, pc) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pill-btn';
      btn.dataset.pc = String(pc);
      btn.textContent = name;
      btn.addEventListener('click', () => {
        this.rootPc = pc;
        this.refresh();
      });
      this.rootButtonsEl.appendChild(btn);
    });

    // Quality buttons
    this.qualityButtonsEl.innerHTML = '';
    CHORD_QUALITIES.forEach((q) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pill-btn';
      btn.dataset.qid = q.id;
      btn.textContent = q.label;
      btn.addEventListener('click', () => {
        this.qualityId = q.id;
        this.refresh();
      });
      this.qualityButtonsEl.appendChild(btn);
    });

    // Diatonic keys
    this.diatonicKeySelect.innerHTML = '';
    DIATONIC_KEYS.forEach((k) => {
      const opt = document.createElement('option');
      opt.value = k.id;
      opt.textContent = `คีย์ ${k.label}`;
      this.diatonicKeySelect.appendChild(opt);
    });
    this._renderDiatonicPills();
  }

  _renderDiatonicPills() {
    const chords = getDiatonicChords(this.diatonicKeySelect.value);
    this.diatonicChordsEl.innerHTML = '';
    chords.forEach((ch) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pill-btn';
      btn.textContent = `${ch.roman} (${ch.name})`;
      btn.addEventListener('click', () => {
        this.rootPc = ch.rootPc;
        this.qualityId = ch.qualityId;
        this.inversion = 0;
        this.refresh();
        this.audio.playChord(this.targetMidis, false);
      });
      this.diatonicChordsEl.appendChild(btn);
    });
  }

  _bindEvents() {
    this.diatonicKeySelect.addEventListener('change', () => this._renderDiatonicPills());

    this.handButtonsEl.querySelectorAll('button').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.hand = btn.dataset.hand;
        this.refresh();
      });
    });

    this.labelModeSelect.addEventListener('change', () => {
      this.labelMode = this.labelModeSelect.value;
      this.keyboard.setLabelMode(this.labelMode);
      this.refresh();
    });

    this.btnPlayChord.addEventListener('click', () => {
      this.audio.playChord(this.targetMidis, false);
    });

    this.btnPlayArp.addEventListener('click', () => {
      this.audio.playChord(this.targetMidis, true);
    });

    this.btnPractice.addEventListener('click', () => this._setQuizMode(false));
    this.btnQuiz.addEventListener('click', () => this._setQuizMode(true));
    this.btnNextQuiz.addEventListener('click', () => this._pickRandomQuizChord());
  }

  _setQuizMode(enabled) {
    this._clearQuizTimer();
    this.quizMode = enabled;
    this.btnPractice.classList.toggle('active', !enabled);
    this.btnQuiz.classList.toggle('active', enabled);
    this.btnNextQuiz.classList.toggle('hidden', !enabled);
    this.quizScoreBadge.classList.toggle('hidden', !enabled);
    if (enabled) {
      this.quizScore = 0;
      this.quizScoreBadge.textContent = 'คะแนน: 0';
      this._pickRandomQuizChord();
    } else {
      this.refresh();
    }
  }

  _pickRandomQuizChord() {
    this._clearQuizTimer();
    const diatonic = getDiatonicChords(this.diatonicKeySelect.value);
    const pick = diatonic[Math.floor(Math.random() * diatonic.length)];
    this.rootPc = pick.rootPc;
    this.qualityId = pick.qualityId;
    this.inversion = 0;
    this.quizSolvedCurrent = false;
    this.refresh();
    this.audio.playChord(this.targetMidis, false);
  }

  refresh() {
    const quality = CHORD_QUALITIES.find((q) => q.id === this.qualityId) || CHORD_QUALITIES[0];
    const maxInv = quality.intervals.length - 1;
    if (this.inversion > maxInv) this.inversion = 0;

    // Update active buttons
    this.rootButtonsEl.querySelectorAll('button').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.pc) === this.rootPc);
    });
    this.qualityButtonsEl.querySelectorAll('button').forEach((b) => {
      b.classList.toggle('active', b.dataset.qid === this.qualityId);
    });
    this.handButtonsEl.querySelectorAll('button').forEach((b) => {
      b.classList.toggle('active', b.dataset.hand === this.hand);
    });

    // Inversion buttons
    this.inversionButtonsEl.innerHTML = '';
    const invNames = ['Root', '1st', '2nd', '3rd'];
    for (let i = 0; i <= maxInv; i += 1) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `pill-btn ${i === this.inversion ? 'active' : ''}`;
      btn.textContent = invNames[i];
      btn.addEventListener('click', () => {
        this.inversion = i;
        this.refresh();
      });
      this.inversionButtonsEl.appendChild(btn);
    }

    // Build voicing & fingering
    const fingerMap = new Map();
    let targets = [];
    let fingerSummary = '';

    if (this.hand === 'R' || this.hand === 'L') {
      const notes = buildChordVoicing(this.rootPc, this.qualityId, this.inversion, this.hand);
      const fingers = getChordFingering(notes.length, this.inversion, this.hand);
      notes.forEach((m, idx) => {
        fingerMap.set(m, { finger: fingers[idx] || 1, hand: this.hand });
      });
      targets = notes;
      fingerSummary = `${this.hand === 'R' ? 'ขวา' : 'ซ้าย'}: ${fingers.join(' - ')}`;
    } else {
      const lhNotes = buildChordVoicing(this.rootPc, this.qualityId, this.inversion, 'L');
      const rhNotes = buildChordVoicing(this.rootPc, this.qualityId, this.inversion, 'R');
      const lhFingers = getChordFingering(lhNotes.length, this.inversion, 'L');
      const rhFingers = getChordFingering(rhNotes.length, this.inversion, 'R');

      lhNotes.forEach((m, idx) => fingerMap.set(m, { finger: lhFingers[idx] || 1, hand: 'L' }));
      rhNotes.forEach((m, idx) => fingerMap.set(m, { finger: rhFingers[idx] || 1, hand: 'R' }));
      targets = [...lhNotes, ...rhNotes];
      fingerSummary = `ซ้าย: ${lhFingers.join('-')} | ขวา: ${rhFingers.join('-')}`;
    }

    this.targetMidis = targets;
    this.fingerMap = fingerMap;

    const chordName = `${NOTE_NAMES_EN[this.rootPc]} ${quality.label}`;
    const handText = this.hand === 'R' ? 'มือขวา' : this.hand === 'L' ? 'มือซ้าย' : 'สองมือ';
    this.titleEl.textContent = chordName;
    this.subEl.textContent = `${getInversionLabel(this.inversion)} • ${handText}`;

    // Display notes in EN & TH
    const uniqueMidis = this.hand === 'both' ? buildChordVoicing(this.rootPc, this.qualityId, this.inversion, 'R') : targets;
    const enList = uniqueMidis.map((m) => midiToNoteName(m, 'en', false)).join(' - ');
    const thList = uniqueMidis.map((m) => midiToNoteName(m, 'th', false)).join(' - ');
    this.notesEl.textContent = `${enList} (${thList})`;
    this.fingersEl.textContent = fingerSummary;

    if (this.isActive) {
      this.evaluatePressedNotes();
    }
  }

  evaluatePressedNotes() {
    if (!this.isActive) return;
    const pressed = this.keyboard.userPressed;
    const targetPitchClasses = new Set(this.targetMidis.map((m) => ((m % 12) + 12) % 12));

    const correctMidis = [];
    const wrongMidis = [];

    for (const m of pressed) {
      const pc = ((m % 12) + 12) % 12;
      if (targetPitchClasses.has(pc)) {
        correctMidis.push(m);
      } else {
        wrongMidis.push(m);
      }
    }

    // Highlight matching target keys as green
    for (const t of this.targetMidis) {
      const tPc = ((t % 12) + 12) % 12;
      const isHit = Array.from(pressed).some((m) => ((m % 12) + 12) % 12 === tPc);
      if (isHit) correctMidis.push(t);
    }

    this.keyboard.setChordDisplay(this.targetMidis, this.fingerMap, correctMidis, wrongMidis);

    if (pressed.size === 0) {
      this.feedbackEl.className = 'chord-feedback';
      this.feedbackEl.textContent = this.quizMode
        ? 'โหมดทดสอบ: กดคอร์ดให้ตรงกับโจทย์ด้านบน'
        : 'แตะคีย์บนเปียโนหรือกดคีย์บอร์ด MIDI ตามตำแหน่งที่ไฮไลต์';
      return;
    }

    const hitPcs = new Set(Array.from(pressed).map((m) => ((m % 12) + 12) % 12));
    const allTargetsHit = Array.from(targetPitchClasses).every((pc) => hitPcs.has(pc));

    if (allTargetsHit && wrongMidis.length === 0) {
      this.feedbackEl.className = 'chord-feedback success';
      this.feedbackEl.textContent = '✓ กดคอร์ดถูกต้อง!';
      if (this.quizMode && !this.quizSolvedCurrent) {
        this.quizSolvedCurrent = true;
        this.quizScore += 1;
        this.quizScoreBadge.textContent = `คะแนน: ${this.quizScore}`;
        this._clearQuizTimer();
        this.quizNextTimer = setTimeout(() => {
          this.quizNextTimer = null;
          if (this.quizMode && this.isActive) this._pickRandomQuizChord();
        }, 900);
      }
    } else if (wrongMidis.length > 0) {
      this.feedbackEl.className = 'chord-feedback warn';
      this.feedbackEl.textContent = 'มีโน้ตที่ไม่ตรงกับคอร์ด ลองดูตำแหน่งสีเหลือง';
    } else {
      this.feedbackEl.className = 'chord-feedback';
      this.feedbackEl.textContent = `กดถูกแล้ว ${hitPcs.size}/${targetPitchClasses.size} โน้ต กดเพิ่มให้ครบ...`;
    }
  }
}
