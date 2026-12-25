/* guitarr — listening views: practice, analyze, tuner and history (settings in settings.js).
   Dependency-free ES module: vanilla JS + canvas + SVG. The router (main.js) calls
   showListenerView / hideListenerViews. All user-facing text goes through i18n. */
import { errorText, issueText, msgIsError, msgText, t, tc } from "./lib/i18n.js";
import { inputSocket, isService, sourceName, startLive, stopInput } from "./lib/browser-input.js";
import { $, $$, api, audioCtx, esc, instrument, noteName, progressChanged, toast } from "./lib/ui.js";
import { SongGuitar, soundOf } from "./lib/song-guitar.js";
import { Band } from "./lib/band.js";
import { barAt, instrumentName, marks, place, renderBand } from "./lib/band-panel.js";
import { drawLane, laneAt, laneLayout } from "./lib/tablane.js";
import { bindTakePlayers, grooveHtml, takePlayer, timingVerdictHtml } from "./lib/take.js";
import { touchHtml } from "./lib/touch.js";
import { toneSuggestion } from "./lib/tone.js";
import { bindMix, mixHtml } from "./lib/mixdown.js";
import { barPlayerHtml, bindBarPlayer, stopBarPlayer } from "./lib/bar-player.js";
import { songRecording } from "./lib/recording.js";
import { keepAwake } from "./lib/awake.js";
import { initPedal } from "./lib/pedal.js";
import { renderLoops } from "./lib/loops.js";
import { renderSpots } from "./lib/spots.js";
import { resumeHtml } from "./lib/resume.js";
import { openTabEditor } from "./lib/tab-editor.js";
import { loadSettings, refreshDevicePill, stopTest } from "./settings.js";

// Reads a color token and normalizes it to #rrggbb (accepts hsl/rgb) so a hex alpha can be appended.
const _cc = document.createElement("canvas").getContext("2d");
const css = v => {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  if (!raw) return raw;
  _cc.fillStyle = "#000"; _cc.fillStyle = raw;
  return _cc.fillStyle;
};
const alpha = (c, a) => /^#[0-9a-f]{6}$/i.test(c) ? c + a : c;
const fmtPct = v => v == null ? "—" : `${Math.round(v)}%`;
const signed = v => `${v > 0 ? "+" : ""}${Math.round(v)}`;

const STATUS_COLOR = () => ({
  pending: css("--muted"), ok: css("--gl-ok"), octave: css("--gl-octave"), fixed: css("--gl-ok"),
  wrong: css("--gl-err"), missed: css("--gl-err"), timing: css("--gl-warn"), extra: css("--gl-info"),
  missing: css("--gl-err"), masked: css("--muted"), outside: css("--border"),
});
const ICON = { wrong: "✗", missed: "∅", missing: "∅", fixed: "↻", timing: "⏱", extra: "+", octave: "↕", ok: "✓" };

let isReady;
const ready = new Promise(r => { isReady = r; });       // the songs are loaded (see init)

// ------------------------------------------------------------------ navigation (driven by main.js)
const VIEWS = ["practice", "analyze", "tuner", "history", "settings"];
export const LISTENER_ROUTES = VIEWS;

export function hideListenerViews() {
  $$(".gl-view").forEach(v => (v.hidden = true));
  document.body.classList.remove("is-live");
  stopHearing();
  stopBarPlayer();
  stopTuner();
  stopTest();
}

export function showListenerView(view, params = {}) {
  $$(".gl-view").forEach(v => (v.hidden = v.id !== "view-" + view));
  if (view === "history") loadHistory();
  if (view === "settings") loadSettings();
  if (view === "analyze") loadTakes();
  if (view !== "practice") stopHearing();
  stopBarPlayer();
  document.body.classList.toggle("is-live", view === "practice" && App.live);
  if (view !== "tuner") stopTuner();
  if (view !== "settings") stopTest();
  if (view === "practice" && (params.chart || params.song || params.demo || params.resume)) openPractice(params);
  else if (view === "practice") offerResume();
  if (view !== "practice") closeEditor();
  requestAnimationFrame(() => drawTab());
}

/** A link to practice something: the demo, a chart or a song, or some of its bars. */
async function openPractice(params) {
  await ready;                                  // the songs and your settings for them are loaded
  if (App.live) return toast(t("errors.busy"));
  if (params.demo) return loadDemo();
  $("#pResume").hidden = true;
  if (params.resume) {
    history.replaceState(null, "", "#/practice");
    const r = await api("/api/resume").catch(() => null);
    return r ? resume(r) : toast(t("resume.gone"));
  }
  if (params.speed) {                            // a goal or a review: these bars, this way, at this speed
    history.replaceState(null, "", "#/practice");
    return resume({ song: params.song, chart: params.chart, start_bar: params.from, end_bar: params.to, track: params.track, mode: params.mode || "tempo", speed: params.speed / 100 });
  }
  if (params.from) {
    history.replaceState(null, "", "#/practice");
    return practiceBars(params.chart ? `chart:${params.chart}` : params.song, +params.from, +(params.to || params.from));
  }
  if (params.chart) return useChart(params.chart);
  if (!(await haveSong(params.song))) return toast(t("song.not_found"));
  leaveChart();
  $("#pSong").value = params.song;
  songPageLink();
  await onSongChange("p");
}

/** Whether that song is there; one that has just been made may not be on the list yet. */
async function haveSong(name) {
  const there = () => App.songs.some(s => s.name === name);
  if (!there()) await loadSongs().catch(() => {});
  return there();
}

/** The song or chart you practiced last, with its bars, track and speed: offered until you pick something. */
async function offerResume() {
  await ready;
  const r = App.live ? null : await api("/api/resume").catch(() => null), box = $("#pResume");
  const here = r && (App.chart ? r.chart === App.chart.id : r.song === $("#pSong").value) && String(r.start_bar || "") === $("#pStart").value && String(r.end_bar || "") === $("#pEnd").value;
  box.hidden = !r || App.live || (here && !r.start_bar && !r.end_bar && r.mode === App.mode) || !!(here && r.start_bar);
  if (!box.hidden) box.innerHTML = `<span>${resumeHtml(r)}</span><b>${esc(t("resume.go"))} →</b>`;
}
async function resume(r) {
  if (App.live) return toast(t("errors.busy"));
  if (r.chart) await useChart(r.chart);
  else {
    if (!(await haveSong(r.song))) return toast(t("song.not_found"));
    leaveChart();
    $("#pSong").value = r.song;
    songPageLink();
    await onSongChange("p");
  }
  await openBars(r);
}
/** Bars, track, mode and speed at once. */
async function openBars({ start_bar, end_bar, track, mode, speed }) {
  if (track != null && $(`#pTrack option[value="${CSS.escape(track)}"]`)) $("#pTrack").value = track;
  $("#pStart").value = start_bar ?? "";
  $("#pEnd").value = end_bar ?? "";
  if (mode) setMode(mode);
  if (speed) { $("#pSpeed").value = Math.round(speed * 100); $("#pSpeed").dispatchEvent(new Event("input")); }
  await loadPreview();
}

function show(view) {
  const h = "#/" + view;
  if (location.hash !== h) location.hash = h;
}

// ------------------------------------------------------------------ songs (shared)
export const App = { songs: [], takes: [], preview: null, lane: null, snap: null, layout: null, k: 0, x: 0, live: false, mode: "wait",
                     errorsAt: new Map() };      // errorsAt: bar → mistakes of the last session

async function loadSongs(select) {
  App.songs = await api("/api/songs");
  for (const sel of $$(".songSelect")) {
    const cur = select || sel.value;
    sel.innerHTML = App.songs.length
      ? App.songs.map(s => `<option value="${esc(s.name)}">${esc(s.private ? t("practice.song_here", { name: s.title || s.name }) : s.title || s.name)}</option>`).join("")
      : `<option value="">${esc(t("practice.no_songs_option"))}</option>`;
    if (cur && App.songs.some(s => s.name === cur)) sel.value = cur;
  }
  showEmptyPractice();
}

function showEmptyPractice() {
  const empty = !App.songs.length && !App.chart;
  $("#pEmpty").hidden = !empty;
  $("#pStage").classList.toggle("is-empty", empty);
  if (empty) $("#nowWhere").textContent = t("practice.upload_or_demo");
}

window.addEventListener("guitarr:songs", () => loadSongs().catch(() => {}));     // renamed or deleted in the library

let demoLoading = false;
async function loadDemo() {
  if (demoLoading || App.live) return;
  demoLoading = true;
  history.replaceState(null, "", "#/practice");
  try {
    const r = await api("/api/demo", { method: "POST" });
    leaveChart();
    await loadSongs(r.song);
    await loadTakes();
    $("#pSimulate").value = r.take;
    await onSongChange("p");
    $("#log").innerHTML = `<li class="info">${esc(t("practice.demo_ready"))}</li>`;
    toast(t("practice.demo_loaded"), true);
  } catch (e) { toast(e.message); }
  finally { demoLoading = false; }
}
$("#demoBtn").addEventListener("click", loadDemo);

for (const up of $$(".songUpload")) {
  up.addEventListener("change", async () => {
    const f = up.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    try {
      const { keepNew, PRIVATE_EXT } = await import("./lib/private-songs.js");
      const r = (await isService()) && PRIVATE_EXT.test(f.name)
        ? { name: (await keepNew(f)).name, kept: true }       // a score: it stays in this browser
        : await api("/api/songs", { method: "POST", body: fd });
      await loadSongs(r.name);
      await onSongChange("p");
      await onSongChange("a");
      toast(t(r.kept ? "practice.kept_here" : "practice.uploaded", { name: r.name }), true);
    } catch (e) { toast(e.message); }
    up.value = "";
  });
}

async function loadTracks(prefix) {
  const song = $(`#${prefix}Song`).value;
  const wrap = $(`#${prefix}TrackWrap`), sel = $(`#${prefix}Track`);
  sel.innerHTML = "";
  wrap.hidden = true;
  if (!song) return;
  try {
    const tracks = await api(`/api/songs/${encodeURIComponent(song)}/tracks`);
    if ($(`#${prefix}Song`).value !== song || (prefix === "p" && App.chart)) return;     // you picked something else meanwhile
    if (tracks.length > 1) {
      sel.innerHTML = tracks.map(tr => `<option value="${tr.index}" data-name="${esc(tr.name)}">${tr.index}. ${esc(tr.name)} — ${esc(tr.kind)} (${tr.notes})</option>`).join("");
      const g = tracks.find(tr => /guitar|strings/i.test(tr.kind));
      if (g) sel.value = g.index;
      wrap.hidden = false;
    }
  } catch (e) { toast(e.message); }
}

function applyPreset(prefix) {
  const s = App.songs.find(x => x.name === $(`#${prefix}Song`).value);
  const p = (s && s.preset) || {};
  if (p.track != null && $(`#${prefix}Track`).querySelector(`option[value="${p.track}"]`)) $(`#${prefix}Track`).value = p.track;
  $(`#${prefix}Start`).value = p.start_bar ?? "";
  $(`#${prefix}End`).value = p.end_bar ?? "";
  $(`#${prefix}Transpose`).value = p.transpose ?? 0;
  if (prefix === "p") {
    if (p.mode) setMode(p.mode);
    if (p.speed) { $("#pSpeed").value = Math.round(p.speed * 100); $("#pSpeed").dispatchEvent(new Event("input")); }
  }
}

