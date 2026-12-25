// Chart editor (plain-text format) with a live preview.
import { errorText, t, tc } from "../lib/i18n.js";
import { $, $$, api, esc, once, toast } from "../lib/ui.js";
import { barsHtml, strumHtml } from "./charts.js";
import { renderSections } from "../lib/sections.js";
import { goalPanel } from "../lib/goal.js";
import { chipsHtml } from "../lib/chips.js";

const TEMPLATE = `title: My chart
bpm: 80
time: 4/4
strum: D.DU.UDU
note: A tip for yourself.

[Verse]
G | D | Em | C
G | D | C G | D
`;

/** Sets (or adds) a header line in the chart text: `strum: …`, `time: …`. */
function setHeader(text, key, value) {
  const re = new RegExp(`^${key}\\s*:.*$`, "m");
  return re.test(text) ? text.replace(re, `${key}: ${value}`) : `${key}: ${value}\n${text}`;
}

export async function mount(el, { segs, params = {} }) {
  const id = segs[0] && segs[0] !== "new" ? decodeURIComponent(segs[0]) : null;
  let text = TEMPLATE, mine = false;
  if (id) {
    const c = await api(`/api/charts/${encodeURIComponent(id)}`);
    text = c.text; mine = c.mine;
  } else if (params.draft) {                         // a draft made elsewhere (a chart from a recording)
    try { text = sessionStorage.getItem("guitarr.chart.draft") || text; sessionStorage.removeItem("guitarr.chart.draft"); } catch { /* private window */ }
  } else if (params.strum) {                         // "use in a chart" from the strumming library
    text = setHeader(setHeader(text, "strum", params.strum), "time", params.time || "4/4");
  }
  let patterns = [];
  try { patterns = (await api("/api/strums")).patterns; } catch { /* the editor works without it */ }
  el.innerHTML = `
    <div class="gl-head"><h1>${esc(t(id ? (mine ? "chart.edit_title" : "chart.duplicate_title") : "chart.new_title"))}</h1>
      <p class="muted">${t("chart.help_html")}</p></div>
    <div class="editor">
      <div class="panel">
        ${patterns.length ? `<label class="field-inline small strum-pick">${esc(t("strum.insert"))}
          <select id="strumPick"><option value="">—</option>${patterns.map(p => `<option value="${esc(p.id)}">${esc(tc(`strums.${p.id}.name`, p.name))} · ${esc(p.time)}</option>`).join("")}</select></label>` : ""}
        <details class="paste-sheet" id="pasteBox"><summary>${esc(t("chart.paste_title"))}</summary>
          <p class="muted small">${esc(t("chart.paste_hint"))}</p>
          <textarea id="sheet" rows="8" spellcheck="false" aria-label="${esc(t("chart.paste_title"))}" placeholder="${esc(t("chart.paste_placeholder"))}"></textarea>
          <p class="field-error" id="sheetErr" hidden></p>
          <button class="btn small" id="sheetGo" type="button">${esc(t("chart.paste_convert"))}</button></details>
        <details class="paste-sheet" id="recBox"><summary>${esc(t("chart.rec_title"))}</summary>
          <p class="muted small">${esc(t("chart.rec_hint"))}</p>
          <input type="file" id="recFile" accept="audio/*" aria-describedby="recMsg">
          <p class="small" id="recMsg" aria-live="polite"></p></details>
        <textarea id="txt" spellcheck="false" rows="18" aria-label="${esc(t("chart.text_label"))}">${esc(text)}</textarea>
        <details class="paste-sheet" id="keyBox"${params.key ? " open" : ""}><summary>${esc(t("chart.key_title"))}</summary>
          <div class="row left wrap"><button class="btn small" type="button" data-semi="-1">${esc(t("chart.key_down"))}</button>
            <button class="btn small" type="button" data-semi="1">${esc(t("chart.key_up"))}</button><span class="small muted" id="keyMoved" role="status"></span></div>
          <p class="muted small">${esc(t("chart.capo_hint"))}</p><button class="btn small" type="button" id="capoGo">${esc(t("chart.capo_find"))}</button>
          <ul class="capo-list" id="capoList"></ul><p class="field-error" id="keyErr" hidden></p></details>
        <div class="row" style="margin-top:12px">
          <button class="btn primary" id="save">${esc(t("common.save"))}</button>
          ${mine ? `<button class="btn" id="del">${esc(t("chart.delete"))}</button>` : ""}
          <a class="btn" href="#/charts">${esc(t("common.back"))}</a>
        </div>
        <details class="muted small" style="margin-top:12px"><summary>${esc(t("chart.headers"))}</summary>
          <p>${t("chart.headers_html")}</p></details>
      </div>
      <div class="panel" id="preview"></div>
    </div>
    ${id ? `<section class="panel sec-progress" id="secProgress" aria-labelledby="secTitle"></section>
    <section class="panel" id="chartGoal" aria-labelledby="goalTitle"></section>` : ""}`;
  if (id) renderSections($("#secProgress", el), { base: `/api/charts/${encodeURIComponent(id)}`, practice: `#/practice?chart=${encodeURIComponent(id)}`, queue: `chart:${id}` });
  if (id) goalPanel($("#chartGoal", el), { chart: id });
  const txt = $("#txt", el), pv = $("#preview", el);
  let timer;
  const pickS = $("#strumPick", el);
  if (pickS) pickS.onchange = () => {
    const p = patterns.find(x => x.id === pickS.value);
    if (!p) return;
    txt.value = setHeader(setHeader(txt.value, "strum", p.strum), "time", p.time);
    pickS.value = "";
    validate();
  };
  let asked = 0;
  const validate = async () => {
    const my = ++asked;
    let r;
    try { r = await api("/api/charts/validate", { json: { text: txt.value } }); } catch (e) { r = { detail: { message: e.message } }; }
    if (my !== asked) return r;                    // you typed more: the newer answer is shown
    if (!r.chart) { pv.innerHTML = `<p class="err">⚠️ ${esc(errorText(r.detail))}</p>`; return r; }
    const c = r.chart;
    pv.innerHTML = `<h2>${esc(c.title)}</h2>${chipsHtml({ tuning: c.tuning, bpm: c.bpm, time: `${c.beats_per_bar}/4`, capo: c.capo, swing: c.swing })}
      ${r.unknown && r.unknown.length ? `<p class="err">⚠️ ${t("chart.unknown_html", { chords: esc(r.unknown.join(", ")), interpolation: { escapeValue: false } })}</p>` : ""}
      ${strumHtml(c.strum, c.beats_per_bar)}${barsHtml(c)}`;
    return r;
  };
  txt.oninput = () => { clearTimeout(timer); timer = setTimeout(validate, 300); };
  $("#recFile", el).onchange = async ev => {
    const f = ev.target.files[0], msg = $("#recMsg", el);
    if (!f) return;
    msg.className = "small muted"; msg.textContent = t("chart.rec_working");
    const fd = new FormData();
    fd.append("file", f);
    try {
      const r = await api("/api/charts/from-audio", { method: "POST", body: fd });
      txt.value = r.text;
      msg.className = "small"; msg.textContent = t("chart.rec_done", { bars: r.bars, bpm: r.bpm });
      validate();
    } catch (e) { msg.className = "small field-error"; msg.textContent = e.message; }
  };
  $("#sheetGo", el).onclick = async () => {
    const err = $("#sheetErr", el);
    try {
      const r = await api("/api/charts/import-text", { json: { text: $("#sheet", el).value } });
      if (r.error) { err.textContent = t("chart.paste_none"); err.hidden = false; return; }
      txt.value = r.text; err.hidden = true;
      $("#pasteBox", el).open = false;
      toast(t("chart.paste_done", { count: r.bars }), true);
      validate();
    } catch (e) { err.textContent = e.message; err.hidden = false; }
  };
  // another key, or the same one with a capo and easier chords
  let moved = 0, turn = Promise.resolve();                    // two quick clicks move it twice, one after the other
  const keyErr = $("#keyErr", el), keyFail = e => { keyErr.textContent = e.message; keyErr.hidden = false; };
  $$("[data-semi]", el).forEach(b => b.onclick = () => turn = turn.then(async () => {
    try {
      txt.value = (await api("/api/charts/transpose", { json: { text: txt.value, semitones: +b.dataset.semi } })).text;
      moved += +b.dataset.semi;
      keyErr.hidden = true;
      $("#capoList", el).innerHTML = "";
      $("#keyMoved", el).textContent = moved ? t("chart.key_moved", { n: `${moved > 0 ? "+" : ""}${moved}` }) : t("chart.key_same");
      validate();
    } catch (e) { keyFail(e); }
  }));
  const findCapo = async () => {
    try {
      const rows = await api("/api/charts/capo", { json: { text: txt.value } });
      keyErr.hidden = true;
      $("#capoList", el).innerHTML = (rows.length === 1 ? `<li class="small">${esc(t("chart.capo_best"))}</li>` : "") + rows.map((r, i) => `<li><span><b>${esc(r.capo ? t("charts.capo", { n: r.capo }) : t("chart.capo_none"))}</b>
        · ${esc(r.chords.join(" "))} <small class="muted">· ${esc(t("chart.capo_barres", { count: r.barres }))}</small></span>
        ${r.current ? `<small class="muted">${esc(t("chart.capo_now"))}</small>` : `<button class="btn small" type="button" data-capo="${i}">${esc(t("chart.capo_use"))}</button>`}</li>`).join("");
      $$("[data-capo]", el).forEach(b => b.onclick = () => { txt.value = rows[+b.dataset.capo].text; validate(); findCapo(); });
    } catch (e) { keyFail(e); }
  };
  $("#capoGo", el).onclick = findCapo;
  if (params.key) findCapo();
  validate();
  $("#save", el).onclick = once(async () => {
    try {
      const r = await api("/api/charts", { json: { text: txt.value, id: mine ? id : null } });
      toast(t("chart.saved", { title: r.title }), true);
      if (el.isConnected) location.hash = "#/charts";
    } catch (e) { toast(e.message); }
  });
  const del = $("#del", el);
  if (del) del.onclick = async () => {
    if (!del.dataset.sure) {  // second click to confirm (no browser dialogs)
      del.dataset.sure = "1";
      del.textContent = t("chart.confirm_delete");
      setTimeout(() => { delete del.dataset.sure; del.textContent = t("chart.delete"); }, 4000);
      return;
    }
    try {
      await api(`/api/charts/${encodeURIComponent(id)}`, { method: "DELETE" });
      toast(t("chart.deleted_trash"), true);
      location.hash = "#/charts";
    } catch (e) { toast(e.message); }
  };
}
