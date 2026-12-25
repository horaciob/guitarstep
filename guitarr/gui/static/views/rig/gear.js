// The Gear tab of the tone rig: the chain from the guitar to the last effect, each part drawn in order.
import { t } from "../../lib/i18n.js";
import { $, $$, esc, toast } from "../../lib/ui.js";
import { icon } from "../../lib/icons.js";
import { rig } from "../../lib/rig/engine.js";
import { AMP_KNOBS, AMPS, CABS, EFFECT_GROUPS, EFFECTS, GUITARS, MICS } from "../../lib/rig/effects.js";
import { makeEffect } from "../../lib/rig/presets.js";
import { knob } from "../../lib/rig/knob.js";
import { clipPlot, comparePlots, isDrive, stackCurve } from "../../lib/rig/visuals.js";
import { ampThumb, fmt, knobsByTarget, page, paramLabel, root } from "./shared.js";

// ------------------------------------------------------------------ the chain: pick a part to go to it
export const PARTS = ["guitar", "pedals", "amp", "cab", "post"];
let part = "amp";

/** Marks a part of the chain and brings it into view (they are all drawn, one below the other). */
export function showPart(id) {
  if (PARTS.includes(id)) {
    part = id;
    $(`#sec-${id}`, root).scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }
  renderFlow();
}

export function renderFlow() {
  const f = root && $("#rigFlow", root);
  if (!f) return;
  const s = rig.state, n = list => list.filter(e => e.on).length;
  const fx = list => n(list) ? t("rig.chain_fx", { count: n(list) }) : t("rig.chain_none");
  const nodes = {
    guitar: [icon("charts", 22), t(`rig.guitar_${s.guitar.type}`), true],
    pedals: [icon("tools", 22), fx(s.pedals), n(s.pedals) > 0],
    amp: [ampThumb(s.amp.type), t(`rig.amp_${s.amp.type}`), s.amp.on],
    cab: [icon("speaker", 22), s.cab.ir || t(`rig.cab_${s.cab.type}`), s.cab.on],
    post: [icon("sparkle", 22), fx(s.post), n(s.post) > 0],
  };
  const had = f.contains(document.activeElement) ? document.activeElement.dataset.part : null;
  f.innerHTML = PARTS.map(id => {
    const [pic, value, on] = nodes[id];
    return `<button type="button" class="chain${on ? "" : " off"}${id === part ? " cur" : ""}" data-part="${id}" aria-pressed="${id === part}"><span class="chain-pic">${pic}</span>
      <small>${esc(t(`rig.sec_${id}`))}</small><b>${esc(value)}</b>${!on && (id === "amp" || id === "cab") ? `<em>${esc(t("rig.chain_off"))}</em>` : ""}</button>`;
  }).join("");
  $$("button", f).forEach(b => b.onclick = () => page.show("gear", b.dataset.part));
  if (had) $(`[data-part="${had}"]`, f).focus();
}

export function renderGear() {
  renderGuitar(); renderBoard("pedals"); renderAmp(); renderCab(); renderBoard("post");
  showPart(part);
}

// ------------------------------------------------------------------ guitar voicing
export function renderGuitar() {
  const sec = $("#sec-guitar", root), g = rig.state.guitar;
  sec.innerHTML = `<div class="sec-head"><h2>${icon("charts")} ${esc(t("rig.sec_guitar"))}</h2><p class="muted small">${esc(t("rig.guitar_hint"))}</p></div>
    <div class="panel"><div class="pick-grid" id="gTypes">${Object.keys(GUITARS).map(id =>
      `<button class="pick${id === g.type ? " on" : ""}" data-id="${id}"><b>${esc(t(`rig.guitar_${id}`))}</b><small>${esc(t(`rig.guitar_${id}_desc`))}</small></button>`).join("")}</div>
      <div class="knobs" id="gKnobs"></div></div>`;
  $$("#gTypes .pick", sec).forEach(b => b.onclick = () => { rig.setGuitar({ type: b.dataset.id }); renderGuitar(); });
  if (g.type !== "as_is") {
    $("#gKnobs", sec).append(knob({ label: t("rig.pickup"), min: 0, max: 1, step: 0.01, value: g.pickup, def: 0.5,
      format: v => v < 0.34 ? t("rig.neck") : v > 0.66 ? t("rig.bridge") : t("rig.middle"), onInput: v => rig.setGuitar({ pickup: v }) }));
  }
}

