// Keeps the screen on while you play: nobody touches the phone on the music stand for minutes at a time.
const reasons = new Set();
let lock = null, asking = false;

async function update() {
  if (!navigator.wakeLock || asking) return;                 // an older browser: the screen follows the system's settings
  if (!reasons.size) { if (lock) lock.release().catch(() => {}); lock = null; return; }
  if (lock || document.visibilityState !== "visible") return;
  asking = true;
  try {
    lock = await navigator.wakeLock.request("screen");
    lock.addEventListener("release", e => { if (lock === e.target) lock = null; });
  } catch { /* low battery, for instance */ }
  asking = false;
  if (!reasons.size) update();                                // you stopped meanwhile
}
/** on: `why` (a live session, the band, the stage page…) needs the screen on; off: not any more. */
export function keepAwake(why, on) {
  if (on) reasons.add(why); else reasons.delete(why);
  update();
}
document.addEventListener("visibilitychange", update);        // the lock is lost when you leave the page
