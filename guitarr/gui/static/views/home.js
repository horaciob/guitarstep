// Home: your level, streak, what's next and what you did lately.
import { eventText, lang, setStage, t, tc } from "../lib/i18n.js";
import { $, $$, api, esc, toast } from "../lib/ui.js";
import { levelDialog } from "../lib/level.js";
import { say } from "../lib/answer.js";
import { resumeHtml } from "../lib/resume.js";
import { fmtHM, ring, weekStrip } from "../lib/plan.js";

function ago(iso) {
  const s = (Date.now() - new Date(iso)) / 1000;
  const rtf = new Intl.RelativeTimeFormat(lang(), { numeric: "auto" });
  if (s < 90) return t("home.just_now");
  if (s < 3600) return rtf.format(-Math.round(s / 60), "minute");
  if (s < 86400) return rtf.format(-Math.round(s / 3600), "hour");
  return rtf.format(-Math.round(s / 86400), "day");
}

/** Title of a step of today's practice, from its kind and params. */
function stepTitle(s) {
  const p = s.params;
  switch (s.kind) {
    case "lesson": return t("today.step_lesson", { title: tc(`lessons.${p.lesson}.title`, p.title || p.lesson) });
    case "review_chord": return t("today.step_review_chord", { chord: p.chord });
    case "queued": return t("today.step_queued", { section: p.section, name: p.name });
    case "review_exercise": return t("today.step_review_exercise", { title: tc(`exercises.${p.lesson}/${p.exercise}`, p.title || p.exercise) });
    case "bars": return t("today.step_bars", { name: p.name, from: p.start, to: p.end });
    case "review_bars": return t("today.step_bars", { name: p.name, from: p.start, to: p.end });
    case "review_song": return t("today.step_review_song", { name: p.name });
    case "goal": return t("today.step_goal", { name: p.name, from: p.start, to: p.end, speed: p.speed });
    case "goal_whole": return t("today.step_goal_whole", { name: p.name });
    case "checkup": return t("today.step_checkup", { count: p.left });
    case "chart": return t("today.step_chart", { title: tc(`charts.${p.chart}.title`, p.title) });
    case "drill": return t("today.step_drill", { a: p.chords[0], b: p.chords[1] });
    case "warmup": return t("today.step_warmup", { drill: t(`warmup.${p.drill}`), key: p.key });
    case "weak": return p.more ? t("today.step_weak_more", { what: say(p.label), count: p.more }) : t("today.step_weak", { what: say(p.label) });
    default: return t(`today.step_${s.kind}`);
  }
}

/** The one thing to do now, big and explained; the rest of today comes after it. */
function nextHtml(r) {
  const k = r.steps.findIndex(s => !s.done), s = r.steps[k];
  if (!s) return `<section class="panel next-step all-done"><div><h2>🎉 ${esc(t("today.all_done"))}</h2>
    <p class="muted">${esc(t("today.all_done_hint"))}</p></div><a class="btn big" href="#/practice">${esc(t("today.play_freely"))}</a></section>`;
  return `<section class="panel next-step" aria-labelledby="nextTitle"><div>
      <small class="muted">${esc(t(k ? "today.next_label" : "today.first_label", { k: k + 1, n: r.steps.length }))} · ${s.minutes} min</small>
      <h2 id="nextTitle">${esc(stepTitle(s))}</h2><p>${esc(t(`today.how_${s.kind}`))}</p></div>
    <a class="btn primary big" href="${esc(s.route)}">${esc(t(`today.start_${s.kind}`, { defaultValue: t("today.start") }))}</a></section>`;
}

/** Once: what you play (if we don't know), or that the texts are getting more technical, and the words that come in. */
function wordingHtml(w) {
  if (w.ask) return `<div class="callout"><span>${esc(t("experience.ask"))}</span><button class="btn small" id="askLevel">${esc(t("experience.answer"))}</button></div>`;
  if (!w.new) return "";
  return `<section class="panel new-words"><h2>${esc(t("wording.up_title"))}</h2><p>${esc(t(`wording.up_${w.auto}`))}</p>
    <dl>${WORDS[w.auto].map(k => `<div><dt>${esc(t(`wording.w_${k}`))}</dt><dd>${esc(t(`wording.w_${k}_is`))}</dd></div>`).join("")}</dl>
    <div class="row left wrap"><button class="btn primary" data-wording="">${esc(t("wording.got_it"))}</button>
      <button class="btn ghost" data-wording="${w.auto - 1}">${esc(t("wording.keep_simple"))}</button></div></section>`;
}
const WORDS = { 2: ["tempo", "ms", "passage", "interval"], 3: ["attack", "cents", "fingering", "voicing"] };