// ------------------------------------------------------------------ pedalboard / effects loop
export function renderBoard(where) {
  const sec = $(`#sec-${where}`, root), list = rig.state[where];
  sec.innerHTML = `<div class="sec-head"><h2>${icon(where === "pedals" ? "tools" : "sparkle")} ${esc(t(where === "pedals" ? "rig.sec_pedals" : "rig.sec_post"))}</h2>
      <p class="muted small">${esc(t(where === "pedals" ? "rig.pedals_hint" : "rig.post_hint"))}</p></div>
    <div class="board" data-where="${where}">
      <span class="jack" aria-hidden="true">${esc(t(where === "pedals" ? "rig.jack_guitar" : "rig.jack_amp"))}</span><span class="cable" aria-hidden="true"></span>
      ${list.map(e => `<div class="pedal-slot" data-uid="${esc(e.uid)}"></div><span class="cable" aria-hidden="true"></span>`).join("")}
      <span class="jack" aria-hidden="true">${esc(t(where === "pedals" ? "rig.jack_amp" : "rig.jack_out"))}</span>
      <button class="pedal add" data-add="${where}">${icon("sparkle", 22)}<b>${esc(t("rig.add_effect"))}</b></button></div>`;
  list.forEach(e => $(`.pedal-slot[data-uid="${e.uid}"]`, sec).replaceWith(pedal(e, where)));
  $(`[data-add=${where}]`, sec).onclick = () => openCatalog(where);
  const board = $(".board", sec);
  board.addEventListener("dragover", e => { e.preventDefault(); board.classList.add("drop"); });
  board.addEventListener("dragleave", () => board.classList.remove("drop"));
  board.addEventListener("drop", e => {
    e.preventDefault();
    board.classList.remove("drop");
    const id = e.dataTransfer.getData("text/x-pedal");
    if (!id) return;
    const target = e.target.closest(".pedal[data-uid]");
    let index = rig.state[where].length;
    if (target && target.dataset.uid !== id) index = rig.state[where].findIndex(x => x.uid === target.dataset.uid);
    const from = rig.find(id);
    if (from && from.where === where && from.i < index) index--;
    rig.moveEffect(id, where, index);
    renderBoard("pedals"); renderBoard("post");
  });
}

/** Dark or light print for a pedal's enclosure color (so labels stay readable on any finish). */
function inkFor(hex) {
  const n = parseInt(hex.slice(1), 16), [r, g, b] = [n >> 16, (n >> 8) & 255, n & 255].map(v => (v / 255) ** 2.2);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.25 ? "#16181d" : "#f4f1ea";
}

