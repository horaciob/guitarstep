/* guitarr — Settings: audio input and output (this browser's, as a web service), the level and gate test,
   latency, instrument, reminder, where each setting comes from, and your data (backup, recorded takes).
   app.js shows it (loadSettings) as one of the listening views. */
import { errorText, setStage, t } from "./lib/i18n.js";
import { levelDialog } from "./lib/level.js";
import { browserOutputs, canChooseOutput, chooseOutput, chosenOutput } from "./lib/output.js";
import { browserInputs, chooseInput, chosenInput, isService, lastInputName, startCalibration } from "./lib/browser-input.js";
import { $, api, esc, instrument, loadInstrument, NOTE_NAMES, toast } from "./lib/ui.js";
import { levelVerdict, meterHtml, onPlugged, openInput, setGate, setMeter } from "./lib/input.js";
import { renderGuitars } from "./lib/guitars.js";
import { renderPedal, stopLearning } from "./lib/pedal.js";
import { renderInstall } from "./lib/install.js";
import { App, initTuner, loadTakes, stopTuner } from "./app.js";

// ------------------------------------------------------------------ settings
const Settings = { devices: [], saved: {}, test: null, timer: null, browser: false };

// ------------------------------------------------------------------ instrument: tuning and handedness
async function loadInstrumentPanel() {
  // until it's loaded you can't change it (a late load would undo your change)
  $("#iTuning").disabled = $("#iLefty").disabled = $("#iTabOrder").disabled = true;
  $("#iStatus").textContent = "";
  const inst = await loadInstrument();
  $("#iTuning").innerHTML = Object.entries(inst.tunings || {}).map(([id, ms]) =>
    `<option value="${id}">${esc(t(`instrument.t_${id}`))} · ${ms.slice().reverse().map(m => NOTE_NAMES[m % 12]).join(" ")}</option>`).join("");
  $("#iTuning").value = inst.tuning;
  $("#iLefty").checked = inst.left_handed;
  $("#iTabOrder").value = inst.tab_low_on_top === false ? "high" : "low";
  $("#iTuning").disabled = $("#iLefty").disabled = $("#iTabOrder").disabled = false;
}
// ------------------------------------------------------------------ your level and how technical the texts are
function showWording(w) {
  $("#wChoice").value = w.choice ?? "";
  $("#wStatus").textContent = t("wording.now", { name: t(`wording.s${w.stage}`) });
}
const loadWording = () => api("/api/wording").then(showWording).catch(() => {});
$("#wChoice").addEventListener("change", async () => {
  try {
    const w = await api("/api/wording", { method: "PUT", json: { choice: +$("#wChoice").value || null } });
    setStage(w.stage);
    showWording(w);
  } catch (e) { $("#wStatus").textContent = e.message; }
});
$("#wLevel").addEventListener("click", () => levelDialog(loadWording));

// saves run one after another, and the status says "Saving…" until the last one is done
let instSaving = Promise.resolve(), instPending = 0;
function saveInstrument() {
  instPending++;
  $("#iStatus").textContent = t("instrument.saving");
  instSaving = instSaving.then(doSaveInstrument).finally(() => {
    if (--instPending === 0 && !$("#iStatus").dataset.err) $("#iStatus").innerHTML = `<span class="ok">✓ ${esc(t("instrument.saved"))}</span>`;
  });
  return instSaving;
}
async function doSaveInstrument() {
  try {
    await api("/api/instrument", { method: "PUT", json: { tuning: $("#iTuning").value, left_handed: $("#iLefty").checked, tab_low_on_top: $("#iTabOrder").value === "low" } });
    await loadInstrument();
    initTuner();
    delete $("#iStatus").dataset.err;
    window.dispatchEvent(new CustomEvent("guitarr:instrument"));
  } catch (e) { $("#iStatus").textContent = e.message; $("#iStatus").dataset.err = "1"; }
}
$("#iTuning").addEventListener("change", saveInstrument);
$("#iLefty").addEventListener("change", saveInstrument);
$("#iTabOrder").addEventListener("change", saveInstrument);

