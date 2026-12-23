// Your guitars (Settings): each one with its gate, sensitivity, input and tuning, and the judge fitted to it.
import { t } from "./i18n.js";
import { $, $$, api, esc } from "./ui.js";

/** changed() reloads the settings after going to another guitar. */
export async function renderGuitars(box, changed) {
  let data, ear, error = "", removing = null, renaming = null;
  try { [data, ear] = await Promise.all([api("/api/guitars"), api("/api/ear")]); } catch { box.hidden = true; return; }
  const act = async (path, opts, reload = true) => {
    error = "";
    try { data = await api(path, opts); removing = renaming = null; if (reload) await changed(); ear = await api("/api/ear"); }
    catch (e) { error = e.message; }
    draw();
  };
  function draw() {
    if (!box.isConnected) return;
    box.innerHTML = `<h2>${esc(t("guitars.title"))}</h2><p class="muted small">${esc(t(data.guitars.length ? "guitars.hint" : "guitars.hint_none"))}</p>
      <ul class="guitar-list">${data.guitars.map(g => `<li data-id="${g.id}">${renaming === g.id
        ? `<form class="row left" data-rename><input name="name" maxlength="60" value="${esc(g.name)}" aria-label="${esc(t("guitars.name"))}"><button class="btn small">${esc(t("library.save"))}</button></form>`
        : `<span><b>${esc(g.name)}</b> <small class="muted">· ${esc(t(`guitars.k_${g.kind}`))}</small></span>`}
        <span class="row">${g.id === data.active ? `<span class="pill">${esc(t("guitars.in_use"))}</span>` : `<button type="button" class="btn small" data-use>${esc(t("guitars.use"))}</button>`}
        ${removing === g.id ? `<span class="small">${esc(t("guitars.remove_ask"))}</span><button type="button" class="btn small danger" data-yes>${esc(t("library.delete_yes"))}</button><button type="button" class="btn small" data-no>${esc(t("library.delete_no"))}</button>`
          : `<button type="button" class="btn small ghost" data-edit>${esc(t("guitars.rename"))}</button><button type="button" class="ib" data-del aria-label="${esc(t("guitars.remove", { name: g.name }))}">✕</button>`}</span></li>`).join("")}</ul>
      <form class="row left wrap" id="guitarAdd"><label class="field-inline small">${esc(t("guitars.name"))} <input name="name" maxlength="60" placeholder="${esc(t("guitars.name_ph"))}"></label>
        <label class="field-inline small">${esc(t("guitars.kind"))} <select name="kind">${data.kinds.map(k => `<option value="${k}">${esc(t(`guitars.k_${k}`))}</option>`).join("")}</select></label>
        <button class="btn small">${esc(t("guitars.add"))}</button></form>
      ${error ? `<p class="field-error" role="alert">${esc(error)}</p>` : ""}
      <p class="small">${esc(t("ear.state", { count: ear.count }))} <a href="#/ear">${esc(t("ear.open"))}</a></p>`;
    $("#guitarAdd", box).onsubmit = e => { e.preventDefault(); act("/api/guitars", { json: { name: e.target.elements.name.value, kind: e.target.elements.kind.value } }); };
    $$("li", box).forEach(li => {
      const url = `/api/guitars/${li.dataset.id}`, on = (s, f) => { const b = $(s, li); if (b) b.onclick = f; };
      on("[data-use]", () => act(`${url}/use`, { method: "POST" }));
      on("[data-edit]", () => { renaming = li.dataset.id; draw(); $("[data-rename] input", box).focus(); });
      on("[data-del]", () => { removing = li.dataset.id; draw(); $("[data-no]", box).focus(); });
      on("[data-no]", () => { removing = null; draw(); });
      on("[data-yes]", () => act(url, { method: "DELETE" }));
      const f = $("[data-rename]", li);
      if (f) f.onsubmit = e => { e.preventDefault(); act(url, { method: "PUT", json: { name: f.elements.name.value } }, false); };
    });
  }
  draw();
}