export function pedal(e, where) {
  const def = EFFECTS[e.type], list = rig.state[where], i = list.indexOf(e);
  const el = document.createElement("div");
  el.className = "pedal stomp" + (e.on ? " on" : "");
  el.dataset.uid = e.uid;
  el.draggable = true;
  el.style.setProperty("--pc", def.color);
  el.style.setProperty("--ink", inkFor(def.color));
  el.innerHTML = `
    <div class="pedal-top">
      <span class="pedal-tools">
        <button class="ib" data-act="left" ${i === 0 ? "disabled" : ""} title="${esc(t("rig.move_left"))}" aria-label="${esc(t("rig.move_left"))}">‹</button>
        <button class="ib" data-act="right" ${i === list.length - 1 ? "disabled" : ""} title="${esc(t("rig.move_right"))}" aria-label="${esc(t("rig.move_right"))}">›</button>
        <button class="ib" data-act="swap" title="${esc(t(where === "pedals" ? "rig.to_post" : "rig.to_pedals"))}" aria-label="${esc(t(where === "pedals" ? "rig.to_post" : "rig.to_pedals"))}">⇄</button>
        <button class="ib" data-act="how" title="${esc(t("rig.how"))}" aria-label="${esc(t("rig.how"))}">ⓘ</button>
        <button class="ib" data-act="remove" title="${esc(t("rig.remove"))}" aria-label="${esc(t("rig.remove"))}">✕</button>
      </span>
      <span class="stomp-led"><span class="led"></span><small>${esc(t(e.on ? "rig.led_on" : "rig.led_off"))}</small></span></div>
    <div class="pedal-knobs"></div>
    <div class="pedal-choices"></div>
    <div class="stomp-plate"><b title="${esc(t(`rig.fx_${e.type}_desc`))}">${esc(t(`rig.fx_${e.type}`))}</b></div>
    <button class="footswitch" aria-pressed="${e.on}" title="${esc(t("rig.footswitch"))}" aria-label="${esc(t("rig.footswitch"))} · ${esc(t(`rig.fx_${e.type}`))}"></button>`;
  const knobs = $(".pedal-knobs", el), choices = $(".pedal-choices", el);
  for (const p of def.params) {
    if (p.type === "choice") {
      const seg = document.createElement("div");
      seg.className = "seg mini";
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-label", paramLabel(p.id));
      const long = o => t(`rig.opt_long.${o}`, { defaultValue: "" });      // short labels (♩ ♪.) say their full name
      const named = o => long(o).includes(t(`rig.opt_${o}`)) ? long(o) : `${t(`rig.opt_${o}`)} ${long(o)}`;     // what you see is part of what is read
      seg.innerHTML = p.options.map(o => `<button data-o="${esc(o)}" class="${e.params[p.id] === o ? "active" : ""}"${long(o) ? ` title="${esc(long(o))}" aria-label="${esc(named(o))}"` : ""}>${esc(t(`rig.opt_${o}`))}</button>`).join("");
      $$("button", seg).forEach(b => b.onclick = () => {
        rig.setEffectParam(e.uid, p.id, b.dataset.o);
        $$("button", seg).forEach(x => x.classList.toggle("active", x === b));
      });
      choices.append(seg);
      if (p.id === "sync") choices.append(tapButton(e));
    } else {
      const k = knob({ label: paramLabel(p.id), min: p.min, max: p.max, step: p.step, value: e.params[p.id], def: p.def, size: 46, skin: "pedal",
        format: v => fmt(p.unit, v), onInput: v => rig.setEffectParam(e.uid, p.id, v) });
      knobsByTarget.set(`${e.uid}:${p.id}`, k);
      knobs.append(k);
    }
  }
  $(".footswitch", el).onclick = () => {
    rig.toggleEffect(e.uid);
    el.classList.toggle("on", e.on);
    $(".footswitch", el).setAttribute("aria-pressed", e.on);
    $(".stomp-led small", el).textContent = t(e.on ? "rig.led_on" : "rig.led_off");
  };
  $$(".ib", el).forEach(b => b.onclick = () => {
    if (b.dataset.act === "how") return openHow(e);
    const act = b.dataset.act, idx = rig.state[where].indexOf(e);
    if (act === "left") rig.moveEffect(e.uid, where, idx - 1);
    if (act === "right") rig.moveEffect(e.uid, where, idx + 1);
    if (act === "swap") { const other = where === "pedals" ? "post" : "pedals"; rig.moveEffect(e.uid, other, rig.state[other].length); }
    if (act === "remove") rig.removeEffect(e.uid);
    renderBoard("pedals"); renderBoard("post");
  });
  el.addEventListener("dragstart", ev => { ev.dataTransfer.setData("text/x-pedal", e.uid); ev.dataTransfer.effectAllowed = "move"; el.classList.add("dragging"); });
  el.addEventListener("dragend", () => el.classList.remove("dragging"));
  // dragging a knob must not drag the pedal
  $$(".knob", el).forEach(k => k.addEventListener("pointerdown", () => { el.draggable = false; }));
  el.addEventListener("pointerup", () => { el.draggable = true; });
  return el;
}

