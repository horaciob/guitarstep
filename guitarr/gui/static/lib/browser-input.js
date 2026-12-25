// The guitar as heard by this browser, for the web service: the raw input (no effects: the listener
// grades the clean signal) goes to the server over /ws/stream, and the metronome clicks the server
// schedules are played here, on the same audio clock as the input.
import { api, mediaDevices, toast } from "./ui.js";
import { t } from "./i18n.js";
import { useOutput } from "./output.js";

let current = null;
// asked once, up front, so starting to listen doesn't wait for another round trip
const service = api("/api/status").then(s => !!s.service, () => false);

export function isService() {
  return service;
}

const NAME_KEY = "guitarr.inputName";

/** The name of the input last opened in this browser (its latency calibration is kept by that name). */
export function lastInputName() {
  try { return localStorage.getItem(NAME_KEY) || ""; } catch { return ""; }
}

// The input chosen in this browser (Settings, or the setup): { deviceId, name, channel }. Device ids belong to this
// site in this browser, so the choice is kept here, not on the server.
const CHOICE_KEY = "guitarr.input";

export function chosenInput() {
  try { return JSON.parse(localStorage.getItem(CHOICE_KEY) || "{}") || {}; } catch { return {}; }
}

export function chooseInput(choice) {
  try { localStorage.setItem(CHOICE_KEY, JSON.stringify(choice)); } catch { /* private mode */ }
}

const noMicrophone = e => Object.assign(new Error(t("errors.no_microphone")), { code: "no_microphone", cause: e });
const RAW = { echoCancellation: false, noiseSuppression: false, autoGainControl: false };

async function channelsOf(deviceId) {
  const s = await navigator.mediaDevices.getUserMedia({ audio: { ...RAW, deviceId: { exact: deviceId }, channelCount: { ideal: 8 } } });
  const tr = s.getAudioTracks()[0];
  const caps = tr.getCapabilities ? tr.getCapabilities() : {};
  const n = (caps.channelCount && caps.channelCount.max) || tr.getSettings().channelCount || 1;
  s.getTracks().forEach(x => x.stop());
  return Math.max(1, Math.min(n, 8));
}

/** This browser's audio inputs, shaped like the server's devices: [{ id, name, channels }], and the
 *  one that looks like an interface or USB cable (`suggested`). Asks for the microphone once, so names are known. */
