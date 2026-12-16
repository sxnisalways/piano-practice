import { isBlackKey, midiToNoteName } from './music-theory.js';

export class FallingNotesController {
  constructor({ audio, keyboard }) {
    this.audio = audio;
    this.keyboard = keyboard;

    this.canvas = document.getElementById('fallingCanvas');
    this.ctx = this.canvas.getContext('2d');
    this.stageEl = document.getElementById('canvasStage');

    this.songSelect = document.getElementById('songSelect');
    this.btnRefreshSongs = document.getElementById('btnRefreshSongs');
    this.localMidiInput = document.getElementById('localMidiInput');
    this.btnPlayPause = document.getElementById('btnPlayPause');
    this.btnRestart = document.getElementById('btnRestart');
    this.speedSlider = document.getElementById('speedSlider');
    this.speedValue = document.getElementById('speedValue');
    this.btnLoopA = document.getElementById('btnLoopA');
    this.btnLoopB = document.getElementById('btnLoopB');
    this.btnLoopClear = document.getElementById('btnLoopClear');
    this.btnWaitMode = document.getElementById('btnWaitMode');
    this.btnMuteSong = document.getElementById('btnMuteSong');
    this.btnLeftHand = document.getElementById('btnLeftHand');
    this.btnRightHand = document.getElementById('btnRightHand');
    this.labelSelect = document.getElementById('fallingNoteLabels');

    this.seekBar = document.getElementById('seekBar');
    this.loopHighlight = document.getElementById('loopHighlight');
    this.currentTimeText = document.getElementById('currentTimeText');
    this.totalTimeText = document.getElementById('totalTimeText');
    this.waitOverlay = document.getElementById('waitOverlay');
    this.waitNotesText = document.getElementById('waitNotesText');
    this.emptyHint = document.getElementById('songEmptyHint');

    // Playback state
    this.notes = []; // { id, midi, time, duration, end, velocity, hand }
    this.duration = 0;
    this.currentTime = 0;
    this.isPlaying = false;
    this.speed = 1.0;
    this.lookaheadSec = 2.6;

    // Practice options
    this.leftHandOn = true;
    this.rightHandOn = true;
    this.waitMode = false;
    this.songMuted = false;
    this.labelMode = 'en'; // 'off' | 'en' | 'th'
    this.loopA = null;
    this.loopB = null;

    // Hardware AudioContext clock & 100ms lookahead scheduler state
    this.anchorSongTime = 0;
    this.anchorAudioTime = 0;
    this.anchorUseAudioClock = false;
    this.scheduleAheadSec = 0.10;
    this.schedulerTimer = null;
    this.nextNoteIndex = 0;
    this.scheduledIds = new Set();

    this.waitState = {
      waiting: false,
      clusterIds: [],
      requiredMidis: new Set(),
      satisfiedMidis: new Set(),
      completedIds: new Set(),
    };

    this._bindEvents();
    this._resizeCanvas();
    this.loadSongList();
  }

