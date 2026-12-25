// The theory playgrounds: change one thing and see it on the neck, hear it and read what happened.
// The notes, names and shapes come from the server (guitarr/theory.py); nothing here is graded.
import { t } from "../lib/i18n.js";
import { $, $$, api, chordSvg, esc, instrument, NOTE_NAMES, pluck, strum, toast } from "../lib/ui.js";
import { neck } from "../lib/fretboard.js";

const ROOTS = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const PC = Object.fromEntries(ROOTS.map((r, i) => [r, i]));
const LAST = 12;
const pretty = s => String(s).replace(/b(?=\d)|(?<=[A-G])b/g, "♭").replace(/#/g, "♯");
const pick = list => list[Math.floor(Math.random() * list.length)];
const at = (string, fret) => instrument.strings[string - 1] + fret;
const iv = name => t(`quiz.iv_${name}`);

export async function playground(box, mode, params) {
  const root = ROOTS.includes(params.root) ? params.root : mode === "caged" ? "G" : "C";
  if (mode === "chords") return chords(box, root);
  if (mode === "caged") return caged(box, root, params.shape);
  return intervals(box, root);
}

const seg = (id, label, options, on) => `<div class="play-field"><span class="small muted" id="${id}L">${esc(label)}</span>
  <div class="seg wrap" id="${id}" role="group" aria-labelledby="${id}L">${options.map(([v, text]) =>
    `<button type="button" data-v="${esc(v)}" class="${v === on ? "active" : ""}" aria-pressed="${v === on}">${esc(text)}</button>`).join("")}</div></div>`;

function bindSeg(box, id, onPick) {
  const buttons = $$(`#${id} button`, box);
  const show = v => buttons.forEach(b => { b.classList.toggle("active", b.dataset.v === v); b.setAttribute("aria-pressed", String(b.dataset.v === v)); });
  buttons.forEach(b => b.onclick = () => { show(b.dataset.v); onPick(b.dataset.v); });
  return show;
}
const rootSeg = root => seg("pgRoot", t("theory.root"), ROOTS.map(r => [r, pretty(r)]), root);

/** Marks for every position of some pitch classes: tones = Map(pc → {text, kind}). */
function everywhere(tones, last = LAST) {
  return instrument.strings.flatMap((open, i) => Array.from({ length: last + 1 }, (_, f) => f)
    .filter(f => tones.has((open + f) % 12)).map(f => ({ string: i + 1, fret: f, ...tones.get((open + f) % 12) })));
}

/** Runs only the newest of several overlapping requests' results; errors go to the toast. */
function newest() {
  let n = 0;
  return async (ask, use) => {
    const my = ++n;
    try { const r = await ask; if (my === n) use(r); } catch (e) { if (my === n) toast(e.message); }
  };
}

// ------------------------------------------------------------------ intervals: two notes, what's between them
async function intervals(box, rootName) {
  const strings = instrument.strings, low = strings.length - 1;                  // start on the 5th string
  const home = name => ({ string: low, fret: ((PC[name] - strings[low - 1]) % 12 + 12) % 12 });
  let from = home(rootName), to = null, list = [], name = "M3", target = null, waiting = false;
  box.innerHTML = `<div class="panel play-panel">
      <p class="play-say" id="pgSay" aria-live="polite"></p>
      <p class="muted" id="pgFeel"></p>
      <div id="pgNeck"></div>
      <p class="muted small" id="pgHint"></p>
      <div class="row left wrap"><button class="btn primary" id="pgHear">♪ ${esc(t("theory.hear_apart"))}</button>
        <button class="btn" id="pgBoth">♫ ${esc(t("theory.hear_together"))}</button>
        <button class="btn" id="pgFlip">⇅ ${esc(t("theory.flip"))}</button>
        <button class="btn ghost" id="pgDare">${esc(t("theory.dare"))}</button></div>
      <p class="play-dare" id="pgTask" aria-live="polite" hidden></p></div>
    <div class="panel"><h2>${esc(t("theory.pick_interval"))}</h2><div class="iv-grid" id="pgIvs"></div></div>`;
  const run = newest();
  const fb = neck($("#pgNeck", box), { lo: 0, hi: LAST, selectable: true, label: t("theory.intervals"), onToggle: sel => {
    const [string, fret] = sel[0];
    fb.clear();
    if (waiting) { waiting = false; second({ string, fret }); } else { waiting = true; to = null; first({ string, fret }); }
  } });
  const semis = () => at(to.string, to.fret) - at(from.string, from.fret);
  /** The place for the second note closest to the first, on a higher string when there is one. */
  const place = n => {
    const want = at(from.string, from.fret) + n;
    return strings.map((open, i) => ({ string: i + 1, fret: want - open })).filter(p => p.fret >= 0 && p.fret <= LAST)
      .sort((a, b) => Math.abs(a.fret - from.fret) + 3 * Math.abs(from.string - 1 - a.string) - Math.abs(b.fret - from.fret) - 3 * Math.abs(from.string - 1 - b.string))[0];
  };
  const hear = together => {
    const a = at(from.string, from.fret);
    pluck(a);
    if (to) pluck(at(to.string, to.fret), together ? 0.02 : 0.6);
  };
  function first(p) {
    from = p;
    run(api(`/api/theory/intervals?root=${encodeURIComponent(ROOTS[at(p.string, p.fret) % 12])}`), r => { list = r; draw(); });
  }
  function second(p) {                                       // from the lower note to the higher one, whichever came first
    to = p;
    if (semis() < 0) { [from, to] = [to, from]; const f = to; first(from); to = f; }
    const n = semis() % 12 || (semis() ? 12 : 0);
    name = n ? list.find(x => x.semitones === n)?.interval || name : "P1";
    if (target && n) answer();
    draw();
    hear(false);
  }
  function choose(id) {
    name = id;
    waiting = false;
    const n = list.find(x => x.interval === id).semitones;
    to = place(n);
    if (!to) { from = home(ROOTS[at(from.string, from.fret) % 12]); to = place(n); }      // too high up: start again lower
    draw();
  }
  function answer() {
    const ok = name === target, task = $("#pgTask", box);
    task.className = `play-dare ${ok ? "ok" : "err"}`;
    task.textContent = ok ? `✓ ${t("theory.dare_ok")}` : `✕ ${t("theory.dare_iv_no", { got: iv(name), want: iv(target) })}`;
    if (ok) target = null;
  }
  function draw() {
    const root = ROOTS[at(from.string, from.fret) % 12], hit = list.find(x => x.interval === name);
    const marks = [{ ...from, text: pretty(root), kind: "root" }];
    if (to && !(to.string === from.string && to.fret === from.fret)) marks.push({ ...to, text: pretty(hit ? hit.note : NOTE_NAMES[at(to.string, to.fret) % 12]), kind: "right" });
    fb.set(marks);
    const n = to ? semis() : 0;
    $("#pgSay", box).textContent = !to ? t("theory.now_second", { note: pretty(root) }) : name === "P1" || !hit ? `${pretty(root)} · ${iv("P1")}`
      : t("theory.iv_is", { low: pretty(root), high: pretty(hit.note), name: iv(name), n }) + (n > 12 ? ` ${t("theory.plus_octave")}` : "");
    $("#pgFeel", box).textContent = to && hit ? t(`theory.feel_${name}`) : "";
    $("#pgHint", box).textContent = t(waiting ? "theory.hint_second" : "theory.hint_first");
    ["#pgHear", "#pgBoth", "#pgFlip"].forEach(q => { $(q, box).disabled = !to; });
    $("#pgFlip", box).disabled = !to || !hit || name === "P8";
    $("#pgIvs", box).innerHTML = list.map(x => `<button type="button" class="iv-card${to && x.interval === name ? " active" : ""}" aria-pressed="${!!to && x.interval === name}" data-iv="${x.interval}">
      <b>${esc(iv(x.interval))}</b><small>${esc(t("theory.frets", { count: x.semitones }))} · ${esc(pretty(x.note))}</small></button>`).join("");
    $$("[data-iv]", box).forEach(b => b.onclick = () => {
      choose(b.dataset.iv);
      hear(false);
      $(`[data-iv="${b.dataset.iv}"]`, box).focus();
    });
  }
  $("#pgHear", box).onclick = () => hear(false);
  $("#pgBoth", box).onclick = () => hear(true);
  $("#pgFlip", box).onclick = async () => {                  // the upper note becomes the root; the old root goes up an octave
    const flip = list.find(x => x.interval === name).flip, was = name;
    const up = ROOTS[at(to.string, to.fret) % 12];
    run(api(`/api/theory/intervals?root=${encodeURIComponent(up)}`), r => {
      list = r;
      from = home(up);
      choose(flip);
      $("#pgFeel", box).textContent = t("theory.flipped", { was: iv(was), now: iv(flip) });
      hear(false);
    });
  };
  $("#pgDare", box).onclick = () => {
    target = pick(list.filter(x => x.interval !== name)).interval;
    from = home(pick(ROOTS));
    to = null;
    waiting = true;
    const task = $("#pgTask", box);
    task.hidden = false;
    task.className = "play-dare";
    task.textContent = t("theory.dare_iv", { note: pretty(ROOTS[at(from.string, from.fret) % 12]), want: iv(target) });
    first(from);
  };
  await run(api(`/api/theory/intervals?root=${encodeURIComponent(rootName)}`), r => { list = r; choose(name); });
}

// ------------------------------------------------------------------ chords: pick each ingredient
const PARTS = { third: ["M2", "m3", "M3", "P4"], fifth: ["d5", "P5", "A5"], seventh: ["", "M6", "m7", "M7"], extra: ["", "m9", "M9", "A9", "A11"] };
const RECIPES = { maj: ["M3", "P5"], min: ["m3", "P5"], "7": ["M3", "P5", "m7"], maj7: ["M3", "P5", "M7"], m7: ["m3", "P5", "m7"], sus4: ["P4", "P5"],
  sus2: ["M2", "P5"], dim: ["m3", "d5"], aug: ["M3", "A5"], "6": ["M3", "P5", "M6"], m7b5: ["m3", "d5", "m7"], dim7: ["m3", "d5", "M6"], "9": ["M3", "P5", "m7", "M9"] };
const RECIPE_ORDER = ["maj", "min", "sus2", "sus4", "dim", "aug", "6", "7", "maj7", "m7", "m7b5", "dim7", "9"];     // (an object would list "6", "7" and "9" first)
const DEGREES = { M2: "2", m3: "♭3", M3: "3", P4: "4", d5: "♭5", P5: "5", A5: "♯5", M6: "6", m7: "♭7", M7: "7", m9: "♭9", M9: "9", A9: "♯9", A11: "♯11" };

async function chords(box, startRoot) {
  let root = startRoot, now = null, target = null, labels = "degree";
  const has = { third: "M3", fifth: "P5", seventh: "", extra: "" };
  const partText = (part, v) => v ? `${DEGREES[v]} · ${t(`theory.part_${v}`)}` : t("theory.part_none");
  box.innerHTML = `<div class="panel play-panel">
      <div class="play-chord"><div><p class="play-name" id="pgName" aria-live="polite"></p><p id="pgStack" class="stack-line"></p><p class="muted" id="pgFeel"></p><p class="muted small" id="pgAlso"></p></div>
        <div class="row left wrap"><button class="btn primary" id="pgHear">♫ ${esc(t("theory.hear_chord"))}</button><button class="btn" id="pgApart">♪ ${esc(t("theory.hear_apart"))}</button>
          <button class="btn ghost" id="pgDare">${esc(t("theory.dare"))}</button></div></div>
      <p class="play-dare" id="pgTask" aria-live="polite" hidden></p>
      ${rootSeg(root)}
      ${Object.entries(PARTS).map(([part, opts]) => seg(`pg_${part}`, t(`theory.slot_${part}`), opts.map(v => [v, partText(part, v)]), has[part])).join("")}
      <p class="muted small" id="pgExtraWhy">${esc(t("theory.extra_why"))}</p>
    </div>
    <div class="panel"><div class="row-between wrap"><h2>${esc(t("theory.on_neck"))}</h2>${seg("pgLabels", t("theory.show"), [["degree", t("theory.show_degree")], ["note", t("theory.show_note")]], labels)}</div>
      <div id="pgNeck"></div><p class="muted small">${esc(t("theory.neck_hint"))}</p></div>
    <div class="panel"><h2>${esc(t("theory.shapes"))}</h2>${instrument.tuning !== "standard" ? `<p class="callout small">${esc(t("chords.standard_note"))}</p>` : ""}<div class="mini-chords cf-grid" id="pgShapes"></div></div>
    <div class="panel"><h2>${esc(t("theory.recipes"))}</h2><div class="row left wrap" id="pgRecipes">${RECIPE_ORDER.map(q => `<button class="btn small" data-q="${q}">${esc(t(`theory.q_${q}`))}</button>`).join("")}</div></div>`;
  const run = newest(), fb = neck($("#pgNeck", box), { lo: 0, hi: LAST, label: t("theory.on_neck") });
  const show = Object.fromEntries(Object.keys(PARTS).map(part => [part, bindSeg(box, `pg_${part}`, v => {
    has[part] = v;
    if (part === "seventh" && !["m7", "M7"].includes(v)) { has.extra = ""; show.extra(""); }     // tensions sit on top of a 7th
    update(true);
  })]));
  const midi = () => now.tones.map(x => 48 + PC_OF(root) + x.semitones);
  const PC_OF = r => (PC[r] > 7 ? PC[r] - 12 : PC[r]);          // between E and G♯, in the middle of the guitar
  const hear = apart => now && midi().forEach((p, k) => pluck(p, apart ? k * 0.45 : k * 0.03, 0.28));
  function set(ivs) {
    has.third = ivs.find(x => PARTS.third.includes(x));
    has.fifth = ivs.find(x => PARTS.fifth.includes(x));
    has.seventh = ivs.find(x => PARTS.seventh.includes(x)) || "";
    has.extra = ivs.find(x => PARTS.extra.includes(x)) || "";
    Object.keys(PARTS).forEach(p => show[p](has[p]));
    update(true);
  }
  function drawNeck() {
    fb.set(everywhere(new Map(now.tones.map(x => [x.pc, { text: pretty(labels === "degree" ? x.degree : x.note), kind: x.interval === "P1" ? "root" : "right" }]))));
  }
  async function update(sound) {
    $$("#pg_extra button", box).forEach(b => { b.disabled = !!b.dataset.v && !["m7", "M7"].includes(has.seventh); });
    $("#pgExtraWhy", box).hidden = ["m7", "M7"].includes(has.seventh);
    const sixth = has.seventh === "M6" && has.third === "m3" && has.fifth === "d5" ? "d7" : has.seventh;     // over a diminished triad it's written ♭♭7
    const ivs = ["P1", has.third, has.fifth, sixth, has.extra].filter(Boolean);
    await run(api(`/api/theory/build?root=${encodeURIComponent(root)}&intervals=${ivs.join(",")}`), r => {
      now = r;
      $("#pgName", box).textContent = r.symbol ? pretty(r.symbol) : t("theory.no_name");
      $("#pgStack", box).innerHTML = r.tones.map((x, k) => `${k ? `<span class="step">+${r.steps[k - 1].semitones}</span>` : ""}<span class="tone"><b>${esc(pretty(x.note))}</b><small>${esc(pretty(x.degree))}</small></span>`).join("");
      $("#pgFeel", box).textContent = r.quality ? t(`theory.qfeel_${r.quality}`, { defaultValue: "" }) : t("theory.no_name_why");
      $("#pgAlso", box).textContent = r.others.length ? t("theory.also", { names: r.others.map(pretty).join(", ") }) : "";
      $("#pgShapes", box).innerHTML = r.shapes.length ? r.shapes.map(f => `<div class="mini-chord cf-card">${chordSvg({ id: r.symbol, frets: f }, { size: 100 })}
        <button class="btn small" data-play="${f.join(",")}" aria-label="${esc(t("tools.cf_play", { name: r.symbol }))}">▶</button></div>`).join("") : `<p class="muted">${esc(t("theory.no_shapes"))}</p>`;
      $$("[data-play]", box).forEach(b => b.onclick = () => strum({ frets: b.dataset.play.split(",").map(Number) }));
      drawNeck();
      if (target) check();
      if (sound) hear(false);
    });
  }
  function check() {
    if (now.quality !== target.q || root !== target.root) return;
    const task = $("#pgTask", box);
    task.className = "play-dare ok";
    task.textContent = `✓ ${t("theory.dare_ok")}`;
    target = null;
  }
  bindSeg(box, "pgRoot", v => { root = v; update(true); });
  bindSeg(box, "pgLabels", v => { labels = v; if (now) drawNeck(); });
  $$("#pgRecipes [data-q]", box).forEach(b => b.onclick = () => set(RECIPES[b.dataset.q]));
  $("#pgHear", box).onclick = () => hear(false);
  $("#pgApart", box).onclick = () => hear(true);
  $("#pgDare", box).onclick = () => {
    target = { q: pick(RECIPE_ORDER.filter(q => !now || q !== now.quality)), root: pick(ROOTS) };
    const task = $("#pgTask", box);
    task.hidden = false;
    task.className = "play-dare";
    task.textContent = t("theory.dare_chord", { root: pretty(target.root), quality: t(`theory.q_${target.q}`) });
  };
  await update(false);
}

// ------------------------------------------------------------------ CAGED: one chord, five places
async function caged(box, startRoot, startShape) {
  let root = startRoot, quality = "maj", shapes = [], k = 0, labels = "degree", scale = false;
  box.innerHTML = `<div class="panel play-panel">
      ${instrument.tuning !== "standard" ? `<p class="callout small">${esc(t("chords.standard_note"))}</p>` : ""}
      ${rootSeg(root)}${seg("pgQ", t("theory.quality"), [["maj", t("theory.q_maj")], ["min", t("theory.q_min")]], quality)}
      <div class="caged-now"><button class="btn" id="pgDown">← ${esc(t("theory.down_neck"))}</button>
        <div><p class="play-say" id="pgSay" aria-live="polite"></p><p class="muted" id="pgWhere"></p></div>
        <button class="btn" id="pgUp">${esc(t("theory.up_neck"))} →</button></div>
      <div class="seg wrap caged-shapes" id="pgShapes" role="group" aria-label="${esc(t("theory.shape"))}"></div>
      <div id="pgNeck"></div>
      <div class="row left wrap"><button class="btn primary" id="pgChord">♫ ${esc(t("theory.hear_chord"))}</button><button class="btn" id="pgNotes">♪ ${esc(t("theory.hear_apart"))}</button>
        <label class="check"><input type="checkbox" id="pgScale"> ${esc(t("theory.with_scale"))}</label>
        ${seg("pgLabels", t("theory.show"), [["degree", t("theory.show_degree")], ["note", t("theory.show_note")]], labels)}</div></div>
    <div class="panel caged-grip"><div id="pgGrip"></div><div><h2>${esc(t("theory.how_play"))}</h2><p id="pgHow"></p><p class="muted small">${esc(t("theory.caged_tip"))}</p></div></div>`;
  const run = newest(), fb = neck($("#pgNeck", box), { lo: 0, hi: 15, label: t("theory.caged") });
  const cur = () => shapes[k], m = () => (quality === "min" ? "m" : "");
  const show = x => pretty(labels === "degree" ? x.degree : NOTE_NAMES[x.pitch % 12]);
  function draw() {
    if (!cur()) return;                                       // still loading
    const c = cur(), key = x => `${x.string}:${x.fret}`, inside = new Set(c.tones.map(key));
    const marks = c.tones.map(x => ({ string: x.string, fret: x.fret, text: show(x), kind: x.degree === "1" ? "root" : "right" }));
    if (scale) marks.push(...c.scale.filter(x => !inside.has(key(x))).map(x => ({ string: x.string, fret: x.fret, text: show(x), kind: "mark" })));
    const used = new Set(marks.map(key));                    // the other shapes, faint: where you can go next
    shapes.forEach(o => o !== c && o.tones.forEach(x => { if (!used.has(key(x))) { used.add(key(x)); marks.push({ string: x.string, fret: x.fret, text: "", kind: "ghost" }); } }));
    fb.set(marks);
    const wrap = $("#pgNeck .neck-wrap", box);               // on a phone: bring the shape into view
    wrap.scrollLeft = (instrument.left_handed ? 1 - (c.lo + c.hi) / 30 : (c.lo + c.hi) / 30) * wrap.scrollWidth - wrap.clientWidth / 2;
    $("#pgSay", box).textContent = t("theory.shape_is", { chord: pretty(root) + m(), shape: c.shape + m() });
    $("#pgWhere", box).textContent = t("theory.shape_where", { string: c.string, fret: c.root_fret, lo: c.lo, hi: c.hi });
    $("#pgShapes", box).innerHTML = shapes.map((x, i) => `<button type="button" data-k="${i}" class="${i === k ? "active" : ""}" aria-pressed="${i === k}">${esc(t("theory.shape_n", { shape: x.shape + m(), fret: x.lo }))}</button>`).join("");
    $$("#pgShapes button", box).forEach(b => b.onclick = () => { go(+b.dataset.k); $(`#pgShapes [data-k="${k}"]`, box).focus(); });
    $("#pgDown", box).disabled = k === 0;
    $("#pgUp", box).disabled = k === shapes.length - 1;
    $("#pgGrip", box).innerHTML = c.grip ? chordSvg({ id: pretty(root) + m(), frets: c.grip }, { size: 130 }) : "";
    $("#pgHow", box).textContent = t(c.grip ? `theory.grip_${c.shape}` : "theory.grip_none");
  }
  const hear = apart => {
    const c = cur();
    if (!c) return;
    if (!apart && c.grip) return strum({ frets: c.grip });
    const notes = [...new Set((apart && scale ? c.scale : c.tones).map(x => x.pitch))].sort((a, b) => a - b);
    notes.forEach((p, i) => pluck(p, i * (apart ? 0.28 : 0.02), 0.28));
  };
  function go(i) { if (!shapes[i]) return; k = i; draw(); hear(false); }
  const load = async first => {
    const was = first || cur()?.shape;
    await run(api(`/api/theory/caged?root=${encodeURIComponent(root)}&quality=${quality}`), r => {
      shapes = r;
      k = Math.max(0, shapes.findIndex(x => x.shape === was));
      draw();
    });
  };
  bindSeg(box, "pgRoot", v => { root = v; load(); });
  bindSeg(box, "pgQ", v => { quality = v; load(); });
  bindSeg(box, "pgLabels", v => { labels = v; draw(); });
  $("#pgUp", box).onclick = () => go(k + 1);
  $("#pgDown", box).onclick = () => go(k - 1);
  $("#pgScale", box).onchange = e => { scale = e.target.checked; draw(); };
  $("#pgChord", box).onclick = () => hear(false);
  $("#pgNotes", box).onclick = () => hear(true);
  await load(startShape || "E");
}
