// Bring a whole folder of songs (or many files at once): it says what it found, sends a few at a time, and tells which
// ones were already here and which couldn't be read. Nothing you have is replaced.
import { t } from "./i18n.js";
import { $, $$, api, esc } from "./ui.js";

const MIDI = /\.midi?$/i, OTHER = /\.(gp|gpx|gp3|gp4|gp5|gtp|musicxml|xml|mxl|tab)$/i, AT_ONCE = 4;

/** done() runs after an import that added something. */
export function renderImport(box, done) {
  const folders = "webkitdirectory" in document.createElement("input");      // not on every phone: there, many files
  box.innerHTML = `<div class="row left wrap">${folders ? `<label class="btn file-btn"><span>${esc(t("import.folder"))}</span><input type="file" id="impFolder" webkitdirectory multiple></label>` : ""}
      <label class="btn file-btn"><span>${esc(t("import.files"))}</span><input type="file" id="impFiles" multiple accept=".mid,.midi,.gp,.gpx,.gp3,.gp4,.gp5,.gtp,.musicxml,.xml,.mxl,.tab"></label>
      <a class="btn ghost" href="#/trash">${esc(t("trash.open"))}</a></div>
    <div class="panel" id="impPanel" hidden></div>`;
  const panel = $("#impPanel", box);
  $$("input", box).forEach(input => input.onchange = () => { const files = [...input.files]; input.value = ""; if (files.length) ask(files); });

  function ask(files) {
    files = files.filter(f => !f.name.startsWith("."));
    const midi = files.filter(f => MIDI.test(f.name)), other = files.filter(f => OTHER.test(f.name)), skipped = files.length - midi.length - other.length;
    panel.hidden = false;
    if (!midi.length && !other.length) { panel.innerHTML = `<p role="status">${esc(t("import.nothing"))}</p>`; return; }
    panel.innerHTML = `<h2>${esc(t("import.found", { count: midi.length }))}</h2>
      ${other.length ? `<label class="check"><input type="checkbox" id="impOther"${midi.length ? "" : " checked"}> ${esc(t("import.others", { count: other.length }))}</label>` : ""}
      ${skipped ? `<p class="muted small">${esc(t("import.skipped", { count: skipped }))}</p>` : ""}
      <div class="row left"><button class="btn primary" id="impGo">${esc(t("import.go"))}</button><button class="btn" id="impNo">${esc(t("library.cancel"))}</button></div>`;
    $("#impNo", panel).onclick = () => { panel.hidden = true; };
    $("#impGo", panel).onclick = () => run([...midi, ...($("#impOther", panel)?.checked ? other : [])]);
    $("#impGo", panel).focus();
  }

  async function run(files) {
    if (!files.length) return;
    let stop = false, next = 0, count = 0;
    const got = { added: 0, same: 0 }, bad = [];
    panel.innerHTML = `<label class="small" for="impBar" id="impNow" role="status"></label><progress id="impBar" max="${files.length}" value="0"></progress>
      <div class="row left"><button class="btn small" id="impStop">${esc(t("ear.stop"))}</button></div>`;
    $("#impStop", panel).onclick = () => { stop = true; };
    const show = () => { $("#impBar", panel).value = count; $("#impNow", panel).textContent = t("import.now", { n: count, total: files.length }); };
    show();
    const { keepNew } = await import("./private-songs.js"), { isService } = await import("./browser-input.js");
    const web = await isService();
    const one = async f => {
      if (web) return keepNew(f);
      const fd = new FormData();
      fd.append("file", f, f.name);
      return api("/api/songs/import", { method: "POST", body: fd });
    };
    await Promise.all(Array.from({ length: AT_ONCE }, async () => {
      while (!stop && next < files.length) {
        const f = files[next++];
        try { got[(await one(f)).status]++; }
        catch (e) {
          bad.push([f.webkitRelativePath || f.name, t(`errors.${e.code}`, { defaultValue: e.message })]);
          if (["quota_exceeded", "too_many_songs", "disk_full", "browser_full"].includes(e.code)) stop = true;       // the rest won't fit either
        }
        count++;
        if (panel.isConnected) show();
      }
    }));
    if (got.added) window.dispatchEvent(new CustomEvent("guitarr:songs"));
    if (!panel.isConnected) return;
    const left = files.length - count;
    panel.innerHTML = `<h2 tabindex="-1">${esc(t("import.added", { count: got.added }))}</h2>
      ${got.same ? `<p>${esc(t("import.same", { count: got.same }))}</p>` : ""}${left ? `<p>${esc(t("import.left", { count: left }))}</p>` : ""}
      ${bad.length ? `<details${bad.length < 6 ? " open" : ""}><summary>${esc(t("import.bad", { count: bad.length }))}</summary><ul class="small">${bad.map(([n, why]) => `<li><b>${esc(n)}</b>: ${esc(why)}</li>`).join("")}</ul></details>` : ""}`;
    $("h2", panel).focus();
    if (got.added) await done();
  }
}
