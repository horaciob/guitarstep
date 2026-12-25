// The sound of a layered recording: the base and your tracks at once (heard, or rendered to a file), and recording one
// more in time with them.
import { t } from "./i18n.js";
import { api } from "./ui.js";
import { renderBand } from "./band.js";
import { openInput } from "./browser-input.js";
import { wavHead, wavOf } from "./wav.js";
import { rig } from "./rig/engine.js";

const SR = 44100, AHEAD = 0.25, MAX_S = 600;
const LIMITER_S = 0.006;               // a DynamicsCompressor looks this far ahead: what you hear comes out that much later
const db = v => 10 ** (v / 20);
const AUDIO = /\.(wav|mp3|flac|ogg|m4a|aiff?)$/i;

async function sound(url) {
  const r = await fetch(url);
  if (!r.ok) { const d = await r.json().catch(() => null); throw new Error(d?.detail?.message || `Error ${r.status}`); }
  return new OfflineAudioContext(1, 1, SR).decodeAudioData(await r.arrayBuffer());
}

/** One bar of the metronome, to be looped. */
function clickBar(p) {
  const beat = 60 / p.bpm, ab = new AudioBuffer({ length: Math.round(p.beats_per_bar * beat * SR), sampleRate: SR, numberOfChannels: 1 }), d = ab.getChannelData(0);
  for (let b = 0; b < p.beats_per_bar; b++) {
    const at = Math.round(b * beat * SR), f = b ? 1000 : 1600;
    for (let i = 0; i < 0.03 * SR && at + i < d.length; i++) d[at + i] = (b ? 0.25 : 0.4) * Math.exp(-i / (0.006 * SR)) * Math.sin(2 * Math.PI * f * i / SR);
  }
  return ab;
}

async function baseOf(p) {
  const b = p.base, id = encodeURIComponent(b.id || "");
  if (b.kind === "click") return clickBar(p);
  if (b.kind === "chart") return sound(`/api/charts/${id}/band.wav?times=${b.times}`);
  if (b.kind === "recording") return sound(`/api/songs/${id}/recording/audio`);
  if (AUDIO.test(b.id)) return sound(`/api/songs/${id}/audio`);
  const info = await api(`/api/songs/${id}/band`);                        // without its guitar: that's yours to play
  const mine = Math.max(0, info.tracks.findIndex(x => !x.drum && x.program >= 24 && x.program <= 31));
  return renderBand(info.tracks.length > 1 ? { song: b.id, info, mine } : { song: b.id, info: { tracks: [{ index: null }] }, mine: 0 }, 1, info.duration + 1, SR);
}

/** When a track comes in, once what the input took to arrive is taken off. */
export const startOf = tr => tr.at + (tr.nudge_ms - tr.latency_ms) / 1000;

export class Mixer {
  constructor(project) { this.p = project; this.tracks = new Map(); this.base = null; this.playing = null; this.at = 0; }

  /** Loads what isn't here yet. */
  async load() {
    this.base ||= await baseOf(this.p);
    await Promise.all(this.p.tracks.filter(x => !this.tracks.has(x.id)).map(async x => this.tracks.set(x.id, await sound(`/api/layers/${this.p.id}/tracks/${x.id}`))));
  }
  get length() {
    const ends = this.p.tracks.map(x => startOf(x) + (this.tracks.get(x.id)?.duration || x.seconds));
    return Math.max(0, ...ends, this.p.base.kind === "click" || !this.base ? 0 : this.base.duration);
  }

  /** Plays everything from `pos`, which sounds at `when` on the context's clock. → { gains, stop } */
  schedule(ctx, when, pos, { clicks = true } = {}) {
    const limit = ctx.createDynamicsCompressor(), gains = {}, nodes = [];
    limit.threshold.value = -6; limit.ratio.value = 12; limit.attack.value = 0.003; limit.release.value = 0.15;
    limit.connect(ctx.destination);
    const put = (key, what, buffer, start, loop) => {
      const src = ctx.createBufferSource(), g = gains[key] = ctx.createGain();
      g.gain.value = what.mute ? 0 : db(what.gain);
      src.buffer = buffer;
      src.connect(g).connect(limit);
      if (loop) { src.loop = true; src.start(when, pos % buffer.duration); }
      else if (pos < start) src.start(when + start - pos);
      else if (pos - start < buffer.duration) src.start(when, pos - start);
      nodes.push(src);
    };
    const isClick = this.p.base.kind === "click";
    if (this.base && (!isClick || clicks)) put("base", this.p.base, this.base, 0, isClick);
    for (const x of this.p.tracks) if (this.tracks.has(x.id)) put(x.id, x, this.tracks.get(x.id), startOf(x), false);
    return { gains, stop() { nodes.forEach(n => { try { n.stop(); } catch { /* never started */ } }); limit.disconnect(); } };
  }

