// What you deleted in the last 30 days: bring it back, or delete it for good.
import { lang, t } from "../lib/i18n.js";
import { $, $$, api, esc, toast } from "../lib/ui.js";

export async function mount(el) {
  let data = await api("/api/trash"), sure = null, error = "";
  const browser = () => import("../lib/private-songs.js");
  const mb = n => n >= 1e5 ? ` · ${(n / 1048576).toFixed(1)} MB` : "";
  const day = at => new Intl.DateTimeFormat(lang(), { day: "numeric", month: "short" }).format(new Date(at * 1000));
  const act = async fn => { error = ""; try { await fn(); } catch (e) { error = e.message; } sure = null; draw(); };
  function draw() {
    const yes = (id, q) => `<span class="small">${esc(t(q))}</span><button class="btn small danger" data-yes="${id}">${esc(t("library.delete_yes"))}</button><button class="btn small" data-no>${esc(t("library.delete_no"))}</button>`;
    el.innerHTML = `<a class="btn small" href="#/library">← ${esc(t("nav.library"))}</a>
      <div class="gl-head" style="margin-top:12px"><h1>${esc(t("trash.title"))}</h1><p class="muted">${esc(t("trash.subtitle", { days: data.days }))}</p></div>
      ${error ? `<p class="field-error" role="alert">${esc(error)}</p>` : ""}
      ${data.items.length ? `<ul class="lib-list">${data.items.map(x => `<li class="panel lib-row" data-id="${x.id}"><div class="lib-what">
          <b>${esc(x.kind === "takes" ? t("trash.takes", { count: x.count }) : x.title)}</b>
          <small class="muted">${esc(t(`trash.k_${x.kind}`))} · ${esc(t("trash.when", { day: day(x.at), count: x.days_left }))}${mb(x.bytes)}</small></div>
        <div class="row lib-act">${sure === x.id ? yes(x.id, "trash.sure") : `<button class="btn small primary" data-back>${esc(t("trash.restore"))}</button><button class="btn small ghost" data-del>${esc(t("trash.remove"))}</button>`}</div></li>`).join("")}</ul>
        <div class="row left">${sure === "all" ? yes("all", "trash.sure_all") : `<button class="btn" id="trashEmpty">${esc(t("trash.empty"))}${mb(data.bytes)}</button>`}</div>`
      : `<p class="panel empty">${esc(t("trash.none"))}</p>`}`;
    $$("[data-id]", el).forEach(li => {
      const x = data.items.find(i => i.id === li.dataset.id), on = (s, f) => { const b = $(s, li); if (b) b.onclick = f; };
      on("[data-del]", () => { sure = x.id; draw(); $("[data-no]", el).focus(); });
      on("[data-back]", () => act(async () => {
        if (x.private && !await (await browser()).inTrash(x.id)) throw new Error(t("trash.other_browser"));
        const as = x.private ? `?name=${encodeURIComponent(await (await browser()).freeName(x.name))}` : "";
        const r = await api(`/api/trash/${x.id}/restore${as}`, { method: "POST" });
        if (r.private) await (await browser()).bringBack(x.id, r.name);
        window.dispatchEvent(new CustomEvent("guitarr:songs"));
        toast(t("trash.restored"), true);
        data = await api("/api/trash");
      }));
    });
    const e = $("#trashEmpty", el), no = $("[data-no]", el), y = $("[data-yes]", el);
    if (e) e.onclick = () => { sure = "all"; draw(); $("[data-no]", el).focus(); };
    if (no) no.onclick = () => { sure = null; draw(); };
    if (y) y.onclick = () => act(async () => {
      const all = y.dataset.yes === "all", gone = data.items.filter(x => x.private && (all || x.id === y.dataset.yes));
      data = await api(`/api/trash${all ? "" : `/${y.dataset.yes}`}`, { method: "DELETE" });
      for (const x of gone) await (await browser()).discard(x.id);
    });
  }
  draw();
}