function bindWording(el) {
  const ask = $("#askLevel", el);
  if (ask) ask.onclick = () => levelDialog(() => { if (el.isConnected) mount(el); });
  $$("[data-wording]", el).forEach(b => b.onclick = async () => {
    try { setStage((await api("/api/wording", { method: "PUT", json: { choice: b.dataset.wording ? +b.dataset.wording : null } })).stage); mount(el); }
    catch (e) { toast(e.message); }
  });
}

function todayHtml(r) {
  const fmt = m => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
  const budgets = r.budgets || [15, 30, 60, 120];
  const now = r.steps.find(s => !s.done);
  return `${nextHtml(r)}<div class="panel"><div class="row-between"><h2>${esc(t("today.title"))}</h2>
      <span class="muted small">${esc(t("today.summary", { done: r.done, total: r.steps.length, minutes: fmt(r.minutes), goal: fmt(r.goal) }))}</span></div>
    <ol class="today-steps">${r.steps.map(s => `<li class="${s.done ? "done" : s === now ? "now" : ""}"${s === now ? ' aria-current="step"' : ""}>
      <span class="tick" aria-hidden="true">${s.done ? "✓" : ""}</span>
      <span class="what"><b>${esc(stepTitle(s))}</b><small class="muted"><span class="why-chip">${esc(t(`today.why_${s.kind}`))}</span> · ${s.minutes} min</small></span>
      ${s.kind === "queued" ? `<button class="ib" data-unqueue="${esc(s.params.ref)}" data-section="${esc(s.params.section)}" aria-label="${esc(t("today.unqueue"))}" title="${esc(t("today.unqueue"))}">✕</button>` : ""}
      ${s.kind === "tune" ? `<button class="btn small${s.done ? "" : " ghost"}" data-tick="${esc(s.id)}" aria-pressed="${s.done}">${esc(t(s.done ? "today.ticked" : "today.tick"))}</button>` : ""}
      <a class="btn small${s.done ? " ghost" : ""}" href="${esc(s.route)}">${esc(t(s.done ? "today.again" : "today.go"))}</a></li>`).join("")}</ol>
    <div class="budget-row"><span class="small muted">${esc(t("today.budget"))}</span>
      <div class="seg mini" role="group" aria-label="${esc(t("today.budget"))}">${[null, ...budgets].map(b =>
        `<button data-budget="${b ?? ""}" class="${(r.budget ?? null) === b ? "active" : ""}" aria-pressed="${(r.budget ?? null) === b}">${esc(b ? t("today.budget_n", { n: b }) : t("today.budget_auto"))}</button>`).join("")}</div></div>
    ${r.steps.some(x => x.kind === "queued") ? `<p class="row left"><button class="btn small ghost" id="clearQueue">${esc(t("today.clear_queue"))}</button></p>` : ""}
    </div>`;
}

function bindToday(el) {
  const redraw = r => { $("#todayPlan", el).innerHTML = todayHtml(r); bindToday(el); };
  $$("[data-unqueue]", el).forEach(b => b.onclick = async () => {
    try { redraw(await api(`/api/today/queue?ref=${encodeURIComponent(b.dataset.unqueue)}&section=${encodeURIComponent(b.dataset.section)}`, { method: "DELETE" })); }
    catch (e) { toast(e.message); }
  });
  const clear = $("#clearQueue", el);
  if (clear) clear.onclick = async () => { try { redraw(await api("/api/today/queue", { method: "DELETE" })); } catch (e) { toast(e.message); } };
  $$("[data-budget]", el).forEach(b => b.onclick = async () => {
    try {
      const r = await api("/api/today/budget", { json: { minutes: b.dataset.budget ? +b.dataset.budget : null } });
      $("#todayPlan", el).innerHTML = todayHtml(r);
      bindToday(el);
    } catch (e) { toast(e.message); }
  });
  $$("[data-tick]", el).forEach(b => b.onclick = async () => {
    try {
      const r = await api("/api/today/check", { json: { step: b.dataset.tick, done: b.getAttribute("aria-pressed") !== "true" } });
      $("#todayPlan", el).innerHTML = todayHtml(r);
      bindToday(el);
    } catch (e) { toast(e.message); }
  });
}