async function loadReminder() {
  try {
    const r = await api("/api/reminder");
    $("#remOn").checked = r.enabled;
    $("#remTime").value = r.time;
    const browserOnly = !r.desktop;
    $("#remAllow").hidden = !browserOnly || !("Notification" in window) || Notification.permission === "granted";
    $("#remStatus").textContent = t(browserOnly ? "reminder.browser_only" : "reminder.desktop_ok");
  } catch { /* no server */ }
}
async function saveReminder() {
  try {
    await api("/api/reminder", { method: "PUT", json: { enabled: $("#remOn").checked, time: $("#remTime").value,
      title: t("reminder.notif_title"), body: t("reminder.notif_body") } });
    $("#remStatus").innerHTML = `<span class="ok">✓ ${esc(t("reminder.saved"))}</span>`;
  } catch (e) { $("#remStatus").textContent = e.message; }
}
$("#remOn").addEventListener("change", saveReminder);
$("#remTime").addEventListener("change", saveReminder);
$("#remTest").addEventListener("click", async () => {
  await saveReminder();
  let r;
  try { r = await api("/api/reminder/test", { method: "POST" }); } catch (e) { $("#remStatus").textContent = e.message; return; }
  if (!r.desktop) showBrowserNotification(t("reminder.notif_title"), t("reminder.notif_body").replace("{left}", "0:15"));
});
$("#remAllow").addEventListener("click", async () => {
  if ("Notification" in window) await Notification.requestPermission();
  loadReminder();
});
export function showBrowserNotification(title, body) {
  if ("Notification" in window && Notification.permission === "granted") {
    try { new Notification(title, { body }); return; } catch { /* phones only allow them from a service worker */ }
  }
  toast(body);
}

/** Where each setting comes from (environment, saved by you, auto-detected or default), so a hidden override
 * is never a mystery. */
async function loadSources() {
  const box = $("#sSources");
  if (!box) return;
  let r;
  try { r = await api("/api/settings/sources"); } catch { box.hidden = true; return; }
  const rows = ["home", "device", "channel", "output_device", "latency_ms", "tuning", "left_handed", "tab_low_on_top"];
  const val = (k, v) => v == null || v === "" ? "—" : k === "tuning" ? t(`instrument.t_${v}`) : k === "left_handed" ? t(v ? "common.yes" : "common.no")
    : k === "tab_low_on_top" ? t(v ? "instrument.tab_low_top" : "instrument.tab_high_top") : String(v);
  box.innerHTML = `<h2>${esc(t("sources.title"))}</h2><p class="muted small">${esc(t("sources.hint"))}</p>
    <table class="sources"><tbody>${rows.map(k => `<tr><th scope="row">${esc(t(`sources.k_${k}`))}</th><td class="mono small">${esc(val(k, r[k].value))}</td>
      <td><span class="how-chip src-${r[k].source}">${esc(t(`sources.${r[k].source}`, { env: r[k].env || "" }))}</span></td></tr>`).join("")}</tbody></table>`;
}