async function onSongChange(prefix) {
  const song = $(`#${prefix}Song`).value;
  await loadTracks(prefix);
  if ($(`#${prefix}Song`).value !== song || (prefix === "p" && App.chart)) return;
  applyPreset(prefix);
  if (prefix === "p") {
    const s = App.songs.find(x => x.name === $("#pSong").value);
    toneSuggestion($("#pTone"), s && s.preset && s.preset.tone);
    record.load(song);
    await loadBand(song);
    if ($("#pSong").value === song && !App.chart) loadPreview();
  }
}

// ------------------------------------------------------------------ charts
async function useChart(id) {
  try {
    const { chart } = await api(`/api/charts/${encodeURIComponent(id)}`);
    const info = { ...chart, bars: chart.bars.length };
    App.chart = info;
    closeBand();
    record.load("");
    showEmptyPractice();
    $("#pBackingWrap").hidden = false;
    $("#pChartBanner").hidden = false;
    $("#pSongField").hidden = true;
    $("#pTrackWrap").hidden = true;
    $("#pChartTitle").textContent = tc(`charts.${info.id}.title`, info.title);
    $("#pChartInfo").textContent = [info.artist, `♩=${info.bpm}`, info.capo ? t("charts.capo", { n: info.capo }) : "",
      t("charts.n_chords", { count: info.bars }), info.missing.length ? t("charts.no_fingering", { chords: info.missing.join(", ") }) : ""]
      .filter(Boolean).join(" · ");
    setMode("tempo");
    $("#pLoop").checked = false;
    $("#pStart").value = ""; $("#pEnd").value = "";
    $("#pTranspose").value = 0;
    const note = info.note ? tc(`charts.${info.id}.note`, info.note) : t("practice.chart_hint");
    $("#log").innerHTML = `<li class="muted">${esc(note)}</li>`;
    toneSuggestion($("#pTone"), info.tone);
    loadPreview();
  } catch (e) { toast(e.message); }
}
/** From a chart back to the songs. */
function leaveChart() {
  App.chart = null;
  laneHint();
  $("#pChartBanner").hidden = true;
  $("#pBackingWrap").hidden = true;
  $("#pSongField").hidden = false;
}
$("#pChartClear").addEventListener("click", () => {
  if (App.live) return;
  if (hearing) stopHearing();
  leaveChart();
  history.replaceState(null, "", "#/practice");
  if (App.songs.length) onSongChange("p");
  else { closeBand(); App.lane = App.layout = App.preview = null; renderBars(); drawTab(); }
  showEmptyPractice();
});

function refBody(prefix) {
  if (prefix === "p" && App.fix) return { ...pickedBody(prefix), fix: App.fix };
  return pickedBody(prefix);
}
function pickedBody(prefix) {
  if (prefix === "p" && App.chart) {
    return { chart: App.chart.id, start_bar: $("#pStart").value || null, end_bar: $("#pEnd").value || null,
             transpose: $("#pTranspose").value || 0 };
  }
  const tw = $(`#${prefix}TrackWrap`);
  return {
    ...(prefix === "p" && $("#pLevel").value !== "full" ? { level: $("#pLevel").value } : {}),
    song: $(`#${prefix}Song`).value,
    track: tw.hidden ? null : $(`#${prefix}Track`).value,
    start_bar: $(`#${prefix}Start`).value || null,
    end_bar: $(`#${prefix}End`).value || null,
    transpose: $(`#${prefix}Transpose`).value || 0,
  };
}

$("#pSong").addEventListener("change", () => onSongChange("p"));
// the song page: what the file says, progress per section, videos (not for the built-in charts)
const songPageLink = () => { const a = $("#pSongPage"), v = $("#pSong").value; if (a) { a.hidden = !v; a.href = `#/song/${encodeURIComponent(v)}`; } };
$("#pSong").addEventListener("change", songPageLink);
setInterval(songPageLink, 1000);
$("#aSong").addEventListener("change", () => onSongChange("a"));
$("#pTrack").addEventListener("change", loadPreview);
$("#pStart").addEventListener("change", loadPreview);
$("#pEnd").addEventListener("change", loadPreview);

// ------------------------------------------------------------------ preview (static tab)
function groupEvents(notes) {
  const evs = [];
  for (const n of notes) {
    const last = evs[evs.length - 1];
    if (last && n.s - last.time <= 0.035) {
      if (!last.pitches.includes(n.p)) { last.pitches.push(n.p); last.starts.push(n.s); last.rings.push(n.r); last.vels.push(n.v); last.ids.push(n.id); last.tab.push([n.string, n.fret, n.marks]); last.ends.push(n.e); }
    } else evs.push({ time: n.s, pitches: [n.p], starts: [n.s], ids: [n.id], rings: [n.r], vels: [n.v], tab: [[n.string, n.fret, n.marks]], ends: [n.e], status: "pending", name: n.label });
  }
  return evs.map((e, i) => ({ ...e, i, label: e.name || [...e.pitches].sort((a, b) => a - b).map(noteName).join("+") }));
}

let previewSeq = 0;
async function loadPreview() {
  if (App.live) return;
  const my = ++previewSeq;
  if (App.fix && App.fix.of !== `${$("#pTrack").value}|${App.chart ? App.chart.id : $("#pSong").value}|${$("#pStart").value}-${$("#pEnd").value}`) leaveFix();      // you picked something else
  const body = refBody("p");
  if (!body.song && !body.chart) return;
  if (band && !body.start_bar && !body.end_bar) body.until_bar = band.info.bars.length - 1;      // the part inside the whole song
  try {
    const pv = await api("/api/preview", { json: body });
    if (my !== previewSeq || App.live) return;          // something else was picked, or you started
    const what = body.chart ? `chart:${body.chart}` : body.song;
    // the band and the recording go on with the other instrument's tab
    if (hearing && !(band && hearing.record && App.what === what)) stopHearing();
    if (App.what !== what) { App.what = what; App.errorsAt.clear(); $("#liveReport").hidden = true; }
    App.preview = pv;
    App.lane = groupEvents(pv.notes);
    App.layout = App.lane.length ? laneLayout(pv, App.lane) : null;
    App.k = 0;
    App.snap = null;
    if (band) followBand();
    App.x = targetX();
    renderBars();
    showLoops();
    showSpots();
    showLevel();
    $("#tabEditRow").hidden = !!body.chart || !!body.level || editing || !!App.fix;
    if (editing && (body.chart || body.song !== editor?.song || (body.track || null) !== editor.track)) closeEditor();
    laneHint();
    soundHint();
    showWhat();
    drawTab();
  } catch (e) {
    toast(e.message);
    if (my !== previewSeq || App.live || App.what === (body.chart ? `chart:${body.chart}` : body.song)) return;
    if (hearing) stopHearing();
    App.preview = App.lane = App.layout = App.what = null;            // not the tab of the song you had before
    $("#nowNote").firstChild.textContent = "—";
    $("#nowWhere").textContent = e.message;
    $("#tabEditRow").hidden = $("#spots").hidden = $("#loopList").hidden = true;
    renderBars();
    drawTab();
  }
}

// ------------------------------------------------------------------ the passages you keep missing
function showSpots() {
  if (App.fix) return ($("#spots").hidden = true);
  renderSpots($("#spots"), App.chart ? `chart:${App.chart.id}` : `song:${$("#pSong").value}`, startFix);
}
let beforeFix = null;                       // the options you had, to put them back
async function startFix(s) {
  if (App.live) return toast(t("errors.busy"));
  closeEditor();
  if (band) closeBand();
  beforeFix = { mode: App.mode, speed: $("#pSpeed").value, trainer: $("#pTrainer").checked, loop: $("#pLoop").checked, max: $("#pMax").value };
  if (!App.chart && s.track != null && !$("#pTrackWrap").hidden) {
    const o = [...$("#pTrack").options].find(x => x.dataset.name === s.track || x.value === s.track);
    if (o) $("#pTrack").value = o.value;
  }
  App.fix = { id: s.id, from: s.from, to: s.to, of: `${$("#pTrack").value}|${App.chart ? App.chart.id : $("#pSong").value}|${$("#pStart").value}-${$("#pEnd").value}` };
  setMode("tempo");
  $("#pSpeed").value = Math.round(s.speed * 100); $("#pSpeedVal").textContent = `${$("#pSpeed").value}%`;
  $("#pMax").value = 100;
  $("#pTrainer").checked = $("#pLoop").checked = true; $("#trainerOpts").hidden = false;
  $("#liveReport").hidden = true;
  const box = $("#fixOn");
  box.hidden = false;
  box.innerHTML = `<span>${esc(t("spots.on", { n: s.bar, pct: Math.round(s.speed * 100) }))}</span><button type="button" class="btn small" id="fixOff">${esc(t("spots.off"))}</button>`;
  $("#fixOff").onclick = async () => { leaveFix(); await loadPreview(); };
  await loadPreview();
  box.scrollIntoView({ behavior: "smooth", block: "center" });
}
function leaveFix() {
  if (!App.fix) return;
  App.fix = null;
  $("#fixOn").hidden = true;
  setMode(beforeFix.mode);
  $("#pSpeed").value = beforeFix.speed; $("#pSpeedVal").textContent = `${beforeFix.speed}%`;
  $("#pTrainer").checked = beforeFix.trainer; $("#trainerOpts").hidden = !beforeFix.trainer;
  $("#pLoop").checked = beforeFix.loop; $("#pMax").value = beforeFix.max;
  if (!App.chart) loadBand($("#pSong").value);
}

function showLoops() {
  if (App.fix) return ($("#loopList").hidden = true);
  const pv = App.preview, ref = App.chart ? `chart:${App.chart.id}` : `song:${$("#pSong").value}`;
  const track = () => App.chart || $("#pTrackWrap").hidden ? null : $("#pTrack").value;
  renderLoops($("#loopList"), { ref, track, range: () => { const [a, z] = pickedBars(); return pv.song_bars[0] === pv.song_bars[1] || (a <= pv.song_bars[0] && z >= pv.song_bars[1]) ? null : [a, z]; },
    open: x => { if (App.live) return; $("#pLoop").checked = true; openBars({ ...x, mode: x.speed ? "tempo" : null }); } });
}

