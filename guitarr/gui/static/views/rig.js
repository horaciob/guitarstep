// Tone rig: the page's frame (power, sound, volume, where the guitar comes in) and its three tabs: Sounds
// (rig/sounds.js), Gear (rig/gear.js) and Play & record (rig/tools.js).
// The audio engine (lib/rig/engine.js) keeps running when you leave this page.
import { t } from "../lib/i18n.js";
import { $, $$, api, esc, toast } from "../lib/ui.js";
import { icon } from "../lib/icons.js";
import { rig } from "../lib/rig/engine.js";
import { ARTIST_STYLE, ARTIST_STYLES, ARTISTS, FACTORY, factory } from "../lib/rig/presets.js";
import { knob } from "../lib/rig/knob.js";
import { RIFFS, VOICES } from "../lib/rig/synth.js";
import { fmt, knobsByTarget, page, presetName, root, setRoot } from "./rig/shared.js";
import { loadPreset, renderQuick, renderShape, savePreset } from "./rig/sounds.js";
import { PARTS, renderAmp, renderBoard, renderFlow, renderGear, showPart } from "./rig/gear.js";
import { abSample, renderCapture, renderLooper, renderRecorder, renderTools, stopTools, tunerTick } from "./rig/tools.js";

const HP_KEY = "guitarr.rig.headphones";
let raf = 0, onChange = null, onLoop = null, onParam = null, onMidi = null, onRec = null, onProgram = null, abTimer = 0;

const ackHeadphones = () => { try { return localStorage.getItem(HP_KEY) === "1"; } catch { return false; } };

let onSlash, barSize;

const TABS = ["sounds", "gear", "tools"];
let tab = "sounds";

