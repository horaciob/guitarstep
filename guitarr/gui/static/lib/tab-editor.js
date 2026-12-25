// Correcting the tab of a song: another place on the neck for a note, another note, earlier or later, add or remove,
// and the beat of a recording. The server keeps the corrections; the file never changes.
import { t } from "./i18n.js";
import { $, $$, api, esc, noteName } from "./ui.js";

/** o: { song, track, event() → the note or chord picked on the tab, tuning() , step(±1), changed() → draws the tab again, close() } */
export async function openTabEditor(box, o) {
  const url = `/api/songs/${encodeURIComponent(o.song)}/edits`;
  let info, error = "", resetting = false;
  const load = async () => { info = await api(url + (o.track ? `?track=${encodeURIComponent(o.track)}` : "")); };
  const send = async body => {
    error = "";
    try { await api(url, { json: { ...body, track: o.track } }); await o.changed(); await load(); }
    catch (e) {
      error = e.message;
      const p = $(".te-err", box);
      if (!resetting && p) { p.textContent = error; p.hidden = false; return; }          // what you typed stays
    }
    resetting = false;
    draw();
  };
  const places = tb => {                                    // where else that same note can be played
    const tuning = o.tuning(), pitch = tuning[tb[0] - 1] + tb[1];
    return (tb[2] || []).includes("harm") ? [] : tuning.map((open, k) => [k + 1, pitch - open]).filter(([s, f]) => f >= 0 && f <= 24 && s !== tb[0]);
  };
  function draw() {
    const wasOpen = c => $(c, box)?.open ? " open" : "";
    const e = o.event(), strings = o.tuning().length, keep = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    const num = (name, label, value, attrs) => `<label class="field"><span>${esc(label)}</span><input type="number" name="${name}" value="${value}" ${attrs}></label>`;
    box.innerHTML = `<div class="row-between"><h2>${esc(t("tabedit.title"))}</h2><button type="button" class="btn small primary" data-k="close">${esc(t("tabedit.done"))}</button></div>
      <p class="muted small">${esc(t("tabedit.hint"))}</p>
      <div class="row left"><button type="button" class="btn small" data-k="prev">◀ ${esc(t("tabedit.prev"))}</button><button type="button" class="btn small" data-k="next">${esc(t("tabedit.next"))} ▶</button>
        <b>${e ? esc(e.label) : "—"}</b></div>
      ${e ? e.ids.map((id, j) => id ? `<fieldset class="te-note" data-j="${j}"><legend>${esc(noteName(e.pitches[j]))} · ${esc(e.tab[j][0] ? t("practice.string_fret", { s: e.tab[j][0], f: e.tab[j][1] }) : "—")}</legend>
        ${e.tab[j][0] && places(e.tab[j]).length ? `<div class="row left wrap"><span class="small">${esc(t("tabedit.elsewhere"))}</span>${places(e.tab[j]).map(([s, f]) =>
          `<button type="button" class="btn small" data-k="p${j}-${s}" data-s="${s}" data-f="${f}">${esc(t("practice.string_fret", { s, f }))}</button>`).join("")}</div>` : ""}
        <div class="row left wrap"><button type="button" class="btn small" data-k="e${j}" data-beats="-0.25">◀ ${esc(t("tabedit.earlier"))}</button>
          <button type="button" class="btn small" data-k="l${j}" data-beats="0.25">${esc(t("tabedit.later"))} ▶</button>
          <button type="button" class="btn small" data-k="r${j}" data-remove>${esc(t("tabedit.remove"))}</button></div>
        <form class="row left wrap te-other"><span class="small">${esc(t("tabedit.other"))}</span>
          <label class="field-inline small">${esc(t("tabedit.string"))} <input type="number" name="string" min="1" max="${strings}" value="${e.tab[j][0] || 1}"></label>
          <label class="field-inline small">${esc(t("tabedit.fret"))} <input type="number" name="fret" min="0" max="24" value="${e.tab[j][1] ?? 0}"></label>
          <button class="btn small">${esc(t("tabedit.change"))}</button></form></fieldset>` : "").join("") : ""}
      <p class="field-error te-err" role="alert"${error ? "" : " hidden"}>${esc(error)}</p>
      <details class="te-add"${wasOpen(".te-add")}><summary>${esc(t("tabedit.add"))}</summary><form class="row left wrap">
        ${num("bar", t("tabedit.bar"), e ? o.where(e.time)[0] : 1, 'min="1"')}${num("beat", t("tabedit.beat"), e ? o.where(e.time)[1] : 1, 'min="1" step="0.25"')}
        ${num("string", t("tabedit.string"), 1, `min="1" max="${strings}"`)}${num("fret", t("tabedit.fret"), 0, 'min="0" max="24"')}
        ${num("length", t("tabedit.length"), 1, 'min="0.25" step="0.25"')}<button class="btn small">${esc(t("tabedit.add_it"))}</button></form></details>
      ${info.audio ? `<details class="te-grid"${wasOpen(".te-grid")}><summary>${esc(t("tabedit.grid"))}</summary><p class="muted small">${esc(t("tabedit.grid_hint"))}</p><form class="row left wrap">
        ${num("bpm", "BPM", info.now.bpm, 'min="20" max="400" step="0.1"')}${num("first_beat", t("tabedit.first_beat"), info.now.first_beat, 'min="0" step="0.01"')}
        ${num("beats_per_bar", t("tabedit.per_bar"), info.now.beats_per_bar, 'min="1" max="16"')}<button class="btn small">${esc(t("tabedit.change"))}</button>
        ${info.grid ? `<button type="button" class="btn small ghost" data-k="gridoff">${esc(t("tabedit.grid_auto"))}</button>` : ""}</form></details>` : ""}
      ${info.count || info.grid ? `<div class="row left wrap"><span class="small muted">${esc(t("tabedit.count", { count: info.count }))}</span>${resetting
        ? `<span class="small">${esc(t("tabedit.reset_ask"))}</span><button type="button" class="btn small danger" data-k="resetyes">${esc(t("library.delete_yes"))}</button><button type="button" class="btn small" data-k="resetno">${esc(t("library.delete_no"))}</button>`
        : `<button type="button" class="btn small ghost" data-k="reset">${esc(t("tabedit.reset"))}</button>`}</div>` : ""}`;
    const on = (k, fn) => { const b = $(`[data-k="${k}"]`, box); if (b) b.onclick = fn; };
    on("close", o.close);
    on("prev", () => { o.step(-1); error = ""; draw(); });
    on("next", () => { o.step(1); error = ""; draw(); });
    on("reset", () => { resetting = true; draw(); });
    on("resetno", () => { resetting = false; draw(); });
    on("resetyes", () => send({ op: "reset" }));
    on("gridoff", () => send({ op: "grid" }));
    $$(".te-note", box).forEach(f => {
      const id = e.ids[+f.dataset.j];
      $$("[data-s]", f).forEach(b => b.onclick = () => send({ op: "change", id, string: +b.dataset.s, fret: +b.dataset.f }));
      $$("[data-beats]", f).forEach(b => b.onclick = () => send({ op: "change", id, beats: +b.dataset.beats }));
      $("[data-remove]", f).onclick = () => send({ op: "remove", id });
      $("form", f).onsubmit = ev => { ev.preventDefault(); send({ op: "change", id, string: ev.target.string.value, fret: ev.target.fret.value }); };
    });
    $(".te-add form", box).onsubmit = ev => { ev.preventDefault(); send({ op: "add", ...Object.fromEntries(new FormData(ev.target)) }); };
    const grid = $(".te-grid form", box);
    if (grid) grid.onsubmit = ev => { ev.preventDefault(); send({ op: "grid", ...Object.fromEntries(new FormData(ev.target)) }); };
    const back = keep && $(`[data-k="${keep}"]`, box);
    if (back) back.focus();
  }
  await load();
  box.hidden = false;
  draw();
  return { draw };
}
