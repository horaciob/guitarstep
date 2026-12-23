// A song ready by a date: setting the date, how far each bar has climbed and today's piece. The server works it all out.
import { lang, t } from "./i18n.js";
import { $, $$, api, esc } from "./ui.js";

const day = iso => new Date(`${iso}T00:00:00`).toLocaleDateString(lang(), { weekday: "short", day: "numeric", month: "long" });
const SPEEDS = [60, 80, 100];

/** One goal: where you are in words and numbers, and what to play today. */
export function goalHtml(g, { named = false } = {}) {
  const x = g.today;
  return `<div class="goal" data-ref="${esc(g.ref)}" data-track="${esc(g.track || "")}">
    ${named ? `<h3>${esc(g.name)}</h3>` : ""}
    <p><b>${esc(t(`goal.state_${g.state}`))}</b> · ${esc(t("goal.by", { date: day(g.by) }))}${g.days >= 0 ? ` · ${esc(t("goal.days", { count: g.days }))}` : ""}</p>
    <div class="pbar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${g.pct}" aria-label="${esc(g.name)}"><i style="width:${g.pct}%"></i></div>
    <p class="small">${g.pct}% · ${SPEEDS.map((s, i) => esc(t("goal.step", { speed: s, n: g.steps[i], total: g.bars }))).join(" · ")}</p>
    ${g.ready_on ? `<p class="small muted">${esc(t("goal.pace", { date: day(g.ready_on) }))}</p>` : ""}
    ${g.state === "over" ? `<p class="small">${esc(t("goal.over_hint"))}</p>` : `<p>${x.done ? "✓ " : ""}${esc(t("goal.today"))} <b>${esc(x.whole ? t("goal.whole") : t("goal.piece", { from: x.from, to: x.to, speed: x.speed }))}</b> · ${x.minutes} min</p>`}
    <div class="row left wrap">${g.state === "over" ? "" : `<a class="btn small primary" href="${esc(x.route)}">${esc(t(x.done ? "today.again" : "today.go"))}</a>`}
      <button class="btn small ghost" data-goal-remove>${esc(t("goal.remove"))}</button></div></div>`;
}

/** Removing asks in place. done(goals left) after it. */
export function bindGoals(box, done) {
  $$("[data-goal-remove]", box).forEach(b => b.onclick = () => {
    const g = b.closest(".goal"), row = b.parentElement, was = row.innerHTML;
    row.innerHTML = `<span class="small">${esc(t("goal.remove_ask"))}</span><button class="btn small danger" data-yes>${esc(t("library.delete_yes"))}</button><button class="btn small" data-no>${esc(t("library.delete_no"))}</button><span class="field-error" role="alert"></span>`;
    $("[data-no]", row).focus();
    $("[data-no]", row).onclick = () => { row.innerHTML = was; bindGoals(box, done); $("[data-goal-remove]", row).focus(); };
    $("[data-yes]", row).onclick = async () => {
      try { done(await api(`/api/goals?${new URLSearchParams({ ref: g.dataset.ref, track: g.dataset.track })}`, { method: "DELETE" })); }
      catch (e) { $(".field-error", row).textContent = e.message; }
    };
  });
}

/** The panel of a song's or a chart's page. what: {song} or {chart}. */
export async function goalPanel(box, what) {
  const ref = what.chart ? `chart:${what.chart}` : `song:${what.song}`;
  let goals, tracks = [];
  try {
    goals = await api("/api/goals");
    if (what.song) tracks = await api(`/api/songs/${encodeURIComponent(what.song)}/tracks`);
  } catch { box.hidden = true; return; }
  const guitar = tracks.find(x => /guitar|strings/i.test(x.kind)) || tracks[0];
  const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const inDays = n => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d); };
  const draw = all => {
    if (!box.isConnected) return;
    const mine = all.filter(g => g.ref === ref);
    box.innerHTML = `<h2 id="goalTitle">${esc(t("goal.title"))}</h2>${mine.map(g => goalHtml(g)).join("")}
      ${mine.length ? `<details class="goal-more"><summary>${esc(t("goal.change"))}</summary>` : `<p class="muted small">${esc(t("goal.hint"))}</p>`}
      <form class="row left wrap" id="goalForm" novalidate>
        <label class="field-inline small">${esc(t("goal.date"))} <input type="date" id="goalBy" min="${inDays(1)}" max="${inDays(366)}" value="${mine[0]?.by || inDays(21)}" aria-describedby="goalErr"></label>
        ${tracks.length > 1 ? `<label class="field-inline small">${esc(t("goal.track"))} <select id="goalTrack">${tracks.map(x =>
          `<option value="${x.index}"${String(x.index) === String(mine[0]?.track ?? guitar.index) ? " selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>` : ""}
        <button class="btn small${mine.length ? "" : " primary"}" type="submit">${esc(t("goal.set"))}</button></form>
      <p class="field-error" id="goalErr" role="alert" hidden></p>${mine.length ? "</details>" : ""}`;
    bindGoals(box, draw);
    $("#goalForm", box).onsubmit = async ev => {
      ev.preventDefault();
      try { draw(await api("/api/goals", { json: { ...what, by: $("#goalBy", box).value, track: tracks.length > 1 ? $("#goalTrack", box).value : null } })); }
      catch (e) { const err = $("#goalErr", box); err.textContent = e.message; err.hidden = false; }
    };
  };
  draw(goals);
}

/** The practice plan: every goal, and the songs and bars that will come back. */
export async function studyPanels(box) {
  let goals, back;
  try { [goals, back] = await Promise.all([api("/api/goals"), api("/api/reviews")]); } catch { return; }
  const draw = () => {
    if (!box.isConnected) return;
    box.innerHTML = `<section class="panel" id="planGoals"><h2>${esc(t("goal.plural"))}</h2>${goals.map(g => goalHtml(g, { named: true })).join("") || `<p class="muted small">${esc(t("goal.none"))}</p>`}</section>
      <section class="panel weak-facts" id="planBack"><h2>${esc(t("comeback.title"))}</h2><p class="muted small">${esc(t("comeback.hint"))}</p>
        <ul>${back.map((r, i) => `<li><span><b>${esc(r.name)}</b>${r.from ? ` · ${esc(t("resume.bars", { from: r.from, to: r.to }))}` : ""}
          <small class="muted">· ${esc(r.now ? t("comeback.now") : t("comeback.on", { date: day(r.due) }))} · ${esc(t("comeback.step", { n: r.step, total: r.steps }))}</small></span>
          <span class="row left"><a class="btn small${r.now ? " primary" : ""}" href="${esc(r.route)}">${esc(t("today.go"))}</a>
          <button class="btn small ghost" data-drop="${i}" aria-label="${esc(t("comeback.drop_of", { name: r.name }))}">${esc(t("comeback.drop"))}</button></span></li>`).join("")}</ul>
        ${back.length ? "" : `<p class="muted small">${esc(t("comeback.none"))}</p>`}<p class="field-error" role="alert" hidden></p></section>`;
    bindGoals($("#planGoals", box), g => { goals = g; draw(); });
    $$("[data-drop]", box).forEach(b => b.onclick = async () => {
      try { back = await api(`/api/reviews?key=${encodeURIComponent(back[+b.dataset.drop].key)}`, { method: "DELETE" }); draw(); }
      catch (e) { const err = $("#planBack .field-error", box); err.textContent = e.message; err.hidden = false; }
    });
  };
  draw();
}
