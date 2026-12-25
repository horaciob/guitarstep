// The Play & record tab of the tone rig: tuner, looper, recorder, comparing two sounds and, folded, the advanced tools.
import { t } from "../../lib/i18n.js";
import { $, $$, api, esc, toast } from "../../lib/ui.js";
import { icon } from "../../lib/icons.js";
import { rig } from "../../lib/rig/engine.js";
import { makeEffect } from "../../lib/rig/presets.js";
import { BANDS, eqFor, fileBands, liveBands } from "../../lib/rig/tonematch.js";
import { page, paramLabel, presetName, root } from "./shared.js";
import { renderBoard } from "./gear.js";

// ------------------------------------------------------------------ tuner and expression pedal
export function renderTools() {
  const box = root && $("#midiCol", root);
  if (!box) return;
  const m = rig.source.midi || {};
  const targets = rig.midiTargets();
  const label = tg => tg.type === "master" ? t("rig.volume") : `${t(`rig.fx_${tg.type}`)} · ${paramLabel(tg.param)}`;
  $("#tunerCol", root).innerHTML = `<h2>${icon("tuner")} ${esc(t("rig.tuner"))}</h2>
      <p class="muted small">${esc(t(rig.running ? "rig.tuner_hint" : "rig.tuner_needs_on"))}</p>
      <button class="btn${rig.tuning ? " primary" : ""}" id="tuneBtn" ${rig.running ? "" : "disabled"} aria-pressed="${!!rig.tuning}">${esc(t(rig.tuning ? "rig.tuner_off" : "rig.tuner_on"))}</button>
      <div class="rig-tuner" id="rigTuner" ${rig.tuning ? "" : "hidden"}><b id="rtNote">—</b><div class="mt-scale"><i class="mt-mid"></i><i class="mt-needle" id="rtNeedle"></i></div><small class="muted" id="rtInfo"></small></div>`;
  box.innerHTML = `<h2>${esc(t("rig.expression"))}</h2>
      ${rig.midiAccess ? `<div class="row left wrap">
          <button class="btn small${rig.midiLearning ? " primary" : ""}" id="midiLearn">${esc(rig.midiLearning ? t("rig.midi_move") : m.cc != null ? t("rig.midi_cc", { cc: m.cc }) : t("rig.midi_learn"))}</button>
          <label class="field-inline small">${esc(t("rig.midi_target"))}
            <select id="midiTarget"><option value="">—</option>${targets.map(tg => `<option value="${esc(tg.id)}" ${tg.id === m.target ? "selected" : ""}>${esc(label(tg))}</option>`).join("")}</select></label></div>
          <p class="muted small">${esc(t("rig.midi_devices", { names: [...rig.midiAccess.inputs.values()].map(i => i.name).join(", ") || "—" }))}</p>
          <p class="muted small">${esc(t("rig.midi_program"))}</p>`
        : `<p class="muted small">${esc(t("rig.midi_hint"))}</p><button class="btn small" id="midiConnect">${esc(t("rig.midi_connect"))}</button>`}`;
  renderAB();
  renderMatch();
  const tb = $("#tuneBtn", root);
  if (tb) tb.onclick = () => { rig.setTuning(!rig.tuning); renderTools(); };
  const mc = $("#midiConnect", box);
  if (mc) mc.onclick = async () => {
    try { await rig.connectMidi(); renderTools(); }
    catch (e) { toast(e.message === "no_midi" ? t("rig.midi_unsupported") : t("rig.midi_denied")); }
  };
  const ml = $("#midiLearn", box);
  if (ml) ml.onclick = () => { rig.learnMidi(!rig.midiLearning); renderTools(); };
  const mt = $("#midiTarget", box);
  if (mt) mt.onchange = e => rig.setMidiTarget(e.target.value || null);
}

/** A file input with the page's look: a button and the name of what you picked. */
const fileButton = (id, label, name = "") => `<span class="file-pick"><label class="btn small file-btn">${icon("upload", 14)} ${esc(label)}<input type="file" id="${id}" accept="audio/*,.wav,.flac,.ogg"></label>
  <small class="muted" id="${id}Name">${esc(name)}</small></span>`;