// ------------------------------------------------------------------ correcting the tab
let editing = false, editor = null;
function closeEditor() {
  if (!editing) return;
  editing = false;
  editor = null;
  $("#tabEdit").hidden = true;
  $("#tabEditRow").hidden = !!App.chart || !App.lane;
  cv.classList.remove("editing");
}
$("#tabEditBtn").addEventListener("click", async () => {
  if (App.live || !App.lane || App.chart) return;
  stopHearing();
  const b = refBody("p");
  const go = k => { App.k = Math.max(0, Math.min(App.lane.length - 1, k)); App.x = App.layout.xAt(App.lane[App.k].time); drawTab(); };
  try {
    editing = true;
    const own = { song: b.song, track: b.track || null, draw() {} };
    editor = own;
    Object.assign(own, await openTabEditor($("#tabEdit"), {
      song: b.song, track: own.track, event: () => App.lane && App.lane[App.k], tuning: () => App.preview.tuning, step: d => go(App.k + d),
      where: time => { const d = App.preview.downbeats, i = Math.max(0, d.findLastIndex(x => x <= time + 0.001)); return [App.preview.first_bar + i, Math.round((App.layout.beatAt(time) - App.layout.beatAt(d[i])) * 4) / 4 + 1]; },
      changed: async () => { const time = App.lane[App.k]?.time ?? 0; await loadPreview(); const k = App.lane.findLastIndex(e => e.time <= time + 0.02); go(k); },
      close: () => { closeEditor(); $("#tabEditBtn").focus(); },
    }));
    if (editor !== own) return;
    $("#tabEditRow").hidden = true;
    cv.classList.add("editing");
    drawTab();
  } catch (e) { closeEditor(); toast(e.message); }
});

/** The version of the song you play: as it is, with fewer notes, or the one that grows with you. */
function showLevel() {
  const box = $("#pLevel"), v = App.preview && App.preview.level;
  if (!box.options.length || box.dataset.lang !== document.documentElement.lang) {
    const was = box.value || "full";
    box.dataset.lang = document.documentElement.lang;
    box.innerHTML = ["full", "easy", "medium", "grow"].map(l => `<option value="${l}">${esc(t(`practice.level_${l}`))}</option>`).join("");
    box.value = was;
  }
  $("#pLevelWrap").hidden = !!App.chart || !!App.fix;
  $("#pLevelHint").hidden = !v;
  if (v) $("#pLevelHint").textContent = t("practice.level_hint", { level: t(`practice.level_${v.now}`), kept: v.kept, of: v.of }) + (box.value === "grow" && v.now !== "full" ? ` ${t("practice.level_next")}` : "");
}
$("#pLevel").addEventListener("change", () => { if (!App.live) loadPreview(); });
/** Bars you play from memory: the ones hidden so far. */
const isHidden = e => {
  const m = App.live && App.snap && App.snap.memory;
  if (!m || !m.hidden.length || e.status !== "pending" || (e.errors || 0) >= 3) return false;       // stuck on it: there it is
  const d = App.preview.downbeats, i = d.findLastIndex(x => x <= e.time + 0.02);
  return m.hidden.includes(App.preview.first_bar + Math.max(0, i));
};

/** Above the tab, when nothing is playing: the first note and what the piece is. */
function showWhat() {
  const pv = App.preview;
  $("#nowNote").firstChild.textContent = App.lane.length ? App.lane[0].label : "—";
  const name = App.chart ? $("#pChartTitle").textContent : pv.name;
  $("#nowWhere").textContent = [name + (pv.track ? " · " + pv.track : ""),
    t("practice.bars_range", { from: pv.first_bar, to: pv.last_bar }),
    band && bandEntry() > band.info.bars[pv.first_bar - 1] + 0.01 ? t("band.enters", { bar: barAt(band.info.bars, bandEntry()) }) : "",
    t(App.chart ? "practice.n_chords" : "practice.n_notes", { count: App.lane.length }), `♩=${pv.bpm}`].filter(Boolean).join(" · ");
  $("#lastMsg").textContent = $("#chips").innerHTML = "";
  $("#speedBadge").hidden = true;
}

// ------------------------------------------------------------------ mode / options
window.addEventListener("guitarr:wording", () => {       // the two hints written from here
  $("#pModeHint").textContent = t(`practice.${App.mode}_hint`);
  if (App.preview) renderBars();
  soundHint();
});
function setMode(m) {
  App.mode = m;
  $$("#pMode button").forEach(b => {
    b.classList.toggle("active", b.dataset.mode === m);
    b.setAttribute("aria-pressed", String(b.dataset.mode === m));
  });
  $("#pModeHint").textContent = t(`practice.${m}_hint`);
  $("#tempoOpts").hidden = m !== "tempo";
  laneHint();
}
$$("#pMode button").forEach(b => b.addEventListener("click", () => setMode(b.dataset.mode)));
setMode(App.mode);
$("#pSpeed").addEventListener("input", () => ($("#pSpeedVal").textContent = $("#pSpeed").value + "%"));
$("#pTrainer").addEventListener("change", () => {
  $("#trainerOpts").hidden = !$("#pTrainer").checked;
  if ($("#pTrainer").checked) $("#pLoop").checked = true;
});
$("#pSavePreset").addEventListener("click", async () => {
  const b = refBody("p");
  if (b.chart) return toast(t("practice.presets_files_only"));
  try {
    await api("/api/presets", { json: { ...b, mode: App.mode, speed: $("#pSpeed").value / 100 } });
    await loadSongs();
    toast(t("practice.preset_saved", { song: b.song }), true);
  } catch (e) { toast(e.message); }
});

// ------------------------------------------------------------------ live practice
let ws, starting = false, early = [];
function connectLive() {
  if (ws && ws.readyState <= 1) return;
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/live`);
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (starting) { if (m.type !== "state") early.push(m); return; }     // the last session's, or a very short one's
    if (App.session && m.session !== App.session) return;
    if (m.type === "state") onState(m.state);
    else if (m.type === "report") onReport(m.report);
    else if (m.type === "error") { toast(errorText({ code: m.code, message: m.error })); setLive(false); }
  };
  ws.onclose = () => {
    if (!App.live) return;
    setTimeout(async () => {      // back: is the session still there? (a server restart loses it)
      try {
        const st = await api("/api/live/state");
        if (!App.live) return;
        if (st.active && st.session === App.session && st.report) { onReport(st.report); return; }     // it ended meanwhile
        if (!st.active || !st.state.running || st.session !== App.session) {
          setLive(false);
          stopInput();
          $("#log").insertAdjacentHTML("afterbegin", `<li class="err">${esc(t("practice.session_lost"))}</li>`);
          toast(t("practice.session_lost"));
          return;
        }
      } catch { /* the server is still down: keep trying */ }
      connectLive();
    }, 500);
  };
}

function setLive(on) {
  App.live = on;
  keepAwake("practice", on);
  const b = $("#pStartBtn");
  b.textContent = on ? t("practice.stop") : t("practice.start");
  b.className = "btn big " + (on ? "danger" : "primary");
  $$(".p-opts input, .p-opts select, .p-opts button").forEach(el => (el.disabled = on));
  $("#pListen").disabled = on;
  document.body.classList.toggle("is-live", on && !$("#view-practice").hidden);      // only the tab and Stop stay on screen
  if (on) window.scrollTo(0, 0);
  drawTab();
  $("#devicePill").classList.toggle("live", on);
}

$("#pStartBtn").addEventListener("click", startStop);
async function startStop() {
  if (starting) return;
  stopHearing();
  stopBarPlayer();
  if (App.live) {
    try { const r = await api("/api/live/stop", { method: "POST" }); if (r.report) onReport(r.report); } catch (e) { toast(e.message); }
    setLive(false);
    return;
  }
  const body = {
    ...refBody("p"), mode: App.mode, speed: $("#pSpeed").value / 100, click: $("#pClick").checked,
    loop: $("#pLoop").checked, trainer: $("#pTrainer").checked, speed_step: $("#pStep").value,
    target: $("#pTarget").value, max_speed: $("#pMax").value, legato: $("#pLegato").checked,
    simulate: $("#pSimulate").value || null, backing: !!App.chart && $("#pBacking").checked && $("#pClick").checked,
    memory: $("#pMemory").checked && !App.fix,
    record: App.mode === "tempo" && !App.chart && !App.fix ? record.body() : null,
  };
  if (!body.song && !body.chart) return toast(t("practice.pick_song_first"));
  try {
    $("#liveReport").hidden = true;
    clearMarks();
    App.k = 0;
    $("#log").innerHTML = "";
    starting = true;
    early = [];
    connectLive();
    App.session = (await startLive(body)).session;
    setLive(true);
    starting = false;
    early.filter(m => m.session === App.session).forEach(m => ws.onmessage({ data: JSON.stringify(m) }));
  } catch (e) { toast(e.message); setLive(false); }
  finally { starting = false; }
}

/** Your foot pedal (lib/pedal.js) in Practice. A change of speed while you play starts over at the new one. */
async function pedal(action) {
  if (starting) return;
  if (action === "toggle") return startStop();
  if (action === "listen") return App.live ? undefined : $("#pListen").click();
  const live = App.live;
  if (live) await startStop();
  if (action !== "restart") {
    const s = $("#pSpeed");
    if (App.mode !== "tempo") setMode("tempo");
    s.value = +s.value + (action === "faster" ? 5 : -5);
    s.dispatchEvent(new Event("input"));
    toast(t("practice.speed") + `: ${s.value}%`, true);
  }
  if (live || action === "restart") await startStop();
}
initPedal(action => $("#view-practice").hidden ? false : pedal(action));

// Space toggles practice, Esc stops it (ignored while typing in a field).
document.addEventListener("keydown", e => {
  if ($("#view-practice").hidden || e.metaKey || e.ctrlKey || e.altKey) return;
  const tag = (e.target.tagName || "").toLowerCase();
  if (["input", "select", "textarea", "button"].includes(tag) || e.target.isContentEditable) return;
  if (e.code === "Space") { e.preventDefault(); $("#pStartBtn").click(); }
  else if (e.key === "Escape" && App.live) { e.preventDefault(); $("#pStartBtn").click(); }
});

function msgClass(m) {
  if (!m) return "";
  if (msgIsError(m)) return "err";
  if (m.code === "pass") return "info";
  return "ok";
}

function onState(s) {
  if (!App.snap || s.pos !== App.snap.pos) App.snapAt = performance.now();
  App.snap = s;
  markLane(s);
  if (!s.running) { if (s.done && App.live) setLive(false); return; }
  const cur = s.lane.find(e => e.current) || s.lane[s.lane.length - 1];
  $("#nowNote").firstChild.textContent = cur ? App.lane && App.lane[cur.i] && isHidden(App.lane[cur.i]) ? "?" : cur.label : "✓";
  $("#nowWhere").textContent = t("practice.position", { bar: s.bar, beat: s.beat.toFixed(2), k: Math.min(s.k + 1, s.total), total: s.total });
  const lm = $("#lastMsg");
  lm.textContent = s.last ? msgText(s.last) : (s.mode === "tempo" ? "" : t("practice.play_first"));
  lm.className = "lastmsg " + msgClass(s.last);
  const st = s.stats;
  const chips = [];
  if (st.pct != null) chips.push(t("practice.chip_hits", { pct: st.pct }));
  chips.push(t("practice.chip_mistakes", { n: st.errors }));
  if (st.extras) chips.push(t("practice.chip_extra", { n: st.extras }));
  if (s.memory) chips.push(t("practice.chip_memory", { n: s.memory.hidden.length, total: s.memory.total }));
  $("#chips").innerHTML = chips.map(c => `<span class="chip">${esc(c)}</span>`).join("") +
    `<span class="chip"><span class="mono">${esc(s.source)}</span></span>`;
  $("#speedBadge").hidden = s.mode !== "tempo";
  $("#speedVal").textContent = Math.round(s.speed * 100) + "%";
  $("#countdown").hidden = !s.countdown;
  $("#countdown").textContent = s.countdown || "";
  $("#overlayMsg").hidden = !s.waiting_first;
  $("#overlayMsg").textContent = t("practice.waiting_first");
  const lv = Math.max(0, Math.min(1, (s.level_db + 60) / 60));
  $("#levelMeter > div").style.width = (lv * 100).toFixed(1) + "%";
  $("#levelMeter").classList.toggle("clip", s.peak >= 0.9);
  const lt = $("#levelTxt");
  lt.textContent = s.clip ? t("practice.clipping") : `${Math.round(s.level_db)} dB`;
  lt.className = s.clip ? "err" : (s.level_db < s.gate_db && s.now > 1 ? "warn" : "");
  if (s.tuning != null) {
    $("#tuneTxt").textContent = `${signed(s.tuning)} cents` + (Math.abs(s.tuning) > 15 ? ` — ${t("practice.tune_up")}` : "");
    $("#tuneTxt").className = Math.abs(s.tuning) > 15 ? "warn" : "";
    const tb = $("#tuneBar");
    const x = Math.max(-50, Math.min(50, s.tuning));
    tb.style.marginLeft = (50 + Math.min(0, x)) + "%";
    tb.style.width = Math.max(1, Math.abs(x)) + "%";
  }
  if (s.log.length) {
    $("#log").innerHTML = [...s.log].reverse().map(([tm, m]) =>
      `<li class="${msgClass(m)}"><span class="t">${tm.toFixed(2)}s</span><span>${esc(msgText(m))}</span></li>`).join("");
  }
  renderPasses(s.passes);
}

/** What the server says happened to each note, kept on the tab (also after the session ends). */
function markLane(s) {
  if (s.k < App.k) clearMarks();                      // a new pass: a clean tab
  App.k = s.k;
  if (!App.lane || App.lane.length !== s.total) return;
  for (const e of s.lane) Object.assign(App.lane[e.i], { status: e.status, dt: e.dt, errors: e.errors });
}
function clearMarks() { (App.lane || []).forEach(e => { e.status = "pending"; e.dt = null; e.errors = 0; }); }

/** The notes of a bar as they should sound, from its start. */
function rightBar(bar) {
  const pv = App.preview, from = pv.downbeats[bar - pv.first_bar], to = pv.downbeats[bar - pv.first_bar + 1];
  return { sound: chosenSound(), notes: App.lane.filter(e => e.time >= from - 0.02 && e.time < to - 0.02).flatMap(e => e.pitches.map((pitch, j) =>
    ({ at: Math.max(0, e.starts[j] - from), len: e.rings[j] - e.starts[j], pitch, vel: e.vels[j] }))) };
}

function renderPasses(passes) {
  $("#passesPanel").hidden = !passes.length;
  $("#passes").innerHTML = passes.slice(-24).map((p, i, shown) => {
    const cls = p.score >= 90 ? "" : p.score >= 65 ? "mid" : "low";
    const sp = p.speed ? `${Math.round(p.speed * 100)}%` : `#${passes.length - shown.length + i + 1}`;
    return `<div class="bar ${cls}" style="height:${Math.max(4, p.score * 0.7)}px" title="${p.score}%${p.speed ? " @ " + sp : ""}"><span>${sp}</span></div>`;
  }).join("");
}

