// Layered recordings: over a song, a chart's band or the click, one track of yours after another; each with its volume,
// and all of it as a WAV.
import { t, tc } from "../lib/i18n.js";
import { $, $$, api, audioCtx, esc, once } from "../lib/ui.js";
import { Mixer, record } from "../lib/layers.js";
import { keepAwake } from "../lib/awake.js";

let mixer = null, rec = null, raf = 0, visit = 0;
export function stopLayers() {
  visit++;
  if (rec && rec.stop) rec.stop();                          // still opening the input: it closes when it opens
  if (mixer) mixer.stop();
  rec = mixer = null;
  clearInterval(raf);
  keepAwake("layers", false);
}
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const baseName = b => b.kind === "click" ? t("layers.b_click") : b.kind === "chart" ? `${t("layers.b_chart")}: ${tc(`charts.${b.id}.title`, b.id)}` : `${t(`layers.b_${b.kind}`)}: ${b.id.replace(/\.[^.]+$/, "")}`;

export async function layers(box, params) {
  return params.id ? project(box, params.id) : list(box);
}

async function list(box) {
  const [all, songs, charts] = await Promise.all([api("/api/layers"), api("/api/songs").catch(() => []), api("/api/charts").catch(() => [])]);
  const opt = (v, label) => `<option value="${esc(v)}">${esc(label)}</option>`;
  const draw = items => {
    box.innerHTML = `<div class="panel"><h2>${esc(t("layers.new"))}</h2><p class="muted">${esc(t("layers.intro"))}</p>
        <form id="lyNew" class="row left wrap" novalidate><label class="field-inline small">${esc(t("riff.name"))} <input type="text" id="lyName" maxlength="60" aria-describedby="lyErr"></label>
          <label class="field-inline small">${esc(t("layers.over"))} <select id="lyBase">${opt("click:", t("layers.b_click"))}
            ${songs.length ? `<optgroup label="${esc(t("nav.library"))}">${songs.map(s => opt(`song:${s.name}`, s.title || s.name)).join("")}</optgroup>` : ""}
            <optgroup label="${esc(t("nav.charts"))}">${charts.filter(c => !c.error).map(c => opt(`chart:${c.id}`, tc(`charts.${c.id}.title`, c.title))).join("")}</optgroup></select></label>
          <span id="lyMore" class="row left wrap"></span><button class="btn primary" type="submit">${esc(t("layers.create"))}</button></form>
        <p class="field-error" id="lyErr" role="alert" hidden></p></div>
      ${items.length ? `<div class="panel weak-facts"><h2>${esc(t("layers.yours"))}</h2><ul>${items.map(p => `<li data-id="${p.id}"><span><b>${esc(p.name)}</b>
        <small class="muted">· ${esc(baseName(p.base))} · ${esc(t("layers.count", { count: p.tracks.length }))}</small></span>
        <span class="row left"><a class="btn small primary" href="#/tools?tab=layers&id=${p.id}">${esc(t("layers.open"))}</a><button class="btn small ghost" data-del>${esc(t("library.delete"))}</button></span></li>`).join("")}</ul></div>` : ""}`;
    const base = $("#lyBase", box), more = $("#lyMore", box), err = $("#lyErr", box);
    const options = async () => {
      const [kind, ...rest] = base.value.split(":"), id = rest.join(":");
      more.innerHTML = kind === "click" ? `<label class="field-inline small">BPM <input type="number" id="lyBpm" min="30" max="300" value="90"></label>
          <label class="field-inline small">${esc(t("riff.per_bar"))} <select id="lyBar">${[2, 3, 4, 5, 6, 7].map(n => `<option${n === 4 ? " selected" : ""}>${n}</option>`).join("")}</select></label>`
        : kind === "chart" ? `<label class="field-inline small">${esc(t("layers.times"))} <select id="lyTimes">${[1, 2, 3, 4, 6, 8].map(n => `<option${n === 2 ? " selected" : ""}>${n}</option>`).join("")}</select></label>` : "";
      if (kind !== "song") return;
      const r = await api(`/api/songs/${encodeURIComponent(id)}/recording`).catch(() => null);
      if (base.value === `song:${id}` && r && r.ready && !r.own) more.innerHTML = `<label class="check small"><input type="checkbox" id="lyRec"> ${esc(t("layers.use_recording"))}</label>`;
    };
    base.onchange = options;
    options();
    $("#lyNew", box).onsubmit = once(async () => {
      const [kind, ...rest] = base.value.split(":"), id = rest.join(":"), title = base.selectedOptions[0].textContent;
      try {
        const facts = kind === "song" ? await api(`/api/songs/${encodeURIComponent(id)}/facts`).catch(() => ({})) : {};
        const p = await api("/api/layers", { json: { name: $("#lyName", box).value.trim() || title, base: { kind: $("#lyRec", box)?.checked ? "recording" : kind, id, times: +$("#lyTimes", box)?.value || null },
          bpm: kind === "click" ? +$("#lyBpm", box).value : facts.bpm || null, beats_per_bar: +$("#lyBar", box)?.value || parseInt(facts.time) || 4 } });
        if (box.isConnected) location.hash = `#/tools?tab=layers&id=${p.id}`;
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    });
    $$("[data-del]", box).forEach(b => b.onclick = () => sure(b, t("layers.delete_ask"), async () => draw(await api(`/api/layers/${b.closest("li").dataset.id}`, { method: "DELETE" }))));
  };
  draw(all);
}

/** Asks in place, where the button was. */
function sure(b, question, yes) {
  const row = document.createElement("span");
  row.className = "row left";
  row.innerHTML = `<span class="small">${esc(question)}</span><button class="btn small danger" data-yes>${esc(t("library.delete_yes"))}</button><button class="btn small" data-no>${esc(t("library.delete_no"))}</button><span class="field-error" role="alert"></span>`;
  b.replaceWith(row);
  $("[data-no]", row).focus();
  $("[data-no]", row).onclick = () => { row.replaceWith(b); b.focus(); };
  $("[data-yes]", row).onclick = async () => { try { await yes(); } catch (e) { $(".field-error", row).textContent = e.message; } };
}

async function project(box, id) {
  const my = visit, left = () => my !== visit;
  let p = await api(`/api/layers/${encodeURIComponent(id)}`), loading = true, error = "";
  if (left()) return;
  const m = mixer = new Mixer(p), url = `/api/layers/${p.id}`;
  box.innerHTML = `<div class="panel" id="lyDesk"><div class="row-between"><h2>${esc(p.name)}</h2><a class="btn small" href="#/tools?tab=layers">${esc(t("layers.all"))}</a></div>
      <div class="row left wrap"><button class="btn primary" id="lyPlay" disabled>▶ ${esc(t("layers.play"))}</button>
        <button class="btn danger" id="lyRecord" data-pedal="toggle" disabled>● ${esc(t("layers.record"))}</button>
        <input type="range" id="lyPos" min="0" max="1" step="0.1" value="0" aria-label="${esc(t("layers.position"))}"><span class="mono" id="lyTime">0:00</span></div>
      <div class="row left wrap"><label class="check small"><input type="checkbox" id="lyCount" checked> ${esc(t("layers.count_in"))}</label>
        <label class="check small"><input type="checkbox" id="lyRig"> ${esc(t("layers.with_rig"))}</label></div>
      <p class="muted small">${esc(t("layers.headphones"))}</p>
      <p class="ex-msg muted" id="lyMsg" aria-live="polite">${esc(t("layers.loading"))}</p></div>
    <div class="panel" id="lyTracks"></div>
    <div class="row left wrap"><button class="btn" id="lyWav" disabled>${esc(t("layers.wav"))}</button><span class="small" id="lyFile" role="status"></span></div>`;
  const msg = $("#lyMsg", box), play = $("#lyPlay", box), recBtn = $("#lyRecord", box), pos = $("#lyPos", box), time = $("#lyTime", box), wav = $("#lyWav", box);
  const say = (text, cls = "muted") => { msg.className = `ex-msg ${cls}`; msg.textContent = text; };
  const where = s => { pos.max = Math.max(1, m.length); if (document.activeElement !== pos || m.playing || rec) pos.value = s; time.textContent = `${clock(s)} / ${clock(m.length)}`; };
  const buttons = () => {
    play.textContent = m.playing ? `■ ${t("layers.stop")}` : `▶ ${t("layers.play")}`;
    recBtn.textContent = rec ? `■ ${t("layers.stop")}` : `● ${t("layers.record")}`;
    play.disabled = loading || !!rec;
    recBtn.disabled = loading || p.tracks.length >= 8 && !rec;
    pos.disabled = !!rec;
    wav.disabled = loading || !!rec || !p.tracks.length;
  };
  const put = async body => { try { p = m.p = await api(url, { method: "PUT", json: body }); } catch (e) { say(e.message, "err"); } };
  const row = (key, x, name) => `<div class="ly-row" data-key="${key}">
      ${key === "base" ? `<b>${esc(name)}</b>` : `<input type="text" data-name maxlength="60" value="${esc(x.name)}" aria-label="${esc(t("layers.track_name"))}">`}
      <label class="field-inline small">${esc(t("layers.volume"))} <input type="range" data-gain min="-40" max="12" step="1" value="${x.gain}" aria-label="${esc(t("layers.volume_of", { name }))}"><span class="mono" data-db>${x.gain > 0 ? "+" : ""}${Math.round(x.gain)} dB</span></label>
      <label class="check small"><input type="checkbox" data-mute${x.mute ? " checked" : ""}> ${esc(t("layers.mute"))}</label>
      ${key === "base" ? "" : `<label class="field-inline small" title="${esc(t("layers.nudge_hint"))}">${esc(t("layers.nudge"))} <input type="number" data-nudge min="-500" max="500" step="5" value="${x.nudge_ms}"> ms</label>
        <button class="btn small ghost" data-remove>${esc(t("library.delete"))}</button>`}</div>`;
  const tracks = () => {
    $("#lyTracks", box).innerHTML = `<h2>${esc(t("layers.tracks"))}</h2>${row("base", p.base, baseName(p.base))}${p.tracks.map(x => row(x.id, x, x.name)).join("")}
      ${p.tracks.length ? "" : `<p class="muted small">${esc(t("layers.no_tracks"))}</p>`}`;
    $$(".ly-row", box).forEach(r => {
      const key = r.dataset.key, one = () => key === "base" ? p.base : p.tracks.find(x => x.id === key);
      const send = o => put(key === "base" ? { base: o } : { track: key, ...o });
      const gain = $("[data-gain]", r), nudge = $("[data-nudge]", r), name = $("[data-name]", r), del = $("[data-remove]", r);
      gain.oninput = () => { one().gain = +gain.value; $("[data-db]", r).textContent = `${gain.value > 0 ? "+" : ""}${gain.value} dB`; m.level(key, one()); };
      gain.onchange = () => send({ gain: +gain.value });
      $("[data-mute]", r).onchange = e => { one().mute = e.target.checked; m.level(key, one()); send({ mute: e.target.checked }); };
      if (nudge) nudge.onchange = async () => { await send({ nudge_ms: +nudge.value || 0 }); nudge.value = one().nudge_ms; if (m.playing) { m.stop(); m.play(audioCtx(), buttons); } };
      if (name) name.onchange = () => send({ name: name.value });
      if (del) del.onclick = () => sure(del, t("layers.delete_ask"), async () => { m.stop(); p = m.p = await api(`${url}/tracks/${key}`, { method: "DELETE" }); m.tracks.delete(key); tracks(); buttons(); });
    });
  };
  const load = async () => {
    loading = true; buttons();
    try { await m.load(); error = ""; } catch (e) { error = e.message; }
    if (left()) return;
    loading = !!error;
    say(error, error ? "err" : "muted");
    buttons(); where(m.time);
  };
  play.onclick = () => { if (m.playing) m.stop(); else { say(""); m.play(audioCtx(), buttons); } buttons(); };
  pos.oninput = () => { const on = !!m.playing; m.stop(); m.at = +pos.value; if (on) m.play(audioCtx(), buttons); where(m.at); };
  recBtn.onclick = async () => {
    if (rec) { if (rec.stop) rec.stop(); return; }
    rec = {};                                               // from now, a second press stops it
    buttons();
    $("#lyFile", box).textContent = "";
    say(t("layers.opening"));
    keepAwake("layers", true);
    let clipped = false;
    try {
      const r = await record(m, { countIn: $("#lyCount", box).checked, withRig: $("#lyRig", box).checked }, s => {
        if (left()) return;
        clipped ||= s.peak >= 0.99;
        if (s.countdown) say(t("lesson.count_in", { n: s.countdown }));
        else { say(`● ${t("layers.recording", { time: clock(s.seconds) })}${clipped ? ` · ${t("layers.clipped")}` : ""}`, clipped ? "err" : "ok"); where(s.time); }
      });
      if (left()) r.stop();
      else { rec = r; buttons(); }
      const got = await r.done;
      if (!got) say(t("layers.too_short"));
      else {
        say(t("layers.saving"));
        const fd = new FormData();
        fd.append("file", got.wav, "layer.wav");
        for (const [k, v] of Object.entries({ name: t("layers.track_n", { n: p.tracks.length + 1 }), at: got.at, latency_ms: got.latency_ms, input_name: got.input_name })) fd.append(k, v);
        p = m.p = await api(`${url}/tracks`, { method: "POST", body: fd });
        if (!left()) { m.at = got.at; tracks(); await load(); if (!error) say(`✓ ${t("layers.saved")}`, "ok"); }
      }
    } catch (e) { if (!left()) say(e.message, "err"); }
    if (left()) return;                                       // stopLayers let everything go
    rec = null;
    keepAwake("layers", false);
    buttons();
  };
  let made = null;
  wav.onclick = async () => {
    const out = $("#lyFile", box);
    wav.disabled = true;
    out.textContent = t("mix.making");
    try {
      if (made) URL.revokeObjectURL(made);
      made = URL.createObjectURL(await m.file());
      out.innerHTML = `✓ <a href="${made}" download="${esc(p.name)}.wav">${esc(t("mix.download"))}</a>`;
      $("a", out).focus();
    } catch (e) { out.textContent = e.message; }
    buttons();
  };
  raf = setInterval(() => { if (m.playing) where(m.time); }, 100);
  tracks();
  buttons();
  await load();
}