/** Goes to a tab (and to a part of the chain), keeping the address in step so a link or a reload lands on it. */
function show(id, part) {
  tab = TABS.includes(id) ? id : "sounds";
  for (const x of TABS) $(`#rig-${x}`, root).hidden = x !== tab;
  $$("#rigTabs a", root).forEach(a => {
    a.classList.toggle("active", a.dataset.tab === tab);
    if (a.dataset.tab === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  if (tab === "sounds") renderShape();                        // the same knobs live in two tabs: draw them as they are now
  if (tab === "gear") { renderAmp(); renderBoard("pedals"); renderBoard("post"); showPart(part); }
  history.replaceState(null, "", `#/rig${tab === "sounds" ? "" : `/${tab}`}${tab === "gear" && part ? `/${part}` : ""}`);
}

export async function mount(el, { segs = [], params = {} } = {}) {
  setRoot(el);
  Object.assign(page, { renderAll, show, confirmDelete: false });
  await rig.load();
  if (root !== el) return;                                    // you left while it was loading
  if (params.preset && factory(params.preset)) {               // a link to a sound (from the search): load it
    rig.loadState(factory(params.preset), { kind: "factory", id: params.preset });
    history.replaceState(null, "", "#/rig");
  }
  el.innerHTML = `
    <div class="gl-head head-row"><div><h1>${esc(t("rig.title"))}</h1><p class="muted">${esc(t("rig.subtitle"))}</p></div></div>
    <div class="rig-bar panel" id="rigBar"></div>
    <div class="rig-hp callout" id="rigHp" hidden></div>
    <div class="panel rig-source" id="rigSource"></div>
    <nav class="seg play-tabs" id="rigTabs" aria-label="${esc(t("rig.title"))}">${TABS.map(x => `<a href="#/rig${x === "sounds" ? "" : `/${x}`}" data-tab="${x}">${esc(t(`rig.tab_${x}`))}</a>`).join("")}</nav>
    <div id="rig-sounds">
      <section class="panel rig-shape" id="rigShape" aria-labelledby="shapeName"></section>
      <section class="rig-quick" id="rigQuick" aria-label="${esc(t("rig.tab_sounds"))}"></section>
    </div>
    <div id="rig-gear" hidden>
      <p class="muted small">${esc(t("rig.chain_hint"))}</p>
      <div class="flow" id="rigFlow" role="group" aria-label="${esc(t("rig.flow"))}"></div>
      ${PARTS.map(p => `<section class="rig-sec" id="sec-${p}"></section>`).join("")}
    </div>
    <div id="rig-tools" hidden>
      <div class="rig-tools">
        <section class="panel" id="sec-looper"></section>
        <div class="rig-col"><section class="panel" id="tunerCol"></section><section class="panel" id="abCol"></section></div>
      </div>
      <details class="panel rig-more" id="rigMore"><summary>${esc(t("rig.advanced"))} <small class="muted">${esc(t("rig.advanced_hint"))}</small></summary>
        <div class="rig-tools"><section id="matchCol"></section><section id="midiCol"></section><section id="sec-capture"></section></div></details>
    </div>
    <dialog class="rig-dialog" id="fxDialog"></dialog>
    <p class="muted small center">${esc(t("rig.clean_note"))}</p>`;
  renderAll();
  $$("#rigTabs a", el).forEach(a => a.onclick = e => { e.preventDefault(); show(a.dataset.tab); });
  show(segs[0], segs[1]);
  let toolsKey = "";
  onChange = () => {
    updateBar(); renderFlow();
    const k = JSON.stringify([rig.running, !!rig.tuning, !!rig.midiAccess, rig.midiLearning, rig.midiTargets().length]);
    if (k !== toolsKey) { toolsKey = k; renderTools(); }
  };
  onLoop = () => renderLooper();
  onRec = () => { const sec = root && $("#sec-looper", root); if (sec) renderRecorder(sec); };
  rig.addEventListener("change", onRec);
  rig.addEventListener("change", onChange);
  rig.addEventListener("looper", onLoop);
  onParam = e => { const k = knobsByTarget.get(e.detail.target); if (k && k.isConnected) k.setValue(e.detail.value); };
  onMidi = () => renderTools();
  rig.addEventListener("param", onParam);
  rig.addEventListener("midi", onMidi);
  onProgram = e => {                                            // MIDI program change: your favorites in order (or the factory sounds)
    const favs = (rig.favorites || []).filter(id => factory(id));
    const list = favs.length ? favs : Object.keys(FACTORY);
    const id = list[e.detail.n % list.length];
    loadPreset(`factory:${id}`);
    toast(t("rig.midi_loaded", { name: t(`rig.preset.${id}`), n: e.detail.n + 1 }), true);
  };
  rig.addEventListener("program", onProgram);
  abTimer = setInterval(abSample, 100);
  const tick = () => { meters(); tunerTick(); raf = requestAnimationFrame(tick); };
  raf = requestAnimationFrame(tick);
  onSlash = e => {                                            // "/" jumps to the search (not while typing)
    if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey || e.target.closest("input, textarea, select, [contenteditable]")) return;
    const input = root && $("#presetSearch", root);
    if (input) { e.preventDefault(); if (tab !== "sounds") show("sounds"); input.focus(); input.select(); }
  };
  document.addEventListener("keydown", onSlash);
  // the search sticks right below whatever stays at the top: the rig bar (wide screens) and the app bar (phones)
  const place = () => {
    const bar = $("#rigBar", el), rail = document.querySelector(".rail");
    let top = 0;
    if (rail && getComputedStyle(rail).position === "sticky" && rail.offsetWidth >= innerWidth * 0.9) top += rail.offsetHeight;
    if (bar && getComputedStyle(bar).position === "sticky") top += bar.offsetHeight + 8;
    el.style.setProperty("--rig-search-top", `${Math.ceil(top)}px`);
  };
  barSize = new ResizeObserver(place);
  barSize.observe($("#rigBar", el));
  const rail = document.querySelector(".rail");
  if (rail) barSize.observe(rail);
}

export function unmount() {
  cancelAnimationFrame(raf);
  if (onChange) rig.removeEventListener("change", onChange);
  if (onLoop) rig.removeEventListener("looper", onLoop);
  if (onParam) rig.removeEventListener("param", onParam);
  if (onMidi) rig.removeEventListener("midi", onMidi);
  if (onProgram) rig.removeEventListener("program", onProgram);
  clearInterval(abTimer);
  stopTools();
  if (onRec) rig.removeEventListener("change", onRec);
  if (onSlash) document.removeEventListener("keydown", onSlash);
  if (barSize) barSize.disconnect();
  if (rig.tuning) rig.setTuning(false);
  knobsByTarget.clear();
  setRoot(null);
}

function renderAll() {
  renderBar(); renderQuick(); renderSource(); renderGear(); renderTools(); renderCapture(); renderLooper();
  if (tab !== "gear") renderShape();                          // last: a pedal's knob that moves by itself is the one you see
}

// ------------------------------------------------------------------ top bar: power, presets, levels
// Re-render the bar only when what it shows changes (re-rendering would cut a knob drag short).
const barKey = () => JSON.stringify([rig.running, rig.preset && [rig.preset.kind, rig.preset.id, rig.preset.name], (rig.userPresets || []).map(p => [p.id, p.name]), rig.favorites || []]);
function updateBar() {
  const bar = $("#rigBar", root);
  if (!bar) return;
  if (bar.dataset.k !== barKey()) { renderBar(); renderShape(); renderQuick(); return; }
  const sel = $("#rigPreset", bar), opt = sel && sel.selectedOptions[0];     // only the "edited" mark changed
  const shown = $("#shapeName", root);
  if (shown) shown.textContent = presetName();
  if (opt) opt.textContent = opt.value ? opt.textContent.replace(/ \*$/, "") + (rig.preset && rig.preset.edited ? " *" : "") : presetName();
}

function renderBar() {
  const bar = root && $("#rigBar", root);                     // you may have left meanwhile
  if (!bar) return;
  bar.dataset.k = barKey();
  const on = rig.running;
  const user = rig.userPresets || [];
  const cur = rig.preset ? `${rig.preset.kind}:${rig.preset.id}` : "";
  // a sound shows once: under favorites if starred, else under its style
  const favList = (rig.favorites || []).filter(id => factory(id));
  const opt = id => `<option value="factory:${id}" ${cur === "factory:" + id ? "selected" : ""}>${esc(t(`rig.preset.${id}`))}${cur === "factory:" + id && rig.preset.edited ? " *" : ""}</option>`;
  const notFav = id => !favList.includes(id);
  bar.innerHTML = `
    <button class="power${on ? " on" : ""}" id="rigPower" aria-pressed="${on}">${icon("power", 18)}<span>${esc(t(on ? "rig.turn_off" : "rig.turn_on"))}</span></button>
    <div class="rig-preset">
      <label class="small muted" for="rigPreset">${esc(t("rig.preset_label"))}</label>
      <select id="rigPreset">
        <option value="" ${cur ? "" : "selected"}>${esc(presetName())}</option>
        ${favList.length ? `<optgroup label="★ ${esc(t("rig.favorites"))}">${favList.map(opt).join("")}</optgroup>` : ""}
        ${ARTIST_STYLES.map(st => `<optgroup label="${esc(t("rig.artists_title"))} · ${esc(t(`rig.artist_style.${st}`))}">${Object.keys(ARTISTS).filter(id => ARTIST_STYLE[id] === st && notFav(id)).map(opt).join("")}</optgroup>`).join("")}
        <optgroup label="${esc(t("rig.factory"))}">${Object.keys(FACTORY).filter(notFav).map(opt).join("")}</optgroup>
        ${user.length ? `<optgroup label="${esc(t("rig.mine"))}">${user.map(p => `<option value="user:${esc(p.id)}" ${cur === "user:" + p.id ? "selected" : ""}>${esc(p.name)}${cur === "user:" + p.id && rig.preset.edited ? " *" : ""}</option>`).join("")}</optgroup>` : ""}
      </select>
      <button class="btn small" id="rigSave">${esc(t("rig.save"))}</button>
      ${rig.preset && rig.preset.kind === "user" ? (page.confirmDelete
        ? `<span class="confirm-inline"><span class="small">${esc(t("rig.delete_confirm", { name: rig.preset.name }))}</span>
            <button class="btn small danger" id="rigDelYes">${esc(t("rig.yes"))}</button><button class="btn small" id="rigDelNo">${esc(t("rig.no"))}</button></span>`
        : `<button class="btn small ghost" id="rigDel" title="${esc(t("rig.delete_preset"))}" aria-label="${esc(t("rig.delete_preset"))}">✕</button>`) : ""}
    </div>
    <div class="rig-levels"${on ? "" : " hidden"}>
      <div class="mtr"><span>${esc(t("rig.in"))}</span><div class="lv" id="mIn"><div class="lv-fill"></div></div></div>
      <div class="mtr"><span>${esc(t("rig.out"))}</span><div class="lv" id="mOut"><div class="lv-fill"></div></div></div>
      <small class="muted" id="rigLat"></small>
    </div>
    ${on ? "" : `<p class="muted small rig-idle">${esc(t("rig.idle"))}</p>`}
    <div class="rig-trims" id="rigVolume"></div>`;
  const volume = knob({ label: t("rig.volume"), min: -40, max: 6, step: 0.5, value: rig.state.master.volume, def: -12, size: 48, format: v => fmt("dB", v), onInput: v => rig.setLevel("master", v) });
  $("#rigVolume", bar).append(volume);
  knobsByTarget.set("master", volume);
  $("#rigPower", bar).onclick = () => power();
  $("#rigPreset", bar).onchange = e => loadPreset(e.target.value);
  $("#rigSave", bar).onclick = savePreset;
  const del = $("#rigDel", bar);
  if (del) del.onclick = () => { page.confirmDelete = true; renderBar(); };
  const no = $("#rigDelNo", bar);
  if (no) no.onclick = () => { page.confirmDelete = false; renderBar(); };
  const yes = $("#rigDelYes", bar);
  if (yes) yes.onclick = deletePreset;
}

async function power() {
  if (rig.running) { await rig.stop(); return; }
  if (rig.source.kind === "input" && !ackHeadphones()) return askHeadphones();
  try {
    await rig.start();
    renderSource();
  } catch (e) {
    toast(e.name === "NotAllowedError" ? t("rig.mic_denied") : e.name === "NotFoundError" ? t("rig.no_input") : (e.message || t("errors.generic")));
  }
}

function askHeadphones() {
  const box = $("#rigHp", root);
  box.hidden = false;
  box.innerHTML = `<span>${icon("headphones", 20)} ${t("rig.headphones_html")}</span>
    <span class="row left"><button class="btn small" id="hpVirtual">${esc(t("rig.use_virtual"))}</button>
    <button class="btn primary small" id="hpOk">${esc(t("rig.headphones_ok"))}</button></span>`;
  $("#hpOk", box).onclick = () => { try { localStorage.setItem(HP_KEY, "1"); } catch { /* ok */ } box.hidden = true; power(); };
  $("#hpVirtual", box).onclick = async () => { box.hidden = true; await rig.setSource({ kind: "virtual" }); renderSource(); power(); };
}

async function deletePreset() {
  const p = rig.preset;
  page.confirmDelete = false;
  if (!p || p.kind !== "user") return renderBar();
  try {
    await api(`/api/rig/presets/${encodeURIComponent(p.id)}`, { method: "DELETE" });
    rig.preset = null;
    rig.save();
    await rig.refreshPresets();
  } catch (e) { toast(e.message); renderBar(); }
}

function meters() {
  if (!root) return;
  const lv = rig.levels();
  const put = (id, db) => {
    const m = $(id, root);
    if (!m) return;
    m.querySelector(".lv-fill").style.width = Math.max(0, Math.min(100, (db + 60) / 60 * 100)).toFixed(1) + "%";
    m.classList.toggle("hot", db > -3);
  };
  put("#mIn", lv.input);
  put("#mOut", lv.output);
  const lat = $("#rigLat", root);
  if (lat) lat.textContent = rig.running && rig.latencyMs() != null ? t("rig.latency", { ms: rig.latencyMs() }) : "";
}

// ------------------------------------------------------------------ source: your guitar or the virtual one
let fineOpen = false;
function renderSource() {
  const box = root && $("#rigSource", root);
  if (!box) return;
  const s = rig.source, virtual = s.kind === "virtual";
  const inputs = rig.inputs || [];
  box.innerHTML = `
    <div class="seg" id="srcKind">
      <button data-k="input" class="${virtual ? "" : "active"}">${icon("plug", 15)} ${esc(t("rig.src_input"))}</button>
      <button data-k="virtual" class="${virtual ? "active" : ""}">${icon("sparkle", 15)} ${esc(t("rig.src_virtual"))}</button>
    </div>
    ${virtual ? `
      <label class="field"><span>${esc(t("rig.voice"))}</span><select id="srcVoice">${Object.keys(VOICES).map(v => `<option value="${v}" ${v === s.voice ? "selected" : ""}>${esc(t(`rig.voice_${v}`))}</option>`).join("")}</select></label>
      <label class="field"><span>${esc(t("rig.riff"))}</span><select id="srcRiff">${Object.keys(RIFFS).map(r => `<option value="${r}" ${r === s.riff ? "selected" : ""}>${esc(t(`rig.riff_${r}`))}</option>`).join("")}</select></label>
      <label class="field"><span>${esc(t("rig.tempo"))}: <b id="srcBpmV">${s.bpm || RIFFS[s.riff].bpm}</b></span><input type="range" id="srcBpm" min="50" max="180" value="${s.bpm || RIFFS[s.riff].bpm}"></label>
      ${rig.running ? `<button class="btn small" id="srcPlay">${esc(t(rig.vg && rig.vg.playing ? "rig.pause" : "rig.play"))}</button>` : ""}`
    : `
      ${inputs.length || s.label ? "" : `<span class="muted small">${esc(t("rig.turn_on_to_list"))}</span>`}
      <label class="field"${inputs.length || s.label ? "" : " hidden"}><span>${esc(t("rig.device"))}</span><select id="srcDev" ${inputs.length ? "" : "disabled"}>${inputs.length
        ? inputs.map(d => `<option value="${esc(d.deviceId)}" ${d.deviceId === s.deviceId ? "selected" : ""}>${esc(d.label || t("rig.unnamed"))}</option>`).join("")
        : `<option>${esc(s.label || t("rig.turn_on_to_list"))}</option>`}</select></label>
      ${rig.channels > 1 ? `<label class="field"><span>${esc(t("rig.channel"))}</span><select id="srcCh">${Array.from({ length: rig.channels }, (_, i) => `<option value="${i + 1}" ${i + 1 === s.channel ? "selected" : ""}>${esc(t("settings.channel_n", { n: i + 1 }))}</option>`).join("")}</select></label>` : ""}`}`;
  box.insertAdjacentHTML("beforeend", `<details class="rig-fine" id="rigFine"${fineOpen ? " open" : ""}><summary class="small">${esc(t("rig.fine_levels"))}</summary>
    <p class="muted small">${esc(t("rig.fine_hint"))}</p><div class="knobs" id="rigTrims"></div></details>`);
  const trims = $("#rigTrims", box);
  trims.append(
    knob({ label: t("rig.input_trim"), min: -24, max: 24, step: 0.5, value: rig.state.input.trim, def: 0, size: 44, format: v => fmt("dB", v), onInput: v => rig.setLevel("input", v) }),
    knob({ label: t("rig.level"), min: -24, max: 24, step: 0.5, value: rig.state.level || 0, def: 0, size: 44, format: v => fmt("dB", v), onInput: v => rig.setLevel("level", v) }));
  knobsByTarget.set("level", trims.lastChild);
  $("#rigFine", box).ontoggle = e => { fineOpen = e.target.open; };
  $$("#srcKind button", box).forEach(b => b.onclick = async () => {
    try { await rig.setSource({ kind: b.dataset.k }); } catch (e) { toast(e.message); }
    renderSource();
  });
  const on = (id, ev, fn) => { const n = $(id, box); if (n) n.addEventListener(ev, fn); };
  on("#srcVoice", "change", e => rig.setSource({ voice: e.target.value }));
  on("#srcRiff", "change", e => { rig.setSource({ riff: e.target.value, bpm: null }); renderSource(); });
  on("#srcBpm", "input", e => { $("#srcBpmV", box).textContent = e.target.value; rig.setSource({ bpm: +e.target.value }); });
  on("#srcPlay", "click", () => { rig.playVirtual(!(rig.vg && rig.vg.playing)); renderSource(); });
  on("#srcDev", "change", async e => {
    const d = inputs.find(x => x.deviceId === e.target.value);
    try { await rig.setSource({ deviceId: e.target.value, label: d ? d.label : "", channel: 1 }); } catch (err) { toast(err.message); }
    renderSource();
  });
  on("#srcCh", "change", e => rig.setSource({ channel: +e.target.value }).catch(err => toast(err.message)));
}