function onReport(r) {
  setLive(false);
  if (r && r.award && App.rewarded !== r.date) {
    App.rewarded = r.date;
    if (r.award.xp) toast(t("practice.xp_practice", { xp: r.award.xp }), true);
    if (r.award.learned) toast(t("comeback.learned"), true);
    progressChanged();
  }
  if (r && r.level && r.level.up) loadPreview();
  if (App.preview) showWhat();
  App.k = 0;                                          // the tab from its first note, with what happened marked on it
  App.x = targetX();
  drawTab();
  if (!App.fix) App.errorsAt = new Map((r.bars || []).map(b => [b.bar, b.errors]));
  renderBars();
  const el = $("#liveReport");
  el.hidden = false;
  el.innerHTML = renderReport(r);
  bindReport(el, r);
  bindBarPlayer(el, r, rightBar);
  bindMix(el, r, band);
  showSpots();
  el.scrollIntoView({ behavior: "smooth", block: "nearest" });
  const head = el.querySelector("h2");            // the session ended: keyboard and screen reader land on its report
  if (head) { head.tabIndex = -1; head.focus({ preventScroll: true }); }
}

// ------------------------------------------------------------------ tab drawing
const cv = $("#tabCanvas");

/** The chart's strum pattern as arrows, one group per beat: "D.DU.UDU" → "↓ ↓↑ ·↑ ↓↑". */
function strumArrows(pattern) {
  const sym = c => c === "D" ? "↓" : c === "U" ? "↑" : c === "_" ? "–" : "·";
  const slots = (pattern || "").replace(/[^DU._^]/g, "").replace(/\^/g, "");
  const out = [];
  for (let i = 0; i < slots.length; i += 2) out.push(sym(slots[i]) + (slots[i + 1] && slots[i + 1] !== "." ? sym(slots[i + 1]) : ""));
  return out.join(" ");
}

/** Under the tab, for charts: what a column is and what each mode expects from you. */
function laneHint() {
  const el = $("#laneHint");
  if (!el) return;
  el.hidden = !App.chart;
  if (!App.chart) return;
  const n = App.chart.beats_per_bar || 4, strum = strumArrows(App.chart.strum) || Array(n).fill("↓").join(" ");
  el.textContent = t(App.mode === "tempo" ? "practice.chart_hint_tempo" : "practice.chart_hint_wait", { n, strum });
}

/** What belongs on the playhead: the beat of the metronome, or the note you're on. */
function targetX() {
  if (!App.layout) return 0;
  if (hearing) return App.layout.xAt(hearing.time);
  if (band && !App.live) return App.layout.xAt(band.time);
  const s = App.snap;
  if (App.live && s && s.running && s.mode === "tempo" && s.pos != null) {
    // the server tells the position ~20 times a second: in between, the tab keeps moving at the song's speed
    const since = s.pos > 0 ? Math.min(0.15, (performance.now() - App.snapAt) / 1000) * s.speed : 0;
    return App.layout.xAt(App.layout.timeAt(Math.max(0, s.pos) + (App.preview.lead || 0)) + since);
  }
  return App.layout.xAt(App.lane[Math.min(Math.max(0, App.k), App.lane.length - 1)].time);
}

const tabMoves = () => App.live || !!hearing || !!(band && (band.playing || band.at > 0));
function drawTab() {
  const s = App.snap, active = tabMoves();
  const beat = hearing ? App.layout && App.layout.beatAt(hearing.time) : band && band.playing && App.layout ? App.layout.beatAt(band.time)
    : App.live && s && s.running && s.mode === "tempo" ? s.pos + (App.preview.lead || 0) : null;
  drawLane(cv, {
    layout: App.layout, lane: App.lane, hidden: isHidden, k: App.k, x: App.x, active, picking: editing, big: App.live, icons: ICON,
    beat: beat == null || beat < -0.05 ? null : Math.floor(beat + 0.05),
    muted: App.preview && App.preview.muted, tuning: (App.preview && App.preview.tuning) || instrument.strings,
    colors: { ...STATUS_COLOR(), text: css("--text"), muted: css("--muted"), panel: css("--gl-panel"), string: css("--gl-string"),
              accent: css("--gl-accent"), ink: css("--gl-accent-ink") },
    text: { bar: n => t("practice.bar_short", { n }), empty: t("practice.tab_placeholder") },
  });
  describeTab(App.lane);
}

// drag the tab sideways to look ahead (when nothing is playing)
let dragX = null;
cv.addEventListener("click", e => {                                  // while correcting it: a click picks a note
  if (!editing || !App.layout) return;
  const x = laneAt(cv, App.x, e.clientX - cv.getBoundingClientRect().left, tabMoves());
  const k = App.lane.reduce((best, ev, i) => Math.abs(App.layout.xAt(ev.time) - x) < Math.abs(App.layout.xAt(App.lane[best].time) - x) ? i : best, 0);
  if (Math.abs(App.layout.xAt(App.lane[k].time) - x) > 30) return;
  App.k = k;
  drawTab();
  if (editor) editor.draw();
});
cv.addEventListener("pointerdown", e => { if (!App.live && !hearing && !(band && band.playing) && App.layout) { dragX = e.clientX; cv.setPointerCapture(e.pointerId); } });
cv.addEventListener("pointermove", e => {
  if (dragX == null) return;
  App.x = Math.max(0, Math.min(App.layout.xAt(band ? band.info.duration : App.lane[App.lane.length - 1].time), App.x - (e.clientX - dragX)));
  dragX = e.clientX;
  if (band) { const x = App.x; band.seek(App.layout.timeOf(x)); followBand(); place($("#band"), band); App.x = x; }
  drawTab();
});
for (const ev of ["pointerup", "pointercancel"]) cv.addEventListener(ev, () => { dragX = null; });