export async function mount(el) {
  const [p, course, hist, plan, today, facts, skills] = await Promise.all([api("/api/progress"), api("/api/course"), api("/api/history").catch(() => []),
    api("/api/plan").catch(() => null), api("/api/today").catch(() => null), api("/api/weak").catch(() => []), api("/api/skills").catch(() => null)]);
  const [weekly, last] = await Promise.all([api("/api/weekly").catch(() => null), api("/api/resume").catch(() => null)]);
  const lv = p.level;
  let weak = null;
  if (hist.length) {
    try {
      const h = await api(`/api/history/${encodeURIComponent(hist[0].id)}`);
      if (h.problem_bars.length && h.song) weak = { h, bars: h.problem_bars.slice(0, 2).map(b => b.bar) };
    } catch { /* no details */ }
  }
  const all = course.levels.flatMap(l => l.lessons);
  const dayFmt = new Intl.DateTimeFormat(lang(), { weekday: "narrow" });
  const week = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(); d.setDate(d.getDate() - (6 - i));
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    return { iso, on: p.days.includes(iso), label: dayFmt.format(d) };
  });
  el.innerHTML = `
    <div class="gl-head"><h1>${esc(t(p.practiced_today ? "home.title_done" : "home.title"))}</h1>
      <p class="muted">${esc(p.streak ? t("home.streak_line", { count: p.streak }) : t("home.no_streak"))}</p></div>
    ${wordingHtml(p.wording)}
    ${today ? `<div class="today-plan" id="todayPlan">${todayHtml(today)}</div>` : ""}
        ${course.next && !(today && today.steps.some(x => x.kind === "lesson")) ? `<a class="callout" href="#/lesson/${encodeURIComponent(course.next.id)}"><span>${t("home.next_lesson_html", { title: esc(tc(`lessons.${course.next.id}.title`, course.next.title)), interpolation: { escapeValue: false } })}</span><span class="btn small primary">${esc(t("home.go"))}</span></a>` : ""}
        ${weak ? `<a class="callout" href="#/history"><span>${t("home.weak_html", { song: esc(weak.h.reference.name || weak.h.id), bars: weak.bars.join(" & "), interpolation: { escapeValue: false } })}</span><span class="btn small">${esc(t("home.see"))}</span></a>` : ""}
        ${facts.length ? `<div class="panel weak-facts"><h2>${esc(t("weak.title"))}</h2><p class="muted small">${esc(t("weak.intro"))}</p>
          <ul>${facts.map(f => `<li><span><b>${esc(say(f.label))}</b> <small class="muted">· ${esc(f.lesson === "__tools__" ? t("weak.from_tools")
            : tc(`exercises.${f.lesson}/${f.exercise}`, f.title || f.exercise))} · ${esc(t("weak.misses", { count: f.misses }))}</small></span>
            <a class="btn small" href="${esc(f.route)}">${esc(t("weak.practice"))}</a></li>`).join("")}</ul></div>` : ""}
    ${last ? `<a class="callout" href="#/practice?resume=1"><span>${resumeHtml(last)}</span><b>${esc(t("resume.go"))} →</b></a>` : ""}
    <h2 class="sub">${esc(t("home.other_title"))}</h2>
        <div class="home-quick">
          <a class="panel" href="#/charts"><b>♫ ${esc(t("home.q_chart"))}</b><span class="muted small">${esc(t("home.q_chart_hint"))}</span></a>
          <a class="panel" href="#/tools?tab=drill"><b>⏱ ${esc(t("home.q_drill"))}</b><span class="muted small">${esc(t("home.q_drill_hint"))}</span></a>
          <a class="panel" href="#/chords"><b>▦ ${esc(t("home.q_chords"))}</b><span class="muted small">${esc(t("home.q_chords_hint"))}</span></a>
          <a class="panel" href="#/tuner"><b>◎ ${esc(t("home.q_tune"))}</b><span class="muted small">${esc(t("home.q_tune_hint"))}</span></a>
        </div>
    <h2 class="sub">${esc(t("home.progress_title"))}</h2>
    <div class="dash">
      <div class="panel level-card">
        <small class="muted">${esc(t("level.label", { n: lv.level }))}</small><h2>${esc(t(`level.title_${lv.level}`))}</h2>
        <div class="xpbar"><i style="width:${Math.round(lv.progress * 100)}%"></i></div>
        <div class="muted small">${esc(lv.next_xp ? t("home.xp_to_next", { xp: p.xp, left: lv.next_xp - p.xp, n: lv.level + 1 }) : t("home.xp_max", { xp: p.xp }))}</div>
      </div>
      ${plan ? `<a class="panel plan-card" href="#/plan">
        <div class="plan-card-top">${ring(plan.week.goal ? 100 * plan.week.minutes / plan.week.goal : 0, plan.week.estimate, 64)}
          <div><small class="muted">${esc(t("plan.this_week"))}</small><h2>${fmtHM(plan.week.minutes)} <span class="muted small">/ ${fmtHM(plan.week.goal)}</span></h2>
          <small class="muted">🔥 ${esc(t("plan.goal_streak_short", { count: plan.streak }))} · ${esc(plan.week.previous == null ? t("plan.no_data_prev") : t("plan.prev_short", { time: fmtHM(plan.week.previous) }))}</small></div></div>
        ${weekStrip(plan.week.days)}
      </a>` : `<div class="panel">
        <small class="muted">${esc(t("home.streak"))}</small><h2>🔥 ${esc(t("common.days", { count: p.streak }))}</h2>
        <div class="week">${week.map(d => `<span class="${d.on ? "on" : ""}" title="${d.iso}"><i></i>${esc(d.label)}</span>`).join("")}</div>
      </div>`}
      <div class="panel">
        <small class="muted">${esc(t("nav.course"))}</small><h2>${esc(t("home.lessons", { done: p.lessons.length, total: all.length }))}</h2>
        <div class="muted small">${esc(t("home.mastered", { chords: Object.keys(p.chords).length, records: Object.keys(p.drills).length }))}</div>
      </div>
    </div>
    <details class="home-more"><summary>${esc(t("home.more"))}</summary>
      <div class="dash two"><div class="stack">
      ${weekly ? `<div class="panel weekly-card"><h2>${esc(t("weekly.title"))}</h2><p class="muted small">${esc(t("weekly.hint", { xp: weekly.bonus }))}</p>
        <ul class="weekly-list">${weekly.challenges.map(c => `<li class="${c.done ? "done" : ""}">
          <span>${c.done ? "✓ " : ""}${esc(t(`weekly.c_${c.id}`, { count: c.need }))}</span><b>${c.n}/${c.need}</b>
          <span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="${c.need}" aria-valuenow="${c.n}" aria-label="${esc(t(`weekly.c_${c.id}`, { count: c.need }))}"><i style="width:${Math.round(100 * c.n / c.need)}%"></i></span></li>`).join("")}</ul></div>` : ""}
      <div class="panel"><h2>${esc(t("home.latest"))}</h2>
        ${p.events.length ? `<ul class="events">${p.events.slice(0, 8).map(e => `<li><span>${esc(eventText(e))}</span><span class="muted small">${e.xp ? `+${e.xp} XP · ` : ""}${esc(ago(e.at))}</span></li>`).join("")}</ul>`
          : `<p class="muted">${t("home.nothing_yet_html")}</p>`}
      </div>
      </div><div class="stack">
      ${skills ? `<div class="panel skills-card"><h2>${esc(t("skills.title"))}</h2>${radarSvg(skills)}
        <ul class="skills-list">${skills.map(s => `<li><span>${esc(t(`skills.${s.area}`))}</span><b>${s.value}%</b>
          <small class="muted">${esc(skillDetail(s))}</small></li>`).join("")}</ul></div>` : ""}
      </div></div>
    </details>`;
  bindToday(el);
  bindWording(el);
}

