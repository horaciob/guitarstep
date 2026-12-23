// The practice tab: notes placed by time (a long note takes more room than a short one), with bar lines, the
// beats to count, how long each note rings and what happened to it. Pure layout and drawing: app.js owns the state.
import { NOTE_NAMES, stringRow } from "./ui.js";

const interp = (x, xs, ys) => {                       // piecewise linear, extended past both ends
  const n = xs.length;
  if (n < 2) return ys[0] ?? 0;
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] <= x) lo = m; else hi = m; }
  const d = xs[hi] - xs[lo];
  return d ? ys[lo] + (ys[hi] - ys[lo]) * (x - xs[lo]) / d : ys[lo];
};

/** Where everything goes, in px from the first note. `events` are the grouped notes of the preview `pv`. */
export function laneLayout(pv, events) {
  const beats = pv.beats, idx = beats.map((_, k) => k);
  const beatAt = time => interp(time, beats, idx), timeAt = beat => interp(beat, idx, beats);
  const at = events.map(e => beatAt(e.time));
  const gaps = at.slice(1).map((b, i) => b - at[i]).filter(g => g > 0.05).sort((a, b) => a - b);
  const short = gaps.length ? gaps[Math.floor(gaps.length * 0.1)] : 1;       // the quickest usual note sets the scale
  const px = Math.max(38, Math.min(150, 42 / short));
  const T = [beats[0]], X = [0];
  const push = (time, min) => {
    const last = T.length - 1;
    if (time - T[last] < 0.001) return;
    X.push(X[last] + Math.max(min, (beatAt(time) - beatAt(T[last])) * px));
    T.push(time);
  };
  events.forEach(e => push(e.time, 30));
  push(beats[beats.length - 1], 30);
  const xAt = time => interp(time, T, X);
  const bars = pv.downbeats.map((time, k) => ({ bar: pv.first_bar + k, x: xAt(time) - 17, last: k === pv.downbeats.length - 1 }));
  let count = 0;
  const counts = beats.slice(0, -1).map((time, k) => {
    count = pv.downbeats.some(d => Math.abs(d - time) < 0.02) ? 1 : count + 1;
    return { k, n: count, x: xAt(time) };
  });
  const timeOf = x => interp(x, X, T);
  return { xAt, timeOf, beatAt, timeAt, bars, counts };
}

/** A fret with how it's played, as written tab does: h7 (hammer-on), p5 (pull-off), /9 \\5 (slides), 7b (bend), 7~ (vibrato), <12> (harmonic). */
export function fretText(fret, marks = []) {
  const has = m => marks.includes(m), before = marks.find(m => "hp/\\".includes(m)) || "";
  const core = has("harm") ? `<${fret}>` : fret;
  return `${before}${core}${has("b") ? "b" : ""}${has("tr") ? "tr" : ""}${has("~") ? "~" : ""}`;
}

/** Where a click falls, in px from the first note (the opposite of what drawLane does). */
export const laneAt = (cv, x, px, active) => x + px - playhead(cv.clientWidth, active);
const playhead = (W, active) => active ? Math.min(W * 0.28, 260) : 72;

/** Draws the lane. o: { layout, lane, k (the event to play now), x (what sits on the playhead), active (playing or
 * sounding), beat (the beat lit up, or null), hidden(event): play it from memory, tuning, colors, text: { bar(n), empty } , big } */