// ------------------------------------------------------------------ hear it first
let hearing = null;       // { time (in the song), raf, guitar }
/** The guitar you chose for listening, or "auto": the one the file gives the track. */
function chosenSound() {
  const id = $("#pSound").value;
  return id === "auto" ? soundOf(App.preview && App.preview.program) : id;
}
function soundHint() {
  const mine = band && band.info.tracks[band.mine];
  $("#pSound option[value=auto]").textContent = t("practice.sound_auto", { sound: mine ? instrumentName(mine) : t(`practice.sound_${soundOf(App.preview && App.preview.program)}`) });
  $("#pSoundLabel").textContent = t(band ? "band.sound" : "practice.sound");
}
try { $("#pSound").value = localStorage.getItem("guitarr.songSound") || "auto"; } catch { /* private mode */ }
if (!$("#pSound").value) $("#pSound").value = "auto";
$("#pSound").addEventListener("change", () => {
  if (band) { band.sound = $("#pSound").value; if (band.playing) { band.pause(); playBand(); } return; }
  try { localStorage.setItem("guitarr.songSound", $("#pSound").value); } catch { /* private mode */ }
  if (hearing) { hearing.guitar.stop(); hearing.guitar = new SongGuitar(chosenSound()); }      // goes on with the new one
});
const record = songRecording($("#pRecording"), { onListen: toggleRecord, track: () => $("#pTrackWrap").hidden ? "" : $("#pTrack").value });
/** The original recording, with the tab following it. */
function toggleRecord() {
  if (hearing && hearing.record) return stopHearing();
  if (App.live || starting || !App.layout) return;
  stopHearing();
  const lane = App.lane, bars = App.preview.downbeats, whole = !$("#pStart").value && !$("#pEnd").value;
  hearing = { time: bars[0], raf: 0, record: true, guitar: { stop: () => record.stop() } };
  App.k = 0;
  if (cv.getBoundingClientRect().top < 60) cv.closest(".tabpanel").scrollIntoView({ behavior: "smooth" });
  record.listen({
    from: bars[0], to: whole ? Infinity : bars[bars.length - 1], speed: App.mode === "tempo" ? $("#pSpeed").value / 100 : 1,
    transpose: +$("#pTranspose").value || 0, loop: () => $("#pLoop").checked, end: stopHearing,
    frame: time => {
      if ($("#view-practice").hidden || !hearing) return;
      hearing.time = Math.max(bars[0], time);
      if (App.k >= lane.length || lane[App.k].time > time + 0.03) App.k = 0;
      while (App.k + 1 < lane.length && lane[App.k + 1].time <= time + 0.03) App.k++;
      App.x = targetX();
      drawTab();
    },
  });
}
function stopHearing() {
  if (hearing && hearing.record) {
    hearing = null;
    record.stop();
    App.k = 0;
    App.x = targetX();
    if (band) band.at = 0;
    return drawTab();
  }
  if (!hearing) return band && pauseBand();
  cancelAnimationFrame(hearing.raf);
  hearing.guitar.stop();
  hearing = null;
  App.k = 0;
  App.x = targetX();
  $("#pListen").textContent = t("practice.listen");
  drawTab();
}
function startHearing() {
  if (App.live || starting || !App.layout) return;
  const ac = audioCtx(), lane = App.lane, speed = App.mode === "tempo" ? $("#pSpeed").value / 100 : 1;
  const from = App.preview.beats[0], start = ac.currentTime + 0.3, end = Math.max(...lane.flatMap(e => e.ends));
  let next = 0;
  hearing = { time: from, raf: 0, guitar: new SongGuitar(chosenSound()) };
  $("#pListen").textContent = t("practice.listen_stop");
  const tick = () => {
    const now = from + (ac.currentTime - start) * speed;
    for (; next < lane.length && lane[next].time < now + 0.2 * speed; next++) {
      const ev = lane[next], low = [...ev.pitches].sort((a, b) => a - b), together = ev.starts.every(s => s === ev.time);
      ev.pitches.forEach((p, j) => {                          // notes written at the same instant are strummed, a little apart
        const at = start + (ev.starts[j] - from) / speed + (together && low.length > 2 ? low.indexOf(p) * 0.012 : 0);
        hearing.guitar.note(p, Math.max(ac.currentTime, at), (ev.rings[j] - ev.starts[j]) / speed, ev.vels[j]);
      });
    }
    if (now > end + 0.3) return stopHearing();
    hearing.time = Math.max(from, now);
    while (App.k + 1 < lane.length && lane[App.k + 1].time <= now + 0.03) App.k++;
    App.x = targetX();
    drawTab();
    hearing.raf = requestAnimationFrame(tick);
  };
  App.k = 0;
  if (cv.getBoundingClientRect().top < 60) cv.closest(".tabpanel").scrollIntoView({ behavior: "smooth" });     // on a phone the tab is above the button
  tick();
}
$("#pListen").addEventListener("click", () => band ? toggleBand() : hearing ? stopHearing() : startHearing());

// ------------------------------------------------------------------ the whole song (MIDI and Guitar Pro files): the band plays, the tab follows your instrument
let band = null, bandRaf = 0, bandLoading = false;
const savedSound = () => { try { return localStorage.getItem("guitarr.songSound") || "auto"; } catch { return "auto"; } };
function closeBand() {
  if (!band) return;
  pauseBand();
  band = null;
  $("#band").hidden = true;
  $("#pTrackWrap").classList.remove("by-band");
  $("#pListen").classList.remove("by-band");
  $("#pListen").textContent = t("practice.listen");
  $("#pListen").closest(".start-dock").after($("#pSoundWrap"));
  $("#pSound").value = savedSound();
}
async function loadBand(song) {
  if (!/\.(midi?|gp[345x]?|gtp)$/i.test(song)) return closeBand();
  let info;
  try { info = await api(`/api/songs/${encodeURIComponent(song)}/band`); }
  catch (e) { closeBand(); return toast(e.message); }
  if ($("#pSong").value !== song || App.chart) return;
  closeBand();
  band = new Band(song, info);
  $("#pSound").value = "auto";
  $("#pTrackWrap").classList.add("by-band");                       // the rows choose the instrument, and the band has its own button
  $("#pListen").classList.add("by-band");
  drawBand();
}
/** The row of the instrument the tab shows. */
const bandRow = () => Math.max(0, band.info.tracks.findIndex(tr => tr.index != null && String(tr.index) === ($("#pTrack").value || "0")));
/** When your instrument plays its first note of what's on the tab. */
const bandEntry = () => App.lane.length ? App.lane[0].time : 0;
function drawBand() {
  band.mine = bandRow();
  $("#band").hidden = false;
  renderBand($("#band"), band, {
    toggle: toggleBand,
    seek: time => { band.seek(time); followBand(); App.x = targetX(); drawTab(); place($("#band"), band); },
    pick: k => { $("#pTrack").value = band.info.tracks[k].index; loadPreview(); },
    mix: () => band.mix(),
    rate: r => band.setRate(r),
  });
  $("#bandSound").append($("#pSoundWrap"));
}
/** What the tab marks for the time the song is at (after choosing another instrument too). */
function followBand() {
  const row = bandRow();
  if (row !== band.mine) {
    band.mine = row;
    marks($("#band"), band);
    if (band.sound !== "auto") { band.sound = $("#pSound").value = "auto"; if (band.playing) { band.pause(); playBand(); } }
    else band.mix();
  }
  const time = band.time, lane = App.lane || [];
  if (!lane.length) return;
  if (App.k >= lane.length || lane[App.k].time > time + 0.03) App.k = 0;
  while (App.k + 1 < lane.length && lane[App.k + 1].time <= time + 0.03) App.k++;
  if (time > 0) $("#nowNote").firstChild.textContent = time >= lane[App.k].time - 0.03 && time <= Math.max(...lane[App.k].ends) + 0.1 ? lane[App.k].label : "—";
}
const bandRange = () => { const bars = band.info.bars, [a, z] = App.preview ? pickedBars() : [1, bars.length - 1]; return $("#pStart").value || $("#pEnd").value ? [bars[a - 1] ?? 0, bars[z] ?? band.info.duration] : [0, band.info.duration]; };
function toggleBand() { if (hearing) stopHearing(); band.playing || bandLoading ? pauseBand() : playBand(); }
function pauseBand() {
  cancelAnimationFrame(bandRaf);
  band.pause();
  keepAwake("band", false);
  bandLoading = false;
  place($("#band"), band);
  drawTab();
}
async function playBand() {
  if (App.live || starting || !App.layout) return;
  const b = band, [from, to] = bandRange();
  if (b.at < from - 0.05 || b.at >= to - 0.1) b.at = from;
  bandLoading = true;
  place($("#band"), b, true);
  let ok = false;
  try { ok = await b.play(); }
  catch (e) { if (b === band) { pauseBand(); toast(e.code === "band_insecure" ? t("band.insecure") : t("band.failed", { error: e.message })); } return; }
  if (!ok || b !== band) return;
  bandLoading = false;
  keepAwake("band", true);
  const tick = () => {
    if ($("#view-practice").hidden) return pauseBand();              // you went to another page
    const [lo, hi] = bandRange();
    if (b.time >= hi - 0.01 || b.time < lo - 0.5) {
      if (b.time >= hi - 0.01 && !$("#pLoop").checked) { pauseBand(); b.at = lo; App.k = 0; App.x = targetX(); place($("#band"), b); drawTab(); return; }
      b.seek(lo);
    }
    followBand();
    App.x = targetX();
    place($("#band"), b);
    drawTab();
    bandRaf = requestAnimationFrame(tick);
  };
  cancelAnimationFrame(bandRaf);
  tick();
}

// ------------------------------------------------------------------ pick the bars to practice
const strip = $("#barStrip");
function pickedBars() {
  const all = App.preview.song_bars;
  return [+$("#pStart").value || all[0], +$("#pEnd").value || all[1]];
}
function renderBars() {
  const pv = App.preview, box = $("#barPick");
  box.hidden = !pv || !!App.fix || !pv.song_bars || pv.song_bars[0] === pv.song_bars[1];
  if (box.hidden) { strip.innerHTML = ""; return; }
  const [first, last] = pv.song_bars, [a, z] = pickedBars(), all = a <= first && z >= last;
  const focused = document.activeElement && document.activeElement.parentElement === strip ? document.activeElement.dataset.bar : null;
  strip.innerHTML = Array.from({ length: last - first + 1 }, (_, i) => {
    const n = first + i, bad = App.errorsAt.get(n), on = !all && n >= a && n <= z;
    const label = t("practice.bar_n", { n }) + (bad ? `, ${t("practice.bar_mistakes", { count: bad })}` : "");
    return `<button type="button" data-bar="${n}" class="${on ? "on" : ""}${bad ? " bad" : App.errorsAt.has(n) ? " good" : ""}" aria-pressed="${on}" aria-label="${esc(label)}"
      title="${esc(label)}" tabindex="${n === Math.max(first, a) ? 0 : -1}">${n}${bad ? `<small>✗${bad}</small>` : App.errorsAt.has(n) ? "<small>✓</small>" : ""}</button>`;
  }).join("");
  $("#barAll").hidden = all;
  $("#barHint").textContent = all ? t("practice.bars_hint") : a === z ? t("practice.bars_one", { n: a }) : t("practice.bars_some", { from: a, to: z });
  if (focused) { const b = $(`[data-bar="${focused}"]`, strip); if (b) { $$("button", strip).forEach(x => (x.tabIndex = -1)); b.tabIndex = 0; b.focus(); } }
}
function setBars(a, z) {
  if (App.live) return;
  $("#pStart").value = a ?? "";
  $("#pEnd").value = z ?? "";
  renderBars();
  loadPreview();
}
$("#barAll").addEventListener("click", () => setBars(null, null));
let anchor = null, reach = null;
const barUnder = e => { const b = document.elementFromPoint(e.clientX, e.clientY)?.closest?.("#barStrip [data-bar]"); return b ? +b.dataset.bar : null; };
const chooseBars = (a, z) => {
  const [p, q] = pickedBars();
  if (a === z && p === a && q === a) setBars(null, null);           // the same bar again: back to the whole song
  else setBars(Math.min(a, z), Math.max(a, z));
};
strip.addEventListener("pointerdown", e => {
  if (App.live) return;
  anchor = reach = barUnder(e);
  if (anchor != null) strip.setPointerCapture(e.pointerId);
});
strip.addEventListener("pointermove", e => {
  if (anchor == null) return;
  const n = barUnder(e);
  if (n == null || n === reach) return;
  reach = n;
  $$("[data-bar]", strip).forEach(b => b.classList.toggle("on", +b.dataset.bar >= Math.min(anchor, reach) && +b.dataset.bar <= Math.max(anchor, reach)));
});
strip.addEventListener("pointerup", () => { if (anchor != null) chooseBars(anchor, reach); anchor = null; });
strip.addEventListener("pointercancel", () => { if (anchor != null) { anchor = null; renderBars(); } });
strip.addEventListener("click", e => {                                // Enter or Space on a bar (Shift: up to here)
  const b = e.target.closest("[data-bar]");
  if (e.detail || !b || App.live) return;
  const n = +b.dataset.bar, [a] = pickedBars();
  if (e.shiftKey) setBars(Math.min(a, n), Math.max(a, n)); else chooseBars(n, n);
});
strip.addEventListener("keydown", e => {
  const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key], cur = e.target.closest("[data-bar]");
  if (!step || !cur) return;
  const b = $(`[data-bar="${+cur.dataset.bar + step}"]`, strip);
  if (!b) return;
  e.preventDefault();
  cur.tabIndex = -1; b.tabIndex = 0; b.focus();
});