/** `guitars: false` leaves that panel alone: it draws itself after a change, and you may be typing in it. */
export async function loadSettings({ guitars = true } = {}) {
  if (guitars) renderGuitars($("#guitarsPanel"), async () => { await loadSettings({ guitars: false }); initTuner(); window.dispatchEvent(new CustomEvent("guitarr:instrument")); });
  renderPedal($("#pedalPanel"));
  renderInstall($("#installPanel"));
  loadReminder();
  loadTakesUsage();
  loadInstrumentPanel();
  loadWording();
  loadSources();
  loadLatency();
  let [dv, cfg] = await Promise.all([api("/api/devices"), api("/api/config")]);
  if (dv.error) toast(errorText(dv.error));
  Settings.browser = !!dv.browser;
  const a = cfg.audio;
  let device = a.device, channel = a.channel || 1;
  if (dv.browser) {          // web service: this browser's inputs and outputs, chosen here (kept in this browser)
    try { dv = { ...dv, ...(await browserInputs()) }; } catch (e) { toast(e.message); }
    dv.outputs = await browserOutputs().catch(() => []);
    const c = chosenInput();
    device = dv.inputs.some(d => d.id === c.deviceId) ? c.deviceId : dv.suggested ?? (dv.inputs[0] || {}).id;
    channel = c.deviceId === device ? c.channel || 1 : 1;
    if (device != null && c.deviceId !== device) chooseBrowserInput(dv.inputs, device, channel);
  }
  else {                     // what you chose stays chosen while it's unplugged
    const there = (list, id) => id == null || list.some(d => d.id === id) ? list : [{ id, name: t("settings.unplugged", { name: id }), channels: a.channel || 1 }, ...list];
    dv = { ...dv, inputs: there(dv.inputs, a.device), outputs: there(dv.outputs, a.output_device) };
  }
  Settings.devices = dv.inputs;
  Settings.saved = cfg.saved;
  $("#sDevice").innerHTML = dv.inputs.map(d => `<option value="${esc(d.id)}">${esc(d.name)}${d.id === dv.suggested ? " — " + esc(t("settings.looks_like_interface")) : ""}</option>`).join("");
  if (device != null) $("#sDevice").value = device;
  fillChannels(channel);
  $("#sOutput").innerHTML = `<option value="">${esc(t("settings.system_output"))}</option>` +
    dv.outputs.map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
  $("#sOutputLabel").dataset.i18n = dv.browser ? "settings.output_browser" : "settings.output";   // kept on a language change
  $("#sOutputLabel").textContent = t($("#sOutputLabel").dataset.i18n);
  $("#sOutput").disabled = dv.browser && !canChooseOutput();
  $("#sOutputHint").hidden = !$("#sOutput").disabled;
  $("#sOutputHint").textContent = t("settings.output_unsupported");
  $("#sOutput").value = dv.browser ? (dv.outputs.some(d => d.id === chosenOutput().deviceId) ? chosenOutput().deviceId : "") : a.output_device ?? "";
  $("#sGate").value = a.gate_db ?? -50; $("#sGateVal").textContent = $("#sGate").value + " dB";
  $("#sSens").value = a.sensitivity ?? 1; $("#sSensVal").textContent = sensLabel(+$("#sSens").value);
  $("#sLatency").value = a.latency_ms ?? 0;
  $("#sMeterBox").innerHTML = meterHtml("sMeter", +$("#sGate").value);
  $("#sState").textContent = t("settings.autosave", { path: cfg.path });
}

onPlugged(() => {
  if (App.live) return;
  if ($("#view-settings").hidden) return refreshDevicePill();
  stopTest();
  loadSettings({ guitars: false }).then(refreshDevicePill, () => {});
});

function chooseBrowserInput(inputs, deviceId, channel) {
  const d = inputs.find(x => x.id === deviceId);
  chooseInput({ deviceId, name: d ? d.name : "", channel: +channel || 1 });
  refreshDevicePill();
}

function fillChannels(cur) {
  const d = Settings.devices.find(x => String(x.id) === $("#sDevice").value);
  const n = Math.max(1, Math.min(d ? d.channels : 1, 16));
  $("#sChannel").innerHTML = Array.from({ length: n }, (_, k) => `<option value="${k + 1}">${esc(t("settings.channel_n", { n: k + 1 }))}</option>`).join("");
  $("#sChannel").value = Math.min(cur, n);
  $("#sChannelWrap").hidden = n < 2;
}

const sensLabel = v => `${v.toFixed(1)} · ${t(v < 0.8 ? "settings.sens_low" : v > 1.6 ? "settings.sens_high" : "settings.sens_mid")}`;

function saveSettings() {
  clearTimeout(Settings.timer);
  $("#sState").textContent = t("settings.saving");
  Settings.timer = setTimeout(async () => {
    const body = { ...Settings.saved, device: $("#sDevice").value, channel: $("#sChannel").value, output_device: $("#sOutput").value,
                   gate_db: $("#sGate").value, sensitivity: $("#sSens").value, latency_ms: $("#sLatency").value };
    if (Settings.browser) {    // the input is chosen in this browser, not on the server
      for (const k of ["device", "channel", "output_device"]) if (k in Settings.saved) body[k] = Settings.saved[k]; else delete body[k];
    }
    try {
      const r = await api("/api/config", { json: body });
      Settings.saved = r.saved;
      $("#sState").innerHTML = `<span class="ok">✓ ${esc(t("settings.saved"))}</span>`;
      refreshDevicePill();
      loadLatency();
    } catch (e) { $("#sState").textContent = e.message; toast(e.message); }
  }, 350);
}