export function drawLane(cv, o) {
  const W = cv.clientWidth;
  if (!W) return;
  const dpr = window.devicePixelRatio || 1, strings = o.tuning.length;
  const z = o.big && W > 700 ? 1.35 : 1;
  const gap = (strings > 6 ? 23 : 27) * z, top = 50 * z, bottom = top + (strings - 1) * gap, H = Math.round(bottom + 56 * z);
  if (cv.style.height !== `${H}px`) cv.style.height = `${H}px`;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  const g = cv.getContext("2d"), c = o.colors, font = (w, px, fam = "system-ui") => { g.font = `${w} ${Math.round(px * z)}px ${fam}`; };
  const MONO = "ui-monospace, Menlo, monospace", left = 34;
  const rowY = s => top + stringRow(s, strings) * gap;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.lineWidth = 1;
  for (let s = 1; s <= strings; s++) {
    const y = rowY(s);
    g.strokeStyle = c.string;
    g.beginPath(); g.moveTo(left, y); g.lineTo(W - 8, y); g.stroke();
    font(700, 12, MONO); g.fillStyle = c.muted;
    g.fillText(NOTE_NAMES[o.tuning[s - 1] % 12] || "", 12, y + 4 * z);
  }
  if (!o.lane || !o.lane.length || !o.layout) {
    font(400, 14); g.fillStyle = c.muted; g.textAlign = "center";
    const y = top + (strings - 1) / 2 * gap, w = g.measureText(o.text.empty).width + 24;
    g.fillStyle = c.panel; g.fillRect(W / 2 - w / 2, y - 14 * z, w, 28 * z);
    g.fillStyle = c.muted; g.fillText(o.text.empty, W / 2, y + 5);
    g.textAlign = "left";
    return;
  }
  const { xAt, bars, counts } = o.layout;
  const cx = playhead(W, o.active);
  const sx = x => cx + (x - o.x) * z;
  const seen = x => x > left - 40 && x < W + 40;
  g.save();
  g.beginPath(); g.rect(left, 0, W - left - 8, H); g.clip();
  if (o.active) { g.fillStyle = c.accent + "2b"; g.fillRect(cx - 17 * z, top - 18 * z, 34 * z, bottom - top + 36 * z); }

  g.strokeStyle = c.muted; g.textAlign = "left";
  for (const b of bars) {
    const x = sx(b.x);
    if (!seen(x)) continue;
    g.lineWidth = b.last ? 3 : 1.5;
    g.beginPath(); g.moveTo(x, top - 6); g.lineTo(x, bottom + 6); g.stroke();
    if (!b.last) { font(600, 11); g.fillStyle = c.muted; g.fillText(o.text.bar(b.bar), x + 4, 16 * z); }
  }
  g.textAlign = "center";
  for (const b of counts) {
    const x = sx(b.x);
    if (!seen(x)) continue;
    const on = o.beat === b.k;
    font(on ? 800 : 500, on ? 15 : 11); g.fillStyle = on ? c.text : c.muted;
    g.fillText(String(b.n), x, bottom + 46 * z);
  }

  // how long each note rings
  for (const e of o.lane) {
    const x = sx(xAt(e.time));
    if (x > W + 40) break;
    if (o.hidden && o.hidden(e)) continue;
    const col = e.i === o.k && o.active ? c.accent : c[e.status] || c.pending;
    (e.tab || []).forEach((tb, j) => {
      if (!tb || !tb[0] || !e.ends) return;
      const x2 = sx(xAt(e.ends[j])) - 14 * z;
      if (x2 - x < 14 * z || x2 < left) return;
      g.fillStyle = col + "2e";
      g.beginPath(); g.roundRect(x, rowY(tb[0]) - 5 * z, x2 - x, 10 * z, 5 * z); g.fill();
    });
  }
  for (const m of o.muted || []) {                         // muted notes: an x to see, not graded
    const x = sx(xAt(m.s));
    if (!seen(x)) continue;
    font(700, 14, MONO); g.fillStyle = c.muted;
    g.fillText("x", x, rowY(m.string) + 5 * z);
  }
  let labelEnd = -1e9;
  for (const [i, e] of o.lane.entries()) {
    const x = sx(xAt(e.time));
    if (x > W + 40) break;
    if (!seen(x)) continue;
    const now = e.i === o.k && (o.active || o.picking), col = c[e.status] || c.pending;
    if (o.hidden && o.hidden(e)) {
      font(800, 16); g.fillStyle = now ? c.accent : c.muted;
      g.fillText("?", x, (top + bottom) / 2 + 5 * z);
      continue;
    }
    const tab = (e.tab || []).filter(tb => tb && tb[0]);
    for (const [s, f, marks] of tab) {
      const y = rowY(s), txt = fretText(f, marks || []);
      font(800, 15, MONO);
      const w = Math.max(20 * z, g.measureText(txt).width + 10 * z);
      g.fillStyle = now ? c.accent : c.panel;
      g.beginPath(); g.roundRect(x - w / 2, y - 10 * z, w, 20 * z, 6 * z); g.fill();
      g.fillStyle = now ? c.ink : e.status === "pending" ? c.text : col;
      g.fillText(txt, x, y + 5 * z);
    }
    if (tab.some(tb => (tb[2] || []).includes("PM"))) { font(600, 10); g.fillStyle = c.muted; g.fillText("PM", x, top - 7 * z - (tab.some(tb => rowY(tb[0]) < top + 5) ? 6 * z : 0)); }
    if (!tab.length) { font(700, 13); g.fillStyle = col; g.fillText(e.label, x, (top + bottom) / 2); }
    const chord = tab.length > 2;
    font(chord || now ? 700 : 500, chord ? 14 : 11);
    const name = e.label.length > 9 ? e.label.slice(0, 8) + "…" : e.label, w = g.measureText(name).width;
    if (now || x - w / 2 > labelEnd + 4) {                       // names never pile up on quick notes
      g.fillStyle = now || chord ? c.text : c.muted;
      g.fillText(name, x, bottom + 27 * z);
      labelEnd = x + w / 2;
    }
    if (e.status !== "pending") {
      font(800, 14); g.fillStyle = col;
      const room = i + 1 < o.lane.length ? sx(xAt(o.lane[i + 1].time)) - x : 99;       // how early or late (ms), if it fits
      const off = room > 64 * z && e.dt != null && Math.abs(e.dt) >= 15 ? ` ${e.dt > 0 ? "+" : ""}${Math.round(e.dt)}` : "";
      g.fillText((o.icons[e.status] || "") + off, x, top - 20 * z);
    }
  }
  g.restore();
  g.textAlign = "left";
}
