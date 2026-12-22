// The guitar that plays a song for you ("Hear how it goes"): a plucked-string model with five sounds. Notes keep the
// length and the strength the file gives them. The electric ones go through the rig's amp and cabinet models.
import { audioCtx } from "./ui.js";
import { biquad, dbToGain, reverbIR, series } from "./rig/dsp.js";
import { ampDefaults, buildAmp, buildCab } from "./rig/effects.js";

/** The sound a file's track asks for (its General MIDI program), or acoustic when it doesn't say a guitar. */
export const soundOf = program => program === 24 ? "classical" : program >= 26 && program <= 28 ? "clean" : program >= 29 && program <= 31 ? "distorted" : "acoustic";

/** bright: how sharp the pick is, 0..1 · pick: where it hits, as a fraction of the string · damp: how fast the highs
 *  die · ring: seconds an open low E takes to fade 60 dB · release: seconds to stop · room: reverb · trim: dB that
 *  make all five equally loud (tests/e2e: test_song_guitars_sound_right). */
export const SOUNDS = {
  acoustic:  { bright: 0.8, pick: 0.17, damp: 0.35, ring: 13, release: 0.09, room: 0.16, trim: -9.6,
               body: [["highpass", 75, 0.7, 0], ["peaking", 105, 2, 5], ["peaking", 215, 1.6, 4], ["peaking", 1500, 0.8, -2], ["highshelf", 5000, 0.7, 4]] },
  electro:   { bright: 0.95, pick: 0.08, damp: 0.22, ring: 15, release: 0.07, room: 0.08, trim: -10,        // the pickup under the saddle: brighter, less wood
               body: [["highpass", 95, 0.7, 0], ["peaking", 750, 0.9, -6], ["peaking", 2800, 1, 4], ["highshelf", 6000, 0.7, 3]] },
  classical: { bright: 0.28, pick: 0.28, damp: 0.5, ring: 9, release: 0.1, room: 0.2, trim: -11,
               body: [["highpass", 70, 0.7, 0], ["peaking", 100, 2, 4], ["peaking", 200, 1.4, 5], ["lowpass", 5200, 0.7, 0]] },
  clean:     { bright: 0.75, pick: 0.2, damp: 0.25, ring: 20, release: 0.05, room: 0.12, trim: -8.2, amp: "clean", cab: "c1x12_open", body: [["peaking", 3000, 1, 2]] },
  distorted: { bright: 0.6, pick: 0.22, damp: 0.25, ring: 30, release: 0.04, room: 0.1, trim: -5.6, amp: "lead", cab: "c4x12_closed", body: [["peaking", 600, 0.8, 3]] },
};

const SECONDS = 6;                     // the longest a note can ring
const buffers = new Map();
/** One plucked note as a buffer, and the playback rate that puts it exactly in tune (the string is a whole number of samples). */
function string(ctx, id, midi) {
  const S = SOUNDS[id], sr = ctx.sampleRate, key = `${id}|${midi}|${sr}`;
  if (buffers.has(key)) return buffers.get(key);
  const f = 440 * 2 ** ((midi - 69) / 12), P = Math.max(4, Math.round(sr / f + S.damp)), n = Math.floor(sr * SECONDS);
  const loop = 10 ** (-3 / (f * S.ring * 2 ** ((40 - midi) / 30)));        // higher notes die sooner
  const buf = new Float32Array(P), out = new Float32Array(n);
  let seed = midi * 31 + 7, lp = 0;
  const soft = 0.12 + 0.88 * S.bright;
  for (let i = 0; i < 2 * P; i++) { seed = (seed * 16807) % 2147483647; lp += soft * (seed / 1073741823.5 - 1 - lp); buf[i % P] = lp; }
  const hit = Math.max(1, Math.round(P * S.pick)), raw = buf.slice();
  for (let i = 0; i < P; i++) buf[i] = raw[i] - 0.8 * raw[(i - hit + P) % P];        // a pick near the bridge is thinner
  const mean = buf.reduce((a, b) => a + b, 0) / P;
  for (let i = 0; i < P; i++) buf[i] -= mean;
  for (let i = 0; i < n; i++) {
    const j = i % P;
    out[i] = buf[j];
    buf[j] = loop * ((1 - S.damp) * buf[j] + S.damp * buf[(j + 1) % P]);
  }
  let e = 0;
  const m = Math.floor(sr * 0.25);
  for (let i = 0; i < m; i++) e += out[i] * out[i];
  const k = 0.2 / Math.sqrt(e / m);                         // every note starts equally loud
  for (let i = 0; i < n; i++) out[i] *= k * Math.min(1, i / 40, (n - i) / 2000);
  const ab = ctx.createBuffer(1, n, sr);
  ab.copyToChannel(out, 0);
  const made = { ab, rate: f * (P - S.damp) / sr };
  buffers.set(key, made);
  return made;
}

export class SongGuitar {
  constructor(id, ctx = audioCtx(), out = ctx.destination) {
    this.id = SOUNDS[id] ? id : "acoustic";
    this.ctx = ctx;
    const S = SOUNDS[this.id];
    this.bus = ctx.createGain();
    this.bus.gain.value = S.amp ? 0.35 : 1;                 // about what a guitar gives an amp
    const chain = [this.bus, ...S.body.map(([t, f, q, g]) => biquad(ctx, t, f, q, g))];
    if (S.amp) chain.push(buildAmp(ctx, S.amp, ampDefaults(S.amp)), buildCab(ctx, S.cab, { type: "dynamic", position: 0.4, distance: 0.3, room: 0 }));
    const trim = ctx.createGain(), wet = ctx.createGain(), room = ctx.createConvolver(), limit = ctx.createDynamicsCompressor();
    trim.gain.value = dbToGain(S.trim);
    wet.gain.value = S.room;
    room.buffer = reverbIR(ctx, "room", 0.9, 0.5);
    limit.threshold.value = -6; limit.ratio.value = 20; limit.attack.value = 0.002; limit.release.value = 0.15;
    this.end = ctx.createGain();
    series(...chain, trim, limit, this.end);
    trim.connect(room); room.connect(wet); wet.connect(limit);
    this.end.connect(out);
  }
  /** Plays `midi` at the context's time `when` for `len` seconds; vel 0..1. */
  note(midi, when, len, vel = 0.8) {
    const S = SOUNDS[this.id], { ab, rate } = string(this.ctx, this.id, midi), src = this.ctx.createBufferSource(), g = this.ctx.createGain();
    const stop = when + Math.max(0.06, len);
    src.buffer = ab;
    src.playbackRate.value = rate;
    g.gain.setValueAtTime(0.25 + 0.75 * vel, when);
    g.gain.setTargetAtTime(0, stop, S.release);
    src.connect(g).connect(this.bus);
    src.start(when);
    src.stop(stop + S.release * 8);
  }
  /** Silence, without a click. */
  stop() {
    this.end.gain.setTargetAtTime(0, this.ctx.currentTime, 0.02);
    setTimeout(() => this.end.disconnect(), 200);
  }
}
