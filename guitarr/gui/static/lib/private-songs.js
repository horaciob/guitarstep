// Songs kept in this browser (web service): the scores you upload (MIDI, Guitar Pro, MusicXML, tab) live here in
// IndexedDB, and the server never saves them. When the app opens they are handed over, and the server holds
// them in memory while you use them; if it lost one (a restart), api() hands it over again (song_not_loaded).
const DB = "guitarr-songs", STORE = "songs";
export const PRIVATE_EXT = /\.(mid|midi|gp|gpx|gp3|gp4|gp5|gtp|musicxml|xml|mxl|tab|txt)$/i;

function open() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: "name" });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function tx(mode, fn) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const t = db.transaction(STORE, mode);
      const req = fn(t.objectStore(STORE));
      t.oncomplete = () => resolve(req && req.result);
      t.onerror = () => reject(t.error);
    });
  } finally { db.close(); }
}

const all = () => tx("readonly", s => s.getAll()).catch(() => []);

async function send(song) {
  const fd = new FormData();
  fd.append("file", new File([song.data], song.name));
  const r = await fetch("/api/songs/private", { method: "POST", body: fd });
  if (!r.ok) {
    let detail = null;
    try { detail = (await r.json()).detail; } catch { /* no body */ }
    const err = new Error((detail && detail.message) || `Error ${r.status}`);
    err.code = detail && detail.code;
    throw err;
  }
  return (await r.json()).name;
}

/** Keeps a score in this browser and hands it to the server; returns the name the server uses. */
export async function keep(file) {
  const data = await file.arrayBuffer();
  const name = await send({ name: file.name, data });       // the server checks the format and size first
  await tx("readwrite", s => s.put({ name, data, added: Date.now() }));
  return name;
}

/** Hands every song kept here to the server (when the app opens, or after it lost them). */
export async function handOver() {
  const songs = await all();
  const done = await Promise.allSettled(songs.map(send));
  return done.some(d => d.status === "fulfilled");
}

/** Forgets a song here and on the server. */
export async function forget(name) {
  await tx("readwrite", s => s.delete(name));
  await fetch(`/api/songs/private/${encodeURIComponent(name)}`, { method: "DELETE" }).catch(() => {});
}
