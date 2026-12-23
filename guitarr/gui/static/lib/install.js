// guitarr as an app on your phone or computer: its own window and icon.
import { t } from "./i18n.js";
import { $, esc } from "./ui.js";

let offer = null, redraw = () => {};
const installed = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
window.addEventListener("beforeinstallprompt", e => { e.preventDefault(); offer = e; redraw(); });
window.addEventListener("appinstalled", () => { offer = null; redraw(); });
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => { /* http on another computer: no offline copy */ });

export function renderInstall(box) {
  redraw = () => {
    if (!box.isConnected) return;
    const apple = /iPad|iPhone|iPod/.test(navigator.userAgent) || navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1;
    box.innerHTML = `<h2>${esc(t("install.title"))}</h2><p class="muted small">${esc(t("install.hint"))}</p>
      ${installed() ? `<p class="small">✓ ${esc(t("install.done"))}</p>` : offer ? `<button type="button" class="btn small primary" id="installGo">${esc(t("install.go"))}</button>`
        : `<p class="small">${esc(t(!window.isSecureContext ? "install.insecure" : apple ? "install.apple" : "install.menu"))}</p>`}`;
    const b = $("#installGo", box);
    if (b) b.onclick = async () => { offer.prompt(); await offer.userChoice; offer = null; redraw(); };
  };
  redraw();
}