export async function browserInputs() {
  let devs = await mediaDevices().enumerateDevices();
  if (!devs.some(d => d.kind === "audioinput" && d.label)) {
    try { (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach(x => x.stop()); } catch (e) { throw noMicrophone(e); }
    devs = await navigator.mediaDevices.enumerateDevices();
  }
  const ins = devs.filter(d => d.kind === "audioinput" && d.deviceId !== "default" && d.deviceId !== "communications");
  const inputs = [];
  for (const d of ins) {
    let channels = 1;
    try { channels = await channelsOf(d.deviceId); } catch { /* busy or gone: list it anyway */ }
    inputs.push({ id: d.deviceId, name: d.label || t("account.browser_input"), channels });
  }
  const builtin = d => /micro|built-in|integrad|internal|webcam|camera|airpods|headset/i.test(d.name);
  const suggested = (inputs.find(d => !builtin(d)) || {}).id ?? null;
  return { inputs, suggested };
}

/** Opens the input: { ctx, sr, name, latency_ms, onBlock(fn), onLost(fn), close() }. Blocks are { start, samples, t0 };
 *  onLost: it was unplugged, or the browser's permission taken back.
 *  `deviceId` and `channel` (1-based) default to this browser's choice; without one, the browser's default input. */
export async function openInput({ deviceId, channel } = {}) {
  const choice = chosenInput();
  deviceId = deviceId || choice.deviceId || null;
  const want = Math.max(1, +(channel || choice.channel || 1));
  // made (and resumed) first, while the tap that started this still counts: Safari on iOS keeps a context made
  // after the microphone prompt suspended, and then no audio comes in and no click plays
  const devices = mediaDevices(), ctx = new AudioContext({ latencyHint: "interactive" });
  const resumed = ctx.state === "suspended" ? ctx.resume().catch(() => {}) : Promise.resolve();
  let stream;
  try {
    stream = await devices.getUserMedia({ audio: {
      ...RAW, channelCount: { ideal: Math.max(2, want) }, ...(deviceId ? { deviceId: { exact: deviceId } } : {}) } });
  } catch (e) {
    ctx.close();
    if (deviceId && (e.name === "OverconstrainedError" || e.name === "NotFoundError"))
      throw Object.assign(new Error(t("errors.input_missing")), { code: "input_missing", cause: e });
    throw noMicrophone(e);
  }
  await resumed;
  if (ctx.state === "suspended") await ctx.resume().catch(() => {});
  try {
    await useOutput(ctx);                       // the clicks and the backing play here
    await ctx.audioWorklet.addModule("/static/lib/stream-worklet.js");
  } catch (e) { stream.getTracks().forEach(tr => tr.stop()); ctx.close(); throw e; }
  const src = ctx.createMediaStreamSource(stream);
  const track = stream.getAudioTracks()[0], settings = track.getSettings();
  // the guitar's channel of the interface, as it is (no mixing of the channels)
  const n = Math.max(1, settings.channelCount || 1);
  const node = new AudioWorkletNode(ctx, "stream-capture", { numberOfOutputs: 0, channelCount: n,
    channelCountMode: "explicit", channelInterpretation: "discrete", processorOptions: { channel: Math.min(want, n) - 1 } });
  try { localStorage.setItem(NAME_KEY, track.label || ""); } catch { /* private mode */ }
  // what the listener subtracts: input latency plus output latency (you play along with the clicks)
  const latency_ms = 1000 * ((settings.latency || 0) + (ctx.baseLatency || 0) + (ctx.outputLatency || 0));
  let closed = false;
  return {
    ctx, sr: ctx.sampleRate, name: track.label || "", latency_ms,
    onBlock(fn) { node.port.onmessage = e => fn(e.data); src.connect(node); },
    onLost(fn) { track.addEventListener("ended", fn); },
    close() {
      if (closed) return;
      closed = true;
      node.port.onmessage = null;
      try { src.disconnect(); } catch { /* not connected yet */ }
      stream.getTracks().forEach(tr => tr.stop());
      ctx.close();
    },
  };
}

/** Sends the input's blocks over an open /ws/stream socket. */
export function frame(block) {
  const buf = new ArrayBuffer(8 + block.samples.byteLength);
  new DataView(buf).setBigUint64(0, BigInt(block.start), true);
  new Float32Array(buf, 8).set(block.samples);
  return buf;
}

/** The name of an input as the server reports it ("browser" is this page's own input). */
export const sourceName = name => (name === "browser" ? t("account.browser_input") : name);

/** A socket to a listener of the input (/ws/tuner, /ws/signal). As a web service the server waits for this
 *  browser's input: it's opened here and streamed over the same socket ({type: "start", sr} first). A blocked
 *  microphone arrives as a message like the server's errors: {error: {code, message}}. */
export function inputSocket(path, params = {}) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== ""));
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}${qs.toString() ? "?" + qs : ""}`);
  ws.binaryType = "arraybuffer";
  let input = null;
  if (!params.simulate) ws.addEventListener("open", async () => {
    if (!(await isService())) return;
    const fail = (code, message) => {
      ws.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({ error: { code, message } }) }));
      ws.close();
    };
    // a device being tried (setup, Settings) before it's chosen
    try { input = await openInput({ deviceId: params.device, channel: params.channel }); } catch (e) { return fail(e.code || "audio", e.message); }
    input.onLost(() => fail("input_lost", t("errors.input_lost")));
    if (ws.readyState !== 1) { input.close(); return; }
    ws.send(JSON.stringify({ type: "start", sr: input.sr }));
    input.onBlock(b => { if (ws.readyState === 1) ws.send(frame(b)); });
  });
  ws.addEventListener("close", () => input && input.close());
  return ws;
}

/** Plays sounds given in seconds of the stream once t0 (the context time of sample 0) is known.
 *  `sound(at, key)` makes one at context time `at`; one that's already late is skipped, unless `evenLate(at, key)`. */
function scheduler(ctx, sound, evenLate = () => false) {
  const queue = [];
  let t0 = null, got = 0;
  const timer = setInterval(() => {
    if (t0 === null) return;
    const horizon = ctx.currentTime + 0.3;
    while (queue.length && t0 + queue[0][0] < horizon) {
      const [ct, key] = queue.shift(), at = t0 + ct;
      if (at >= ctx.currentTime || evenLate(at, key)) sound(at, key);       // too late to play: skip it
    }
  }, 50);
  return {
    // `from`: the server's count before these (after a reconnection it sends them all again: skip what we have)
    add(items, from = null) {
      if (from !== null && from !== undefined) {
        if (from + items.length <= got) return;
        items = items.slice(Math.max(0, got - from));
        got = Math.max(got, from) + items.length;
      }
      queue.push(...items); queue.sort((a, b) => a[0] - b[0]);
    },
    start(t) { if (t0 === null) t0 = t; },
    stop() { clearInterval(timer); queue.length = 0; },
  };
}

/** The metronome: a click is [time, accent], or [time, i] with `tones` (Hz): the cable test gives each its own tone. */
export function clickPlayer(ctx, tones = null) {
  return scheduler(ctx, (at, accent) => {
    const osc = ctx.createOscillator(), g = ctx.createGain();
    osc.frequency.value = tones ? tones[accent] : accent ? 1600 : 1000;
    g.gain.setValueAtTime(0.5, at);
    g.gain.exponentialRampToValueAtTime(0.001, at + 0.04);
    osc.connect(g).connect(ctx.destination);
    osc.start(at);
    osc.stop(at + 0.05);
  });
}

/** Bass & drums for a chart: [time, "kick" | "snare" | "hat" | "bass:<midi>"], the sounds of audio_io.BackingSounds. */
export function backingPlayer(ctx, volume = 0.5) {
  const out = ctx.createGain();
  out.gain.value = volume;
  out.connect(ctx.destination);
  const noise = ctx.createBuffer(1, Math.round(0.2 * ctx.sampleRate), ctx.sampleRate);
  const d = noise.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  const env = (at, peak, decay, len) => {
    const g = ctx.createGain();
    g.gain.setValueAtTime(peak, at);
    g.gain.setTargetAtTime(0, at, decay);
    g.connect(out);
    return [g, at + len];
  };
  const tone = (at, freq, peak, decay, len, glide = null) => {
    const osc = ctx.createOscillator(), [g, end] = env(at, peak, decay, len);
    osc.frequency.setValueAtTime(freq, at);
    if (glide) osc.frequency.setTargetAtTime(glide, at, 0.03);
    osc.connect(g); osc.start(at); osc.stop(end);
  };
  const hiss = (at, peak, decay, len, cutoff) => {
    const src = ctx.createBufferSource(), hp = ctx.createBiquadFilter(), [g, end] = env(at, peak, decay, len);
    src.buffer = noise; hp.type = "highpass"; hp.frequency.value = cutoff;
    src.connect(hp).connect(g); src.start(at); src.stop(end);
  };
  const records = {};            // "rec:<speed>": the original recording, stretched by the server
  const fetchRecord = key => records[key] ||= fetch(`/api/live/record/${key}`).then(r => r.ok ? r.arrayBuffer() : Promise.reject(r.status))
    .then(b => ctx.decodeAudioData(b)).catch(() => null);
  const playRecord = async (at, key) => {
    const buffer = await fetchRecord(key);
    if (!buffer || ctx.state === "closed" || stopped) return;
    const src = playing = ctx.createBufferSource(), late = Math.max(0, ctx.currentTime + 0.02 - at);     // it took long to arrive: joins where the song is
    src.buffer = buffer;
    src.connect(out);
    if (late < buffer.duration) src.start(at + late, late);
  };
  let playing = null, stopped = false;
  const plays = scheduler(ctx, (at, key) => {
    if (key.startsWith("rec:")) playRecord(at, key);
    else if (key === "kick") tone(at, 120, 0.9, 0.09, 0.25, 45);
    else if (key === "snare") { hiss(at, 0.35, 0.05, 0.18, 1500); tone(at, 185, 0.3, 0.03, 0.18); }
    else if (key === "hat") hiss(at, 0.12, 0.012, 0.05, 7000);
    else if (key.startsWith("bass:")) {
      const f = 440 * 2 ** ((+key.slice(5) - 69) / 12);
      [[1, 0.7], [2, 0.245], [3, 0.084]].forEach(([h, a]) => tone(at, f * h, a, 0.35, 0.7));
    }
  }, (at, key) => key.startsWith("rec:"));
  return {
    ...plays,
    add(items, from) { items.forEach(([, key]) => key.startsWith("rec:") && fetchRecord(key)); plays.add(items, from); },
    stop() { stopped = true; plays.stop(); if (playing) playing.disconnect(); },
  };
}

/** /api/live/start, with the guitar coming from this browser when this is the web service. */
export async function startLive(payload) {
  stopInput();
  if (payload.simulate || !(await isService())) return api("/api/live/start", { json: payload });
  const input = await openInput();
  let r;
  try {
    r = await api("/api/live/start", { json: { ...payload, input: "browser", sr: input.sr, input_name: input.name,
      latency_ms: input.latency_ms } });
  } catch (e) { input.close(); throw e; }
  attach(input, { type: "attach" });
  return r;
}

/** /api/calibrate: as a web service this browser plays the clicks and sends what its input hears. */
export async function startCalibration(body) {
  stopInput();
  if (!(await isService())) return api("/api/calibrate", { json: body });
  const input = await openInput();
  let r;
  try {
    r = await api("/api/calibrate", { json: { ...body, input: "browser", sr: input.sr, input_name: input.name } });
  } catch (e) { input.close(); throw e; }
  attach(input, { type: "attach", to: "calibrate" }, r.clicks, r.tones);
  return r;
}

const RECONNECT_MS = 9000;      // the server keeps a practice session STREAM_RECONNECT_S (10 s) for us

/** Streams the input to what the server opened for it (over /ws/stream) and plays its clicks. If the connection
 *  drops while practicing (wifi, a phone changing networks) it connects again and goes on: the server fills the
 *  gap with silence. */
function attach(input, hello, clicksNow = [], tones = null) {
  const clicks = clickPlayer(input.ctx, tones), backing = backingPlayer(input.ctx);
  clicks.add(clicksNow);
  let ws = null, closed = false, streaming = false, giveUpAt = 0;
  const me = current = { close() {
    closed = true; clicks.stop(); backing.stop(); input.close();
    if (ws && ws.readyState <= 1) ws.close();
    if (current === me) current = null;
  } };
  const again = hello.to !== "calibrate";
  input.onLost(() => {                 // what was heard until then counts
    toast(t("errors.input_lost"));
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "stop" }));
  });
  const connect = () => {
    const sock = ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/stream`);
    sock.binaryType = "arraybuffer";
    sock.onopen = () => sock.send(JSON.stringify(hello));
    sock.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.type === "ready") {
        giveUpAt = 0;
        if (!streaming) {
          streaming = true;
          input.onBlock(b => { clicks.start(b.t0); backing.start(b.t0); if (ws.readyState === 1) ws.send(frame(b)); });
        }
      } else if (m.type === "clicks") clicks.add(m.clicks, m.from);
      else if (m.type === "backing") backing.add(m.items, m.from);
      else if (m.type === "ended" || m.type === "error") me.close();
    };
    sock.onclose = () => {
      if (closed || sock !== ws) return;
      if (!again || !streaming) return me.close();
      giveUpAt = giveUpAt || Date.now() + RECONNECT_MS;
      if (Date.now() > giveUpAt) return me.close();
      setTimeout(() => { if (!closed) connect(); }, 1000);
    };
  };
  connect();
}

export function stopInput() {
  if (current) current.close();
}
