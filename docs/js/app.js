import { PianoAudio } from './audio.js';
import { ChordTrainerController } from './chord-trainer.js';
import { FallingNotesController } from './falling-notes.js';
import { MidiInputManager } from './midi-input.js';
import { PianoKeyboard } from './piano-keyboard.js';

const tabFalling = document.getElementById('tabFalling');
const tabChords = document.getElementById('tabChords');
const fallingPanel = document.getElementById('fallingPanel');
const chordPanel = document.getElementById('chordPanel');
const keyRangeSelect = document.getElementById('keyRangeSelect');

const btnAudioUnlock = document.getElementById('btnAudioUnlock');
const audioStatusText = document.getElementById('audioStatusText');
const midiBadge = document.getElementById('midiBadge');
const midiStatusText = document.getElementById('midiStatusText');

let activeMode = 'falling'; // 'falling' | 'chords'

const audio = new PianoAudio(({ ready, label }) => {
  btnAudioUnlock.classList.toggle('ready', ready);
  audioStatusText.textContent = label;
});

const keyboard = new PianoKeyboard(document.getElementById('pianoKeyboard'), {
  onNoteOn: (midi, vel) => handleUserNoteOn(midi, vel, false),
  onNoteOff: (midi) => handleUserNoteOff(midi, false),
});

const fallingController = new FallingNotesController({ audio, keyboard });
const chordController = new ChordTrainerController({ audio, keyboard });
switchMode('falling');

function handleUserNoteOn(midi, velocity = 0.85, isExternalMidi = false) {
  audio.noteOn(midi, velocity, 'user');
  if (isExternalMidi) {
    keyboard.setExternalUserNote(midi, true);
  }
  if (activeMode === 'falling') {
    fallingController.handleUserNoteOn(midi);
  } else {
    chordController.evaluatePressedNotes();
  }
}

function handleUserNoteOff(midi, isExternalMidi = false) {
  audio.noteOff(midi, 'user');
  if (isExternalMidi) {
    keyboard.setExternalUserNote(midi, false);
  }
  if (activeMode === 'chords') {
    chordController.evaluatePressedNotes();
  }
}

const midiInput = new MidiInputManager({
  onNoteOn: (midi, vel) => handleUserNoteOn(midi, vel, true),
  onNoteOff: (midi) => handleUserNoteOff(midi, true),
  onSustain: (down) => audio.setSustain(down),
  onStatusChange: ({ connected, label }) => {
    midiBadge.classList.toggle('ready', connected);
    midiStatusText.textContent = label;
  },
});
midiInput.init();

btnAudioUnlock.addEventListener('click', () => audio.unlock());
window.addEventListener('pointerdown', () => audio.unlock(), { once: true });

keyRangeSelect.addEventListener('change', () => {
  keyboard.setRange(Number(keyRangeSelect.value));
  if (activeMode === 'chords') {
    chordController.refresh();
  }
});

function switchMode(mode) {
  activeMode = mode;
  tabFalling.classList.toggle('active', mode === 'falling');
  tabChords.classList.toggle('active', mode === 'chords');
  fallingPanel.classList.toggle('active', mode === 'falling');
  chordPanel.classList.toggle('active', mode === 'chords');

  audio.releaseAll();
  keyboard.clearAllHighlights();
  chordController.setActive(mode === 'chords');

  if (mode === 'chords') {
    fallingController.pause();
  } else {
    fallingController._resizeCanvas();
  }
}

tabFalling.addEventListener('click', () => switchMode('falling'));
tabChords.addEventListener('click', () => switchMode('chords'));

// Main animation loop
function animate(ts) {
  if (activeMode === 'falling') {
    fallingController.tick(ts);
  }
  requestAnimationFrame(animate);
}
requestAnimationFrame(animate);

// Register Service Worker for iPad PWA
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('./sw.js').catch(() => {});
  });
}
