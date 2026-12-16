export class MidiInputManager {
  constructor({ onNoteOn, onNoteOff, onSustain, onStatusChange }) {
    this.onNoteOn = onNoteOn;
    this.onNoteOff = onNoteOff;
    this.onSustain = onSustain;
    this.onStatusChange = onStatusChange;
    this.access = null;
  }

  async init() {
    if (typeof navigator.requestMIDIAccess !== 'function') {
      this._emit(false, 'MIDI: ใช้ได้บน Chrome/Desktop (iPad Safari ใช้แตะจอ)');
      return;
    }

    try {
      this.access = await navigator.requestMIDIAccess({ sysex: false });
      this._bindInputs();
      this.access.onstatechange = () => this._bindInputs();
    } catch (_) {
      this._emit(false, 'MIDI: ไม่ได้รับอนุญาต');
    }
  }

  _bindInputs() {
    if (!this.access) return;
    const names = [];
    for (const input of this.access.inputs.values()) {
      names.push(input.name || 'MIDI Keyboard');
      input.onmidimessage = (evt) => this._handleMessage(evt);
    }

    if (names.length > 0) {
      this._emit(true, `MIDI: ${names[0]}`);
    } else {
      this._emit(false, 'MIDI: รอเชื่อมต่อคีย์บอร์ด');
    }
  }

  _handleMessage(event) {
    const data = event.data;
    if (!data || data.length < 2) return;
    const status = data[0] & 0xf0;
    const data1 = data[1];
    const data2 = data.length > 2 ? data[2] : 0;

    if (status === 0x90 && data2 > 0) {
      this.onNoteOn?.(data1, data2 / 127);
    } else if (status === 0x80 || (status === 0x90 && data2 === 0)) {
      this.onNoteOff?.(data1);
    } else if (status === 0xb0 && data1 === 64) {
      this.onSustain?.(data2 >= 64);
    }
  }

  _emit(connected, label) {
    this.onStatusChange?.({ connected, label });
  }
}