  play(ctx, onEnd) {
    this.stop();
    const when = ctx.currentTime + 0.1, from = this.at >= this.length - 0.05 ? 0 : this.at;
    const h = this.schedule(ctx, when, from);
    const end = this.length || Infinity;
    const timer = setInterval(() => { if (this.time >= end) { this.stop(); this.at = 0; onEnd(); } }, 100);
    this.playing = { ...h, ctx, when, from, timer };
  }
  get time() { const p = this.playing; return p ? Math.max(p.from, p.from + p.ctx.currentTime - p.when) : this.at; }
  stop() {
    const p = this.playing;
    if (!p) return;
    this.at = Math.min(this.time, this.length || this.time);
    clearInterval(p.timer);
    p.stop();
    this.playing = null;
  }
  /** The volume or the mute of a track (or "base") changed. */
  level(key, what) {
    const p = this.playing, g = p && p.gains[key];
    if (g) g.gain.setTargetAtTime(what.mute ? 0 : db(what.gain), p.ctx.currentTime, 0.02);
  }
  /** Everything mixed, as a WAV (without the click). */
  async file() {
    await this.load();
    const ctx = new OfflineAudioContext(2, Math.ceil(Math.max(1, this.length) * SR), SR);
    this.schedule(ctx, 0, 0, { clicks: false });
    return wavOf(await ctx.startRendering());
  }
}

function monoWav(samples, sr) {
  const pcm = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) pcm[i] = Math.max(-1, Math.min(1, samples[i])) * 32767;
  return new Blob([wavHead(samples.length, sr, 1), pcm], { type: "audio/wav" });
}

/** The input as it is, or what comes out of Amp & effects (then you hear it as you play). */
async function openSource(withRig) {
  if (!withRig) return openInput();
  await rig.load();
  const was = rig.running;
  await rig.start();
  const ctx = rig.ctx;
  await ctx.audioWorklet.addModule("/static/lib/stream-worklet.js");
  const node = new AudioWorkletNode(ctx, "stream-capture", { numberOfOutputs: 0, channelCount: 1, channelCountMode: "explicit" });
  return { ctx, sr: ctx.sampleRate, name: rig.source.kind === "input" ? rig.source.label || "" : "", latency_ms: 1000 * ((rig.inputLatency || 0) + (ctx.baseLatency || 0) + (ctx.outputLatency || 0)),
    onBlock(fn) { node.port.onmessage = e => fn(e.data); rig.match.connect(node); },
    close() { node.port.onmessage = null; try { rig.match.disconnect(node); } catch { /* rebuilt meanwhile */ } if (!was) rig.stop(); } };
}

/** Records a track from where the mixer is, over everything else. onState({ countdown | seconds, peak, time }).
 *  → { stop(), done: { wav, at, latency_ms, input_name } or null when stopped before it began } */
export async function record(mixer, { countIn = true, withRig = false } = {}, onState = () => {}) {
  mixer.stop();
  await mixer.load();
  const input = await openSource(withRig), { ctx, sr } = input, p = mixer.p, pos = mixer.at >= mixer.length - 0.05 ? 0 : mixer.at;
  const beat = p.bpm ? 60 / p.bpm : 1, count = countIn ? p.bpm ? p.beats_per_bar : 3 : 0;
  const blocks = [];
  let t0 = null, peak = 0, finish, coming;
  const over = new Promise(r => { finish = r; }), arriving = new Promise(r => { coming = r; });
  if (input.onLost) input.onLost(() => finish());
  input.onBlock(b => {
    if (t0 === null) { t0 = b.at; coming(); }
    blocks.push(b);
    for (const v of b.samples) peak = Math.max(peak, Math.abs(v));
  });
  await Promise.race([arriving, new Promise(r => setTimeout(r, 3000))]);        // the base waits until the input is running
  if (t0 === null) { input.close(); throw new Error(t("errors.layer_silent")); }
  const start = ctx.currentTime + AHEAD, when = start + count * beat;
  if (p.bpm) for (let i = 0; i < count; i++) {
    const o = ctx.createOscillator(), g = ctx.createGain(), at = start + i * beat;
    o.frequency.value = i ? 1000 : 1600;
    g.gain.setValueAtTime(0.4, at);
    g.gain.exponentialRampToValueAtTime(0.001, at + 0.04);
    o.connect(g).connect(ctx.destination);
    o.start(at); o.stop(at + 0.05);
  }
  const playing = mixer.schedule(ctx, when, pos);
  const last = p.base.kind === "click" || !mixer.base ? MAX_S : Math.min(MAX_S, Math.max(mixer.length - pos + 1, 5));
  const timer = setInterval(() => {
    const s = ctx.currentTime - when;
    onState(s < 0 ? { countdown: Math.ceil(-s / beat), peak } : { seconds: s, peak, time: pos + s });
    peak = 0;
    if (s > last) finish();
  }, 100);
  const done = over.then(async () => {
    const played = ctx.currentTime - when;
    if (played > 0) await new Promise(r => setTimeout(r, Math.min(600, input.latency_ms) + 150));     // what's still on its way in
    clearInterval(timer);
    playing.stop();
    input.close();
    if (played < 0.2) return null;
    const place = b => Math.round((b.at - t0) * sr), end = blocks[blocks.length - 1];       // each where it came in: a gap doesn't move the rest
    const all = new Float32Array(place(end) + end.samples.length);
    for (const b of blocks) all.set(b.samples, place(b));
    return { wav: monoWav(all.subarray(Math.max(0, Math.round((when + LIMITER_S - t0) * sr))), sr), at: pos, latency_ms: input.latency_ms, input_name: input.name };
  });
  return { stop: () => finish(), done };
}
