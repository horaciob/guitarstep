// The band under the practice tab: play, move around the song, and one row per instrument that shows when it plays.
// Choosing a row shows its tab; the song goes on.
import { t } from "./i18n.js";
import { $, $$, esc } from "./ui.js";
import { icon } from "./icons.js";

export const instrumentName = tr => tr.drum ? t("gm.drums") : t(`gm.${tr.program}`);
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const RATES = [0.5, 0.6, 0.7, 0.8, 0.9, 1];

/** The bar (from 1) that sounds at `time`. */
export function barAt(bars, time) {
  let k = 0;
  while (k + 1 < bars.length - 1 && bars[k + 1] <= time + 0.01) k++;
  return k + 1;
}

/** Draws the panel. on: { toggle(), seek(time), pick(k), mix(), rate(v) } */
export function renderBand(box, band, on) {
  const { tracks, duration } = band.info, pct = s => `${(s / duration * 100).toFixed(2)}%`;
  box.innerHTML = `<p class="band-rest" id="bandRest"></p>
    <div class="band-bar">
      <button type="button" class="btn primary" id="bandPlay"></button>
      <input type="range" id="bandSeek" min="0" max="${duration}" step="0.1" aria-label="${esc(t("band.position"))}">
      <span class="small mono" id="bandPos"></span>
      <label class="small">${esc(t("band.speed"))} <select id="bandRate">${RATES.map(r => `<option value="${r}" ${r === band.rate ? "selected" : ""}>${Math.round(r * 100)}%</option>`).join("")}</select></label>
    </div>
    <p class="small muted">${esc(t("band.hint"))}</p>
    <ul class="band-rows">${tracks.map((tr, k) => {
      const gm = instrumentName(tr), name = tr.name || gm, sub = tr.name ? gm : "";
      const label = `<b>${esc(name)}</b><small>${esc(sub)}</small>`;
      return `<li class="band-row" data-k="${k}">
        ${tr.index == null ? `<span class="band-name" title="${esc(t("band.no_tab"))}">${label}</span>`
          : `<button type="button" class="band-name" data-pick="${k}" title="${esc(t("band.see_tab", { name }))}">${icon("tab", 16)}<span>${label}</span></button>`}
        <span class="band-line" aria-hidden="true">${tr.spans.map(([a, b]) => `<i style="left:${pct(a)};width:max(3px,${pct(b - a)})"></i>`).join("")}</span>
        <span class="band-btns"><button type="button" class="btn small" data-solo="${k}" aria-label="${esc(t("band.solo_named", { name }))}">${esc(t("band.solo"))}</button>
          <button type="button" class="btn small" data-mute="${k}" aria-label="${esc(t("band.mute_named", { name }))}">${esc(t("band.mute"))}</button></span></li>`;
    }).join("")}</ul>
    <div class="band-mine"><span class="small" id="bandMineLabel">${esc(t("band.mine"))}</span>
      <div class="seg mini" role="group" aria-labelledby="bandMineLabel">${["normal", "up", "off"].map(p => `<button type="button" data-part="${p}">${esc(t(`band.part_${p}`))}</button>`).join("")}</div>
      <span id="bandSound"></span></div>`;
  $("#bandPlay", box).onclick = () => on.toggle();
  $("#bandSeek", box).oninput = e => on.seek(+e.target.value);
  $("#bandRate", box).onchange = e => on.rate(+e.target.value);
  $$("[data-pick]", box).forEach(b => b.onclick = () => on.pick(+b.dataset.pick));
  const flip = (set, k) => { set.has(k) ? set.delete(k) : set.add(k); on.mix(); marks(box, band); };
  $$("[data-solo]", box).forEach(b => b.onclick = () => flip(band.solo, +b.dataset.solo));
  $$("[data-mute]", box).forEach(b => b.onclick = () => flip(band.muted, +b.dataset.mute));
  $$("[data-part]", box).forEach(b => b.onclick = () => { band.part = b.dataset.part; on.mix(); marks(box, band); });
  $$(".band-line", box).forEach(l => l.onclick = e => { const r = l.getBoundingClientRect(); on.seek((e.clientX - r.left) / r.width * duration); });
  marks(box, band);
  place(box, band);
}

/** What is chosen, muted or alone. */
export function marks(box, band) {
  const press = (b, yes) => { b.classList.toggle("active", yes); b.setAttribute("aria-pressed", yes); };
  $$(".band-row", box).forEach(li => {
    const k = +li.dataset.k;
    li.classList.toggle("on", k === band.mine);
    li.classList.toggle("silent", band.gain(k) === 0);
    const pick = $("[data-pick]", li);
    if (pick) pick.setAttribute("aria-pressed", k === band.mine);
    press($("[data-solo]", li), band.solo.has(k));
    press($("[data-mute]", li), band.muted.has(k));
  });
  $$("[data-part]", box).forEach(b => press(b, b.dataset.part === band.part));
}

/** While your instrument is silent: when it comes back, one click away. */
function rest(box, band, time, seek) {
  const tr = band.info.tracks[band.mine], name = tr.name || instrumentName(tr), el = $("#bandRest", box);
  const next = tr.spans.some(([a, b]) => time >= a - 0.05 && time <= b) ? null : tr.spans.find(([a]) => a > time);
  const over = !next && time > tr.spans[tr.spans.length - 1][1], key = `${band.mine}|${next ? next[0] : over}`;
  if (el.dataset.k === key) return;
  el.dataset.k = key;
  el.innerHTML = next ? `<span>${esc(t("band.rests", { name, bar: barAt(band.info.bars, next[0]) }))}</span><button type="button" class="btn small">${esc(t("band.go"))}</button>`
    : over ? esc(t("band.finished", { name })) : "";
  if (next) $("button", el).onclick = () => seek(Math.max(0, next[0] - 1));         // a second before, to get ready
}

/** Where the song is. */
export function place(box, band, loading = false) {
  const seek = $("#bandSeek", box);
  if (!seek) return;
  const { duration, bars } = band.info, time = Math.min(duration, band.time), bar = barAt(bars, time);
  if (document.activeElement !== seek || band.playing) seek.value = time;
  box.style.setProperty("--pos", `${(time / duration * 100).toFixed(2)}%`);
  const text = t("band.where", { bar, bars: bars.length - 1, time: clock(time), total: clock(duration) });
  rest(box, band, time, s => { seek.value = s; seek.oninput({ target: seek }); });
  const pos = $("#bandPos", box);
  if (pos.textContent !== text) { pos.textContent = text; seek.setAttribute("aria-valuetext", text); }
  const play = $("#bandPlay", box), state = loading ? "loading" : band.playing ? "pause" : "play";
  if (play.dataset.s !== state) { play.dataset.s = state; play.textContent = t(`band.${state}`); play.setAttribute("aria-busy", loading); }
  $$(".band-row", box).forEach(li => li.classList.toggle("sounding", band.playing && band.info.tracks[+li.dataset.k].spans.some(([a, b]) => time >= a && time <= b)));
}
