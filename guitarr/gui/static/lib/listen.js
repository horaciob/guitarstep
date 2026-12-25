// "Listen to me": asks the backend to listen to the guitar for a task (chord, exercise,
// chord-change minute…) and reports the state until the report with the earned XP arrives.
import { api, progressChanged } from "./ui.js";
import { keepAwake } from "./awake.js";
import { startLive } from "./browser-input.js";
import { errorText, t } from "./i18n.js";

export function listen(payload, { onState, onMessage, timeoutS = 0 } = {}) {
  let stopped = false, started = false, failed = 0, lastMsg = "", timer = null;
  const stop = async () => {
    if (stopped) return;
    stopped = true;
    if (started) await halt();                 // else as soon as it has started
  };
  const halt = async () => { try { await api("/api/live/stop", { method: "POST" }); } catch { /* already finished */ } };
  const done = (async () => {
    const { session } = await startLive(payload);
    started = true;
    if (stopped) await halt();
    if (timeoutS) timer = setTimeout(stop, timeoutS * 1000);
    for (;;) {
      await new Promise(r => setTimeout(r, 120));
      let st;
      try { st = await api("/api/live/state"); failed = 0; } catch (e) {
        if (++failed > 80) { clearTimeout(timer); throw e; }         // the server has been gone for ~10 s
        continue;
      }
      if (st.session !== session) {              // the server restarted, or another page started one: ours is gone
        clearTimeout(timer);
        throw new Error(t("practice.session_lost"));
      }
      if (st.state) {
        onState && onState(st.state);
        const key = st.state.last && JSON.stringify(st.state.last);
        if (key && key !== lastMsg) {
          lastMsg = key;
          onMessage && onMessage(st.state.last);
        }
        if (st.state.error) throw Object.assign(new Error(errorText({ code: st.state.error_code, message: st.state.error })), { code: st.state.error_code });
      }
      if (st.report) {
        clearTimeout(timer);
        progressChanged();
        return st.report;
      }
    }
  })();
  keepAwake("listen", true);
  done.catch(() => {}).finally(() => keepAwake("listen", false));
  return { done, stop };
}