  _bindEvents() {
    window.addEventListener('resize', () => this._resizeCanvas());

    this.songSelect.addEventListener('change', () => {
      const path = this.songSelect.value;
      if (path) this.loadMidiFromUrl(path);
    });

    this.btnRefreshSongs.addEventListener('click', () => this.loadSongList());

    this.localMidiInput.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const buf = await file.arrayBuffer();
      this.loadMidiArrayBuffer(buf, file.name);
      this.localMidiInput.value = '';
    });

    this.btnPlayPause.addEventListener('click', () => this.togglePlay());
    this.btnRestart.addEventListener('click', () => this.seekTo(this.loopA ?? 0));

    this.speedSlider.addEventListener('input', () => {
      const nowSong = this.getPlaybackSongTime();
      const pct = Number(this.speedSlider.value);
      this.speed = pct / 100;
      this.speedValue.textContent = `${pct}%`;
      if (this.isPlaying && !this.waitState.waiting) {
        this.audio.releaseAll();
        this._resyncSchedulerTo(nowSong);
        this._anchorClock(nowSong);
        this._scheduleAudio();
      }
    });

    this.seekBar.addEventListener('input', () => {
      const targetTime = Number(this.seekBar.value);
      this.seekTo(targetTime);
    });

    this.btnLoopA.addEventListener('click', () => {
      this.loopA = this.currentTime;
      if (this.loopB !== null && this.loopB <= this.loopA + 0.2) {
        this.loopB = null;
      }
      this._updateLoopUI();
    });

    this.btnLoopB.addEventListener('click', () => {
      if (this.loopA === null) {
        this.loopA = 0;
      }
      if (this.currentTime > this.loopA + 0.2) {
        this.loopB = this.currentTime;
      }
      this._updateLoopUI();
    });

    this.btnLoopClear.addEventListener('click', () => {
      this.loopA = null;
      this.loopB = null;
      this._updateLoopUI();
    });

    this.btnWaitMode.addEventListener('click', () => {
      this.waitMode = !this.waitMode;
      this.btnWaitMode.classList.toggle('active', this.waitMode);
      if (!this.waitMode) {
        this._clearWaitState();
      }
    });

    this.btnMuteSong.addEventListener('click', () => {
      this.songMuted = !this.songMuted;
      this.audio.setSongMuted(this.songMuted);
      this.btnMuteSong.classList.toggle('muted-active', this.songMuted);
      this.btnMuteSong.textContent = this.songMuted ? '🔇 ปิดเสียงเพลง' : '🔊 เสียงเพลง';
    });

    this.btnLeftHand.addEventListener('click', () => {
      this.leftHandOn = !this.leftHandOn;
      this.btnLeftHand.classList.toggle('active', this.leftHandOn);
      const nowSong = this.getPlaybackSongTime();
      this.audio.releaseAll();
      if (this.isPlaying && !this.waitState.waiting) {
        this._resyncSchedulerTo(nowSong);
        this._anchorClock(nowSong);
        this._scheduleAudio();
      }
    });

    this.btnRightHand.addEventListener('click', () => {
      this.rightHandOn = !this.rightHandOn;
      this.btnRightHand.classList.toggle('active', this.rightHandOn);
      const nowSong = this.getPlaybackSongTime();
      this.audio.releaseAll();
      if (this.isPlaying && !this.waitState.waiting) {
        this._resyncSchedulerTo(nowSong);
        this._anchorClock(nowSong);
        this._scheduleAudio();
      }
    });

    this.labelSelect.addEventListener('change', () => {
      this.labelMode = this.labelSelect.value;
      if (this.labelMode === 'en' || this.labelMode === 'th') {
        this.keyboard.setLabelMode(this.labelMode);
      } else {
        this.keyboard.setLabelMode('en');
      }
    });
  }

  _resizeCanvas() {
    const rect = this.stageEl.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.canvas.width = Math.floor(rect.width * dpr);
    this.canvas.height = Math.floor(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.canvasCssWidth = rect.width;
    this.canvasCssHeight = rect.height;
  }

  async loadSongList() {
    try {
      const res = await fetch(`songs/index.json?t=${Date.now()}`, { cache: 'no-cache' });
      if (!res.ok) throw new Error('index.json not found');
      const data = await res.json();
      const songs = Array.isArray(data.songs) ? data.songs : [];

      this.songSelect.innerHTML = '';
      if (!songs.length) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = 'ยังไม่มีเพลงในคลัง';
        this.songSelect.appendChild(opt);
        this.emptyHint.classList.remove('hidden');
        return;
      }

      songs.forEach((song) => {
        const opt = document.createElement('option');
        opt.value = song.file;
        const artistPart = song.artist ? ` — ${song.artist}` : '';
        opt.textContent = `${song.title}${artistPart}`;
        this.songSelect.appendChild(opt);
      });

      this.songSelect.value = songs[0].file;
      await this.loadMidiFromUrl(songs[0].file);
    } catch (_) {
      this.songSelect.innerHTML = '<option value="">ไม่พบคลังเพลง (เปิดไฟล์ .mid เองได้)</option>';
      this.emptyHint.classList.remove('hidden');
    }
  }

  async loadMidiFromUrl(url) {
    try {
      const res = await fetch(`${url}?t=${Date.now()}`, { cache: 'no-cache' });
      if (!res.ok) throw new Error('Failed to fetch MIDI');
      const buf = await res.arrayBuffer();
      this.loadMidiArrayBuffer(buf, url);
    } catch (err) {
      console.error('MIDI load error:', err);
      this.emptyHint.classList.remove('hidden');
    }
  }

  loadMidiArrayBuffer(arrayBuffer, _name = '') {
    if (typeof window.Midi === 'undefined') {
      this.emptyHint.textContent = 'ไม่สามารถโหลดไลบรารี @tonejs/midi ได้ กรุณาตรวจสอบอินเทอร์เน็ตแล้วรีเฟรชหน้าเว็บ';
      this.emptyHint.classList.remove('hidden');
      return;
    }
    this.pause();

    const midi = new window.Midi(arrayBuffer);
    const nonEmptyTracks = midi.tracks.filter((t) => t.notes && t.notes.length > 0);
    const parsed = [];
    let idCounter = 1;

    if (nonEmptyTracks.length >= 2) {
      // Determine RH vs LH by track name or average pitch
      const trackInfos = nonEmptyTracks.map((t, idx) => {
        const avg = t.notes.reduce((acc, n) => acc + n.midi, 0) / t.notes.length;
        const nameLower = (t.name || '').toLowerCase();
        return { track: t, idx, avg, nameLower };
      });

      trackInfos.forEach((info, i) => {
        let hand = 'R';
        if (info.nameLower.includes('left') || info.nameLower.includes('lh')) {
          hand = 'L';
        } else if (info.nameLower.includes('right') || info.nameLower.includes('rh')) {
          hand = 'R';
        } else {
          // Higher average pitch track = Right Hand
          const maxAvg = Math.max(...trackInfos.map((x) => x.avg));
          hand = info.avg >= maxAvg - 0.01 && i === trackInfos.findIndex((x) => x.avg === maxAvg) ? 'R' : 'L';
        }

        info.track.notes.forEach((n) => {
          parsed.push({
            id: idCounter++,
            midi: n.midi,
            time: n.time,
            duration: Math.max(0.06, n.duration),
            end: n.time + Math.max(0.06, n.duration),
            velocity: n.velocity ?? 0.8,
            hand,
          });
        });
      });
    } else if (nonEmptyTracks.length === 1) {
      nonEmptyTracks[0].notes.forEach((n) => {
        parsed.push({
          id: idCounter++,
          midi: n.midi,
          time: n.time,
          duration: Math.max(0.06, n.duration),
          end: n.time + Math.max(0.06, n.duration),
          velocity: n.velocity ?? 0.8,
          hand: n.midi >= 60 ? 'R' : 'L',
        });
      });
    }

    parsed.sort((a, b) => a.time - b.time || a.midi - b.midi);

    // Clean overlapping or duplicate same-pitch notes so audio never stacks/muddies
    const cleaned = [];
    const lastByPitch = new Map();
    for (const n of parsed) {
      const prev = lastByPitch.get(n.midi);
      if (prev) {
        if (n.time - prev.time < 0.04) {
          if (n.velocity > prev.velocity) {
            prev.velocity = n.velocity;
            prev.end = Math.max(prev.end, n.end);
            prev.duration = prev.end - prev.time;
          }
          continue;
        }
        if (n.time < prev.end) {
          prev.end = Math.max(prev.time + 0.04, n.time - 0.015);
          prev.duration = prev.end - prev.time;
        }
      }
      lastByPitch.set(n.midi, n);
      cleaned.push(n);
    }

    this.notes = cleaned;
    this.duration = cleaned.length ? Math.max(...cleaned.map((n) => n.end)) + 0.5 : 0;

    this.audio.releaseAll();
    this.loopA = null;
    this.loopB = null;
    this.seekBar.max = String(Math.max(1, this.duration));
    this.totalTimeText.textContent = this._formatTime(this.duration);
    this.emptyHint.classList.toggle('hidden', cleaned.length > 0);
    this._updateLoopUI();
    this.seekTo(0);
  }

  _anchorClock(songTime) {
    this.currentTime = songTime;
    this.anchorSongTime = songTime;
    this.anchorAudioTime = this.audio.getNow();
    this.anchorUseAudioClock = this.audio.isAudioClockRunning();
  }

  getPlaybackSongTime(clockNow = this.audio.getNow()) {
    if (!this.isPlaying || this.waitState.waiting) {
      return this.currentTime;
    }
    return this.anchorSongTime + (clockNow - this.anchorAudioTime) * this.speed;
  }

  _findFirstNoteIndexAt(songTime) {
    let lo = 0;
    let hi = this.notes.length;
    const target = songTime - 0.015;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.notes[mid].time < target) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  _resyncSchedulerTo(songTime) {
    this.scheduledIds.clear();
    for (const n of this.notes) {
      if (n.time < songTime - 0.015) {
        this.scheduledIds.add(n.id);
      } else {
        break;
      }
    }
    this.nextNoteIndex = this._findFirstNoteIndexAt(songTime);
  }

  _startScheduler() {
    this._stopScheduler();
    this.schedulerTimer = setInterval(() => this._scheduleAudio(), 25);
    this._scheduleAudio();
  }

  _stopScheduler() {
    if (this.schedulerTimer !== null) {
      clearInterval(this.schedulerTimer);
      this.schedulerTimer = null;
    }
  }

  _scheduleAudio() {
    if (!this.isPlaying || this.waitState.waiting || !this.notes.length) return;

    const clockNow = this.audio.getNow();
    const songNow = this.getPlaybackSongTime(clockNow);
    const horizonSong = songNow + this.scheduleAheadSec * this.speed;
    const hasLoop = this.loopA !== null && this.loopB !== null;
    const hardStopSong = hasLoop ? Math.min(horizonSong, this.loopB) : horizonSong;

    while (this.nextNoteIndex < this.notes.length) {
      const n = this.notes[this.nextNoteIndex];
      if (n.time > hardStopSong) break;

      if (this.waitMode && !this.waitState.completedIds.has(n.id) && this._isHandEnabled(n.hand)) {
        break;
      }

      this.nextNoteIndex += 1;
      if (!this._isHandEnabled(n.hand) || this.scheduledIds.has(n.id)) continue;

      this.scheduledIds.add(n.id);
      const audioStart = this.anchorAudioTime + (n.time - this.anchorSongTime) / this.speed;
      const effectiveEnd = hasLoop ? Math.min(n.end, this.loopB) : n.end;
      const durReal = Math.max(0.05, (effectiveEnd - n.time) / this.speed);
      this.audio.scheduleSongNote(n.midi, n.velocity, audioStart, durReal);
    }
  }

  async togglePlay() {
    if (!this.notes.length) return;
    await this.audio.unlock();
    if (this.isPlaying) {
      this.pause();
    } else {
      if (this.currentTime >= this.duration - 0.05) {
        this.seekTo(this.loopA ?? 0);
      }
      this.isPlaying = true;
      this._anchorClock(this.currentTime);
      this._resyncSchedulerTo(this.currentTime);
      this._startScheduler();
      this._updatePlayButton();
    }
  }

  pause() {
    if (this.isPlaying && !this.waitState.waiting) {
      this.currentTime = Math.min(this.duration, this.getPlaybackSongTime());
    }
    this.isPlaying = false;
    this._stopScheduler();
    this.audio.releaseAll();
    this._resyncSchedulerTo(this.currentTime);
    this._updatePlayButton();
  }

  seekTo(timeSec) {
    const clamped = Math.max(0, Math.min(this.duration, timeSec));
    this.audio.releaseAll();
    this._clearWaitState();
    this._anchorClock(clamped);

    this.scheduledIds.clear();
    this.waitState.completedIds.clear();
    for (const n of this.notes) {
      if (n.time < clamped - 0.015) {
        this.scheduledIds.add(n.id);
        this.waitState.completedIds.add(n.id);
      } else {
        break;
      }
    }
    this.nextNoteIndex = this._findFirstNoteIndexAt(clamped);

    this.seekBar.value = String(clamped);
    this.currentTimeText.textContent = this._formatTime(clamped);
    if (this.isPlaying) {
      this._scheduleAudio();
    }
  }

  handleUserNoteOn(midi) {
    if (!this.waitMode || !this.waitState.waiting) return;
    if (this.waitState.requiredMidis.has(midi)) {
      this.waitState.satisfiedMidis.add(midi);
      this._checkWaitSatisfied();
    }
  }

  _checkWaitSatisfied() {
    const { requiredMidis, satisfiedMidis } = this.waitState;
    for (const m of requiredMidis) {
      if (!satisfiedMidis.has(m)) return;
    }

    // All notes in cluster pressed!
    this.waitState.clusterIds.forEach((id) => this.waitState.completedIds.add(id));
    this._clearWaitState();
    if (this.isPlaying) {
      this._anchorClock(this.currentTime);
      this._scheduleAudio();
    }
  }

  _clearWaitState() {
    this.waitState.waiting = false;
    this.waitState.clusterIds = [];
    this.waitState.requiredMidis.clear();
    this.waitState.satisfiedMidis.clear();
    this.waitOverlay.classList.add('hidden');
    this.keyboard.setWaitTargets([]);
  }

  _isHandEnabled(hand) {
    return hand === 'R' ? this.rightHandOn : this.leftHandOn;
  }

  _updatePlayButton() {
    this.btnPlayPause.classList.toggle('playing', this.isPlaying);
    this.btnPlayPause.textContent = this.isPlaying ? '⏸ หยุด' : '▶ เล่น';
  }

  _updateLoopUI() {
    this.btnLoopA.classList.toggle('active', this.loopA !== null);
    this.btnLoopB.classList.toggle('active', this.loopB !== null);
    if (this.loopA !== null && this.loopB !== null && this.duration > 0) {
      const leftPct = (this.loopA / this.duration) * 100;
      const widthPct = ((this.loopB - this.loopA) / this.duration) * 100;
      this.loopHighlight.style.left = `${leftPct}%`;
      this.loopHighlight.style.width = `${Math.max(1, widthPct)}%`;
      this.loopHighlight.classList.remove('hidden');
    } else {
      this.loopHighlight.classList.add('hidden');
    }
  }

  _formatTime(sec) {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, '0')}`;
  }

  tick(_nowTs) {
    if (this.isPlaying && !this.waitState.waiting) {
      if (this.anchorUseAudioClock !== this.audio.isAudioClockRunning()) {
        this._anchorClock(this.currentTime);
      }

      this.currentTime = this.getPlaybackSongTime();

      // A-B Loop check
      if (this.loopA !== null && this.loopB !== null && this.currentTime >= this.loopB) {
        this.seekTo(this.loopA);
      } else if (this.currentTime >= this.duration) {
        this.currentTime = this.duration;
        this.pause();
      }

      // Wait Mode detection
      if (this.waitMode && this.isPlaying) {
        const nextCluster = this._findNextWaitCluster();
        if (nextCluster.length > 0) {
          this.currentTime = nextCluster[0].time;
          this.waitState.waiting = true;
          this.waitState.clusterIds = nextCluster.map((n) => n.id);
          this.waitState.requiredMidis = new Set(nextCluster.map((n) => n.midi));
          this.waitState.satisfiedMidis = new Set();

          // Play cluster cue once if not yet scheduled
          for (const n of nextCluster) {
            if (!this.scheduledIds.has(n.id)) {
              this.scheduledIds.add(n.id);
              this.audio.scheduleSongNote(n.midi, n.velocity, null, Math.max(0.08, n.duration / this.speed));
            }
          }

          // Forgiveness: if user is already holding the key right as it hits the line
          for (const m of this.waitState.requiredMidis) {
            if (this.keyboard.userPressed.has(m)) {
              this.waitState.satisfiedMidis.add(m);
            }
          }

          const labels = Array.from(this.waitState.requiredMidis)
            .sort((a, b) => a - b)
            .map((m) => midiToNoteName(m, this.labelMode === 'th' ? 'th' : 'en', true));
          this.waitNotesText.textContent = labels.join(' + ');
          this.waitOverlay.classList.remove('hidden');
          this.keyboard.setWaitTargets(this.waitState.requiredMidis);
          this._checkWaitSatisfied();
        }
      }

      this.seekBar.value = String(this.currentTime);
      this.currentTimeText.textContent = this._formatTime(this.currentTime);
    }

    this._renderFrame();
  }

  _findNextWaitCluster() {
    const cluster = [];
    let anchorTime = null;
    for (const n of this.notes) {
      if (!this._isHandEnabled(n.hand)) continue;
      if (this.waitState.completedIds.has(n.id)) continue;
      if (n.time > this.currentTime + 0.01) break;
      if (n.time < this.currentTime - 0.12) {
        this.waitState.completedIds.add(n.id);
        continue;
      }
      if (anchorTime === null) anchorTime = n.time;
      if (Math.abs(n.time - anchorTime) <= 0.04) {
        cluster.push(n);
      }
    }
    return cluster;
  }

  _renderFrame() {
    const w = this.canvasCssWidth || this.canvas.clientWidth;
    const h = this.canvasCssHeight || this.canvas.clientHeight;
    if (!w || !h) return;

    const ctx = this.ctx;
    ctx.clearRect(0, 0, w, h);

    // Draw subtle vertical key guide lines on C notes
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.12)';
    ctx.lineWidth = 1;
    for (let m = this.keyboard.minMidi; m <= this.keyboard.maxMidi; m += 1) {
      if (m % 12 === 0) {
        const rect = this.keyboard.getKeyRect(m, w);
        if (rect) {
          ctx.beginPath();
          ctx.moveTo(rect.x, 0);
          ctx.lineTo(rect.x, h);
          ctx.stroke();
        }
      }
    }

    // Hit line near bottom
    const hitY = h - 4;
    ctx.fillStyle = 'rgba(56, 189, 248, 0.35)';
    ctx.fillRect(0, hitY, w, 4);

    const t = this.currentTime;
    const pxPerSec = hitY / this.lookaheadSec;

    const rhActive = new Set();
    const lhActive = new Set();

    for (const n of this.notes) {
      if (n.end < t - 0.05) continue;
      if (n.time > t + this.lookaheadSec) break;

      const keyRect = this.keyboard.getKeyRect(n.midi, w);
      if (!keyRect) continue;

      const enabled = this._isHandEnabled(n.hand);
      const isActiveNow = n.time <= t && n.end >= t;
      if (isActiveNow && enabled && this.isPlaying) {
        if (n.hand === 'R') rhActive.add(n.midi);
        else lhActive.add(n.midi);
      }

      const yBottom = hitY - (n.time - t) * pxPerSec;
      const yTop = hitY - (n.end - t) * pxPerSec;
      const barTop = Math.max(-20, yTop);
      const barBottom = Math.min(hitY, yBottom);
      const barH = Math.max(8, barBottom - barTop);
      const barX = keyRect.x + 1.5;
      const barW = Math.max(4, keyRect.width - 3);

      // Color by hand
      let fill = n.hand === 'R' ? '#38bdf8' : '#34d399';
      let stroke = n.hand === 'R' ? '#bae6fd' : '#a7f3d0';
      if (!enabled) {
        fill = 'rgba(100, 116, 139, 0.25)';
        stroke = 'rgba(148, 163, 184, 0.25)';
      } else if (isActiveNow && this.isPlaying) {
        fill = n.hand === 'R' ? '#7dd3fc' : '#6ee7b7';
      }

      ctx.fillStyle = fill;
      ctx.strokeStyle = stroke;
      ctx.lineWidth = isActiveNow && enabled ? 1.5 : 0.8;

      this._roundRect(ctx, barX, barTop, barW, barH, Math.min(6, barW / 2));
      ctx.fill();
      ctx.stroke();

      // Draw note name on falling bar
      if (this.labelMode !== 'off' && barH >= 15 && barW >= 10 && enabled) {
        const label = midiToNoteName(n.midi, this.labelMode, false);
        const fontSize = isBlackKey(n.midi) ? Math.min(10, barW * 0.68) : Math.min(12, barW * 0.55);
        if (fontSize >= 7) {
          ctx.fillStyle = '#061224';
          ctx.font = `700 ${Math.round(fontSize)}px sans-serif`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'bottom';
          ctx.fillText(label, barX + barW / 2, barTop + barH - 2, barW - 2);
        }
      }
    }

    this.keyboard.setSongHighlights(rhActive, lhActive);
  }

  _roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }
}
