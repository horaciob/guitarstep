// Teach the listener your guitar: it asks for a strum at a time (some wrong on purpose), and then finds how strict to
// be so that your right chords pass and the wrong ones don't.
import { t } from "../lib/i18n.js";
import { $, api, chordSvg, esc } from "../lib/ui.js";
import { listen } from "../lib/listen.js";

let task = null, gone = false;
export function unmount() { gone = true; if (task) task.stop(); task = null; }

export async function mount(el) {
  gone = false;
  let v = await api("/api/ear"), shapes = {}, result = null, fitted = null, error = "", running = false, sure = false, note = "";
  try { for (const c of (await api("/api/chords")).chords) shapes[c.id] = c; } catch { /* without the drawings */ }
  const measure = async () => { result = v.count || v.other ? await api("/api/ear/measure") : null; };
  await measure();
  const line = s => t("ear.line", { ok: s.right - s.false_mistakes, right: s.right, caught: s.caught, wrong: s.wrong });

  function draw(focus) {
    if (gone) return;
    const next = v.script[0], done = v.total - v.script.length;
    el.innerHTML = `<div class="gl-head"><h1>${esc(t("ear.title"))}</h1><p class="muted">${esc(t("ear.subtitle"))}</p></div>
      <div class="panel ear-ask">${next ? `<p class="muted small">${esc(t("ear.step", { n: done + 1, total: v.total }))}</p>
        <div class="ear-chord">${shapes[next.played] ? chordSvg(shapes[next.played]) : ""}<div><h2>${esc(t(next.asked === next.played ? "ear.play" : "ear.play_wrong", next))}</h2>
        <p class="muted">${esc(t(next.asked === next.played ? "ear.play_hint" : "ear.play_wrong_hint", next))}</p></div></div>` : `<h2>✓ ${esc(t("ear.all"))}</h2>`}
        <p class="ex-msg" role="status">${esc(note)}</p>${error ? `<p class="field-error" role="alert">${esc(error)}</p>` : ""}
        <div class="row left">${next ? `<button class="btn primary" id="earGo">${esc(t(running ? "ear.stop" : done ? "ear.go_on" : "ear.start"))}</button>` : ""}
          <a class="btn" href="#/settings">${esc(t("common.back"))}</a></div></div>
      ${result && !running ? `<div class="panel"><h2>${esc(t("ear.result"))}</h2><p>${esc(line(result.now))}</p>
        ${result.need.right || result.need.wrong ? `<p class="muted small">${esc(t("ear.need", result.need))}</p>`
          : fitted ? `<p class="small">✓ ${esc(t("ear.fitted"))}</p>`
          : result.best.thr === result.now.thr ? `<p class="small">✓ ${esc(t("ear.best_now"))}</p>`
          : `<p>${esc(t("ear.would"))} <b>${esc(line(result.best))}</b></p><button class="btn primary" id="earFit">${esc(t("ear.fit"))}</button>`}
        ${result.now.wrong && result.best && result.best.caught < result.best.wrong ? `<p class="muted small">${esc(t("ear.limits"))}</p>` : ""}
        ${result.notes ? `<h3>${esc(t("ear.notes"))}</h3><p>${esc(t("ear.notes_line", { right: result.notes.right, n: result.notes.n }))}</p>
          ${result.notes.right < result.notes.n ? `<ul class="small">${Object.entries(result.notes.heard).map(([k, n]) => `<li>${esc(t(`ear.heard_${k}`, { count: n }))}</li>`).join("")}</ul>` : ""}
          ${result.notes.cents ? `<p class="small">${esc(t(result.notes.cents > 0 ? "ear.notes_sharp" : "ear.notes_flat", { cents: Math.abs(result.notes.cents) }))}</p>` : ""}`
          : v.other ? `<p class="muted small">${esc(t("ear.other", { count: v.other }))}</p>` : ""}${v.folder ? `<p class="muted small">${esc(t("ear.folder"))} <code>${esc(v.folder)}</code></p>` : ""}
        <div class="row left">${sure ? `<span class="small">${esc(t("ear.reset_ask"))}</span><button class="btn small danger" id="earYes">${esc(t("library.delete_yes"))}</button><button class="btn small" id="earNo">${esc(t("library.delete_no"))}</button>`
          : `<button class="btn small ghost" id="earReset">${esc(t("ear.reset"))}</button>`}</div></div>` : ""}`;
    const on = (id, f) => { const b = $(id, el); if (b) b.onclick = f; };
    on("#earGo", () => running ? (running = false, task && task.stop()) : record());
    on("#earFit", async () => { try { await api("/api/ear/fit", { method: "POST" }); fitted = true; await measure(); error = ""; } catch (e) { error = e.message; } draw(); });
    on("#earReset", () => { sure = true; draw("#earNo"); });
    on("#earNo", () => { sure = false; draw("#earReset"); });
    on("#earYes", async () => { try { v = await api("/api/ear/reset", { json: { strums: true } }); result = null; fitted = sure = false; } catch (e) { error = e.message; } draw(); });
    if (focus) { const b = $(focus, el); if (b) b.focus(); }
  }
  async function record() {
    running = true; error = note = "";
    while (running && !gone && v.script.length) {
      const ask = v.script[0];
      note = note || t("ear.listening");
      draw("#earGo");
      try {
        task = listen({ teach: ask }, { timeoutS: 20 });
        const r = await task.done;
        task = null;
        if (!r.teach.kept) { if (running) { running = false; error = t("ear.nothing"); } break; }
        note = t("ear.kept", { chord: ask.played });
        v = await api("/api/ear");
      } catch (e) { error = e.message; break; }
    }
    task = null; running = false; note = ""; fitted = false;
    if (gone) return;
    try { await measure(); } catch (e) { error = e.message; }
    draw("#earGo");
  }
  draw();
}
