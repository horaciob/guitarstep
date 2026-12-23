// 16-bit stereo WAV files made in the browser.
export function wavHead(frames, sr) {
  const head = new DataView(new ArrayBuffer(44)), str = (o, s) => [...s].forEach((ch, i) => head.setUint8(o + i, ch.charCodeAt(0)));
  str(0, "RIFF"); head.setUint32(4, 36 + frames * 4, true); str(8, "WAVE"); str(12, "fmt ");
  head.setUint32(16, 16, true); head.setUint16(20, 1, true); head.setUint16(22, 2, true); head.setUint32(24, sr, true);
  head.setUint32(28, sr * 4, true); head.setUint16(32, 4, true); head.setUint16(34, 16, true); str(36, "data");
  head.setUint32(40, frames * 4, true);
  return head;
}
/** An AudioBuffer (stereo) as a WAV, as loud as it can be without clipping. */
export function wavOf(ab) {
  const l = ab.getChannelData(0), r = ab.getChannelData(ab.numberOfChannels > 1 ? 1 : 0), pcm = new Int16Array(2 * ab.length);
  let top = 1e-6;
  for (let i = 0; i < ab.length; i++) top = Math.max(top, Math.abs(l[i]), Math.abs(r[i]));
  const k = Math.min(8, 0.89 / top) * 32767;                  // peaks at -1 dB
  for (let i = 0; i < ab.length; i++) { pcm[2 * i] = l[i] * k; pcm[2 * i + 1] = r[i] * k; }
  return new Blob([wavHead(ab.length, ab.sampleRate), pcm], { type: "audio/wav" });
}