/** Tap tempo for a synced delay: the average of your last taps sets its bpm (and switches sync on). */
function tapButton(e) {
  const b = document.createElement("button");
  b.className = "btn small tap-tempo";
  b.type = "button";
  b.textContent = t("rig.tap");
  b.title = t("rig.tap_hint");
  let taps = [];
  b.onclick = () => {
    const now = performance.now();
    taps = taps.filter(x => now - x < 2500).concat(now);
    if (taps.length < 2) return;
    const gaps = taps.slice(1).map((x, i) => x - taps[i]);
    const bpm = Math.max(40, Math.min(240, Math.round(60000 / (gaps.reduce((a, c) => a + c) / gaps.length))));
    rig.setEffectParam(e.uid, "bpm", bpm);
    const k = knobsByTarget.get(`${e.uid}:bpm`);
    if (k && k.setValue) k.setValue(bpm);
    if (e.params.sync === "free") {                        // tapping means you want it in time
      rig.setEffectParam(e.uid, "sync", "e_dot");
      const seg = b.previousElementSibling;
      if (seg) $$("button", seg).forEach(x => x.classList.toggle("active", x.dataset.o === "e_dot"));
    }
  };
  return b;
}

function openCatalog(where) {
  const dlg = $("#fxDialog", root);
  dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("rig.add_to", { where: t(where === "pedals" ? "rig.sec_pedals" : "rig.sec_post") }))}</h2>
      <button class="btn small ghost" value="close" aria-label="${esc(t("rig.close"))}">✕</button></form>
    ${EFFECT_GROUPS.map(g => `<h3>${esc(t(`rig.group_${g}`))}</h3><div class="pick-grid">${Object.entries(EFFECTS).filter(([, d]) => d.group === g).map(([id, d]) =>
      `<button class="pick fx" data-id="${id}" style="--pc:${d.color}"><b>${esc(t(`rig.fx_${id}`))}</b><small>${esc(t(`rig.fx_${id}_desc`))}</small></button>`).join("")}</div>`).join("")}`;
  $$(".pick", dlg).forEach(b => b.onclick = () => {
    rig.addEffect(where, makeEffect(b.dataset.id));
    dlg.close();
    renderBoard(where);
  });
  dlg.showModal();
}

// ------------------------------------------------------------------ amp
export function renderAmp() {
  const sec = $("#sec-amp", root), a = rig.state.amp;
  sec.innerHTML = `<div class="sec-head"><h2>${icon("amp")} ${esc(t("rig.sec_amp"))}</h2>
      <label class="check"><input type="checkbox" id="ampOn" ${a.on ? "checked" : ""}> ${esc(t("rig.amp_on"))}</label></div>
    <div class="pick-grid" id="ampTypes">${Object.keys(AMPS).map(id =>
      `<button class="pick amp-pick${id === a.type ? " on" : ""}" data-id="${id}" aria-pressed="${id === a.type}">${ampThumb(id)}
        <b>${esc(t(`rig.amp_${id}`))}</b><small>${esc(t(`rig.amp_${id}_desc`))}</small></button>`).join("")}</div>
    <div class="amp skin-${a.type}${a.on ? " on" : ""}">
      <div class="amp-handle" aria-hidden="true"></div>
      <div class="amp-front"><span class="amp-logo">${esc(t(`rig.amp_${a.type}`))}</span></div>
      <div class="amp-panel">
        <span class="amp-jewel" aria-hidden="true"></span><small class="amp-state">${esc(t(a.on ? "rig.led_on" : "rig.led_off"))}</small>
        <div class="knobs" id="ampKnobs"></div>
        <details class="stack-box"><summary class="small">${esc(t("rig.stack_title"))}</summary><p class="muted small">${esc(t("rig.stack_hint"))}</p><div id="stackCurve"></div></details>
      </div>
    </div>`;
  $$("#ampTypes .pick", sec).forEach(b => b.onclick = () => {
    if (b.dataset.id === a.type) return;
    rig.setAmp({ type: b.dataset.id, params: { ...defaultsOf(b.dataset.id) } });
    renderAmp(); renderFlow();
  });
  $("#ampOn", sec).onchange = e => { rig.setAmp({ on: e.target.checked }); renderAmp(); };
  const box = $("#ampKnobs", sec);
  for (const p of AMP_KNOBS) {
    box.append(knob({ label: t(`rig.amp_knob_${p.id}`), min: p.min, max: p.max, step: p.step, value: a.params[p.id], def: defaultsOf(a.type)[p.id], size: 58,
      skin: CHICKEN_AMPS.has(a.type) ? "chicken" : "pedal", format: v => (+v).toFixed(1), onInput: v => { rig.setAmpParam(p.id, v); drawStack(sec); } }));
  }
  drawStack(sec);
}
// amps whose panel uses pointer ("chicken-head") knobs; the rest use round caps
export const CHICKEN_AMPS = new Set(["tweed", "chime", "crunch", "lead"]);
const defaultsOf = type => Object.fromEntries(AMP_KNOBS.map(p => [p.id, (AMPS[type].defaults || {})[p.id] ?? p.def]));

// ------------------------------------------------------------------ cabinet and microphone
export async function renderCab() {
  const sec = root && $("#sec-cab", root), c = rig.state.cab, m = rig.state.mic;
  if (!sec) return;                                            // you left while a file was loading
  const irs = await rig.listIRs();
  if (!root) return;
  const usingIR = c.ir && irs.some(x => x.name === c.ir);
  sec.innerHTML = `<div class="sec-head"><h2>${icon("speaker")} ${esc(t("rig.sec_cab"))}</h2>
      <label class="check"><input type="checkbox" id="cabOn" ${c.on ? "checked" : ""}> ${esc(t("rig.cab_on"))}</label></div>
    <div class="panel">
      <div class="pick-grid" id="cabTypes">${Object.keys(CABS).map(id =>
        `<button class="pick${id === c.type && !usingIR ? " on" : ""}" data-id="${id}"><b>${esc(t(`rig.cab_${id}`))}</b><small>${esc(t(`rig.cab_${id}_desc`))}</small></button>`).join("")}</div>
      ${cabVisual(usingIR ? "ir" : c.type, c.on, usingIR ? c.ir : "")}
      <div class="cab-row">
        <div><h3>${esc(t("rig.mic"))}</h3>${usingIR ? `<p class="muted small">${esc(t("rig.ir_replaces_mic"))}</p>` : `<div class="seg mic-seg" id="micTypes">${Object.keys(MICS).map(id =>
          `<button data-id="${id}" class="${id === m.type ? "active" : ""}" title="${esc(t(`rig.mic_${id}_desc`))}">${esc(t(`rig.mic_${id}`))}</button>`).join("")}</div>`}
          <div class="knobs" id="micKnobs"></div></div>
        <div class="ir-box"><h3>${esc(t("rig.ir"))}</h3>
          <p class="muted small">${esc(usingIR ? t("rig.ir_loaded", { name: c.ir }) : t("rig.ir_hint"))}</p>
          ${irs.length ? `<ul class="ir-list">${irs.map(x => `<li class="${x.name === c.ir ? "on" : ""}">
              <button class="linkish" data-ir="${esc(x.name)}" aria-pressed="${x.name === c.ir}">${esc(x.name)}</button>
              <button class="ib" data-ir-del="${esc(x.name)}" title="${esc(t("rig.remove"))}" aria-label="${esc(t("rig.remove"))} ${esc(x.name)}">✕</button></li>`).join("")}</ul>` : ""}
          <div class="row left"><label class="btn small file-btn">${icon("upload", 14)} ${esc(t("rig.ir_load"))}<input type="file" id="irFile" accept=".wav,.flac,.aif,.aiff,audio/wav"></label>
          ${usingIR ? `<button class="btn small ghost" id="irClear">${esc(t("rig.ir_clear"))}</button>` : ""}</div></div>
      </div>
    </div>`;
  $$("#cabTypes .pick", sec).forEach(b => b.onclick = () => { rig.setCab({ type: b.dataset.id, ir: null }); renderCab(); renderFlow(); });
  $("#cabOn", sec).onchange = e => { rig.setCab({ on: e.target.checked }); renderFlow(); };
  $$("#micTypes button", sec).forEach(b => b.onclick = () => { rig.setMic({ type: b.dataset.id }); renderCab(); });
  if (!usingIR) {
    const box = $("#micKnobs", sec);
    const k = (id, def, f) => box.append(knob({ label: t(`rig.mic_${id}_knob`), min: 0, max: 1, step: 0.01, value: m[id], def, size: 48, format: f,
      onInput: v => { rig.setMic({ [id]: v }); placeMic(sec); } }));
    k("position", 0.3, v => v < 0.33 ? t("rig.center") : v > 0.66 ? t("rig.edge") : t("rig.off_axis"));
    k("distance", 0.2, v => `${Math.round(1 + v * 59)} cm`);
    k("room", 0.1, v => `${Math.round(v * 100)}%`);
  }
  $$("[data-ir]", sec).forEach(b => b.onclick = () => { rig.useIR(b.dataset.ir); renderCab(); });
  $$("[data-ir-del]", sec).forEach(b => b.onclick = async () => {
    try { await rig.deleteIR(b.dataset.irDel); renderCab(); } catch (e) { toast(e.message); }
  });
  $("#irFile", sec).onchange = async e => {
    const f = e.target.files[0];
    if (!f) return;
    try { const name = await rig.loadIR(f); renderCab(); toast(t("rig.ir_loaded", { name }), true); }
    catch (err) { toast(err.message); }
  };
  const clr = $("#irClear", sec);
  if (clr) clr.onclick = () => { rig.clearIR(); renderCab(); };
  placeMic(sec);
}

// speakers per cabinet: [count, size in inches]
const SPEAKERS = { c1x12_open: [1, 12], c2x12_open: [2, 12], c4x12_closed: [4, 12], c1x10: [1, 10], c2x10: [2, 10], c1x15: [1, 15], c4x10_bass: [4, 10] };

/** A drawn cabinet: grille cloth with its speakers, and the mic in front of the first one. */
function cabVisual(type, on, ir) {
  const [count, inch] = SPEAKERS[type] || [0, 0];
  const body = type === "direct" ? `<span class="cab-di">DI</span>`
    : type === "ir" ? `<span class="cab-di" title="${esc(ir)}">IR</span>`
    : `<div class="cab-grille n${count}" style="--sp:${inch}">${Array.from({ length: count }, (_, i) =>
        `<span class="speaker">${i === 0 ? `<span class="cab-mic"><i></i></span>` : ""}</span>`).join("")}</div>`;
  return `<div class="cab-visual${on ? "" : " off"}${count ? "" : " plain"}" aria-hidden="true">${body}</div>`;
}

/** Moves the drawn mic: position goes from the center to the edge of the cone, distance makes it smaller. */
function placeMic(sec) {
  const mic = $(".cab-mic", sec);
  if (!mic) return;
  const m = rig.state.mic;
  mic.style.setProperty("--x", `${(m.position * 42).toFixed(1)}%`);
  mic.style.setProperty("--s", (1.15 - m.distance * 0.6).toFixed(2));
}

// ------------------------------------------------------------------ how it works, clipping and the tone stack
function openHow(e) {
  const dlg = $("#fxDialog", root), name = t(`rig.fx_${e.type}`);
  dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("rig.how_title", { name }))}</h2>
      <button class="btn small ghost" value="close" aria-label="${esc(t("rig.close"))}">✕</button></form>
    <p>${esc(t(`rig.how_${e.type}`))}</p>
    ${isDrive(e.type) ? `<h3>${esc(t("rig.clip_title"))}</h3><div class="clip-box">${clipPlot(e.type, e.params)}</div>
      <h3>${esc(t("rig.clip_compare"))}</h3><div class="cp-row">${comparePlots()}</div>` : ""}`;
  dlg.showModal();
}

function drawStack(sec) {
  const box = $("#stackCurve", sec);
  if (box) box.innerHTML = stackCurve(rig.state.amp.type, rig.state.amp.params);
}

