// A song's tab or a chord chart on paper: "Print" opens the browser's dialog, where "Save as PDF" makes a file.
import { t, tc } from "../lib/i18n.js";
import { $, api, chordSvg, esc, instrument, NOTE_NAMES, stringRow } from "../lib/ui.js";
import { chipsHtml } from "../lib/chips.js";
import { fretText } from "../lib/tablane.js";
import { barNotes, clef, keyWidth, reach, staffLines, time } from "../lib/score.js";
import { barsHtml, strumHtml } from "./charts.js";

const W = 1000, GAP = 15, TOP = 34, MIN = 27, BEAT = 40;

/** The bars with their notes placed: [{ bar, w, notes: [{ x, tab }], beats: [{ x, n }] }]; x from the bar line. */
function barsOf(pv) {
  const at = time => {                                     // in beats
    let k = pv.beats.findIndex(b => b > time + 1e-6) - 1;
    if (k < 0) k = time < pv.beats[0] ? 0 : pv.beats.length - 2;
    return k + (time - pv.beats[k]) / (pv.beats[k + 1] - pv.beats[k]);
  };
  return pv.downbeats.slice(0, -1).map((from, i) => {
    const to = pv.downbeats[i + 1], b0 = at(from + 1e-4), b1 = at(to - 1e-4), stops = [];
    for (const n of pv.notes.filter(n => n.s >= from - 0.02 && n.s < to - 0.02)) {
      const last = stops[stops.length - 1];
      if (last && n.s - last.time <= 0.035) last.tab.push(n); else stops.push({ time: n.s, tab: [n] });
    }
    // every note after the one before, with room for its number; the rest in proportion to the time
    const B = [b0], X = [20];
    const push = (b, min) => { const k = B.length - 1; if (b - B[k] > 0.01) { X.push(X[k] + Math.max(min, (b - B[k]) * BEAT)); B.push(b); } };
    stops.forEach(s => push(at(s.time), MIN));
    push(b1, stops.length ? MIN : 60);
    const xOf = b => { let k = 1; while (k < B.length - 1 && B[k] < b) k++; return X[k - 1] + (X[k] - X[k - 1]) * (b - B[k - 1]) / (B[k] - B[k - 1]); };
    const beats = [];
    for (let b = Math.round(b0), n = 1; b < b1 - 0.01; b++, n++) beats.push({ x: xOf(b), n });
    return { bar: pv.first_bar + i, w: X[X.length - 1], xOf: k => xOf(b0 + k), beats, notes: stops.map(s => ({ x: xOf(at(s.time)), tab: s.tab })) };
  });
}

function systems(bars, LEFT) {
  const rows = [];
  let row = [], w = 0;
  for (const b of bars) {
    if (row.length && w + b.w > W - LEFT) { rows.push([row, w]); row = []; w = 0; }
    row.push(b); w += b.w;
  }
  if (row.length) rows.push([row, w]);
  return rows.map(([r, sum], i) => [r, i === rows.length - 1 ? Math.min(1.25, (W - LEFT) / sum) : (W - LEFT) / sum]);
}

/** One row. `score`: its standard notation goes over the tab (or alone, with `only`). */
function systemSvg([row, k], tuning, LEFT, score, only) {
  const written = score && row.map(b => score.bars.find(x => x.bar === b.bar)).filter(Boolean);
  if (score) {
    const { up, down } = reach(written), mid = up + 14, H = mid + down + (only ? 8 : 0);
    let x = LEFT, notes = "";
    for (const b of row) {
      const w = score.bars.find(s => s.bar === b.bar), x0 = x;
      if (w) notes += barNotes(w, tick => x0 + b.xOf(tick / w.beat) * k, mid) + (b.first || w.time !== score.bars[score.bars.indexOf(w) - 1].time ? time(x0 + (x0 === LEFT ? -9 : 8), mid, w.time) : "");
      notes += `<path class="bl" d="M${x0} ${mid - 16}V${mid + 16}"/>` + (only ? `<text class="bn" x="${x0 + 3}" y="${mid - 22}">${b.bar}</text>` : "");
      x += b.w * k;
    }
    const label = esc(t("sheet.bars", { from: row[0].bar, to: row[row.length - 1].bar }));
    const staff = `<svg class="tab-system staff-system" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t("sheet.notation"))}, ${label}">${staffLines(4, x, mid)}${clef(4, mid, score.fifths)}${notes}<path class="bl" d="M${x} ${mid - 16}V${mid + 16}"/></svg>`;
    return only ? staff : `<div class="score-system">${staff}${systemSvg([row, k], tuning, LEFT)}</div>`;
  }
  const n = tuning.length, bottom = TOP + (n - 1) * GAP, y = s => TOP + stringRow(s, n) * GAP, H = bottom + 26;
  let x0 = LEFT, out = "";
  for (const b of row) {
    out += `<path class="bl" d="M${x0} ${TOP}V${bottom}"/><text class="bn" x="${x0 + 3}" y="${TOP - 18}">${b.bar}</text>`;
    out += b.beats.map(c => `<text class="bt" x="${x0 + c.x * k}" y="${bottom + 19}">${c.n}</text>`).join("");
    for (const s of b.notes) {
      const x = x0 + s.x * k, tab = s.tab.filter(q => q.string);
      if (tab.some(q => (q.marks || []).includes("PM"))) out += `<text class="bt" x="${x}" y="${TOP - 8}">PM</text>`;
      if (!tab.length) out += `<text class="fr" x="${x}" y="${(TOP + bottom) / 2 + 4}">${esc(NOTE_NAMES[s.tab[0].p % 12])}</text>`;
      out += tab.map(q => { const txt = fretText(q.fret, q.marks || []), w = 8 + 8 * String(txt).length;
        return `<rect class="bg" x="${x - w / 2}" y="${y(q.string) - 7}" width="${w}" height="14"/><text class="fr" x="${x}" y="${y(q.string) + 5}">${esc(txt)}</text>`; }).join("");
    }
    x0 += b.w * k;
  }
  const lines = tuning.map((m, i) => `<path d="M${LEFT} ${y(i + 1)}H${x0}"/><text class="st" x="4" y="${y(i + 1) + 4}">${NOTE_NAMES[m % 12]}</text>`).join("");
  return `<svg class="tab-system" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t("sheet.bars", { from: row[0].bar, to: row[row.length - 1].bar }))}">${lines}<path class="bl" d="M${x0} ${TOP}V${bottom}"/>${out}</svg>`;
}