// ------------------------------------------------------------------ tone match: your sound's EQ toward a recording's
const match = { target: null, name: "", start: 0, mine: null, busy: "", progress: 0 };

function renderMatch() {
  const col = root && $("#matchCol", root);
  if (!col) return;
  const row = (label, xs) => xs ? `<tr><th>${esc(label)}</th>${xs.map(v => `<td>${v.toFixed(0)}</td>`).join("")}</tr>` : "";
  const norm = xs => xs && (m => xs.map(x => x - m))(xs.reduce((a, b) => a + b, 0) / xs.length);
  col.innerHTML = `<h2>${esc(t("rig.match_title"))}</h2>
    <p class="muted small">${esc(t("rig.match_hint"))}</p>
    <div class="row left wrap">
      ${fileButton("mFile", t("rig.match_file"), match.name)}
      <label class="field-inline small">${esc(t("rig.match_from"))} <input type="number" id="mStart" min="0" step="1" value="${match.start}" style="width:5em"> s</label>
    </div>
    <div class="row left wrap">
      <button class="btn small" id="mMine" ${rig.running && !match.busy ? "" : "disabled"}>${esc(t("rig.match_measure"))}</button>
      <button class="btn small primary" id="mApply" ${match.target && match.mine ? "" : "disabled"}>${esc(t("rig.match_apply"))}</button>
    </div>
    <p class="small" id="mMsg" aria-live="polite">${esc(match.busy === "file" ? t("rig.match_reading") : match.busy === "mine" ? t("rig.match_playing", { pct: Math.round(match.progress * 100) })
      : [match.target ? t("rig.match_have_ref", { name: match.name }) : "", match.mine ? t("rig.match_have_mine") : "", rig.running ? "" : t("rig.match_needs_on")].filter(Boolean).join(" · "))}</p>
    ${match.target || match.mine ? `<table class="match-table"><tr><th></th>${BANDS.map(f => `<th>${f >= 1000 ? f / 1000 + "k" : f}</th>`).join("")}</tr>
      ${row(t("rig.match_ref"), norm(match.target))}${row(t("rig.match_mine"), norm(match.mine))}</table>` : ""}`;
  $("#mFile", col).onchange = async e => {
    const f = e.target.files[0];
    if (!f) return;
    match.busy = "file"; renderMatch();
    try { match.target = (await fileBands(f, match.start)).bands; match.name = f.name; }
    catch { toast(t("rig.match_bad_file")); }
    match.busy = ""; renderMatch();
  };
  $("#mStart", col).oninput = e => { match.start = Math.max(0, +e.target.value || 0); };
  $("#mMine", col).onclick = async () => {
    match.busy = "mine"; match.progress = 0; renderMatch();
    match.mine = await liveBands(rig, 6, p => { match.progress = p; const m = root && $("#mMsg", root); if (m) m.textContent = t("rig.match_playing", { pct: Math.round(p * 100) }); });
    match.busy = ""; renderMatch();
  };
  $("#mApply", col).onclick = () => {
    let eq = [...rig.state.post].reverse().find(e => e.type === "eq");
    if (!eq) { eq = makeEffect("eq"); rig.addEffect("post", eq); }
    const now = BANDS.map(f => eq.params[`b${f}`] || 0);
    const gains = eqFor(match.target, match.mine, now);
    if (!eq.on) rig.toggleEffect(eq.uid);
    BANDS.forEach((f, i) => rig.setEffectParam(eq.uid, `b${f}`, gains[i]));
    match.mine = null;                                          // your sound changed: measure again to refine
    renderBoard("post"); renderMatch();
    toast(t("rig.match_applied"), true);
  };
}

// ------------------------------------------------------------------ A/B: two sounds, switched instantly, at the same loudness
const ab = { A: null, B: null, on: null, loud: { A: [], B: [] }, match: true, timer: 0 };