/** What a skill value was made from, in words ("12 of 40 exercises · best ear score 85%"). */
function skillDetail(s) {
  const parts = [];
  if (s.total) parts.push(t("skills.exercises", { passed: s.passed, total: s.total }));
  if (s.tool != null) parts.push(t(`skills.tool_${s.tool_kind}`, { n: s.tool }));
  return parts.join(" · ") || t("skills.nothing");
}

/** A radar of the areas (0–100): the shape you have now. The list next to it carries the numbers. */
function radarSvg(skills) {
  const n = skills.length, R = 90, C = 120;
  const pt = (k, v) => {
    const a = -Math.PI / 2 + 2 * Math.PI * k / n;
    return [C + Math.cos(a) * R * v / 100, C + Math.sin(a) * R * v / 100];
  };
  const ring = v => skills.map((_, k) => pt(k, v).join(",")).join(" ");
  const shape = skills.map((s, k) => pt(k, Math.max(3, s.value)).join(",")).join(" ");
  const labels = skills.map((s, k) => {
    const [x, y] = pt(k, 122);
    return `<text x="${x}" y="${y}" text-anchor="${x < C - 5 ? "end" : x > C + 5 ? "start" : "middle"}" dominant-baseline="middle">${esc(t(`skills.${s.area}`))}</text>`;
  }).join("");
  return `<svg class="radar" viewBox="-90 0 420 240" role="img" aria-label="${esc(t("skills.radar_label"))}">
    ${[25, 50, 75, 100].map(v => `<polygon points="${ring(v)}" class="radar-ring"/>`).join("")}
    ${skills.map((_, k) => `<line x1="${C}" y1="${C}" x2="${pt(k, 100)[0]}" y2="${pt(k, 100)[1]}" class="radar-ring"/>`).join("")}
    <polygon points="${shape}" class="radar-shape"/>${labels}</svg>`;
}
