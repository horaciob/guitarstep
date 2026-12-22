// What the parts of the tone rig's page share: the page's element, the knobs that follow the engine, and small helpers.
import { t } from "../../lib/i18n.js";
import { rig } from "../../lib/rig/engine.js";

/** The page's element while it's on screen, else null. */
export let root = null;
export const setRoot = el => { root = el; };
/** renderAll: draws everything again (a new sound was loaded) · show(tab, part): goes to a tab. Set by views/rig.js. */
export const page = { renderAll() {}, show() {}, confirmDelete: false };
/** "uid:param", "master" or "level" → knob element (to follow an expression pedal, or the level set for you). */
export const knobsByTarget = new Map();

export const fmt = (unit, v) => {
  if (unit === "dB") return `${v > 0 ? "+" : ""}${(+v).toFixed(Math.abs(v) < 10 && v % 1 ? 1 : 0)} dB`;
  if (unit === "ms") return `${Math.round(v)} ms`;
  if (unit === "Hz") return `${(+v).toFixed(v < 1 ? 2 : 1)} Hz`;
  if (unit === "st") return `${v > 0 ? "+" : ""}${Math.round(v)} st`;
  if (unit === "¢") return `${v > 0 ? "+" : ""}${Math.round(v)}¢`;
  if (unit === "s") return `${(+v).toFixed(1)} s`;
  if (unit === "bpm") return `♩ ${Math.round(v)}`;
  return (+v).toFixed(1);
};
export const paramLabel = id => /^[bc]\d+$/.test(id) ? (+id.slice(1) >= 1000 ? `${+id.slice(1) / 1000}k` : id.slice(1)) : t(`rig.param.${id}`);
export const ampThumb = id => `<span class="amp-thumb skin-${id}" aria-hidden="true"><i></i></span>`;

/** The name of the sound you have now, with a * once you changed it. */
export function presetName() {
  const p = rig.preset;
  if (!p) return t("rig.custom");
  const name = p.kind === "factory" ? t(`rig.preset.${p.id}`) : p.name;
  return name + (p.edited ? " *" : "");
}