export function renderAB() {
  const col = root && $("#abCol", root);
  if (!col) return;
  const both = ab.A && ab.B;
  const diff = abDiff();
  col.innerHTML = `<h2>${icon("analyze")} ${esc(t("rig.ab_title"))}</h2>
    <div class="row left wrap">
      <button class="btn small${ab.on === "A" ? " primary" : ""}" id="abA">${esc(ab.A ? t("rig.ab_play", { s: "A" }) : t("rig.ab_store", { s: "A" }))}</button>
      <button class="btn small${ab.on === "B" ? " primary" : ""}" id="abB">${esc(ab.B ? t("rig.ab_play", { s: "B" }) : t("rig.ab_store", { s: "B" }))}</button>
      <button class="btn small" id="abSwap" ${both ? "" : "disabled"}>A ⇄ B</button>
      <label class="check small"><input type="checkbox" id="abMatch" ${ab.match ? "checked" : ""}> ${esc(t("rig.ab_match"))}</label>
      ${ab.A || ab.B ? `<button class="btn small ghost" id="abClear">${esc(t("rig.ab_clear"))}</button>` : ""}
    </div>
    <p class="muted small" id="abInfo">${esc([ab.A ? `A: ${ab.A.name}` : "", ab.B ? `B: ${ab.B.name}` : ""].filter(Boolean).join(" · ") || t("rig.ab_hint"))}</p>
    <p class="small" id="abLevel" aria-live="polite">${esc(both && ab.match ? (diff == null ? t("rig.ab_measuring") : Math.abs(diff) < 0.5 ? t("rig.ab_same")
      : t("rig.ab_louder", { s: diff > 0 ? "A" : "B", db: Math.abs(diff).toFixed(1) })) : "")}</p>`;
  const slotBtn = s => () => {
    if (!ab[s]) {                                               // store the sound you have now
      ab[s] = { state: JSON.parse(JSON.stringify(rig.state)), preset: rig.preset ? { ...rig.preset } : null, name: presetName() };
      ab.loud[s] = []; ab.on = s;
      applyMatch(); renderAB(); return;
    }
    switchTo(s);
  };
  $("#abA", col).onclick = slotBtn("A");
  $("#abB", col).onclick = slotBtn("B");
  $("#abSwap", col).onclick = () => switchTo(ab.on === "A" ? "B" : "A");
  $("#abMatch", col).onchange = e => { ab.match = e.target.checked; applyMatch(); renderAB(); };
  const clear = $("#abClear", col);
  if (clear) clear.onclick = () => { ab.A = ab.B = ab.on = null; ab.loud = { A: [], B: [] }; applyMatch(); renderAB(); };
}

/** Stops comparing: the sound you have now isn't one of the pair. */
export function endCompare() { ab.on = null; rig.setMatch(0); }

function switchTo(s) {
  const slot = ab[s];
  if (!slot) return;
  ab.on = s;
  rig.loadState(slot.state, slot.preset);
  applyMatch();
  page.renderAll();
}

/** How much louder A is than B (dB), from what was measured while you played each; null until both have enough. */
function abDiff() {
  const avg = x => x.length >= 8 ? x.reduce((a, b) => a + b, 0) / x.length : null;
  const a = avg(ab.loud.A), b = avg(ab.loud.B);
  return a == null || b == null ? null : a - b;
}

function applyMatch() {
  const d = abDiff();
  if (!ab.match || d == null || !ab.on) return rig.setMatch(0);
  rig.setMatch(ab.on === "A" ? Math.min(0, -d) : Math.min(0, d));   // only the louder one is turned down
}

export function abSample() {                                           // loudness of the sound playing now, while there's signal
  if (!ab.on || !rig.running) return;
  const L = rig.loudness(), lv = rig.levels();
  if (L == null || lv.input < -50) return;
  const arr = ab.loud[ab.on];
  arr.push(L);
  if (arr.length > 80) arr.shift();
  applyMatch();
  if (arr.length % 8 === 0) renderAB();                         // the reading changes slowly: refresh now and then
}

