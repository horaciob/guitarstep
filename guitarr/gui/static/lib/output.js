// Where this page's sound goes (the metronome, a chart's backing, the tone rig, the sounds of the lessons):
// an output chosen in Settings, kept in this browser. Browsers that can't pick one (AudioContext.setSinkId:
// Chrome and Edge can) use the system's output.
const KEY = "guitarr.output";
const live = new Set();

export const canChooseOutput = () => typeof AudioContext !== "undefined" && "setSinkId" in AudioContext.prototype;

export function chosenOutput() {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch { return {}; }
}

/** This browser's audio outputs: [{ id, name }] (their names are known once the microphone was allowed). */
export async function browserOutputs() {
  const devs = await navigator.mediaDevices.enumerateDevices();
  return devs.filter(d => d.kind === "audiooutput" && d.deviceId !== "default" && d.deviceId !== "communications")
    .map(d => ({ id: d.deviceId, name: d.label || d.deviceId.slice(0, 8) }));
}

async function apply(ctx) {
  if (!canChooseOutput() || ctx.state === "closed") return;
  const id = chosenOutput().deviceId || "";
  try { await ctx.setSinkId(id); } catch { if (id) await ctx.setSinkId("").catch(() => {}); }   // unplugged: the system's
}

/** Sends a context's sound to the chosen output, now and whenever the choice changes. */
export async function useOutput(ctx) {
  live.add(ctx);
  ctx.addEventListener("statechange", () => { if (ctx.state === "closed") live.delete(ctx); });
  await apply(ctx);
}

export async function chooseOutput(choice) {
  try { localStorage.setItem(KEY, JSON.stringify(choice || {})); } catch { /* private mode */ }
  await Promise.all([...live].map(apply));
}
