// Theory: intervals, building chords and CAGED. Each one is a path through the course's lessons, open from the
// start, with a playground to try the idea on the neck (playground.js).
import { t, tc } from "../lib/i18n.js";
import { $, api, esc } from "../lib/ui.js";
import { playground } from "./playground.js";

const MODES = ["intervals", "chords", "caged"];

export async function mount(el, { segs, params }) {
  if (segs[0] === "play") return playPage(el, MODES.includes(segs[1]) ? segs[1] : "intervals", params);
  const [paths, course] = await Promise.all([api("/api/theory/paths"), api("/api/course")]);
  const byId = new Map(course.levels.flatMap(l => l.lessons).map(x => [x.id, x]));
  el.innerHTML = `<div class="gl-head"><h1>${esc(t("theory.title"))}</h1><p class="muted">${esc(t("theory.subtitle"))}</p></div>
    <div class="theory-paths">${MODES.map((m, k) => pathHtml(m, k, paths[m].map(id => byId.get(id)))).join("")}</div>`;
}

function pathHtml(mode, k, lessons) {
  const done = lessons.filter(x => x.done).length, next = lessons.find(x => !x.done);
  const title = x => tc(`lessons.${x.id}.title`, x.title);
  return `<section class="panel theory-path" aria-labelledby="tp-${mode}">
    <h2 id="tp-${mode}"><span class="lvl-num">${k + 1}</span> ${esc(t(`theory.${mode}`))}</h2>
    <p class="muted">${esc(t(`theory.${mode}_about`))}</p>
    <div class="row left wrap">${next ? `<a class="btn primary" href="#/lesson/${encodeURIComponent(next.id)}">▶ ${esc(t(done ? "theory.next" : "theory.start"))}</a>` : ""}
      <a class="btn" href="#/theory/play/${mode}">${esc(t("theory.open_play"))}</a></div>
    <p class="small muted">${esc(t("theory.progress", { done, total: lessons.length }))}</p>
    <ol class="path-list">${lessons.map(x => `<li class="${x.done ? "done" : x === next ? "now" : ""}"><a href="#/lesson/${encodeURIComponent(x.id)}">
      <span class="tick" aria-hidden="true">${x.done ? "✓" : ""}</span><span>${esc(title(x))}</span><small class="muted">${esc(x.done ? t("theory.done") : t("course.minutes", { n: x.minutes }))}</small></a></li>`).join("")}</ol>
  </section>`;
}

async function playPage(el, mode, params) {
  el.innerHTML = `<a class="btn small" href="#/theory">← ${esc(t("nav.theory"))}</a>
    <div class="gl-head" style="margin-top:12px"><h1>${esc(t("theory.play_title"))}</h1><p class="muted">${esc(t(`theory.${mode}_play`))}</p></div>
    <nav class="seg play-tabs" aria-label="${esc(t("theory.play_title"))}">${MODES.map(m =>
      `<a href="#/theory/play/${m}" class="${m === mode ? "active" : ""}"${m === mode ? ' aria-current="page"' : ""}>${esc(t(`theory.${m}`))}</a>`).join("")}</nav>
    <div id="play"></div>`;
  await playground($("#play", el), mode, params);
}