export function tunerTick() {
  if (!rig.tuning) return;
  const p = rig.pitch(), note = $("#rtNote", root), needle = $("#rtNeedle", root), info = $("#rtInfo", root);
  if (!note) return;
  if (!p) { note.textContent = "—"; note.className = ""; needle.style.left = "50%"; info.textContent = t("tuner.play_open"); return; }
  const c = p.string ? p.stringCents : p.cents, ok = Math.abs(c) <= 5;
  note.textContent = p.note; note.className = ok ? "ok" : "";
  needle.style.left = (50 + Math.max(-50, Math.min(50, c))) + "%";
  needle.className = "mt-needle" + (ok ? " ok" : "");
  info.textContent = `${c > 0 ? "+" : ""}${c.toFixed(0)}¢ · ${p.freq.toFixed(1)} Hz` + (p.string ? ` · ${t("tuner.string_n", { n: p.string })}` : "");
}

// ------------------------------------------------------------------ recorder
let recTick = 0;
export function renderRecorder(sec) {
  const box = $("#recBtns", sec);
  if (!box) return;
  const key = `${rig.running}|${!!rig.recording}|${!!rig.lastTake}`;
  if (box.dataset.k === key) return;
  box.dataset.k = key;
  clearInterval(recTick);
  if (rig.recording) {
    box.innerHTML = `<button class="btn lp-rec live" id="recStop">■ ${esc(t("rig.rec_stop"))}</button><span class="mono" id="recTime">0:00</span>`;
    recTick = setInterval(() => {
      const s = Math.floor(rig.recordingSeconds()), el = $("#recTime", sec);
      if (el) el.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }, 500);
    $("#recStop", box).onclick = () => { rig.stopRecording(); renderRecorder(sec); };
    return;
  }
  box.innerHTML = `<button class="btn lp-rec" id="recStart" ${rig.running ? "" : "disabled"}>● ${esc(t("rig.rec_start"))}</button>
    ${rig.lastTake ? `<a class="btn" id="recDl" download>${esc(t("rig.rec_download", { s: Math.round(rig.lastTakeSeconds) }))}</a>
      <button class="btn" id="recSave">${esc(t("rig.rec_save"))}</button>` : ""}`;
  $("#recStart", box).onclick = () => { rig.startRecording(); renderRecorder(sec); };
  const dl = $("#recDl", box);
  if (dl) {
    dl.href = URL.createObjectURL(rig.lastTake);
    dl.download = takeName();
  }
  const save = $("#recSave", box);
  if (save) save.onclick = async () => {
    const fd = new FormData();
    fd.append("file", new File([rig.lastTake], takeName(), { type: "audio/wav" }));
    try { const r = await api("/api/takes", { method: "POST", body: fd }); toast(t("rig.rec_saved", { name: r.name }), true); }
    catch (e) { toast(e.message); }
  };
}
const takeName = () => `rig-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.wav`;

// ------------------------------------------------------------------ looper
const AUTO_KEY = "guitarr.rig.loopAuto";
let loopAuto = (() => { try { return localStorage.getItem(AUTO_KEY) === "1"; } catch { return false; } })();