$("#sDevice").addEventListener("change", () => {
  fillChannels(1);
  if (Settings.browser) chooseBrowserInput(Settings.devices, $("#sDevice").value, 1); else saveSettings();
  restartTest();
});
$("#sChannel").addEventListener("change", () => {
  if (Settings.browser) chooseBrowserInput(Settings.devices, $("#sDevice").value, $("#sChannel").value); else saveSettings();
  restartTest();
});
$("#sOutput").addEventListener("change", () => {
  if (!Settings.browser) return saveSettings();
  const o = $("#sOutput").selectedOptions[0];
  chooseOutput($("#sOutput").value ? { deviceId: $("#sOutput").value, name: o ? o.textContent : "" } : {});
  $("#sState").innerHTML = `<span class="ok">✓ ${esc(t("settings.saved"))}</span>`;
});
$("#sLatency").addEventListener("change", saveSettings);
$("#sGate").addEventListener("input", () => { $("#sGateVal").textContent = $("#sGate").value + " dB"; setGate($("#sMeter"), +$("#sGate").value); });
$("#sGate").addEventListener("change", saveSettings);
$("#sSens").addEventListener("input", () => ($("#sSensVal").textContent = sensLabel(+$("#sSens").value)));
$("#sSens").addEventListener("change", saveSettings);

function startTest() {
  if (App.live) return toast(t("tuner.stop_practice"));
  stopTuner();
  const vs = {};
  $("#sTest").textContent = t("settings.test_stop");
  Settings.test = openInput({
    device: $("#sDevice").value, channel: $("#sChannel").value,
    onReading: r => {
      setMeter($("#sMeter"), r.level_db);
      const v = levelVerdict(vs, r);
      const below = vs.heardAt && performance.now() - vs.heardAt < 2000 && vs.heardDb < +$("#sGate").value;
      $("#sVerdict").textContent = below ? t("settings.below_gate") : `${v.text} · ${Math.round(r.level_db)} dB`;
      $("#sVerdict").className = "small " + (below ? "warn" : v.cls);
    },
    onError: msg => { $("#sVerdict").textContent = msg; $("#sVerdict").className = "small err"; stopTest(); },
  });
}
export function stopTest() {
  stopLearning();
  if (Settings.test) { Settings.test.close(); Settings.test = null; }
  $("#sTest").textContent = t("settings.test_start");
  setMeter($("#sMeter"), -120);
}
function restartTest() { if (Settings.test) { stopTest(); setTimeout(() => { if (!$("#view-settings").hidden) startTest(); }, 300); } }
$("#sTest").addEventListener("click", () => (Settings.test ? stopTest() : startTest()));
/** The cable help's drawing: the metronome output going back into input 2 (labels translated, colors from the theme). */
function cableDiagram() {
  const L = k => esc(t(`cable.d_${k}`));   // rebuilt on every visit, so it follows the language
  return `<svg viewBox="0 0 520 185" role="img">
    <rect x="150" y="40" width="300" height="115" rx="12" fill="var(--gl-panel-2)" stroke="currentColor" stroke-opacity=".5"/>
    <text x="300" y="146" text-anchor="middle" font-size="12" fill="currentColor">${L("interface")}</text>
    <circle cx="200" cy="90" r="14" fill="none" stroke="currentColor" stroke-width="2"/><text x="200" y="122" text-anchor="middle" font-size="11" fill="var(--muted)">${L("in1")}</text>
    <circle cx="270" cy="90" r="14" fill="none" stroke="var(--gl-accent)" stroke-width="3"/><text x="270" y="122" text-anchor="middle" font-size="11" fill="var(--gl-accent)">${L("in2")}</text>
    <circle cx="400" cy="90" r="10" fill="none" stroke="var(--gl-accent)" stroke-width="3"/><text x="400" y="122" text-anchor="middle" font-size="11" fill="var(--gl-accent)">${L("phones")}</text>
    <path d="M400 80 C 400 -5, 270 -5, 270 76" fill="none" stroke="var(--gl-accent)" stroke-width="4" stroke-linecap="round"/>
    <text x="392" y="26" font-size="12" font-weight="700" fill="var(--gl-accent)">${L("cable")}</text>
    <path d="M30 90 L 186 90" stroke="currentColor" stroke-opacity=".45" stroke-width="3" stroke-dasharray="6 5"/>
    <text x="70" y="80" text-anchor="middle" font-size="11" fill="var(--muted)">${L("guitar")}</text>
    <text x="300" y="177" text-anchor="middle" font-size="11" fill="var(--muted)">${L("monitor_off")}</text>
  </svg>`;
}