/** The canvas is a picture: tell screen readers what it shows (the note or chord to play now). */
const MARK_KEYS = { h: "hammer", p: "pull", "/": "slide", "\\": "slide", b: "bend", "~": "vibrato", PM: "mute", harm: "harmonic", ring: "ring", tr: "trill" };
function describeTab(lane) {
  let label = t("practice.tab_placeholder");
  if (lane && lane.length && isHidden(lane[Math.min(App.k, lane.length - 1)])) label = t("practice.tab_hidden", { k: App.k + 1, total: lane.length });
  else if (lane && lane.length) {
    const e = lane[Math.min(App.k, lane.length - 1)];
    const where = (e.tab || []).filter(tb => tb && tb[0]).map(([s, f, m]) => [t("practice.string_fret", { s, f }), ...(m || []).filter(x => MARK_KEYS[x]).map(x => t(`practice.mark_${MARK_KEYS[x]}`))].join(" ")).join(", ");
    label = t("practice.tab_now", { label: e.label, where: where || "—", k: e.i + 1, total: lane.length });
  }
  if (cv.getAttribute("aria-label") !== label) cv.setAttribute("aria-label", label);
}

let drawnAt = 0;
function animate(now) {
  const dt = Math.min(100, now - drawnAt);
  drawnAt = now;
  if (App.live && App.layout) {
    const d = targetX() - App.x;
    if (Math.abs(d) > 0.3) { App.x += d * (1 - Math.exp(-dt / 58)); drawTab(); }      // the same pace on any screen (60 or 120 Hz)
  }
  requestAnimationFrame(animate);
}
new ResizeObserver(() => drawTab()).observe(cv);          // the window, the menu or the playing layout changed its width

// ------------------------------------------------------------------ reports (shared)
function stat(v, l, cls = "") { return `<div class="stat ${cls}"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`; }

function renderReport(r) {
  const s = r.summary, live = r.kind === "live";
  if (live && !s.judged) return `<h2>${esc(t("report.v_none"))}</h2><p class="muted">${esc(t("report.nothing_played"))}</p>
    <p class="row left"><a class="btn small" href="#/signal">${esc(t("report.check_signal"))}</a></p>`;
  const rated = (r.bars || []).map(b => ({ ...b, rate: b.notes ? (b.errors + 0.5 * b.timing) / b.notes : 0 }));
  const worst = rated.filter(b => b.rate > 0).sort((a, b) => b.rate - a.rate).slice(0, 2)
    .filter((b, _, two) => Math.abs(b.bar - two[0].bar) < 4);          // far apart: only the worst one
  const a = Math.min(...worst.map(w => w.bar)), z = Math.max(...worst.map(w => w.bar));
  const news = [r.level && r.level.up && t("practice.level_up", { level: t(`practice.level_${["easy", "medium", "full"][r.level.now - 1]}`) }),
    r.memory && t(r.memory.done ? "practice.memory_done" : "practice.memory_so_far", { n: r.memory.hidden.length, total: r.memory.total })].filter(Boolean)
    .map(x => `<p class="callout">${esc(x)}</p>`).join("");
  let html = live ? liveVerdict(r, worst, a, z) + news + `<details class="r-more"><summary>${esc(t("report.more"))}</summary>` : `<h2>${esc(t("report.title"))}</h2>`;
  html += `<div class="summary">`;
  if (live) {
    html += stat(s.score != null ? Math.round(s.score) : "—", t("report.score"), s.score >= 85 ? "good" : s.score >= 60 ? "warn" : "bad");
    html += stat(`${s.first_try}/${s.judged}`, t("report.first_try", { pct: fmtPct(s.first_try_pct) }));
    if (r.mode === "wait") html += stat(s.fixed, t("report.fixed"), s.fixed ? "warn" : "");
    html += stat(s.wrong, t("report.wrong"), s.wrong ? "bad" : "good");
    html += stat(s.missed, t("report.missed"), s.missed ? "bad" : "good");
    if (r.mode === "tempo") {
      html += stat(s.extras, t("report.extra_notes"), s.extras ? "warn" : "");
      if (s.timing_mean_ms != null) html += stat(`${signed(s.timing_mean_ms)} ms`, t("report.avg_timing", { std: Math.round(s.timing_std_ms) }), Math.abs(s.timing_mean_ms) > 30 ? "warn" : "good");
    }
    if (s.tuning_cents != null && Math.abs(s.tuning_cents) > 15) html += stat(`${signed(s.tuning_cents)}¢`, t("report.tune"), "warn");
    html += `</div>`;
    if (s.timing_verdict) html += timingVerdictHtml(s.timing_verdict);
    if (s.bend) {
      const c = s.bend.mean_cents, dir = Math.abs(c) < 10 ? "on" : c > 0 ? "sharp" : "flat";
      html += `<p class="small">${esc(t("report.bend_avg", { cents: Math.abs(c), dir: t(`report.bend_dir_${dir}`), n: s.bend.n }))}</p>`;
      if (s.bend.vib_n) html += `<p class="small">${esc(t("report.bend_vib_avg", { width: s.bend.width, rate: s.bend.rate, n: s.bend.vib_n }))}</p>`;
    }
    if (r.passes && r.passes.length > 1) html += `<p class="muted">${esc(t("report.passes"))}: ${r.passes.map(p => `${Math.round(p.score)}%${p.speed ? " @" + Math.round(p.speed * 100) + "%" : ""}`).join(" · ")}</p>`;
  } else {
    html += stat(Math.round(s.score), t("report.score"), s.score >= 85 ? "good" : s.score >= 60 ? "warn" : "bad");
    html += stat(`${s.correct}/${s.ref_notes}`, t("report.correct", { pct: fmtPct(s.correct_pct) }));
    html += stat(s.wrong, t("report.wrong_note"), s.wrong ? "bad" : "good");
    html += stat(s.missing, t("report.missing"), s.missing ? "bad" : "good");
    html += stat(s.extra, t("report.extra"), s.extra ? "warn" : "");
    html += stat(s.timing_loose, t("report.loose_timing"), s.timing_loose ? "warn" : "good");
    html += stat(`${Math.round(100 * s.tempo_ratio)}%`, t("report.tempo_ratio"));
    if (s.timing_mean_ms != null) html += stat(`${signed(s.timing_mean_ms)} ms`,
      Math.abs(s.timing_mean_ms) < 15 ? t("timing.on_time") : t(s.timing_mean_ms > 0 ? "report.drag" : "report.rush"));
    html += `</div>`;
    if (s.masked) html += `<p class="muted">${esc(t("report.masked", { n: s.masked }))}</p>`;
  }
  html += grooveHtml(s.groove) + touchHtml(r);
  if (r.transpose_suggestion) html += `<p class="callout">${esc(t("report.transpose_hint", { k: r.transpose_suggestion }))}</p>`;
  if (r.bars && r.bars.length) {
    html += `<h3>${esc(t("report.per_bar"))}</h3><div class="heat">` + r.bars.map(b => {
      const rate = b.notes ? (b.errors + 0.5 * b.timing) / b.notes : 0;
      const col = rate === 0 ? css("--gl-ok") : rate < 0.25 ? css("--gl-warn") : css("--gl-err");
      return `<div data-bar="${b.bar}" title="${esc(t("report.bar_tooltip", { bar: b.bar, errors: b.errors, timing: b.timing }))}" style="background:${alpha(col, rate === 0 ? "33" : "88")};color:var(--text)">${b.bar}</div>`;
    }).join("") + `</div>`;
    if (worst.length && !live) {
      html += `<div class="callout" style="margin-top:12px"><span>${t("report.weakest_html", { bars: worst.map(w => w.bar).join(" & ") })}</span>
        <button class="btn primary small" data-practice="${a}-${z}">${esc(t("report.practice_bars", { from: a, to: z }))}</button></div>`;
    }
  }
  if (r.issues && r.issues.length) {
    html += `<h3>${esc(t("report.details", { n: r.issues.length }))}</h3>${live && !r.simulated ? `<p class="muted small">${esc(t("ear.dispute_hint"))}</p>` : ""}<table class="issues">` + r.issues.map((it, i) =>
      `<tr class="t-${it.type}" data-t="${it.t}"><td class="ico">${ICON[it.type] || "·"}</td><td class="muted mono" style="white-space:nowrap">${esc(t("report.where", { bar: it.bar, beat: it.beat.toFixed(2) }))}</td><td>${esc(issueText(it))}</td>${live && !r.simulated ? `<td>${it.disputed ? `<small>${esc(t("ear.disputed"))}</small>` : it.at != null && it.type !== "timing" ? `<button type="button" class="btn small ghost" data-dispute="${i}">${esc(t("ear.dispute"))}</button>` : ""}</td>` : ""}</tr>`).join("") + `</table>`;
  } else html += `<p style="color:var(--gl-ok);font-weight:600;margin-top:14px">${esc(t("report.no_mistakes"))}</p>`;
  if (r.take && r.kind === "live") {
    const name = r.take.split("/").pop(), song = !refOf(r).startsWith("chart:");      // a take is analyzed against a song
    html += `<div class="callout" style="margin-top:14px"><span>${esc(t("report.take_saved"))}</span>${song ? `<button class="btn small" data-analyze="${esc(name)}">${esc(t("report.analyze_take"))}</button>` : ""}</div>
      ${takePlayer(name, r.take_info)}`;
  }
  return html + (live ? "</details>" : "");
}

/** The end of a session: how it went in a sentence, and the one thing to do next. */
function liveVerdict(r, worst, a, z) {
  const s = r.summary, score = s.score == null ? null : Math.round(s.score);
  if (r.fix) {                                // one passage on its own: how fast you can play it clean
    const x = r.fix;
    return `<div class="verdict v-${x.done ? "great" : "close"}"><div class="v-score"><b>${x.best_speed ? `${Math.round(100 * x.best_speed)}%` : "—"}</b><small class="muted">${esc(t("spots.best"))}</small></div>
      <div><h2>${esc(t(x.done ? "spots.v_done" : x.record ? "spots.v_record" : "spots.v_more"))}</h2><p>${esc(t(x.done ? "spots.next_done" : "spots.next_more"))}</p>
      <div class="row left wrap">${x.done ? "" : `<button class="btn primary" data-again>${esc(t("report.again"))}</button>`}<button class="btn${x.done ? " primary" : ""}" data-fix-off>${esc(t("spots.off"))}</button></div></div></div>${barPlayerHtml(r)}${mixHtml(r, band)}`;
  }
  const level = score == null ? "slow" : score >= 85 ? "great" : score >= 60 ? "close" : "slow";
  const tip = worst.length ? t(a === z ? "report.next_bar" : "report.next_bars", { from: a, to: z })
    : r.mode === "wait" ? t("report.next_tempo") : t("report.next_none");
  return `<div class="verdict v-${level}">
    <div class="v-score"><b>${score == null ? "—" : `${score}%`}</b><small class="muted">${esc(t("report.v_hits", { ok: s.first_try, total: s.judged }))}</small></div>
    <div><h2>${esc(t(`report.v_${level}`))}</h2><p>${esc(tip)}</p>
      <div class="row left wrap">${worst.length ? `<button class="btn primary" data-practice="${a}-${z}">${esc(t(a === z ? "report.do_bar" : "report.do_bars", { from: a, to: z }))}</button>` : ""}
        ${!worst.length && r.mode === "wait" ? `<button class="btn primary" data-to-tempo>${esc(t("report.do_tempo"))}</button>` : ""}
        <button class="btn" data-again>${esc(t("report.again"))}</button></div></div></div>${barPlayerHtml(r)}${mixHtml(r, band)}`;
}

