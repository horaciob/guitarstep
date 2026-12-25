// Loops with a name (under the bars): the tempo you got to in each one, and one click to go back to it.
import { t } from "./i18n.js";
import { $, $$, api, esc, once, toast } from "./ui.js";

const pct = v => `${Math.round(v * 100)}%`;
let seq = 0;

/** ref: "song:<file>" or "chart:<id>" · range: () → [from, to] of the bars picked, or null for the whole song ·
 * track: () → the track picked · open(loop): sets the page up to practice it. */
export async function renderLoops(box, { ref, range, track, open }) {
  const my = ++seq;
  let list = [], removing = null;
  try { list = await api(`/api/loops?ref=${encodeURIComponent(ref)}`); } catch { box.hidden = true; return; }
  if (my !== seq) return;
  const draw = () => {
    if (my !== seq) return;                                    // the page went on to another song
    const picked = range(), saved = picked && list.some(x => x.start_bar === picked[0] && x.end_bar === picked[1] && (x.track || null) === track());
    box.hidden = !list.length && !picked;
    box.innerHTML = (list.length ? `<small class="muted">${esc(t("loops.title"))}</small><ul>${list.map(x => `<li>
        <button type="button" class="chip loop" data-open="${x.id}"><b>${esc(x.name)}</b> ${esc(t(x.start_bar === x.end_bar ? "loops.bar" : "loops.bars", { from: x.start_bar, to: x.end_bar }))}${
          x.speed ? ` · ${esc(t("loops.last", { pct: pct(x.speed) }))}` : ""}${x.best_speed ? ` · ★ ${esc(t("loops.best", { pct: pct(x.best_speed) }))}` : x.best_score ? ` · ★ ${x.best_score}%` : ""}</button>
        ${removing === x.id ? `<span class="small">${esc(t("loops.remove_ask"))}</span> <button type="button" class="btn small danger" data-yes="${x.id}">${esc(t("library.delete_yes"))}</button>
          <button type="button" class="btn small" data-no>${esc(t("library.delete_no"))}</button>`
          : `<button type="button" class="ib" data-del="${x.id}" aria-label="${esc(t("loops.remove", { name: x.name }))}">✕</button>`}</li>`).join("")}</ul>` : "")
      + (picked && !saved ? `<form class="row left loop-form"><label class="field-inline small">${esc(t("loops.save", { from: picked[0], to: picked[1] }))}
          <input name="name" maxlength="60" placeholder="${esc(t("loops.name_ph"))}"></label><button class="btn small">${esc(t("library.save"))}</button></form><p class="field-error" hidden></p>` : "");
    $$("[data-open]", box).forEach(b => b.onclick = () => open(list.find(x => x.id === b.dataset.open)));
    $$("[data-del]", box).forEach(b => b.onclick = () => { removing = b.dataset.del; draw(); $("[data-no]", box).focus(); });
    const no = $("[data-no]", box), yes = $("[data-yes]", box), form = $(".loop-form", box);
    if (no) no.onclick = () => { removing = null; draw(); };
    if (yes) yes.onclick = async () => {
      try { list = await api(`/api/loops/${yes.dataset.yes}?ref=${encodeURIComponent(ref)}`, { method: "DELETE" }); removing = null; draw(); }
      catch (e) { toast(e.message); }
    };
    if (form) form.onsubmit = once(async () => {
      const err = $(".field-error", box);
      try { list = await api("/api/loops", { json: { ref, name: form.elements.name.value, start_bar: picked[0], end_bar: picked[1], track: track() } }); draw(); }
      catch (e) { err.textContent = e.message; err.hidden = false; form.elements.name.focus(); }
    });
  };
  draw();
}