export function renderLooper() {
  const sec = $("#sec-looper", root);
  if (!sec) return;
  const L = rig.looperState, st = L.state, running = rig.running;
  const pct = L.len ? (L.pos / L.len) * 100 : st === "recording" ? (L.pos / L.max) * 100 : 0;
  if (!sec.firstChild) {
    sec.innerHTML = `<h2>${icon("history")} ${esc(t("rig.sec_looper"))}</h2><p class="muted small">${esc(t("rig.looper_hint"))}</p>
      <div class="looper"><div class="row left wrap" id="lpBtns"></div>
        <label class="check small"><input type="checkbox" id="lpAuto" ${loopAuto ? "checked" : ""}> ${esc(t("rig.lp_auto"))}</label>
        <div class="lp-bar"><i id="lpPos"></i></div><b id="lpState"></b>
        <div class="rec-row"><h2>${icon("mic")} ${esc(t("rig.rec_title"))}</h2><div class="row left wrap" id="recBtns"></div><p class="muted small">${esc(t("rig.rec_hint"))}</p></div></div>`;
    $("#lpAuto", sec).onchange = e => {
      loopAuto = e.target.checked;
      try { localStorage.setItem(AUTO_KEY, loopAuto ? "1" : "0"); } catch { /* ok */ }
    };
  }
  const btns = $("#lpBtns", sec);
  const want = `${st}|${running}`;
  if (btns.dataset.k !== want) {
    btns.dataset.k = want;
    const recLabel = st === "empty" ? "rig.lp_rec" : st === "armed" ? "rig.lp_cancel" : st === "recording" ? "rig.lp_close" : st === "overdubbing" ? "rig.lp_stop_dub" : "rig.lp_dub";
    btns.innerHTML = `
      <button class="btn lp-rec${st === "recording" || st === "overdubbing" || st === "armed" ? " live" : ""}" data-c="rec" data-pedal="toggle" ${running ? "" : "disabled"}>● ${esc(t(recLabel))}</button>
      <button class="btn" data-c="play" data-pedal="restart" ${running && (st === "stopped" || st === "recording" || st === "overdubbing") ? "" : "disabled"}>▶ ${esc(t("rig.lp_play"))}</button>
      <button class="btn" data-c="stop" data-pedal="listen" ${running && st !== "empty" && st !== "stopped" && st !== "armed" ? "" : "disabled"}>■ ${esc(t("rig.lp_stop"))}</button>
      <button class="btn ghost" data-c="clear" ${st !== "empty" && st !== "armed" ? "" : "disabled"}>${esc(t("rig.lp_clear"))}</button>`;
    $$("button", btns).forEach(b => b.onclick = () =>
      rig.loop(b.dataset.c === "rec" && rig.looperState.state === "empty" && loopAuto ? "arm" : b.dataset.c));
  }
  renderRecorder(sec);
  $("#lpPos", sec).style.width = pct.toFixed(1) + "%";
  $("#lpPos", sec).className = `lp-${st}`;
  $("#lpState", sec).textContent = !running ? t("rig.lp_off") : t(`rig.lp_${st}`, { len: L.len.toFixed(1), pos: L.pos.toFixed(1) });
}

// ------------------------------------------------------------------ capture your amp (experimental)
export function renderCapture() {
  const sec = $("#sec-capture", root);
  if (!sec) return;
  sec.innerHTML = `<h2>${esc(t("rig.capture_title"))}</h2><p class="muted small">${esc(t("rig.capture_hint"))}</p>
    <form id="capForm">
      ${fileButton("capDi", t("rig.capture_di"))}
      ${fileButton("capAmp", t("rig.capture_amp"))}
      <button class="btn small primary" type="submit">${esc(t("rig.capture_go"))}</button>
      <p class="field-error" id="capErr" hidden></p>
      <div id="capOut"></div>
    </form>`;
  for (const id of ["capDi", "capAmp"]) {
    $(`#${id}`, sec).onchange = e => { $(`#${id}Name`, sec).textContent = e.target.files[0] ? e.target.files[0].name : ""; };
  }
  $("#capForm", sec).onsubmit = async ev => {
    ev.preventDefault();
    const err = $("#capErr", sec), out = $("#capOut", sec), di = $("#capDi", sec).files[0], amp = $("#capAmp", sec).files[0];
    err.hidden = true;
    if (!di || !amp) { err.textContent = t("rig.capture_need_both"); err.hidden = false; return; }
    const fd = new FormData();
    fd.append("di", di); fd.append("amp", amp);
    try {
      const r = await api("/api/rig/capture", { method: "POST", body: fd });
      out.innerHTML = `<p class="ex-msg ok">${esc(t("rig.capture_done", { drive: r.params.drive, match: r.match }))}</p>
        <p class="small muted">${Object.entries(r.bands).map(([f, g]) => `${+f >= 1000 ? f / 1000 + "k" : f}: ${g > 0 ? "+" : ""}${g} dB`).join(" · ")}</p>
        <button class="btn" type="button" id="capAdd">${esc(t("rig.capture_add"))}</button>`;
      $("#capAdd", sec).onclick = () => { rig.addEffect("pedals", makeEffect("capture", r.params)); renderBoard("pedals"); toast(t("rig.fx_capture"), true); };
    } catch (e) { err.textContent = e.message; err.hidden = false; }
  };
}

/** Leaving the page: nothing keeps ticking and both sounds of the pair are forgotten as "playing". */
export function stopTools() { clearInterval(recTick); endCompare(); }
