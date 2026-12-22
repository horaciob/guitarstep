// What you already play: one question with four answers, or one skill per level for a finer one. It decides where
// the course and today's practice start and how technical the texts are; nothing is marked as passed.
import { setStage, t, tc } from "./i18n.js";
import { $, $$, api, esc, toast } from "./ui.js";

const EXPERIENCE = ["new", "chords", "songs", "advanced"];       // guitarr/placement.py

export async function saveLevel(body) {
  const r = await api("/api/placement", { json: body });
  setStage(r.wording.stage);
  return r;
}

export const levelChoicesHtml = () => `<div class="choice-grid level-choices">${EXPERIENCE.map(x =>
  `<button class="choice" data-exp="${x}"><b>${esc(t(`experience.${x}`))}</b><small>${esc(t(`experience.${x}_hint`))}</small></button>`).join("")}</div>
  <p class="small"><button class="link-btn" data-skills>${esc(t("experience.unsure"))}</button></p>`;

export function bindLevelChoices(el, done) {
  $$("[data-exp]", el).forEach(b => b.onclick = async () => {
    try { await saveLevel({ experience: b.dataset.exp }); } catch (e) { return toast(e.message); }
    done();
  });
  $("[data-skills]", el).onclick = () => skillsDialog(done);
}

/** The question on its own, from Home or Settings. */
export function levelDialog(done) {
  const dlg = document.createElement("dialog");
  dlg.className = "gl rig-dialog placement";
  dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("experience.title"))}</h2><button class="btn ghost small" value="x" aria-label="${esc(t("placement.close"))}">✕</button></form>
    <p class="muted small">${esc(t("experience.lead"))}</p>${levelChoicesHtml()}`;
  document.body.appendChild(dlg);
  dlg.onclose = () => dlg.remove();
  bindLevelChoices(dlg, () => { dlg.close(); done(); });
  dlg.showModal();
}

/** One skill per level, yes or no: the first "no" is where you start. */
export async function skillsDialog(done, doneText = t("setup.continue")) {
  let p;
  try { p = await api("/api/placement"); } catch (e) { return toast(e.message); }
  const dlg = document.createElement("dialog");
  dlg.className = "gl rig-dialog placement";
  document.body.appendChild(dlg);
  dlg.onclose = () => dlg.remove();
  const answers = [];
  const close = () => { dlg.close(); dlg.remove(); };
  const ask = () => {
    const k = answers.length, lv = p.levels[k];
    if (k === p.levels.length || answers.includes(false)) return finish();
    dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("placement.title"))}</h2><button class="btn ghost small" value="x" aria-label="${esc(t("placement.close"))}">✕</button></form>
      <p class="muted small">${esc(t("placement.step", { k: k + 1, n: p.levels.length }))}</p>
      <p class="placement-q">${esc(t(`placement.skill_${lv.id}`))}</p>
      <div class="row center"><button class="btn primary" data-a="1">${esc(t("placement.yes"))}</button>
        <button class="btn" data-a="0">${esc(t("placement.no"))}</button>
        ${k ? `<button class="btn ghost small" data-back>${esc(t("placement.back"))}</button>` : ""}</div>`;
    $$("[data-a]", dlg).forEach(b => b.onclick = () => { answers.push(b.dataset.a === "1"); ask(); });
    const back = $("[data-back]", dlg);
    if (back) back.onclick = () => { answers.pop(); ask(); };
    $("form", dlg).onsubmit = close;
    $("[data-a]", dlg).focus();
  };
  const finish = async () => {
    let r;
    try { r = await saveLevel({ answers }); } catch (e) { close(); return toast(e.message); }
    const lv = p.levels.find(l => l.id === r.start_level);
    dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("placement.title"))}</h2></form>
      <p class="placement-q">${esc(lv ? t("placement.result", { level: `${lv.number} · ${tc(`levels.${lv.id}.title`, lv.title)}` }) : t("placement.result_start"))}</p>
      <p class="muted small">${esc(t("placement.result_hint"))}</p>
      <div class="row center"><button class="btn primary" id="plDone">${esc(doneText)}</button></div>`;
    $("#plDone", dlg).onclick = () => { close(); done(); };
  };
  ask();
  dlg.showModal();
  dlg.addEventListener("cancel", close);
}