// latency: how it was measured, your own tendency, and warnings about the devices
async function loadLatency() {
  const dg = $("#cableDiagram");
  if (dg) dg.innerHTML = cableDiagram();
  const box = $("#latStatus");
  if (!box) return;
  let st;
  const name = lastInputName();       // the browser's input, as a web service
  try { st = await api(`/api/latency${name ? "?input=" + encodeURIComponent(name) : ""}`); } catch { box.innerHTML = ""; return; }
  const now = $("#cableNow");
  if (now) now.textContent = st.current_output ? t(st.current_output === st.current_input ? "cable.now_same" : "cable.now_other",
    { output: st.current_output, input: st.current_input || "?" }) : "";
  const lines = [];
  const output = st.output || (await isService() ? t("latency.browser_output") : "?");
  if (st.applied_ms != null) lines.push(`<b>${esc(t("latency.applied", { ms: Math.round(st.applied_ms) }))}</b> · ${esc(st.method ? t(`latency.how_${st.method}`, { input: st.input || "?", output }) : t("latency.how_manual"))}`);
  if (st.tendency_ms != null) lines.push(esc(t(Math.abs(st.tendency_ms) < 15 ? "latency.tendency_none" : st.tendency_ms < 0 ? "latency.tendency_early" : "latency.tendency_late", { ms: Math.round(Math.abs(st.tendency_ms)) })));
  const warn = (st.warnings || []).map(w => `<li>${esc(t(`latency.warn_${w.code}`, w.params))}</li>`).join("");
  box.innerHTML = `<p class="small">${lines.join("<br>")}</p>${warn ? `<ul class="callout warn small lat-warn">${warn}</ul>` : ""}`;
}

function runCalibration(body, status) {
  return async () => {
    stopTest();
    try {
      await startCalibration(body);
      $("#cStart").disabled = $("#cLoop").disabled = true;
      let failed = 0, ended = false;
      const poll = setInterval(async () => {
        let s;
        try { s = await api("/api/calibrate"); failed = 0; } catch (e) {
          if (++failed < 40) return;                       // a few seconds without the server: give up
          s = { running: false, result: { message: e.message } };
        }
        if (ended) return;                                 // a slower answer after the last one
        if (s.running) {
          status.innerHTML = s.mode === "loopback"
            ? `<span class="muted">${esc(t("latency.loop_running", { beat: s.beat, total: s.total }))}</span>`
            : s.warmup
              ? `<span class="muted">${esc(t("settings.cal_pulse", { beat: s.beat, total: s.total }))}</span>`
              : `<b style="color:var(--gl-accent)">${esc(t("settings.cal_play", { beat: s.beat, total: s.total }))}</b>`;
          return;
        }
        ended = true;
        clearInterval(poll);
        $("#cStart").disabled = $("#cLoop").disabled = false;
        const r = s.result || {};
        if (r.ok) {
          const msg = r.method === "loopback" ? t("latency.loop_ok", { ms: Math.round(r.latency_ms), spread: r.spread_ms })
            : t("settings.cal_ok", { ms: Math.round(r.latency_ms), spread: Math.round(r.spread_ms), hits: r.hits });
          status.innerHTML = `<b style="color:var(--gl-ok)">✓ ${esc(msg)}</b>`;
          if (r.status) { $("#sLatency").value = r.status.applied_ms; Settings.saved.latency_ms = r.status.applied_ms; }
        } else {
          const known = { too_few_hits: "settings.cal_few_hits", no_loop: "latency.no_loop", loop_unsteady: "latency.loop_unsteady",
            loop_other_sound: "latency.loop_other_sound" }[r.code];
          status.innerHTML = `<span style="color:var(--gl-err)">${esc(known ? t(known, r) : r.message ? errorText(r) : t("settings.cal_failed"))}</span>`;
          if (r.code?.startsWith("loop") || r.code === "no_loop") $("#cableHelp").open = true;   // the guide has the fixes
        }
        loadLatency();
      }, 150);
    } catch (e) { toast(e.message); }
  };
}
$("#cStart").addEventListener("click", runCalibration({ mode: "play" }, $("#cStatus")));
$("#cLoop").addEventListener("click", () => runCalibration({ mode: "loopback", channel: +$("#cLoopCh").value }, $("#cStatus"))());

