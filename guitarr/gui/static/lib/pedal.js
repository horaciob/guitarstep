// Hands-free: a MIDI foot controller, or a Bluetooth page-turner (it types keys), to start, repeat and change the speed.
// What each pedal does is kept in this browser: the pedal is plugged into this computer.
import { t } from "./i18n.js";
import { $, $$, esc } from "./ui.js";

export const ACTIONS = ["toggle", "restart", "slower", "faster", "listen"];
const KEY = "guitarr.pedal", RESERVED = ["Tab", "Escape", "Shift", "Control", "Alt", "Meta", "Enter", " "];
let map = {}, access = null, learning = null, run = () => {}, redraw = () => {};
try { map = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { /* private mode */ }
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(map)); } catch { /* private mode */ } };

/** What a message says was pressed: "cc:64", "note:60", "pc:3"; null for a release and everything else. */
export function pressed([status, a, b]) {
  const kind = status & 0xf0;
  if (kind === 0x90 && b > 0) return `note:${a}`;
  if (kind === 0xc0) return `pc:${a}`;
  if (kind === 0xb0) return b >= 64 ? `cc:${a}` : null;
  return null;
}
const down = new Set();                                 // a pedal that sends its value many times counts once
function onMidi({ data }) {
  const id = pressed(data);
  if ((data[0] & 0xf0) === 0xb0 && !id) { down.delete(`cc:${data[1]}`); return; }
  if (!id || down.has(id)) return;
  if (id.startsWith("cc:")) down.add(id);
  use(id);
}
/** The buttons say what a pedal does on their page: data-pedal="toggle". With a dialog open, only the dialog's count. */
function dispatch(action) {
  const open = [...document.querySelectorAll("dialog[open]")].pop();
  const b = [...(open || document).querySelectorAll(`[data-pedal~="${action}"]`)].find(x => x.offsetParent !== null);
  if (b) { if (!b.disabled) b.click(); return true; }
  return !open && run(action) !== false;
}
/** True when it did something. */
function use(id) {
  if (learning) {
    for (const k of Object.keys(map)) if (k === id || map[k] === learning) delete map[k];
    map[id] = learning;
    learning = null;
    save();
    redraw();
    return true;
  }
  if (!map[id]) return false;
  return dispatch(map[id]);
}
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
  if (learning && e.key === "Escape") { e.preventDefault(); learning = null; redraw(); return; }
  if (RESERVED.includes(e.key) || !learning && e.target.closest("input:not([type=range], [type=checkbox]), select, textarea, [contenteditable]")) return;
  if (use(`key:${e.key}`)) { e.preventDefault(); e.stopPropagation(); }
}, true);

async function connect() {
  if (access) return;
  if (!navigator.requestMIDIAccess) throw new Error(t("rig.midi_unsupported"));
  try { access = await navigator.requestMIDIAccess(); } catch { throw new Error(t("rig.midi_denied")); }
  const attach = () => access.inputs.forEach(i => { i.onmidimessage = onMidi; });
  attach();
  access.onstatechange = () => { attach(); redraw(); };
}
/** action(name) does it on the pages without buttons for it (false: not now). A MIDI pedal you already set up is connected again on its own. */
export function initPedal(action) {
  run = action;
  if (Object.keys(map).some(k => !k.startsWith("key:"))) connect().catch(() => {});
}

const nameOf = id => { const [k, ...v] = id.split(":"); return k === "key" ? v.join(":") : t(`pedal.in_${k}`, { n: v[0] }); };
/** The panel in Settings: each action, its pedal, and a way to choose it by pressing it. */
export function renderPedal(box) {
  let error = "";
  redraw = () => {
    if (!box.isConnected) return;
    const names = access ? [...access.inputs.values()].map(i => i.name) : [];
    box.innerHTML = `<h2>${esc(t("pedal.title"))}</h2><p class="muted small">${esc(t("pedal.hint"))}</p>
      <table class="pedal-map"><tbody>${ACTIONS.map(a => {
        const id = Object.keys(map).find(k => map[k] === a);
        return `<tr><th scope="row">${esc(t(`pedal.a_${a}`))}</th><td>${learning === a ? `<b role="status">${esc(t("pedal.press"))}</b>` : id ? `<kbd>${esc(nameOf(id))}</kbd>` : `<span class="muted">—</span>`}</td>
          <td><button type="button" class="btn small" data-learn="${a}" aria-label="${esc(t("pedal.choose_for", { action: t(`pedal.a_${a}`) }))}">${esc(t(learning === a ? "library.cancel" : "pedal.choose"))}</button>
          ${id && learning !== a ? `<button type="button" class="ib" data-clear="${esc(id)}" aria-label="${esc(t("pedal.clear_for", { action: t(`pedal.a_${a}`) }))}">✕</button>` : ""}</td></tr>`;
      }).join("")}</tbody></table>
      ${access ? `<p class="muted small">${esc(t("rig.midi_devices", { names: names.join(", ") || "—" }))}</p>` : `<button type="button" class="btn small" id="pedalMidi">${esc(t("rig.midi_connect"))}</button>`}
      ${error ? `<p class="field-error">${esc(error)}</p>` : ""}`;
    $$("[data-learn]", box).forEach(b => b.onclick = () => {
      learning = learning === b.dataset.learn ? null : b.dataset.learn;
      redraw();
      $(`[data-learn="${b.dataset.learn}"]`, box).focus();
    });
    $$("[data-clear]", box).forEach(b => b.onclick = () => { delete map[b.dataset.clear]; save(); redraw(); });
    const m = $("#pedalMidi", box);
    if (m) m.onclick = async () => { error = ""; try { await connect(); } catch (e) { error = e.message; } redraw(); };
  };
  redraw();
}
export const stopLearning = () => { learning = null; };
