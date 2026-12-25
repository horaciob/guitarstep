// The original recording of the song in Practice: attach it, listen to it with the tab following, and play over it.
// The server finds where each beat of the score is in it (recording.py) and mixes it under your session.
import { t } from "./i18n.js";
import { $, api, esc, toast } from "./ui.js";

const saved = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { /* private window */ } return null; };

/** Interpolates in a table of pairs; beyond the ends, at the pace there. */
function through(map, x, from, to) {
  if (!map) return x;
  let i = map.findIndex(p => p[from] > x);
  if (i < 0) i = map.length - 1;
  const a = map[Math.max(0, i - 1)], b = map[Math.max(1, i)];
  return a[to] + (x - a[from]) * (b[to] - a[to]) / (b[from] - a[from]);
}

/** { load(song), body(), on, ready, listen({from, to, speed, transpose, loop, frame, end}), stop, playing } in `box`. */
export function songRecording(box, { onListen, track }) {
  let song = "", info = null, audio = null, raf = 0, busy = "";
  const url = (s = "") => `/api/songs/${encodeURIComponent(song)}/recording${s}`;
  const over = () => saved("guitarr.overRecord") !== "0", without = () => !!(info && info.separated && saved("guitarr.noGuitar") === "1");

  async function load(name) {
    stop();
    song = name; info = null; busy = "";
    draw();
    if (!name) return;
    const got = await api(url()).catch(() => null);
    if (song === name) { info = got; draw(); }
  }
  /** Runs something slow, saying what; what it answers is the new state. */
  async function work(text, fn) {
    const name = song;
    busy = text; draw();
    let error = "";
    try { await fn(); } catch (e) { error = e.message; }
    if (song !== name) return;
    busy = "";
    info = await api(url()).catch(() => info);
    draw(error);
  }
  function draw(error = "") {
    box.hidden = !song || !info;
    if (box.hidden) return;
    const r = info;
    box.innerHTML = `<h2>${esc(t("record.title"))}</h2>
      ${r.ready ? `
        ${r.own ? "" : `<p class="small"><b>${esc(r.file)}</b> <span class="muted">· ${esc(t(r.poor ? "record.fit_poor" : "record.fit", { pct: Math.round(r.quality * 100) }))}${
          r.semitones ? ` · ${esc(t(r.semitones > 0 ? "record.raised" : "record.lowered", { count: Math.abs(r.semitones) }))}` : ""}</span></p>`}
        <label class="check"><input type="checkbox" id="recOver"${over() ? " checked" : ""}> <span>${esc(t("record.over"))}</span></label>
        <label class="check"><input type="checkbox" id="recNoGuitar"${without() ? " checked" : ""}${r.separated ? "" : " disabled"}> <span>${esc(t("record.no_guitar"))}</span></label>
        ${r.separated ? "" : r.separable ? `<button class="btn small" id="recSeparate" type="button"${busy ? " disabled" : ""}>${esc(t("record.separate"))}</button>`
          : `<p class="muted small">${esc(t("record.needs_demucs"))}</p>`}
        <div class="row left wrap"><button class="btn small" id="recListen" type="button">${esc(t(audio ? "practice.listen_stop" : "record.listen"))}</button>
          ${r.own ? "" : `<label class="field-inline small">${esc(t("record.nudge"))} <input type="number" id="recNudge" min="-500" max="500" step="10" value="${r.nudge_ms}"></label>
            <span id="recRemoveBox"><button class="btn small ghost" id="recRemove" type="button">${esc(t("record.remove"))}</button></span>`}</div>
        <p class="muted small">${esc(t(r.own ? "record.hint_own" : "record.hint"))}</p>`
      : `<p class="muted small">${esc(t("record.why"))}</p>
        <label class="btn small file-btn"${busy ? ' aria-disabled="true"' : ""}><span>${esc(t("record.attach"))}</span><input type="file" id="recFile" accept="audio/*"${busy ? " disabled" : ""}></label>`}
      <p class="field-error" id="recErr"${error ? "" : " hidden"}>${esc(error)}</p>
      <p class="small" id="recBusy" role="status">${esc(busy)}</p>`;
    const on = (id, ev, fn) => { const el = $(id, box); if (el) el[ev] = fn; };
    on("#recFile", "onchange", e => {
      const f = e.target.files[0];
      if (!f) return;
      const fd = new FormData();
      fd.append("file", f); fd.append("track", track() || "");
      work(t("record.finding"), () => api(url(), { method: "POST", body: fd }));
    });
    on("#recOver", "onchange", e => saved("guitarr.overRecord", e.target.checked ? "1" : "0"));
    on("#recNoGuitar", "onchange", e => { saved("guitarr.noGuitar", e.target.checked ? "1" : "0"); if (audio) onListen(); });
    on("#recSeparate", "onclick", () => work(t("record.separating"), () => api(url("/separate"), { method: "POST" })));
    on("#recListen", "onclick", onListen);
    on("#recNudge", "onchange", async e => {
      const name = song;
      try { const got = await api(url(), { method: "PUT", json: { nudge_ms: +e.target.value || 0 } }); if (song === name) info = got; } catch (err) { toast(err.message); }
    });
    on("#recRemove", "onclick", () => {
      const b = $("#recRemoveBox", box);
      b.innerHTML = `${esc(t("record.remove_sure"))} <button class="btn small danger" type="button">${esc(t("record.yes"))}</button> <button class="btn small" type="button">${esc(t("record.no"))}</button>`;
      const [yes, no] = b.querySelectorAll("button");
      yes.onclick = () => work("", () => api(url(), { method: "DELETE" }));
      no.onclick = () => draw();
      no.focus();
    });
  }

  function stop() {
    if (!audio) return;
    cancelAnimationFrame(raf);
    audio.pause();
    audio = null;
    draw();
  }
  /** Plays it from second `from` to `to` of the score; `frame(second of the score)` moves the tab. */
  async function listen({ from, to, speed, transpose, loop, frame, end }) {
    stop();
    const nudge = info.nudge_ms / 1000, at = s => through(info.map, s, 0, 1) + nudge, back = s => through(info.map, s - nudge, 1, 0);
    const a = audio = new Audio(url(`/audio?semitones=${info.semitones + transpose}&no_guitar=${without()}`));
    a.preservesPitch = true;
    a.playbackRate = speed;
    draw();
    const fail = () => { if (audio === a) { stop(); end(); toast(t("record.cant_play")); } };
    a.onerror = fail;
    a.onloadedmetadata = () => { a.playbackRate = speed; a.currentTime = Math.max(0, at(from)); };
    try { await a.play(); } catch { return fail(); }
    const tick = () => {
      if (audio !== a) return;
      if (a.ended || a.currentTime >= at(to)) {
        if (!loop()) { stop(); return end(); }
        a.currentTime = Math.max(0, at(from));
        if (a.paused) a.play().catch(fail);
      }
      frame(back(a.currentTime));
      raf = requestAnimationFrame(tick);
    };
    tick();
  }
  return {
    load, listen, stop,
    get playing() { return !!audio; },
    get ready() { return !!(info && info.ready); },
    /** What /api/live/start needs to put it under you (null: only the metronome). */
    body: () => info && info.ready && over() ? { no_guitar: without() } : null,
  };
}