export async function refreshDevicePill() {
  try {
    const [dv, cfg] = await Promise.all([api("/api/devices"), api("/api/config")]);
    const a = cfg.audio;
    const d = dv.inputs.find(x => x.id === a.device);
    if (dv.browser) {
      const c = chosenInput();
      $("#deviceName").textContent = c.name ? t("settings.device_pill", { name: c.name, ch: c.channel || 1 }) : t("account.browser_input");
      return;
    }
    $("#deviceName").textContent = d ? t("settings.device_pill", { name: d.name, ch: a.channel || 1 })
      : a.device != null ? t("settings.unplugged", { name: a.device }) : t("settings.default_input");
  } catch { $("#deviceName").textContent = t("settings.no_audio"); }
}

// ------------------------------------------------------------------ your data: backup / restore
$("#bkTakes").addEventListener("change", e => { $("#bkDownload").href = "/api/backup" + (e.target.checked ? "?takes=true" : ""); });
$("#bkFile").addEventListener("change", e => {
  const f = e.target.files[0];
  if (!f) return;
  const box = $("#bkConfirm");
  box.hidden = false;
  box.innerHTML = `<span class="small">${esc(t("data.restore_q", { name: f.name }))}</span>
    <button class="btn small danger" id="bkYes">${esc(t("data.yes"))}</button><button class="btn small" id="bkNo">${esc(t("data.no"))}</button>`;
  const done = () => { box.hidden = true; box.innerHTML = ""; $("#bkFile").value = ""; };
  $("#bkNo").onclick = done;
  $("#bkYes").onclick = async () => {
    const fd = new FormData();
    fd.append("file", f);
    $("#bkStatus").textContent = t("data.restoring");
    $("#bkStatus").className = "small muted";
    try {
      const r = await api("/api/backup", { method: "POST", body: fd });
      $("#bkStatus").textContent = t("data.restored", { n: r.restored });
      $("#bkStatus").className = "small ok";
      setTimeout(() => location.reload(), 1200);
    } catch (err) { $("#bkStatus").textContent = err.message; $("#bkStatus").className = "small err"; }
    done();
  };
});

// ------------------------------------------------------------------ your data: recorded takes
const mb = bytes => (bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0);
let takesRoom = null;
async function loadTakesUsage() {
  try { takesRoom = await api("/api/takes/usage"); } catch { return; }
  $("#tkUsage").textContent = t("data.takes_usage", { count: takesRoom.count, mb: mb(takesRoom.bytes) })
    + (takesRoom.space ? " · " + t("account.usage", { used: takesRoom.space.used_mb, quota: takesRoom.space.quota_mb }) : "");
  $("#tkDel").disabled = !takesRoom.count;
}
$("#tkDays").addEventListener("change", () => { $("#tkConfirm").hidden = true; });
$("#tkDel").addEventListener("click", () => {
  const days = $("#tkDays").value, o = takesRoom && takesRoom.older[days];
  const box = $("#tkConfirm");
  box.hidden = false;
  if (!o || !o.count) { box.innerHTML = `<span class="small muted">${esc(t("data.takes_none_older"))}</span>`; return; }
  box.innerHTML = `<span class="small">${esc(t("data.takes_q", { count: o.count, mb: mb(o.bytes) }))}</span>
    <button class="btn small danger" id="tkYes">${esc(t("data.yes"))}</button><button class="btn small" id="tkNo">${esc(t("data.no"))}</button>`;
  $("#tkNo").onclick = () => { box.hidden = true; };
  $("#tkYes").onclick = async () => {
    box.hidden = true;
    try {
      const r = await api("/api/takes/cleanup", { json: { days: +days } });
      $("#tkStatus").textContent = t("data.takes_deleted", { count: r.deleted, mb: mb(r.freed) });
      $("#tkStatus").className = "small ok";
      loadTakes();
    } catch (err) { $("#tkStatus").textContent = err.message; $("#tkStatus").className = "small err"; }
    loadTakesUsage();
  };
});
