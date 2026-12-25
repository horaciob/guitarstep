// The monthly checkup: the same five short tests every month, next to what they gave the month before.
import { lang, msgIsError, msgText, t } from "../lib/i18n.js";
import { $, $$, api, esc, NOTE_NAMES } from "../lib/ui.js";
import { listen } from "../lib/listen.js";
import { tabText } from "../lib/tab.js";
import { dictation } from "./dictation.js";

let task = null, gone = false;
export function unmount() { gone = true; if (task) task.stop(); task = null; }

const value = (p, v) => v == null ? "–" : t(`checkup.unit_${p.unit}`, { count: v });
const monthName = m => new Date(`${m}-01T00:00:00`).toLocaleDateString(lang(), { month: "long", year: "numeric" });

export async function mount(el) {
  gone = false;
  let v = await api("/api/checkup"), said = "";
  const draw = () => {
    if (gone) return;
    el.innerHTML = `<div class="gl-head"><h1>${esc(t("checkup.title"))}</h1><p class="muted">${esc(t("checkup.subtitle"))}</p></div>
      <p><b>${esc(monthName(v.month))}</b> · ${esc(t("checkup.done", { n: v.done, total: v.parts.length }))}</p>
      <p class="ex-msg" role="status">${esc(said)}</p>
      ${v.parts.map(p => `<section class="panel checkup-part" data-part="${p.part}" aria-labelledby="ck_${p.part}">
        <div class="row-between"><div><h2 id="ck_${p.part}">${p.now == null ? "" : "✓ "}${esc(t(`checkup.${p.part}`))}</h2><p class="muted small">${esc(t(`checkup.${p.part}_how`))}</p></div>
          <button class="btn${p.now == null ? " primary" : ""}" data-go>${esc(t(p.now == null ? "today.start" : "checkup.again"))}</button></div>
        <p>${esc(t("checkup.now"))} <b>${esc(value(p, p.now))}</b> · ${esc(t("checkup.before"))} <b>${esc(value(p, p.before))}</b>${p.change ? ` · <b class="${p.change === "worse" ? "warn" : p.change === "better" ? "ok" : ""}">${esc(t(`checkup.${p.change}`))}</b>` : ""}</p>
        <div class="checkup-run" hidden></div></section>`).join("")}
      ${v.months.length > 1 ? `<section class="panel"><h2>${esc(t("checkup.months"))}</h2><div class="table-wrap"><table class="sources"><thead><tr><th>${esc(t("checkup.month"))}</th>${v.parts.map(p => `<th>${esc(t(`checkup.${p.part}`))}</th>`).join("")}</tr></thead>
        <tbody>${v.months.slice().reverse().map(m => `<tr><td>${esc(monthName(m.month))}</td>${v.parts.map(p => `<td>${esc(value(p, m[p.part]))}</td>`).join("")}</tr>`).join("")}</tbody></table></div></section>` : ""}`;
    $$("[data-go]", el).forEach(b => b.onclick = () => run(b.closest(".checkup-part")));
  };
  const finished = async rep => {
    const c = rep.award && rep.award.checkup;
    v = await api("/api/checkup");
    const p = c && v.parts.find(x => x.part === c.part);
    said = c ? `${t(`checkup.${c.part}`)}: ${value(p, c.value)}${c.best !== c.value ? ` · ${t("checkup.kept", { best: value(p, c.best) })}` : ""}` : t("checkup.not_counted");
  };
  async function run(sec) {
    if (task) { task.stop(); return; }
    const part = sec.dataset.part, box = $(".checkup-run", sec), btn = $("[data-go]", sec);
    box.hidden = false;
    if (part === "ear") {                                  // the phrase first; your first try is the one that counts
      btn.hidden = true;
      $$("[data-go]", el).forEach(b => { b.disabled = true; });
      task = dictation(box, { level: 3, payload: { checkup: part }, done: async rep => {
        try { await finished(rep); } catch (e) { said = e.message; }
        if (gone) return;
        task = null;
        $("[role=status]", el).textContent = said;
        box.insertAdjacentHTML("beforeend", `<p class="center"><button class="btn small" data-close>${esc(t("checkup.go_on"))}</button></p>`);
        $("[data-close]", box).onclick = draw;
      } });
      return;
    }
    let tab = "";
    $$("[data-go]", el).forEach(b => { b.disabled = true; });         // until it can be stopped
    if (part === "fingers") try { tab = tabText((await api("/api/warmup?drill=pentatonic&key=A&position=0")).steps); } catch { /* the notes come one by one below */ }
    if (gone) return;
    box.innerHTML = `${tab ? `<pre class="tab" aria-label="${esc(t("lesson.tab_label"))}">${esc(tab)}</pre>` : ""}<p class="big center" data-ask></p><p class="ex-msg muted center" aria-live="polite">${esc(t("lesson.wait_count_in"))}</p>`;
    const ask = $("[data-ask]", box), msg = $(".ex-msg", box);
    btn.textContent = t("lesson.stop");
    $$("[data-go]", el).forEach(b => { b.disabled = b !== btn; });
    task = listen({ checkup: part, click: true }, {
      onState: s => {
        if (s.countdown) { msg.textContent = t("lesson.count_in", { n: s.countdown }); return; }
        const cur = (s.lane || []).find(e => e.current);
        if (part === "neck" && cur?.tab?.[0]) ask.textContent = `${NOTE_NAMES[cur.pitches[0] % 12]} · ${t("neck.on_string", { s: cur.tab[0][0] })}`;
        else if (part === "changes" && cur) ask.textContent = cur.label;
        else if (part === "rhythm" && s.k) ask.textContent = t("rhythm.strum_n", { k: s.k, total: s.total });
      },
      onMessage: m => { msg.textContent = msgText(m); msg.className = `ex-msg center ${msgIsError(m) ? "err" : "ok"}`; },
    });
    try { await finished(await task.done); } catch (e) { said = e.message; }
    task = null;
    draw();
  }
  draw();
}
