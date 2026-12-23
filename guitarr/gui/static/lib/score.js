// Standard notation from the server (engrave.py), drawn over the tab of a sheet: the same x for the note and its fret.
// Everything is written out by the server (durations, ties, which sign to show); here it only gets its place.
import { esc } from "./ui.js";

const GAP = 8, HALF = GAP / 2;                                       // between two lines of the staff
const SHARPS = [4, 1, 5, 2, -1, 3, 0], FLATS = [0, 3, -1, 2, -2, 1, -3];   // the signs of the key: steps from the middle line
export const keyWidth = fifths => 34 + Math.abs(fifths) * 8;

/** How far the notes of these bars go over and under the staff, in px: { up, down } from its middle line. */
export function reach(bars) {
  const steps = bars.flatMap(b => b.events.flatMap(e => e.notes.map(n => n.step)));
  return { up: Math.max(4 + 7, ...steps.map(s => s + 7)) * HALF + 6, down: Math.max(4 + 5, ...steps.map(s => 3 - s)) * HALF + 6 };
}

/** The clef and the key at the start of a row. */
export function clef(x, mid, fifths) {
  const signs = (fifths > 0 ? SHARPS : FLATS).slice(0, Math.abs(fifths));
  return `<text class="nc" x="${x + 2}" y="${mid + 5 * HALF}" aria-hidden="true">𝄞</text><text class="n8" x="${x + 12}" y="${mid + 9 * HALF + 2}">8</text>`
    + signs.map((s, i) => `<text class="na" x="${x + 32 + i * 8}" y="${mid - s * HALF + 4}">${fifths > 0 ? "♯" : "♭"}</text>`).join("");
}
export function time(x, mid, sig) {
  const [n, d] = sig.split("/");
  return `<text class="nt" x="${x}" y="${mid - 1}">${esc(n)}</text><text class="nt" x="${x}" y="${mid + 2 * GAP - 1}">${esc(d)}</text>`;
}

function rest(e, x, mid) {
  if (e.fig === "w") return `<rect x="${x - 6}" y="${mid - GAP}" width="12" height="4" class="nf"/>`;
  if (e.fig === "h") return `<rect x="${x - 6}" y="${mid - 4}" width="12" height="4" class="nf"/>`;
  if (e.fig === "q") return `<path class="nf" d="M${x - 2} ${mid - 12} l5 6 l-4 5 l5 6 c-4 -1.5 -7 .5 -3.5 5 c-6 -3 -5 -7.5 0 -6 l-5 -5.5 l4 -5 z"/>`;
  const n = { e: 1, s: 2, t: 3 }[e.fig];
  return `<path class="nl" d="M${x + 4} ${mid - 7}L${x - 1} ${mid + 3 + n * 4}"/>` + Array.from({ length: n }, (_, i) =>
    `<circle class="nf" cx="${x - 2 - i * 1.5}" cy="${mid - 5 + i * 6}" r="2.2"/>`).join("");
}

