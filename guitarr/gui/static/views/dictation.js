// Dictation: a phrase sounds, you look for it on the guitar in your own time, and it's corrected note by note.
import { msgText, t } from "../lib/i18n.js";
import { $, api, esc, NOTE_NAMES, pluck } from "../lib/ui.js";
import { listen } from "../lib/listen.js";

const LEVELS = [1, 2, 3, 4, 5];
const name = p => `${NOTE_NAMES[p % 12]}${Math.floor(p / 12) - 1}`;
const verdict = n => n.what === "ok" ? "✓" : n.what === "missing" ? t("dictation.missing") : n.what === "octave" ? t("dictation.octave")
  : t(`dictation.${n.what}`, { count: Math.abs(n.off) });

/** Draws the trainer in `box` and returns { stop }. `level` fixes the difficulty; `payload` is what the listener is asked
 * (the monthly checkup sends its own); `done(report)` after each first try. */
export function dictation(box, { level = null, payload = null, done = null } = {}) {
  let task = null, d = null, first = true, songs = [], gone = false, busy = false, what = { level: level || 1 };
  box.innerHTML = `
    ${level ? "" : `<div class="row center wrap"><label class="field-inline small">${esc(t("dictation.from"))} <select id="dcWhat">
      ${LEVELS.map(n => `<option value="${n}">${esc(t("dictation.level", { n }))}</option>`).join("")}<optgroup id="dcSongs" label="${esc(t("dictation.songs"))}" hidden></optgroup></select></label></div>`}
    <div class="row center wrap"><button class="btn primary" id="dcNew">♪ ${esc(t("ear.echo_new"))}</button>
      <button class="btn" id="dcHear" hidden>↻ ${esc(t("quiz.play_again"))}</button>
      <button class="btn primary" id="dcGo" hidden>${esc(t("lesson.listen"))}</button></div>
    <p class="center" id="dcStart"></p>
    <p class="ex-msg muted center" id="dcMsg" aria-live="polite"></p><div id="dcOut"></div>`;
  const msg = $("#dcMsg", box), go = $("#dcGo", box), out = $("#dcOut", box);
  const say = (text, cls = "muted") => { msg.className = `ex-msg ${cls} center`; msg.textContent = text; };
  const play = () => d.phrase.forEach(n => pluck(n.pitch, 0.05 + n.start * 60 / d.bpm, 0.4));
  const pick = $("#dcWhat", box);
  if (pick) {
    api("/api/songs").then(all => {
      songs = all.filter(s => !/\.(wav|mp3|flac|ogg|m4a|aiff?)$/i.test(s.name));
      $("#dcSongs", box).innerHTML = songs.map((s, i) => `<option value="s${i}">${esc(s.title || s.name)}</option>`).join("");
      $("#dcSongs", box).hidden = !songs.length;
    }).catch(() => {});
    pick.onchange = () => { what = pick.value[0] === "s" ? { song: songs[+pick.value.slice(1)].name } : { level: +pick.value }; };
  }
  $("#dcNew", box).onclick = async () => {
    if (task || busy) return;
    busy = true;
    try { d = await api("/api/dictation/draw", { json: what }); } catch (e) { say(e.message, "err"); return; } finally { busy = false; }
    if (gone) return;
    d.what = what; first = true;
    out.innerHTML = "";
    $("#dcStart", box).innerHTML = `${esc(t("dictation.starts", { count: d.phrase.length }))} <b>${esc(name(d.phrase[0].pitch))}</b>`;
    $("#dcHear", box).hidden = go.hidden = false;
    $("#dcNew", box).classList.remove("primary");
    go.textContent = t("lesson.listen");
    say(t("dictation.look"));
    play();
  };
  $("#dcHear", box).onclick = () => { if (!task) play(); };           // never while it listens: it would hear itself
  go.onclick = async () => {
    if (task) { task.stop(); return; }
    const mine = first;
    go.textContent = t("lesson.stop");
    $("#dcNew", box).disabled = $("#dcHear", box).disabled = true;
    say(t("dictation.playing"));
    task = listen(payload && mine ? payload : { dictation: { ...d.what, first: mine } }, { onMessage: m => say(msgText(m)) });
    try {
      const rep = await task.done, r = rep.dictation, a = rep.award || {};
      if (rep.summary.score == null) { say(t("lesson.not_played")); return; }
      first = false;
      say(t("dictation.result", { right: r.right, total: r.notes.length, score: Math.round(rep.summary.score) })
        + (r.extra.length ? ` · ${t("dictation.extra", { count: r.extra.length })}` : "") + (a.xp ? ` · +${a.xp} XP` : "") + (mine ? "" : ` · ${t("dictation.retry")}`), a.passed ? "ok" : "err");
      const show = all => {
        out.innerHTML = `<ol class="dict-notes">${r.notes.map((n, i) => `<li class="${["ok", "octave"].includes(n.what) ? "ok" : "bad"}"><small class="muted">${i + 1}</small>
          <b>${esc(all || ["ok", "octave"].includes(n.what) ? name(n.pitch) : n.heard == null ? "–" : name(n.heard))}</b><span>${esc(verdict(n))}</span></li>`).join("")}</ol>
          ${all || r.right === r.notes.length ? "" : `<p class="center"><button class="btn small ghost" id="dcShow">${esc(t("dictation.show"))}</button></p>`}`;
        const b = $("#dcShow", out);
        if (b) b.onclick = () => show(true);
      };
      show(false);
      if (mine && done) done(rep);
    } catch (e) { say(e.message, "err"); }
    finally {
      task = null;
      go.textContent = t(first ? "lesson.listen" : "dictation.again");
      $("#dcNew", box).disabled = $("#dcHear", box).disabled = false;
    }
  };
  return { stop() { gone = true; if (task) task.stop(); } };
}
