// Course: levels → lessons. Every lesson is passed by playing its exercises. The optional courses are apart, by
// style: #/course/styles lists them and #/course/<style> has the levels of one.
import { t, tc } from "../lib/i18n.js";
import { $, api, esc, toast } from "../lib/ui.js";
import { saveLevel, skillsDialog } from "../lib/level.js";

const tabs = on => `<nav class="seg play-tabs" aria-label="${esc(t("course.title"))}">${[["", "main"], ["/styles", "styles"]].map(([path, k]) =>
  `<a href="#/course${path}" class="${k === on ? "active" : ""}"${k === on ? ' aria-current="page"' : ""}>${esc(t(`course.tab_${k}`))}</a>`).join("")}</nav>`;

export async function mount(el, { segs = [] } = {}) {
  const r = await api("/api/course");
  const style = r.optional.filter(lv => lv.track === segs[0]);
  if (style.length) return stylePage(el, r, style);
  if (segs[0]) return stylesPage(el, r);
  const all = r.levels.flatMap(l => l.lessons);
  const done = all.filter(l => l.done).length;
  const here = r.next && r.levels.find(lv => lv.lessons.some(ls => ls.id === r.next.id)) || r.levels[0];     // the level you're in: open
  el.innerHTML = `
    <div class="gl-head"><h1>${esc(t("course.title"))}</h1>
      <p class="muted">${esc(t("course.subtitle", { done, total: all.length }))}</p></div>
    ${tabs("main")}
    ${r.next ? `<a class="callout" href="#/lesson/${encodeURIComponent(r.next.id)}"><span>${t("course.continue_html", { title: esc(tc(`lessons.${r.next.id}.title`, r.next.title)), interpolation: { escapeValue: false } })}</span><span class="btn small primary">${esc(t("course.continue"))}</span></a>`
              : `<div class="callout"><span>${esc(t("course.finished"))}</span></div>`}
    <p class="placement-line small">${r.start_level ? `${esc(t("placement.starting_at", { level: levelName(r, r.start_level) }))}
      <button class="link-btn" id="plReset">${esc(t("placement.reset"))}</button> · ` : ""}<button class="link-btn" id="plOpen">${esc(t(r.start_level ? "placement.again" : "placement.open"))}</button></p>
    ${levelsHtml(r.levels, here, r.next && r.next.id)}`;
  $("#plOpen", el).onclick = () => skillsDialog(() => mount(el), t("placement.done"));
  const reset = $("#plReset", el);
  if (reset) reset.onclick = async () => { try { await saveLevel({ reset: true }); mount(el); } catch (e) { toast(e.message); } };
}

/** Difficulty of an optional level, 1 to 3: dots and the word (a range when a style gets harder). */
const difficulty = (lo, hi = lo) => `<span class="pill difficulty"><span aria-hidden="true">${"●".repeat(hi)}${"○".repeat(3 - hi)}</span> ${esc(
  lo === hi ? t(`course.difficulty_${lo}`) : t("course.difficulty_range", { from: t(`course.difficulty_${lo}`), to: t(`course.difficulty_${hi}`) }))}</span>`;

/** The styles, one card each, easiest first: what it is, how hard, how long and how far you are. */
function stylesPage(el, r) {
  const range = tr => { const ds = r.optional.filter(lv => lv.track === tr).map(lv => lv.difficulty); return [Math.min(...ds), Math.max(...ds)]; };
  const tracks = [...new Set(r.optional.map(lv => lv.track))].sort((a, b) => range(a)[0] - range(b)[0] || range(a)[1] - range(b)[1]);
  el.innerHTML = `<div class="gl-head"><h1>${esc(t("course.optional_title"))}</h1><p class="muted">${esc(t("course.optional_hint"))}</p></div>
    ${tabs("styles")}
    <ul class="difficulty-key small">${[1, 2, 3].map(n => `<li>${difficulty(n)} <span class="muted">${esc(t(`course.difficulty_${n}_about`))}</span></li>`).join("")}</ul>
    <div class="tool-grid style-grid">${tracks.map(tr => {
      const lvs = r.optional.filter(lv => lv.track === tr), lessons = lvs.flatMap(lv => lv.lessons), d = lessons.filter(l => l.done).length;
      return `<a class="panel tool-card" href="#/course/${tr}"><b>${esc(t(`course.style_${tr}`))}</b>${difficulty(...range(tr))}<span class="muted small">${esc(t(`course.style_${tr}_about`))}</span>
        <span class="small style-progress">${esc(t("course.n_levels", { count: lvs.length }))} · ${esc(t(d === lessons.length ? "course.style_done" : "course.level_progress", { done: d, total: lessons.length }))}</span>
        <span class="bar" aria-hidden="true"><i style="width:${Math.round(100 * d / lessons.length)}%"></i></span></a>`;
    }).join("")}</div>`;
}