function refOf(r) {
  return r.reference && r.reference.path ? r.reference.path.split("/").pop() : $("#pSong").value;
}

function bindReport(el, r) {
  $$("[data-dispute]", el).forEach(b => b.onclick = async () => {
    try {
      const v = await api("/api/live/dispute", { json: { issue: +b.dataset.dispute } });
      b.outerHTML = `<small role="status">✓ ${esc(t("ear.dispute_kept", { count: v.right + v.other }))}</small>`;
    } catch (e) { toast(e.message); }
  });
  bindTakePlayers(el);
  const p = $("[data-practice]", el);
  if (p) p.onclick = () => {
    const [a, z] = p.dataset.practice.split("-");
    practiceBars(refOf(r), +a, +z);
  };
  const again = $("[data-again]", el), toTempo = $("[data-to-tempo]", el);
  if (again) again.onclick = () => $("#pStartBtn").click();
  const off = $("[data-fix-off]", el);
  if (off) off.onclick = () => $("#fixOff").click();
  if (toTempo) toTempo.onclick = () => { setMode("tempo"); $("#pStartBtn").click(); };
  const an = $("[data-analyze]", el);
  if (an) an.onclick = async () => {
    show("analyze");
    await loadTakes(an.dataset.analyze);
    $("#aSong").value = refOf(r);
    await onSongChange("a");
    if (!App.chart && $("#pSong").value === $("#aSong").value) {            // as you played it
      $("#aTrack").value = $("#pTrack").value;
      $("#aTranspose").value = $("#pTranspose").value;
    }
    $("#aStart").value = $("#pStart").value;
    $("#aEnd").value = $("#pEnd").value;
    runAnalysis();
  };
  $$(".heat div", el).forEach(d => d.onclick = () => practiceBars(refOf(r), +d.dataset.bar, +d.dataset.bar));
  $$(".issues tr", el).forEach(tr => tr.onclick = () => { if (App.roll) scrollRollTo(+tr.dataset.t); });
}

async function practiceBars(song, a, z) {
  if (App.live) return toast(t("errors.busy"));
  if (song && !song.startsWith("chart:") && !App.songs.some(s => s.name === song)) return toast(t("song.not_found"));
  show("practice");
  if (song && song.startsWith("chart:")) await useChart(song.slice("chart:".length));
  else if (song && (App.chart || $("#pSong").value !== song)) {
    leaveChart();
    $("#pSong").value = song;
    await loadTracks("p");
    applyPreset("p");                       // its track and transposition
  }
  $("#pStart").value = Math.max(1, a);
  $("#pEnd").value = z;
  setMode("tempo");
  $("#pSpeed").value = 70; $("#pSpeedVal").textContent = "70%";
  $("#pTrainer").checked = true; $("#trainerOpts").hidden = false; $("#pLoop").checked = true;
  await loadPreview();
  window.scrollTo(0, 0);
  toast(t("practice.bars_ready", { from: a, to: z }), true);
}

// ------------------------------------------------------------------ analyze a take
export async function loadTakes(select) {
  try { App.takes = await api("/api/takes"); } catch { App.takes = []; }
  const opts = App.takes.map(tk => `<option value="${esc(tk.name)}">${esc(tk.name)}</option>`).join("");
  const cur = select || $("#aTake").value;
  $("#aTake").innerHTML = opts || `<option value="">${esc(t("analyze.no_takes"))}</option>`;
  if (cur && App.takes.some(tk => tk.name === cur)) $("#aTake").value = cur;
  const simCur = $("#pSimulate").value;
  $("#pSimulate").innerHTML = `<option value="">${esc(t("practice.use_guitar"))}</option>` + opts;
  if (simCur && App.takes.some(tk => tk.name === simCur)) $("#pSimulate").value = simCur;
}

$("#aRun").addEventListener("click", runAnalysis);
async function runAnalysis() {
  const body = { ...refBody("a"), take: $("#aTake").value, timing_tol_ms: $("#aTol").value };
  const up = $("#aTakeUpload").files[0];
  if (!body.song) return toast(t("analyze.pick_reference"));
  if (!body.take && !up) return toast(t("analyze.pick_take"));
  const fd = new FormData();
  fd.append("options", JSON.stringify(body));
  if (up) fd.append("take", up);
  const btn = $("#aRun");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> ${esc(t("analyze.transcribing"))}`;
  $("#aResult").innerHTML = `<div class="panel empty"><span class="spinner"></span> ${esc(t("analyze.listening"))}</div>`;
  try {
    const r = await api("/api/analyze", { method: "POST", body: fd });
    $("#aTakeUpload").value = "";
    await loadTakes(r.take_name);
    renderAnalysis(r);
    if (r.award && r.award.xp) toast(t("analyze.xp", { xp: r.award.xp }), true);
    progressChanged();
  } catch (e) {
    $("#aResult").innerHTML = `<div class="panel empty">${esc(e.message)}</div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = t("analyze.run");
  }
}

function renderAnalysis(r) {
  App.roll = r;
  $("#aResult").innerHTML = `
    <div class="panel" id="aReport"></div>
    <div class="panel">
      <div class="row" style="align-items:center"><h2 style="margin:0">${esc(t("analyze.roll_title"))}</h2>
        <label style="flex:none;display:flex;gap:8px;align-items:center" class="muted">${esc(t("analyze.zoom"))} <input type="range" id="rollZoom" min="40" max="400" value="120" style="width:120px"></label></div>
      <div class="legend">
        <span><i style="border:1.5px solid var(--muted)"></i>${esc(t("analyze.legend_reference"))}</span>
        <span><i style="background:var(--gl-ok)"></i>${esc(t("analyze.legend_ok"))}</span>
        <span><i style="background:var(--gl-warn)"></i>${esc(t("analyze.legend_timing"))}</span>
        <span><i style="background:var(--gl-err)"></i>${esc(t("analyze.legend_wrong"))}</span>
        <span><i style="background:var(--gl-octave)"></i>${esc(t("analyze.legend_octave"))}</span>
        <span><i style="background:var(--gl-info)"></i>${esc(t("analyze.legend_extra"))}</span>
      </div>
      <div class="rollwrap" id="rollWrap"><div id="rollWide"><canvas id="rollCanvas"></canvas></div></div>
      ${r.take_name ? takePlayer(r.take_name, r.take_info) : ""}
    </div>`;
  bindTakePlayers($("#aResult"));
  const rep = $("#aReport");
  rep.innerHTML = renderReport(r);
  bindReport(rep, r);
  $("#rollZoom").addEventListener("input", drawRoll);
  $("#rollWrap").addEventListener("scroll", drawRoll);
  new ResizeObserver(drawRoll).observe($("#rollWrap"));         // the window, the menu, or you were on another page when it was ready
}

/** Only the part in sight: a canvas as wide as a whole song is more than browsers can draw (it stays blank). */
function drawRoll() {
  const r = App.roll;
  const c = $("#rollCanvas"), wrap = $("#rollWrap");
  if (!r || !c || !wrap.clientWidth) return;
  const pps = +$("#rollZoom").value;   // pixels per second
  const all = [...r.roll.ref, ...r.roll.user];
  const tEnd = Math.max(...all.map(n => n[1])) + 0.5;
  const pMin = Math.min(...all.map(n => n[2])) - 2, pMax = Math.max(...all.map(n => n[2])) + 2;
  const rowH = Math.max(6, Math.min(14, 360 / (pMax - pMin + 1)));
  const left = 44, W = Math.ceil(left + tEnd * pps + 20), H = Math.ceil((pMax - pMin + 1) * rowH + 30);
  $("#rollWide").style.width = W + "px";
  const dpr = window.devicePixelRatio || 1, seen = Math.min(W, wrap.clientWidth), from = wrap.scrollLeft;
  c.width = seen * dpr; c.height = H * dpr; c.style.width = seen + "px"; c.style.height = H + "px";
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, -from * dpr, 0);
  const X = tm => left + tm * pps, Y = p => 22 + (pMax - p) * rowH;
  const col = STATUS_COLOR();
  g.font = "10px ui-monospace, Menlo, monospace";
  for (let p = pMin; p <= pMax; p++) {
    if ([1, 3, 6, 8, 10].includes(((p % 12) + 12) % 12)) { g.fillStyle = css("--gl-panel"); g.fillRect(left, Y(p), W - left, rowH); }
    if (p % 12 === 0 || p % 12 === 4 || p % 12 === 9) { g.fillStyle = css("--muted"); g.fillText(noteName(p), 4, Y(p) + rowH - 2); }
  }
  g.strokeStyle = css("--border");
  g.fillStyle = css("--muted");
  (r.downbeats || []).forEach((tm, i) => {
    g.beginPath(); g.moveTo(X(tm), 14); g.lineTo(X(tm), H); g.stroke();
    if (pps * ((r.downbeats[1] || tm + 1) - (r.downbeats[0] || 0)) > 24 || i % 4 === 0) g.fillText(String(i + 1), X(tm) + 3, 11);
  });
  for (const [s, e, p, st] of r.roll.ref) {        // reference (outline)
    g.strokeStyle = st === "missing" ? col.missing : css("--muted");
    g.lineWidth = st === "missing" ? 2 : 1.2;
    g.setLineDash(st === "missing" ? [3, 2] : []);
    g.strokeRect(X(s), Y(p) + 0.5, Math.max(3, (e - s) * pps), rowH - 1);
  }
  g.setLineDash([]);
  for (const [s, e, p, st] of r.roll.user) {       // what you played (filled)
    g.fillStyle = alpha(col[st] || col.ok, "cc");
    g.fillRect(X(s), Y(p) + 2, Math.max(3, (e - s) * pps), rowH - 4);
  }
}

function scrollRollTo(tm) {
  const w = $("#rollWrap");
  if (!w) return;
  const pps = +$("#rollZoom").value;
  w.scrollTo({ left: Math.max(0, 44 + tm * pps - w.clientWidth / 3), behavior: "smooth" });
}

