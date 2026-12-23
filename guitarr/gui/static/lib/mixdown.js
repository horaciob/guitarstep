// Your take with the band, as a file: the rest of the instruments rendered at the speed you played (without sounding),
// and your guitar on top, each bar where it goes (the server's `spans`).
import { t } from "./i18n.js";
import { $, esc } from "./ui.js";
import { renderBand } from "./band.js";
import { wavOf } from "./wav.js";

const SR = 44100, TAIL = 1.5;
/** Only with the metronome: at your own pace there's no speed for the band to follow. */
const can = (r, band) => band && r.mode === "tempo" && r.audio && (r.spans || []).length && band.info.tracks.length > 1;
export const mixHtml = (r, band) => r.take_info && r.take_info.band && r.take
  ? `<div class="row left wrap mixdown"><a class="btn small" href="/takes/${encodeURIComponent(r.take.split("/").pop())}?band=1" download="${esc(`${r.reference.name || "take"} - ${t("mix.file")}.wav`)}">${esc(t("mix.make"))}</a></div>`
  : can(r, band) ? `<div class="row left wrap mixdown"><button type="button" class="btn small" data-mix>${esc(t("mix.make"))}</button>
  <span class="small" role="status" data-mix-now></span></div>` : "";

const rms = (ab, from, to) => {
  let s = 0, n = 0;
  for (let c = 0; c < ab.numberOfChannels; c++) {
    const d = ab.getChannelData(c), z = Math.min(d.length, Math.floor(to * ab.sampleRate));
    for (let i = Math.max(0, Math.floor(from * ab.sampleRate)); i < z; i++, n++) s += d[i] * d[i];
  }
  return Math.sqrt(s / Math.max(1, n));
};

export async function mixdown(r, band) {
  const { spans } = r, first = spans[0], last = spans[spans.length - 1], speed = first.speed || 1;
  const start = band.info.bars[first.bar - 1] / speed, len = last.to - first.from + TAIL;      // where the band is when your first bar starts
  const res = await fetch(`/takes/${encodeURIComponent(r.audio.split("/").pop())}`);
  if (!res.ok) throw new Error(t("take.gone"));
  const ctx = new OfflineAudioContext(2, Math.ceil(len * SR), SR);
  const [take, others] = await Promise.all([res.arrayBuffer().then(b => ctx.decodeAudioData(b)), renderBand(band, speed, start + len, SR)]);
  const mine = ctx.createBufferSource(), rest = ctx.createBufferSource(), g = ctx.createGain(), limit = ctx.createDynamicsCompressor();
  const loud = rms(others, start, start + len - TAIL), you = rms(take, first.from, last.to);
  g.gain.value = loud > 1e-4 && you > 1e-4 ? Math.min(30, loud / you) : 1;                     // you, as loud as the band
  limit.threshold.value = -6; limit.ratio.value = 12; limit.attack.value = 0.003; limit.release.value = 0.15;
  mine.buffer = take;
  rest.buffer = others;
  mine.connect(g).connect(limit);
  rest.connect(limit).connect(ctx.destination);
  mine.start(0, first.from);
  rest.start(0, start);
  return ctx.startRendering();
}

export function bindMix(root, r, band) {
  const b = $("[data-mix]", root);
  if (!b) return;
  const now = $("[data-mix-now]", root);
  b.onclick = async () => {
    b.disabled = true;
    now.textContent = t("mix.making");
    try {
      const url = URL.createObjectURL(wavOf(await mixdown(r, band))), name = `${band.song.replace(/\.[^.]+$/, "")} - ${t("mix.file")}.wav`;
      now.innerHTML = `✓ <a href="${url}" download="${esc(name)}">${esc(t("mix.download"))}</a>`;
      $("a", now).focus();
    } catch (e) { now.textContent = e.message; }
    b.disabled = false;
  };
}
