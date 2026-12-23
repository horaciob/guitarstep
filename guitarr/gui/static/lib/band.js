// Plays a whole MIDI file: every instrument with its own General MIDI sound, from a sound bank (vendor/soundfont)
// played by a synthesizer in an audio worklet (vendor/spessasynth). The server gives each instrument its own channel.
import { audioCtx, api } from "./ui.js";

const VENDOR = new URL("../vendor/", import.meta.url);
let engine = null;                     // one synthesizer for the page: { ctx, synth, seq, out }

const bankBytes = () => fetch(new URL("soundfont/GeneralUserGS.sf3", VENDOR)).then(r => { if (!r.ok) throw new Error(`Error ${r.status}`); return r.arrayBuffer(); });

/** The song without your instrument, at `speed`, from its start to `seconds`: an AudioBuffer. Nothing sounds. */
export async function renderBand(band, speed, seconds, sampleRate) {
  const eng = await ready(), mine = band.info.tracks[band.mine].index;
  if (eng.owner) { eng.owner.pause(); eng.owner = null; }
  const r = await fetch(`/api/songs/${encodeURIComponent(band.song)}/band.mid?speed=${speed}${mine != null ? `&without=${mine}` : ""}`);
  if (!r.ok) throw new Error(`Error ${r.status}`);
  const binary = await r.arrayBuffer();
  eng.out.gain.value = 0;                                   // it's only read here
  await new Promise((done, fail) => {
    eng.seq.eventHandler.addEvent("songChange", "band", done);
    eng.seq.eventHandler.addEvent("midiError", "band", fail);
    eng.seq.loadNewSongList([{ binary, fileName: band.song }]);
  });
  eng.seq.pause();
  const midiSequence = await eng.seq.getMIDI(), ctx = new OfflineAudioContext(2, Math.ceil(seconds * sampleRate), sampleRate);
  await ctx.audioWorklet.addModule(new URL("spessasynth/spessasynth_processor.min.js", VENDOR));
  const { WorkletSynthesizer } = await import("../vendor/spessasynth/spessasynth.js"), synth = new WorkletSynthesizer(ctx);
  synth.connect(ctx.destination);
  await synth.startOfflineRender({ midiSequence, loopCount: 0, soundBankList: [{ bankOffset: 0, soundBankBuffer: await bankBytes() }] });
  return ctx.startRendering();
}

async function build() {
  const ctx = audioCtx();
  if (!ctx.audioWorklet) throw Object.assign(new Error("Audio needs https or localhost"), { code: "band_insecure" });
  const [{ WorkletSynthesizer, Sequencer }, bank] = await Promise.all([
    import("../vendor/spessasynth/spessasynth.js"),
    bankBytes(),
    ctx.audioWorklet.addModule(new URL("spessasynth/spessasynth_processor.min.js", VENDOR)),
  ]);
  const synth = new WorkletSynthesizer(ctx), out = ctx.createGain(), limit = ctx.createDynamicsCompressor();
  limit.threshold.value = -3; limit.ratio.value = 20; limit.attack.value = 0.002; limit.release.value = 0.15;
  synth.connect(out);
  out.connect(limit).connect(ctx.destination);
  await synth.isReady;
  await synth.soundBankManager.addSoundBank(bank, "main");
  return { ctx, synth, out, seq: new Sequencer(synth, { skipToFirstNoteOn: false }) };
}
/** Loads the sounds (once); a failure can be tried again. */
const ready = () => (engine ||= build().catch(e => { engine = null; throw e; }));

export class Band {
  /** song: its name · info: what /api/songs/<name>/band says. */
  constructor(song, info) {
    Object.assign(this, { song, info, muted: new Set(), solo: new Set(), mine: 0, part: "normal", sound: "auto", rate: 1, playing: false, at: 0, loaded: "", eng: null, seq: 0 });
  }
  get time() { return this.playing && this.eng ? this.eng.seq.currentTime : this.at; }

  /** Starts (or goes on) from where it is. False if it was stopped or changed while loading. */
  async play() {
    const my = ++this.seq, eng = await ready();
    if (my !== this.seq) return false;
    this.eng = eng;
    const swap = this.sound !== "auto" && this.info.tracks[this.mine].index != null ? `?track=${this.info.tracks[this.mine].index}&sound=${this.sound}` : "";
    const want = this.song + swap;
    if (this.loaded !== want || eng.owner !== this) {
      const path = `/api/songs/${encodeURIComponent(this.song)}/band.mid${swap}`;
      let r = await fetch(path);
      if (!r.ok) { await api(`/api/songs/${encodeURIComponent(this.song)}/band`); r = await fetch(path); }     // a song kept in the browser is handed over again
      if (!r.ok) throw new Error(`Error ${r.status}`);
      const binary = await r.arrayBuffer();
      if (my !== this.seq) return false;
      await new Promise((done, fail) => {
        eng.seq.eventHandler.addEvent("songChange", "band", done);
        eng.seq.eventHandler.addEvent("midiError", "band", fail);
        eng.seq.loadNewSongList([{ binary, fileName: this.song }]);
      });
      if (my !== this.seq) return false;
      this.loaded = want;
      eng.owner = this;
    }
    await eng.ctx.resume();
    eng.seq.playbackRate = this.rate;
    this.mix();
    eng.seq.currentTime = this.at;
    eng.seq.recalculateStartTime(this.at);                     // the clock is right before the synthesizer answers
    eng.seq.play();
    this.playing = true;
    return true;
  }
  pause() {
    this.seq++;
    if (!this.playing) return;
    this.at = this.time;
    this.playing = false;
    this.eng.seq.pause();
  }
  seek(time) {
    this.at = Math.max(0, Math.min(this.info.duration, time));
    if (this.playing) { this.eng.seq.currentTime = this.at; this.eng.seq.recalculateStartTime(this.at); }
  }
  setRate(rate) {
    this.rate = rate;
    if (this.playing) this.eng.seq.playbackRate = rate;
  }
  /** How loud each instrument is now: solo, mute and what you chose for your part. */
  gain(k) {
    if (this.solo.size ? !this.solo.has(k) : this.muted.has(k)) return 0;
    if (this.part === "off" && k === this.mine) return 0;
    return this.part === "up" ? (k === this.mine ? 1.35 : 0.4) : 1;
  }
  mix() {
    if (!this.eng || this.eng.owner !== this) return;
    this.eng.out.gain.value = this.info.boost;                  // files written very soft or very loud end up alike
    this.info.tracks.forEach((tr, k) => tr.channels.forEach(c => {
      const ch = this.eng.synth.midiChannels[c], g = this.gain(k);
      if (!ch) return;
      ch.setSystemParameter("isMuted", g === 0);
      if (g) ch.setSystemParameter("gain", g);
    }));
  }
}
