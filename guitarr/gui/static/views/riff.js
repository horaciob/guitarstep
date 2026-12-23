// Play something and have it written: record it, see its notation and tab, fix the tempo and the bar line, and keep it as a
// song (then the tab editor, the notation and the files are the same as for any other).
import { msgText, t } from "../lib/i18n.js";
import { $, $$, api, esc, pluck } from "../lib/ui.js";
import { listen } from "../lib/listen.js";
import { tabHtml } from "./sheet.js";

let task = null, gone = false, timers = [];
export function stopRiff() { gone = true; if (task) task.stop(); task = null; quiet(); }
const quiet = () => { timers.forEach(clearTimeout); timers = []; };
const TIMES = [["½", 0.5], ["⅔", 2 / 3], ["1½", 1.5], ["2", 2]];

export async function riff(box, params = {}) {
  gone = false;
  const takes = await api("/api/takes").catch(() => []);
  box.innerHTML = `<div class="panel"><p class="muted">${esc(t("riff.intro"))}</p>
      <div class="row center wrap"><label class="check small"><input type="checkbox" id="rfClick" checked> ${esc(t("riff.click"))}</label>
        <label class="field-inline small">BPM <input type="number" id="rfBpm" min="30" max="300" value="90"></label>
        <label class="field-inline small">${esc(t("riff.per_bar"))} <select id="rfBar">${[2, 3, 4, 5, 6, 7].map(n => `<option${n === 4 ? " selected" : ""}>${n}</option>`).join("")}</select></label></div>
      <p class="muted small center" id="rfHint"></p>
      <div class="row center wrap"><button class="btn primary xl" id="rfGo">${esc(t("lesson.listen"))}</button></div>
      <p class="ex-msg muted center" id="rfMsg" aria-live="polite"></p>
      ${takes.length ? `<label class="field-inline small">${esc(t("riff.from_take"))} <select id="rfTake"><option value="">—</option>${takes.slice(0, 40).map(x =>
        `<option value="${esc(x.name)}">${esc(new Date(x.mtime * 1000).toLocaleString())} · ${esc(x.name)}</option>`).join("")}</select></label>` : ""}</div>
    <div id="rfOut"></div>`;
  const msg = $("#rfMsg", box), go = $("#rfGo", box), out = $("#rfOut", box), withClick = $("#rfClick", box);
  const say = (text, cls = "muted") => { msg.className = `ex-msg ${cls} center`; msg.textContent = text; };
  const hint = () => { $("#rfHint", box).textContent = t(withClick.checked ? "riff.click_hint" : "riff.free_hint"); $("#rfBpm", box).disabled = !withClick.checked; };
  withClick.onchange = hint;
  hint();
  let asked = 0;
  go.onclick = async () => {
    if (task) { task.stop(); return; }
    quiet();
    out.innerHTML = "";
    go.textContent = t("riff.finish");
    say(t("lesson.wait_count_in"));
    let wrote = null;
    task = listen({ riff: { bpm: +$("#rfBpm", box).value, beats_per_bar: +$("#rfBar", box).value }, click: withClick.checked }, {
      onState: s => { if (s.countdown) say(t("lesson.count_in", { n: s.countdown })); else if (!s.last) say(t("riff.play")); },
      onMessage: m => say(msgText(m), "ok"),
    });
    try {
      const rep = await task.done;
      if (!rep.summary.judged || !rep.take) say(t("lesson.not_played"));
      else wrote = rep.take.split("/").pop();
    } catch (e) { say(e.message, "err"); }
    task = null;
    go.textContent = t("lesson.listen");
    if (wrote && !gone) written(wrote);
  };
  const pick = $("#rfTake", box);
  if (pick) pick.onchange = () => { if (pick.value && !task) written(pick.value); };
  async function written(take, opts = {}, keep = null) {
    const my = ++asked;
    quiet();
    say(t("riff.writing"));
    let r;
    const how = { take, beats_per_bar: +$("#rfBar", box).value, ...opts };
    try { r = await api("/api/riff", { json: how }); } catch (e) { if (my === asked) say(e.message, "err"); return; }
    if (gone || my !== asked) return;
    say("");
    const again = (o, focus) => written(take, { ...opts, ...o }, focus), title = $("#rfTitle", box)?.value || "";
    const firsts = [...Array(2 * r.beats_per_bar)].map((_, i) => 1 + i / 2);
    out.innerHTML = `<section class="panel"><div class="row-between"><h2>${esc(t("riff.title"))}</h2><button class="btn" id="rfHear">♪ ${esc(t("riff.hear"))}</button></div>
        <p class="small muted">${esc(t(`riff.how_${r.how}`, { bpm: Math.round(r.bpm), count: r.notes }))}</p>
        <div id="rfSheet" tabindex="0">${tabHtml(r.lane, r.score, "both")}</div>
        ${r.how === "click" ? "" : `<div class="row left wrap riff-fix"><label class="field-inline small">BPM <input type="number" id="rfFix" min="30" max="300" value="${Math.round(r.bpm)}"></label>
          <span class="small">${esc(t("riff.other_tempo"))}</span>${TIMES.map(([n, k]) => [n, Math.round(r.bpm * k)]).filter(([, b]) => b >= 30 && b <= 300).map(([n, b]) =>
            `<button class="btn small" data-bpm="${b}">×${n} · ${b}</button>`).join("")}
          <label class="field-inline small">${esc(t("riff.first"))} <select id="rfFirst">${firsts.map(f => `<option value="${f}"${Math.abs(f - r.first_beat) < .01 ? " selected" : ""}>${String(f).replace(".5", "½")}</option>`).join("")}</select></label>
          <label class="field-inline small">${esc(t("riff.per_bar"))} <select id="rfPer">${[2, 3, 4, 5, 6, 7].map(n => `<option${n === r.beats_per_bar ? " selected" : ""}>${n}</option>`).join("")}</select></label></div>`}
        <form class="row left wrap" id="rfSave" novalidate><label class="field-inline">${esc(t("riff.name"))} <input type="text" id="rfTitle" maxlength="80" value="${esc(title)}" aria-describedby="rfErr"></label>
          <button class="btn primary" type="submit">${esc(t("riff.save"))}</button></form>
        <p class="field-error" id="rfErr" role="alert" hidden></p><p class="muted small">${esc(t("riff.save_hint"))}</p></section>`;
    if (keep) $(keep, out)?.focus();
    const on = (id, f) => { const e = $(id, out); if (e) e.onchange = f; };
    on("#rfFix", e => again({ bpm: +e.target.value }, "#rfFix"));
    on("#rfFirst", e => again({ first_beat: +e.target.value }, "#rfFirst"));
    on("#rfPer", e => again({ beats_per_bar: +e.target.value, first_beat: 1 }, "#rfPer"));
    $$("[data-bpm]", out).forEach(b => b.onclick = () => again({ bpm: +b.dataset.bpm }, "#rfFix"));
    const hear = $("#rfHear", out);
    hear.onclick = () => {
      if (timers.length) { quiet(); hear.textContent = `♪ ${t("riff.hear")}`; return; }
      hear.textContent = t("lesson.stop");
      const s0 = r.lane.notes[0].s, end = Math.max(...r.lane.notes.map(n => n.e)) - s0;
      r.lane.notes.forEach(n => timers.push(setTimeout(() => pluck(n.p, 0, 0.35), 1000 * (n.s - s0))));     // by timers, so it can be stopped
      timers.push(setTimeout(() => { timers = []; hear.textContent = `♪ ${t("riff.hear")}`; }, 1000 * end + 300));
    };
    $("#rfSave", out).onsubmit = async ev => {
      ev.preventDefault();
      const err = $("#rfErr", out);
      try {
        const { name } = await api("/api/riff/save", { json: { ...how, title: $("#rfTitle", out).value } }), song = encodeURIComponent(name);
        err.hidden = true;
        window.dispatchEvent(new CustomEvent("guitarr:songs"));
        ev.target.outerHTML = `<div class="row left wrap" id="rfSaved"><b>✓ ${esc(t("riff.saved"))}</b><a class="btn small primary" href="#/practice?song=${song}">${esc(t("riff.practice"))}</a>
          <a class="btn small" href="#/song/${song}">${esc(t("riff.page"))}</a><a class="btn small" href="/api/songs/${song}/part.mid" download>MIDI</a>
          <a class="btn small" href="/api/songs/${song}/score.musicxml" download>MusicXML</a></div>`;
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    };
  }
  if (params.take) written(params.take);
}