/** A part written out. pv: the lane from the server · score: engrave.py's · w: "tab", "staff" or "both". */
export function tabHtml(pv, score, w) {
  const left = w === "tab" ? 26 : keyWidth(score.fifths) + 18, bars = barsOf(pv);
  bars[0].first = true;
  return systems(bars, left).map(s => systemSvg(s, pv.tuning || instrument.strings, left, w !== "tab" && score, w === "staff")).join("");
}

const page = (back, title, sub, chips, body, extra = "") => `<div class="report-page sheet"><div class="row-between no-print"><a class="btn small" href="${esc(back)}">← ${esc(t("common.back"))}</a>
    <span class="row">${extra}<button class="btn primary" id="sheetPrint">${esc(t("report_week.print"))}</button></span></div>
  <header class="gl-head"><h1>${esc(title)}</h1>${sub ? `<p class="muted">${esc(sub)}</p>` : ""}${chips}</header>${body}</div>`;

const WAYS = ["tab", "both", "staff"];
const way = v => { try { if (v) localStorage.setItem("guitarr.sheet", v); return WAYS.find(w => w === localStorage.getItem("guitarr.sheet")) || "both"; } catch { return v || "both"; } };

export async function mount(el, { segs, params = {} }) {
  const kind = segs[0], id = decodeURIComponent(segs[1] || "");
  try {
    if (kind === "chart") {
      const [{ chart: c }, db] = await Promise.all([api(`/api/charts/${encodeURIComponent(id)}`), api("/api/chords").catch(() => ({ chords: [] }))]);
      const known = new Map(db.chords.map(x => [x.id, x])), used = new Map();
      for (const b of c.bars) if (b.chord && !used.has(b.chord) && (known.get(b.chord) || b.frets)) used.set(b.chord, known.get(b.chord) || { id: b.chord, frets: b.frets });
      el.innerHTML = page("#/charts", c.mine ? c.title : tc(`charts.${c.id}.title`, c.title), "", chipsHtml({ tuning: c.tuning, bpm: c.bpm, time: c.time || `${c.beats_per_bar}/4`, capo: c.capo }),
        `${strumHtml(c.strum, c.beats_per_bar)}<div class="sheet-chords">${[...used.values()].map(x => `<div class="mini-chord"><b>${esc(x.id)}</b>${chordSvg(x, { size: 84, label: false })}</div>`).join("")}</div>${barsHtml(c)}`);
    } else {
      const base = `/api/songs/${encodeURIComponent(id)}`;
      const [f, tracks] = await Promise.all([api(`${base}/facts`), api(`${base}/tracks`).catch(() => [])]);
      const track = params.track != null && params.track !== "" ? params.track : null;
      const body = { song: id, ...(track != null ? { track } : {}) };
      const [pv, score] = await Promise.all([api("/api/preview", { json: body }), api("/api/score", { json: body })]);
      const name = tracks.find(x => String(x.index) === String(track)) || tracks.find(x => x.name === pv.track) || tracks[0];
      const pick = tracks.length > 1 ? `<label class="field-inline small">${esc(t("practice.track"))} <select id="sheetTrack">${tracks.map(x =>
        `<option value="${x.index}"${x === name ? " selected" : ""}>${esc(x.name || `#${x.index}`)}</option>`).join("")}</select></label>` : "";
      el.innerHTML = page(`#/song/${encodeURIComponent(id)}`, f.title, [f.artist, tracks.length > 1 && name && name.name].filter(Boolean).join(" · "),
        chipsHtml({ tuning: f.tuning, key: f.key, bpm: f.bpm, time: f.time, capo: f.capo }), `<div id="sheetBars"></div>`,
        `${pick}<label class="field-inline small">${esc(t("sheet.way"))} <select id="sheetWay">${WAYS.map(w => `<option value="${w}"${w === way() ? " selected" : ""}>${esc(t(`sheet.way_${w}`))}</option>`).join("")}</select></label>
         <a class="btn small" href="${base}/score.musicxml${track != null ? `?track=${encodeURIComponent(track)}` : ""}" download>${esc(t("sheet.musicxml"))}</a>
         <a class="btn small" href="${base}/part.mid${track != null ? `?track=${encodeURIComponent(track)}` : ""}" download>MIDI</a>`);
      const draw = () => { $("#sheetBars", el).innerHTML = tabHtml(pv, score, way()); };
      draw();
      $("#sheetWay", el).onchange = e => { way(e.target.value); draw(); };
      if (pick) $("#sheetTrack", el).onchange = e => { location.hash = `#/sheet/song/${encodeURIComponent(id)}?track=${e.target.value}`; };
    }
  } catch (e) {
    el.innerHTML = `<div class="gl-head"><h1>${esc(t("sheet.none"))}</h1><p class="muted">${esc(e.message)}</p></div><a class="btn" href="${kind === "chart" ? "#/charts" : "#/library"}">${esc(t("common.back"))}</a>`;
    return;
  }
  $("#sheetPrint", el).onclick = () => window.print();
}