/** The notes of one bar. xOf(tick of the bar) → px; `mid`: y of the middle line. */
export function barNotes(bar, xOf, mid) {
  let out = "";
  const beamable = e => !e.rest && "est".includes(e.fig), groups = [];
  bar.events.forEach((e, i) => {
    const prev = groups[groups.length - 1], beat = Math.floor(e.at / bar.beat);
    const wide = bar.beat === 12 ? Math.floor(e.at / 36) : beat;          // 6/8 counted in six: beams of three
    if (beamable(e) && prev && prev.beat === wide && prev.to === i - 1) { prev.to = i; prev.list.push(e); }
    else if (beamable(e)) groups.push({ beat: wide, to: i, list: [e] });
  });
  const X = e => e.rest && e.dur === bar.ticks ? (xOf(0) + xOf(bar.ticks)) / 2 : xOf(e.at);
  const draw = (list, beam) => {
    const all = list.flatMap(e => e.notes.map(n => n.step)), up = (Math.max(...all) + Math.min(...all)) / 2 < 0, side = up ? 4.3 : -4.3;
    const tip = up ? Math.min(mid - Math.max(...all) * HALF - 26, mid) : Math.max(mid - Math.min(...all) * HALF + 26, mid);
    for (const e of list) {
      const x = X(e), ys = e.notes.map(n => mid - n.step * HALF), hollow = e.fig === "w" || e.fig === "h";
      const top = Math.max(...e.notes.map(n => n.step)), low = Math.min(...e.notes.map(n => n.step));
      for (let l = 6; l <= top; l += 2) out += `<path class="ln" d="M${x - 8} ${mid - l * HALF}h16"/>`;
      for (let l = -6; l >= low; l -= 2) out += `<path class="ln" d="M${x - 8} ${mid - l * HALF}h16"/>`;
      const sorted = [...e.notes].sort((a, b) => a.step - b.step);
      let lastStep = -99, shifted = false, signs = 0;
      for (const n of sorted) {
        shifted = n.step - lastStep === 1 && !shifted;                     // a second: the heads sit side by side
        lastStep = n.step;
        const y = mid - n.step * HALF, hx = x + (shifted ? 8.5 : 0);
        out += `<ellipse cx="${hx}" cy="${y}" rx="4.8" ry="3.6" transform="rotate(-20 ${hx} ${y})" class="${hollow ? "nh" : "nf"}"/>`;
        for (let d = 0; d < e.dots; d++) out += `<circle class="nf" cx="${x + 10 + d * 4}" cy="${y - (n.step % 2 ? 0 : 3)}" r="1.5"/>`;
        if (n.acc) out += `<text class="na" x="${x - 11 - (signs++ % 2) * 7}" y="${y + 4}">${n.acc}</text>`;
        if (e.tie) out += `<path class="nl" d="M${x + 5} ${y + (up ? 6 : -6)}q${(xOf(e.at + e.dur) - x) / 2 - 5} ${up ? 7 : -7} ${xOf(e.at + e.dur) - x - 10} 0"/>`;
      }
      if (e.fig !== "w") out += `<path class="nl" d="M${x + side} ${up ? Math.max(...ys) : Math.min(...ys)}V${tip}"/>`;
      if (!beam && "est".includes(e.fig)) for (let f = 0; f < { e: 1, s: 2, t: 3 }[e.fig]; f++)
        out += `<path class="nf" d="M${x + side} ${tip + (up ? f : -f) * 5}q1 ${up ? 5 : -5} 6 ${up ? 8 : -8}q2 ${up ? 4 : -4} 0 ${up ? 8 : -8}q1 ${up ? -6 : 6} -6 ${up ? -10 : 10}z"/>`;
    }
    if (beam) {
      const bars = e => ({ e: 1, s: 2, t: 3 }[e.fig]), h = up ? 1 : -1;
      out += `<rect class="nf" x="${X(list[0]) + side}" y="${tip - (up ? 0 : 3)}" width="${X(list[list.length - 1]) - X(list[0])}" height="3"/>`;
      list.forEach((e, i) => {
        for (let b = 1; b < bars(e); b++) {
          const next = list[i + 1], joined = next && bars(next) > b, before = i && bars(list[i - 1]) > b;
          if (!joined && before) continue;
          const from = X(e) + side, w = joined ? X(next) - X(e) : i ? -6 : 6;
          out += `<rect class="nf" x="${Math.min(from, from + w)}" y="${tip + h * b * 5 - (up ? 0 : 3)}" width="${Math.abs(w)}" height="3"/>`;
        }
      });
    }
    return { up, tip };
  };
  const done = new Set();
  for (const g of groups) {
    const { up, tip } = draw(g.list, g.list.length > 1);
    g.list.forEach(e => done.add(e));
    if (g.list.length > 1 && g.list.every(e => e.trip)) out += `<text class="n3" x="${(X(g.list[0]) + X(g.list[g.list.length - 1])) / 2}" y="${tip + (up ? -4 : 11)}">3</text>`;
    else g.list.filter(e => e.trip).forEach(e => { out += `<text class="n3" x="${X(e)}" y="${tip + (up ? -4 : 11)}">3</text>`; });
  }
  for (const e of bar.events) {
    if (done.has(e)) continue;
    if (e.rest) { out += rest(e, X(e), mid) + (e.dots ? `<circle class="nf" cx="${X(e) + 9}" cy="${mid - 3}" r="1.5"/>` : ""); if (e.trip) out += `<text class="n3" x="${X(e)}" y="${mid - 18}">3</text>`; continue; }
    const { up, tip } = draw([e], false);
    if (e.trip) out += `<text class="n3" x="${X(e)}" y="${tip + (up ? -4 : 11)}">3</text>`;
  }
  return out;
}
export const staffLines = (x0, x1, mid) => [-4, -2, 0, 2, 4].map(s => `<path class="ln" d="M${x0} ${mid - s * HALF}H${x1}"/>`).join("");
