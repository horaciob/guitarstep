// The changes and passages you keep missing (the server finds them in your sessions), each one to practice on its own.
import { t } from "./i18n.js";
import { $$, api, esc } from "./ui.js";

let seq = 0;
/** ref: "song:<file>" or "chart:<id>" · fix(spot): sets the page up to practice it. */
export async function renderSpots(box, ref, fix) {
  const my = ++seq;
  let list = [];
  try { list = await api(`/api/spots?ref=${encodeURIComponent(ref)}`); } catch { /* nothing to show */ }
  if (my !== seq) return;
  box.hidden = !list.length;
  box.innerHTML = list.length ? `<h2>${esc(t("spots.title"))}</h2><p class="muted small">${esc(t("spots.hint"))}</p><ul>${list.map((s, i) => `<li>
      <span><b>${esc(t("practice.bar_n", { n: s.bar }))}</b> · ${esc(s.count > 1 ? t("spots.passage", { label: s.label, count: s.count }) : s.label)}
        <small class="muted">· ${esc(t("spots.times", { count: s.times }))}${s.best_speed ? ` · ${esc(t("loops.best", { pct: `${Math.round(s.best_speed * 100)}%` }))}` : ""}</small></span>
      <button type="button" class="btn small" data-spot="${i}" aria-label="${esc(t("spots.fix_of", { n: s.bar, label: s.label }))}">${esc(t("spots.fix"))}</button></li>`).join("")}</ul>` : "";
  $$("[data-spot]", box).forEach(b => b.onclick = () => fix(list[+b.dataset.spot]));
}
