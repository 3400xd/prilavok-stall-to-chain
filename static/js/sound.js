/** Subtle procedural Web Audio feedback (muted by default, zero external audio assets). */

class SoundEngine {
  constructor() {
    this.enabled = false;
    this.ctx = null;
  }

  toggle() {
    this.enabled = !this.enabled;
    if (this.enabled) {
      this._ensureCtx();
      this.playClick();
    }
    return this.enabled;
  }

  _ensureCtx() {
    if (!this.ctx && (window.AudioContext || window.webkitAudioContext)) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new Ctx();
    }
    if (this.ctx && this.ctx.state === "suspended") {
      this.ctx.resume().catch(() => {});
    }
  }

  _tone(freq, duration = 0.09, type = "sine", gainPeak = 0.05, delay = 0) {
    if (!this.enabled) return;
    this._ensureCtx();
    if (!this.ctx) return;

    const now = this.ctx.currentTime + delay;
    const osc = this.ctx.createOscillator();
    const gain = this.ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, now);

    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(gainPeak, now + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);

    osc.connect(gain);
    gain.connect(this.ctx.destination);
    osc.start(now);
    osc.stop(now + duration + 0.02);
  }

  playClick() {
    this._tone(520, 0.05, "triangle", 0.03);
  }

  playSale() {
    this._tone(660, 0.08, "sine", 0.04, 0);
    this._tone(880, 0.11, "sine", 0.045, 0.055);
  }

  playSupply() {
    this._tone(310, 0.08, "triangle", 0.04, 0);
    this._tone(420, 0.09, "triangle", 0.035, 0.06);
  }

  playError() {
    this._tone(210, 0.11, "sine", 0.04, 0);
  }

  playUpgrade() {
    this._tone(440, 0.12, "triangle", 0.045, 0);
    this._tone(554, 0.12, "triangle", 0.045, 0.09);
    this._tone(659, 0.18, "triangle", 0.05, 0.18);
  }
}

export const sound = new SoundEngine();

