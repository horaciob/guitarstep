// How you played each note, in a session's report (touch.py): the strumming pattern stroke by stroke, how even it was,
// the notes that stuck out, accents, palm mutes and the strings left sounding. Every verdict is words and numbers.
import { t } from "./i18n.js";
import { esc } from "./ui.js";

const bars = list => t("touch.bars", { count: list.length, list: list.join(", ") });

function strumHtml(s) {
  if (!s) return "";
  const word = (r, i) => r.sign === "." ? (s.added.includes(i) ? "added" : "rest") : s.missed.includes(i) ? "missed" : "ok";
  const name = r => r.part === 0 ? String(r.beat) : r.per === 2 ? t("touch.and") : ["", "e", t("touch.and"), "a"][r.part * 4 / r.per] || "·";
  const cells = s.slots.map((r, i) => `<td class="st-${word(r, i)}"><b>${{ D: "↓", U: "↑", ".": "·" }[r.sign]}</b><small>${esc(name(r))}</small>
    <span>${r.sign === "." && !r.played ? "–" : `${r.played}/${s.bars}`}</span><em>${esc(t(`touch.st_${word(r, i)}`))}</em></td>`).join("");
  const what = [s.missed.length && t("touch.strum_missed", { count: s.missed.length }), s.added.length && t("touch.strum_added", { count: s.added.length })].filter(Boolean);
  return `<h3>${esc(t("touch.strum"))}</h3><div class="table-wrap"><table class="strum-grid"><tr>${cells}</tr></table></div>
    <p class="small">${esc(what.length ? what.join(" ") : t("touch.strum_ok"))} <span class="muted">${esc(t("touch.strum_note"))}</span></p>`;
}

export function touchHtml(r) {
  const x = r.touch || {}, l = x.loudness, out = [];
  if (l) {
    out.push(t(l.spread_db <= 2.5 ? "touch.even" : l.spread_db <= 4 ? "touch.some" : "touch.uneven", { db: l.spread_db }));
    if (l.beat && ["off_softer", "off_louder"].includes(l.beat.code)) out.push(t(`groove.dyn_${l.beat.code}`, { spread: l.beat.spread_pct, db: Math.abs(l.beat.offbeat_db) }));
    if (l.out.length) out.push(t("touch.out", { list: l.out.map(o => t(o.db > 0 ? "touch.loud" : "touch.soft", { note: o.label, bar: o.bar, db: Math.abs(o.db) })).join(", ") }));
    if (l.accents) out.push(t(l.accents.ok ? "touch.accents_ok" : "touch.accents_no", { n: l.accents.n, db: l.accents.db }));
  }
  if (x.muting) out.push(x.muting.bars.length ? t("touch.pm_rang", { n: x.muting.n - x.muting.muted, of: x.muting.n, bars: bars(x.muting.bars) }) : t("touch.pm_ok", { n: x.muting.n }));
  for (const s of x.ringing || []) out.push(t("touch.ringing", { string: s.string, note: s.note, times: s.times, of: s.of, bars: bars(s.bars) }));
  const list = out.length ? `<h3>${esc(t("touch.title"))}</h3><ul class="small touch-list">${out.map(o => `<li>${esc(o)}</li>`).join("")}</ul>` : "";
  return strumHtml(r.strumming) + list;
}