/** One style: its own levels, with the next lesson at hand. */
function stylePage(el, r, levels) {
  const next = levels.flatMap(lv => lv.lessons.map(ls => ({ ls, lv }))).find(x => !x.ls.done);
  const track = levels[0].track;
  el.innerHTML = `<a class="btn small" href="#/course/styles">← ${esc(t("course.tab_styles"))}</a>
    <div class="gl-head" style="margin-top:12px"><h1>${esc(t(`course.style_${track}`))}</h1><p class="muted">${esc(t(`course.style_${track}_about`))}</p></div>
    ${next ? `<a class="callout" href="#/lesson/${encodeURIComponent(next.ls.id)}"><span>${t("course.continue_html", { title: esc(lessonTitle(next.ls, next.lv)), interpolation: { escapeValue: false } })}</span><span class="btn small primary">${esc(t("course.continue"))}</span></a>`
      : `<div class="callout"><span>${esc(t("course.style_finished"))}</span></div>`}
    ${levelsHtml(levels, next ? next.lv : levels[0], next && next.ls.id)}`;
}

const lessonTitle = (ls, lv) => ls.recap ? t("lesson.recap_title", { n: lv.badge || lv.number, level: tc(`levels.${lv.id}.title`, lv.title) }) : tc(`lessons.${ls.id}.title`, ls.title);

/** Folding levels with their lessons; `here` starts open and the lesson `nextId` stands out. */
function levelsHtml(levels, here, nextId) {
  return levels.map(lv => {
      const n = lv.lessons.length, d = lv.lessons.filter(l => l.done).length, full = d === n;
      return `<section class="level${full ? " complete" : ""}${lv.track ? " optional" : ""}">
        <details class="lv-fold"${lv === here ? " open" : ""}><summary class="level-head"><h2><span class="lvl-num">${full ? "✓" : esc(String(lv.badge || lv.number))}</span> ${esc(tc(`levels.${lv.id}.title`, lv.title))}</h2>
          <span class="lvl-prog">${lv.difficulty ? difficulty(lv.difficulty) : ""}<span class="small">${esc(t(full ? "course.level_done" : "course.level_progress", { done: d, total: n }))}</span>
            <span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="${n}" aria-valuenow="${d}" aria-label="${esc(t("course.level_progress", { done: d, total: n }))}"><i style="width:${Math.round(100 * d / n)}%"></i></span></span></summary>
        <p class="muted">${esc(tc(`levels.${lv.id}.subtitle`, lv.subtitle))}</p>
        <div class="lessons">
          ${lv.lessons.map(ls => {
            const passed = ls.exercises.filter(e => e.passed).length;
            const meta = [t("course.minutes", { n: ls.minutes }), t("course.n_exercises", { count: ls.exercises.length }),
                          (ls.chords || []).join(", ")].filter(Boolean).join(" · ");
            const exName = e => e.from ? tc(`exercises.${e.from}`, e.title) : tc(`exercises.${ls.id}/${e.id}`, e.title);
            return `<details class="lesson-row${ls.done ? " done" : ""}${nextId === ls.id ? " next" : ""}">
              <summary class="lesson${ls.done ? " done" : ""}${nextId === ls.id ? " next" : ""}">
                <span class="state">${ls.done ? "✓" : passed ? `${passed}/${ls.exercises.length}` : "○"}</span>
                <span><b>${esc(lessonTitle(ls, lv))}</b><small class="muted">${esc(meta)}</small></span><span class="chev" aria-hidden="true">▸</span>
              </summary>
              <div class="lesson-peek">
                <ul class="peek-list">${ls.exercises.map(e => `<li class="${e.passed ? "ok" : ""}">${e.passed ? "✓" : "○"} ${esc(exName(e))}</li>`).join("")}</ul>
                <a class="btn small primary" href="#/lesson/${encodeURIComponent(ls.id)}">${esc(t("course.open_lesson"))}</a>
              </div>
            </details>`;
          }).join("")}
        </div></details>
      </section>`;
    }).join("");
}

const levelName = (r, id) => {
  const lv = r.levels.find(l => l.id === id);
  return lv ? `${lv.number} · ${tc(`levels.${lv.id}.title`, lv.title)}` : id;
};
