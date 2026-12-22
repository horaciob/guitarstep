// After a session: a bar as you played it (from the take) and as it goes, one after the other.
import { t } from "./i18n.js";
import { $, audioCtx, esc } from "./ui.js";
import { SongGuitar } from "./song-guitar.js";

/** The row for a report whose take was kept: spans = where each bar is in it (the server's `spans`). */
export function barPlayerHtml(r) {
  const spans = r.spans || [];
  if (!r.audio || !spans.length) return "";
  const bad = new Map((r.bars || []).filter(b => b.errors || b.timing).map(b => [b.bar, b.errors + b.timing]));
  const pick = spans.reduce((a, b) => (bad.get(b.bar) || 0) > (bad.get(a.bar) || 0) ? b : a).bar;
  return `<div class="bar-player row left wrap"><label class="field-inline">${esc(t("barplay.title"))}
      <select data-bar-pick>${spans.map(x => `<option value="${x.bar}"${x.bar === pick ? " selected" : ""}>${esc(t("practice.bar_n", { n: x.bar }))}${bad.has(x.bar) ? ` · ${esc(t("practice.bar_mistakes", { count: bad.get(x.bar) }))}` : ""}</option>`).join("")}</select></label>
    <button type="button" class="btn small" data-bar-mine>▶ ${esc(t("barplay.mine"))}</button>
    <button type="button" class="btn small" data-bar-right>▶ ${esc(t("barplay.right"))}</button>
    <button type="button" class="btn small" data-bar-both>▶ ${esc(t("barplay.both"))}</button>
    <span class="small" role="status" data-bar-now></span></div>`;
}

let stopNow = () => {};
export const stopBarPlayer = () => stopNow();

/** right(bar) → { notes: [{ at, len, pitch, vel }] in seconds from the bar's start, sound } */
export function bindBarPlayer(root, r, right) {
  const box = $(".bar-player", root);
  if (!box) return;
  const now = $("[data-bar-now]", box), audio = new Audio(`/takes/${encodeURIComponent(r.audio.split("/").pop())}`);
  let guitar = null, timer = 0, raf = 0, ended = null, run = 0;
  audio.preload = "auto";
  const stop = () => {
    run++;
    cancelAnimationFrame(raf); clearTimeout(timer);
    audio.pause();
    if (guitar) guitar.stop();
    guitar = null;
    now.textContent = "";
    if (ended) ended();
    ended = null;
  };
  const span = () => r.spans.find(x => x.bar === +$("[data-bar-pick]", box).value);
  const mine = x => new Promise((done, fail) => {
    ended = done;
    now.textContent = t("barplay.now_mine");
    const watch = () => { if (audio.currentTime >= x.to || audio.ended) { audio.pause(); done(); } else raf = requestAnimationFrame(watch); };
    audio.currentTime = x.from;
    audio.play().then(watch, fail);
  });
  const good = x => new Promise(done => {
    ended = done;
    now.textContent = t("barplay.now_right");
    const { notes, sound } = right(x.bar), ac = audioCtx(), start = ac.currentTime + 0.1, speed = x.speed || 1;
    guitar = new SongGuitar(sound);
    notes.forEach(n => guitar.note(n.pitch, start + n.at / speed, n.len / speed, n.vel));
    timer = setTimeout(done, 1000 * (0.4 + Math.max(0.3, ...notes.map(n => (n.at + n.len) / speed))));
  });
  const play = parts => async () => {
    stopNow();
    stopNow = stop;
    const my = ++run, x = span();
    try { for (const part of parts) { await part(x); if (my !== run) return; } }
    catch { if (my === run) { stop(); now.textContent = t("take.gone"); } return; }
    stop();
  };
  $("[data-bar-mine]", box).onclick = play([mine]);
  $("[data-bar-right]", box).onclick = play([good]);
  $("[data-bar-both]", box).onclick = play([mine, good]);
}