// ------------------------------------------------------------------ tuner
let tws = null;
// open strings of your tuning: [midi, string number, name]
const strings = () => instrument.strings.map((m, i) => [m, i + 1, noteName(m)]);
export function initTuner() {
  $("#tStrings").innerHTML = strings().reverse().map(([m, n, l]) =>
    `<div data-m="${m}"><b>${l}</b><small>${esc(t("tuner.string_n", { n }))}</small></div>`).join("");
  let ticks = "";
  for (let c = -50; c <= 50; c += 10) {
    const a = (c / 50) * (Math.PI / 2) * 0.98;
    const len = c % 50 === 0 || c === 0 ? 132 : 140;
    ticks += `<line x1="${200 + Math.sin(a) * 150}" y1="${200 - Math.cos(a) * 150}" x2="${200 + Math.sin(a) * len}" y2="${200 - Math.cos(a) * len}" stroke="var(--muted)" stroke-width="2"/>`;
  }
  $("#ticks").innerHTML = ticks;
}
$("#tStart").addEventListener("click", () => (tws ? stopTuner() : startTuner()));
// For a screen reader: the reading changes ~20 times a second, so only a steady one is said (the note and which
// way to turn, or "in tune"), and not more than once every 1.5 s.
const tunerSay = { key: null, since: 0, said: null, at: 0 };
function sayTuner(key, text) {
  const now = performance.now();
  if (key !== tunerSay.key) { tunerSay.key = key; tunerSay.since = now; return; }
  if (key === tunerSay.said || now - tunerSay.since < 700 || now - tunerSay.at < 1500) return;
  tunerSay.said = key; tunerSay.at = now;
  $("#tSay").textContent = text;
}

function startTuner() {
  if (App.live) return toast(t("tuner.stop_practice"));
  const sock = tws = inputSocket("/ws/tuner");
  $("#tStart").textContent = t("tuner.stop");
  tws.onmessage = ev => {
    const r = JSON.parse(ev.data);
    if (r.error) { toast(t(`errors.${r.error.code}`, { defaultValue: r.error.message })); stopTuner(); return; }
    if (r.source) { $("#tSource").textContent = t("tuner.input", { name: sourceName(r.source) }); return; }
    const note = $("#tNote");
    if (!r.note) {
      note.textContent = "—"; note.className = "note";
      $("#tCents").textContent = r.level_db < -55 ? t("tuner.play_open") : "…";
      $("#needle").style.transform = "rotate(0deg)";
      $$("#tStrings div").forEach(d => d.className = "");
      return;
    }
    const cents = r.string_cents != null ? r.string_cents : r.cents;
    const ok = Math.abs(cents) <= 5;
    note.textContent = r.note; note.className = "note" + (ok ? " ok" : "");
    let line = `${cents > 0 ? "+" : ""}${cents.toFixed(1)} cents · ${r.freq.toFixed(1)} Hz`;
    if (r.string) line += ` · ${t("tuner.string_status", { n: r.string, status: t(ok ? "tuner.in_tune" : cents < 0 ? "tuner.tune_up" : "tuner.tune_down") })}`;
    $("#tCents").textContent = line;
    const status = t(ok ? "tuner.in_tune" : cents < 0 ? "tuner.tune_up" : "tuner.tune_down").replace("✓ ", "");
    sayTuner(`${r.note}:${r.string || ""}:${ok ? 0 : Math.sign(cents)}`,
      r.string ? `${r.note}, ${t("tuner.string_status", { n: r.string, status })}` : `${r.note}, ${status}`);
    $("#needle").style.transform = `rotate(${Math.max(-50, Math.min(50, cents)) / 50 * 88}deg)`;
    const near = strings().reduce((a, b) => Math.abs(b[0] - r.midi) < Math.abs(a[0] - r.midi) ? b : a);
    $$("#tStrings div").forEach(d => d.className = +d.dataset.m === near[0] && Math.abs(near[0] - r.midi) < 0.75 ? (ok ? "ok" : "on") : "");
  };
  tws.onclose = () => { if (tws !== sock) return; tws = null; $("#tStart").textContent = t("tuner.start"); };
}
export function stopTuner() { if (tws) { tws.close(); tws = null; } $("#tStart").textContent = t("tuner.start"); }

// ------------------------------------------------------------------ history
async function loadHistory() {
  const el = $("#hSongs");
  let songs;
  try { songs = await api("/api/history"); } catch (e) { el.innerHTML = `<p class="field-error">${esc(e.message)}</p>`; return; }
  $("#hDetail").hidden = !songs.length;
  if (!songs.length) {          // nothing yet: where sessions come from, one click away
    el.innerHTML = `<p class="muted">${esc(t("history.empty"))}</p>
      <div class="row left"><a class="btn small primary" href="#/practice">${esc(t("history.go_practice"))}</a>
        <a class="btn small" href="#/analyze">${esc(t("history.go_analyze"))}</a></div>`;
    return;
  }
  el.innerHTML = songs.map(s => `<button data-id="${esc(s.id)}"><b>${esc(s.name)}</b>${s.track ? ` <span class="muted">· ${esc(s.track)}</span>` : ""}${s.level ? ` <span class="muted">· ${esc(t("history.version", { level: t(`practice.level_${s.level}`).toLowerCase() }))}</span>` : ""}
     <small>${esc(t("history.song_meta", { count: s.sessions, date: (s.last_date || "").slice(0, 10), score: fmtPct(s.last_score) }))}</small></button>`).join("");
  $$("button", el).forEach(b => b.onclick = () => {
    $$("button", el).forEach(x => x.classList.toggle("active", x === b));
    loadSongHistory(b.dataset.id);
  });
}

let historySeq = 0;
async function loadSongHistory(id) {
  const my = ++historySeq;
  let h;
  try { h = await api(`/api/history/${encodeURIComponent(id)}`); } catch (e) { return toast(e.message); }
  if (my !== historySeq) return;                  // you picked another song meanwhile
  const ss = h.sessions;
  const pb = h.problem_bars;
  let html = `<div class="panel"><h2>${esc(t("history.progress_of", { name: h.reference.name || id }))}</h2><svg id="histChart" viewBox="0 0 800 220" preserveAspectRatio="none"></svg>
    <div class="legend"><span><i style="background:var(--gl-accent)"></i>${esc(t("report.score"))}</span><span><i style="background:var(--gl-info)"></i>${esc(t("history.speed_legend"))}</span></div></div>`;
  if (pb.length) {
    const a = Math.min(...pb.slice(0, 2).map(b => b.bar)), z = Math.max(...pb.slice(0, 2).map(b => b.bar));
    html += `<div class="panel"><h2>${esc(t("history.weakest"))}</h2><div class="summary">` +
      pb.map(b => stat(t("history.bar_n", { n: b.bar }), t("history.error_rate", { pct: Math.round(100 * b.rate) }), b.rate > 0.3 ? "bad" : "warn")).join("") +
      `</div>${h.song ? `<div class="callout" style="margin-top:12px"><span>${esc(t("history.practice_hint"))}</span><button class="btn primary small" id="hPractice">${esc(t("history.practice_bars", { from: a, to: z }))}</button></div>` : ""}</div>`;
    App.histPractice = [h.song, a, z];
  }
  if (h.then_now) {
    const { then, now } = h.then_now, side = (k, x) => `<div class="tn-side"><h3>${esc(t(`history.${k}`))}</h3>
      <p class="small muted">${esc((x.date || "").slice(0, 10))} · ${esc(t("report.score"))} <b>${fmtPct(x.score)}</b>${typeof x.speed === "number" ? ` · ${Math.round(x.speed * 100)}%` : ""}</p>
      ${takePlayer(x.take, x.info)}</div>`;
    const d = then.score != null && now.score != null ? Math.round(now.score - then.score) : null;
    html += `<div class="panel then-now"><h2>${esc(t("history.then_now"))}</h2>
      ${d != null ? `<p>${esc(t(d >= 0 ? "history.then_now_up" : "history.then_now_down", { n: Math.abs(d), sessions: h.then_now.sessions }))}</p>` : ""}
      <div class="tn-grid">${side("then", then)}${side("now", now)}</div></div>`;
  }
  html += `<div class="panel"><h2>${esc(t("history.sessions"))}</h2><table class="sessions"><tr><th>${esc(t("history.col_date"))}</th><th>${esc(t("history.col_kind"))}</th><th>${esc(t("history.col_bars"))}</th><th>${esc(t("history.col_speed"))}</th><th>${esc(t("history.col_score"))}</th></tr>` +
    ss.slice().reverse().map(s => `<tr><td>${esc((s.date || "").replace("T", " ").slice(0, 16))}</td><td>${esc(t(s.kind === "file" ? "history.kind_take" : s.mode === "tempo" ? "history.kind_tempo" : "history.kind_wait"))}</td>
      <td>${esc(s.section ? `${s.section.start_bar || 1}–${s.section.end_bar || t("practice.end")}` : t("history.all"))}</td>
      <td>${typeof s.speed === "number" && s.kind !== "file" ? Math.round(s.speed * 100) + "%" : "—"}</td><td><b>${fmtPct(s.score)}</b></td></tr>`).join("") + `</table></div>`;
  $("#hDetail").innerHTML = html;
  bindTakePlayers($("#hDetail"));
  const btn = $("#hPractice");
  if (btn) btn.onclick = () => practiceBars(...App.histPractice);
  drawHistChart(ss);
}

function drawHistChart(ss) {
  const svg = $("#histChart");
  const W = 800, H = 220, pad = 28;
  const n = ss.length;
  const x = i => pad + (n === 1 ? (W - 2 * pad) / 2 : i * (W - 2 * pad) / (n - 1));
  const y = v => H - pad - (v / 100) * (H - 2 * pad);
  let out = "";
  for (const v of [0, 50, 100]) out += `<line x1="${pad}" x2="${W - pad}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/><text x="4" y="${y(v) + 4}" font-size="11" fill="var(--muted)">${v}</text>`;
  const pts = ss.map((s, i) => s.score == null ? null : [x(i), y(s.score)]).filter(Boolean);
  if (pts.length > 1) out += `<polyline points="${pts.map(p => p.join(",")).join(" ")}" fill="none" stroke="var(--gl-accent)" stroke-width="2.5" vector-effect="non-scaling-stroke"/>`;
  out += pts.map(([a, b]) => `<circle cx="${a}" cy="${b}" r="4" fill="var(--gl-accent)"/>`).join("");
  ss.forEach((s, i) => { if (typeof s.speed === "number" && s.kind !== "file") out += `<rect x="${x(i) - 3}" y="${y(Math.min(100, s.speed * 100)) - 3}" width="6" height="6" fill="var(--gl-info)"><title>${Math.round(s.speed * 100)}%</title></rect>`; });
  svg.innerHTML = out;
}

// ------------------------------------------------------------------ startup
window.addEventListener("guitarr:device", refreshDevicePill);

(async function init() {
  initTuner();
  animate();
  refreshDevicePill();
  try {
    await loadTakes();
    await loadSongs();
    if (App.songs.length) await onSongChange("p");
  } catch (e) { toast(e.message); }
  isReady();
  if (App.songs.length) await onSongChange("a");
  try {   // a session was running (you reloaded the page): reattach
    const st = await api("/api/live/state");
    if (st.active && st.state.running && !App.live && !starting) { App.session = st.session; setLive(true); connectLive(); }
  } catch { /* no server */ }
  drawTab();
})();

