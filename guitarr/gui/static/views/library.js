// Your songs: search, filter and sort them, give them a title and tags, mark favorites, delete them.
import { lang, t } from "../lib/i18n.js";
import { $, $$, api, esc, once, toast } from "../lib/ui.js";
import { readinessRing } from "../lib/chips.js";
import { renderImport } from "../lib/import-folder.js";
import { fold, matcher } from "../lib/search.js";

const SORTS = ["added", "title", "artist", "last"], KEY = "guitarr.library";
const state = { q: "", show: "all", tag: "", sort: "added", editing: null, removing: null };
try { Object.assign(state, JSON.parse(localStorage.getItem(KEY) || "{}")); } catch { /* a convenience only */ }

export async function mount(el) {
  let data = await api("/api/library");
  state.editing = state.removing = null;
  el.innerHTML = `<div class="gl-head"><h1>${esc(t("library.title"))}</h1><p class="muted">${esc(t("library.subtitle"))}</p></div>
    <div id="libImport"></div>
    <div class="panel lib-bar">
      <label class="field"><span>${esc(t("library.search"))}</span><input type="search" id="libQ" value="${esc(state.q)}" placeholder="${esc(t("library.search_ph"))}"></label>
      <label class="field"><span>${esc(t("library.show"))}</span><select id="libShow">${["all", "favorite", "new", "learning", "ready"].map(s =>
        `<option value="${s}"${s === state.show ? " selected" : ""}>${esc(t(`library.show_${s}`))}</option>`).join("")}</select></label>
      <label class="field" id="libTagWrap"><span>${esc(t("library.tag"))}</span><select id="libTag"></select></label>
      <label class="field"><span>${esc(t("library.sort"))}</span><select id="libSort">${SORTS.map(s =>
        `<option value="${s}"${s === state.sort ? " selected" : ""}>${esc(t(`library.sort_${s}`))}</option>`).join("")}</select></label></div>
    <p class="muted small" id="libCount" role="status"></p>
    <ul class="lib-list" id="libList"></ul>`;
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify({ show: state.show, tag: state.tag, sort: state.sort })); } catch { /* private mode */ } };
  const url = s => `/api/songs/${encodeURIComponent(s.name)}`;
  const reload = async () => { data = await api("/api/library"); draw(); };

  function rows() {
    const texts = new Map(data.songs.map(s => [s, fold([s.title, s.artist, s.name, ...s.tags].join(" "))]));
    const m = matcher(state.q, [...texts.values()]), by = new Intl.Collator(lang(), { sensitivity: "base", numeric: true }).compare;
    return data.songs.filter(s => (state.show === "all" || (state.show === "favorite" ? s.favorite : s.status === state.show))
      && (!state.tag || s.tags.includes(state.tag)) && m.test(texts.get(s))).sort((a, b) =>
      state.sort === "title" ? by(a.title, b.title) : state.sort === "artist" ? by(a.artist || "\uffff", b.artist || "\uffff") || by(a.title, b.title)
        : state.sort === "last" ? (b.last_date || "").localeCompare(a.last_date || "") || by(a.title, b.title) : b.added - a.added);
  }
  const meta = s => [s.artist, s.key, s.bpm ? `♩=${Math.round(s.bpm)}` : "", t(`library.status_${s.status}`),
    s.sessions ? t("library.sessions", { count: s.sessions }) : "", s.last_score != null ? t("library.last_score", { n: Math.round(s.last_score) }) : "",
    s.loops ? t("library.loops", { count: s.loops }) : ""].filter(Boolean).join(" · ");
  const row = s => `<li class="panel lib-row" data-name="${esc(s.name)}">
      <button class="ib lib-star${s.favorite ? " on" : ""}" data-fav aria-pressed="${s.favorite}" aria-label="${esc(t("library.favorite", { title: s.title }))}">${s.favorite ? "★" : "☆"}</button>
      <div class="lib-what"><a href="#/song/${encodeURIComponent(s.name)}"><b>${esc(s.title)}</b></a>
        <small class="muted">${esc(meta(s))}</small>
        ${s.tags.length ? `<span class="chips">${s.tags.map(x => `<button class="chip" data-tag="${esc(x)}">${esc(x)}</button>`).join("")}</span>` : ""}</div>
      ${readinessRing(s.readiness, 40)}
      <div class="row lib-act"><a class="btn small primary" href="#/practice?song=${encodeURIComponent(s.name)}">${esc(t("charts.play"))}</a>
        <button class="btn small" data-edit aria-expanded="${state.editing === s.name}">${esc(t("library.edit"))}</button>
        ${state.removing === s.name ? `<span class="small">${esc(t("library.delete_ask"))}</span><button class="btn small danger" data-yes>${esc(t("library.delete_yes"))}</button>
          <button class="btn small" data-no>${esc(t("library.delete_no"))}</button>` : `<button class="btn small ghost" data-del>${esc(t("library.delete"))}</button>`}</div>
      ${state.editing === s.name ? `<form class="lib-form">
        <label class="field"><span>${esc(t("library.f_title"))}</span><input name="title" maxlength="120" value="${esc(s.title)}"></label>
        <label class="field"><span>${esc(t("library.f_artist"))}</span><input name="artist" maxlength="120" value="${esc(s.artist || "")}"></label>
        <label class="field"><span>${esc(t("library.f_tags"))}</span><input name="tags" value="${esc(s.tags.join(", "))}" placeholder="${esc(t("library.f_tags_ph"))}"></label>
        <p class="muted small">${esc(t("library.file", { name: s.name }))}</p><p class="field-error" hidden></p>
        <div class="row left"><button class="btn small primary" type="submit">${esc(t("library.save"))}</button><button class="btn small" type="button" data-cancel>${esc(t("library.cancel"))}</button></div></form>` : ""}</li>`;

  let typed = null;                                            // what you're writing in the form stays when the list is drawn again
  function draw(focus) {
    const open = $(".lib-form", el);
    if (open) typed = { of: open.closest(".lib-row").dataset.name, values: Object.fromEntries(new FormData(open)) };
    if (!typed || typed.of !== state.editing) typed = null;
    $(".lib-bar", el).hidden = !data.songs.length;
    if (!data.songs.length) {
      $("#libCount", el).textContent = "";
      $("#libList", el).innerHTML = `<li class="panel empty">${esc(t("library.empty"))} <a class="btn small" href="#/practice">${esc(t("library.go_upload"))}</a></li>`;
      return;
    }
    if (!data.tags.includes(state.tag)) state.tag = "";
    $("#libTagWrap", el).hidden = !data.tags.length;
    $("#libTag", el).innerHTML = `<option value="">${esc(t("library.any_tag"))}</option>` + data.tags.map(x => `<option${x === state.tag ? " selected" : ""}>${esc(x)}</option>`).join("");
    const list = rows();
    $("#libCount", el).textContent = list.length ? t("library.count", { count: list.length }) : t("library.none");
    $("#libList", el).innerHTML = list.map(row).join("");
    $$(".lib-row", el).forEach(li => {
      const s = data.songs.find(x => x.name === li.dataset.name), on = (sel, fn) => { const b = $(sel, li); if (b) b.onclick = fn; };
      on("[data-fav]", async () => {
        const favorite = !s.favorite;
        try { await api(`${url(s)}/details`, { method: "PUT", json: { favorite } }); s.favorite = favorite; draw([s.name, "[data-fav]"]); }
        catch (e) { toast(e.message); }
      });
      $$("[data-tag]", li).forEach(b => b.onclick = () => { state.tag = b.dataset.tag; save(); draw(); });
      on("[data-edit]", () => { state.editing = state.editing === s.name ? null : s.name; draw([s.name, state.editing ? "[name=title]" : "[data-edit]"]); });
      on("[data-cancel]", () => { state.editing = null; draw([s.name, "[data-edit]"]); });
      on("[data-del]", () => { state.removing = s.name; draw([s.name, "[data-no]"]); });
      on("[data-no]", () => { state.removing = null; draw([s.name, "[data-del]"]); });
      on("[data-yes]", once(async () => {
        try {
          const r = await api(url(s), { method: "DELETE" });
          if (s.private) await (await import("../lib/private-songs.js")).forget(s.name, r.trash);
          state.removing = null;
          window.dispatchEvent(new CustomEvent("guitarr:songs"));
          toast(t("library.deleted", { title: s.title }), true);
          await reload();
        } catch (e) { toast(e.message); }
      }));
      const form = $(".lib-form", li);
      if (form && typed) for (const [k, v] of Object.entries(typed.values)) form.elements[k].value = v;
      if (form) form.onsubmit = async ev => {
        ev.preventDefault();
        const f = new FormData(form), err = $(".field-error", form), v = k => f.get(k).trim();
        const json = { tags: v("tags") };
        if (v("title") !== s.title) json.title = v("title");
        if (v("artist") !== (s.artist || "")) json.artist = v("artist");
        try {
          await api(`${url(s)}/details`, { method: "PUT", json });
          state.editing = null;
          window.dispatchEvent(new CustomEvent("guitarr:songs"));
          await reload();
        } catch (e) { err.textContent = e.message; err.hidden = false; }
      };
    });
    if (focus) { const li = $$(".lib-row", el).find(x => x.dataset.name === focus[0]), b = li && $(focus[1], li); if (b) b.focus(); }
  }
  const bind = (id, ev, k) => { const x = $(id, el); if (x) x.addEventListener(ev, () => { state[k] = x.value; save(); draw(); }); };
  bind("#libQ", "input", "q"); bind("#libShow", "change", "show"); bind("#libTag", "change", "tag"); bind("#libSort", "change", "sort");
  draw();
  renderImport($("#libImport", el), reload);
}
