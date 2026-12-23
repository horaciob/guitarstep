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

// a deleted one waits under this prefix, with the id it has in the trash (guitarr/trash.py)
const TRASH = "\u0000trash/", TRASH_DAYS = 30;
const every = () => tx("readonly", s => s.getAll()).catch(() => []);
const all = async () => (await every()).filter(s => !s.name.startsWith(TRASH));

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

/** One of a folder's songs: like keep(), but it never replaces another one. → { name, status: "added" | "same" } */
export async function keepNew(file) {
  const data = await file.arrayBuffer(), mine = await all(), bytes = new Uint8Array(data), dot = file.name.lastIndexOf(".");
  const twin = mine.find(s => s.data.byteLength === data.byteLength && new Uint8Array(s.data).every((b, i) => b === bytes[i]));
  if (twin) return { name: twin.name, status: "same" };
  const stem = file.name.slice(0, dot), ext = file.name.slice(dot).replace(/^\.txt$/i, ".tab"), have = new Set(mine.map(s => s.name));
  let name = stem + ext;
  for (let k = 2; have.has(name); k++) name = `${stem} (${k})${ext}`;
  name = await send({ name, data });
  if (/\.(mid|midi|gp|gpx|gp3|gp4|gp5|gtp)$/i.test(name)) {
    const r = await fetch(`/api/songs/${encodeURIComponent(name)}/tracks`);
    if (!r.ok || !(await r.json()).length) {
      await fetch(`/api/songs/private/${encodeURIComponent(name)}`, { method: "DELETE" }).catch(() => {});
      throw Object.assign(new Error("unreadable"), { code: "unreadable" });
    }
  }
  await tx("readwrite", s => s.put({ name, data, added: Date.now() }));
  return { name, status: "added" };
}

/** Hands every song kept here to the server (when the app opens, or after it lost them). */
export async function handOver() {
  for (const s of await every()) if (s.name.startsWith(TRASH) && Date.now() - s.deleted > TRASH_DAYS * 864e5) await tx("readwrite", x => x.delete(s.name));
  const songs = await all();
  const done = await Promise.allSettled(songs.map(send));
  return done.some(d => d.status === "fulfilled");
}

/** Brings a song back from the trash; false when this browser isn't the one that has it. */
export async function bringBack(id, name) {
  const s = await tx("readonly", x => x.get(TRASH + id));
  if (!s) return false;
  await send({ name, data: s.data });
  await tx("readwrite", x => { x.put({ name, data: s.data, added: s.added }); return x.delete(TRASH + id); });
  return true;
}
export const inTrash = async id => !!(await tx("readonly", x => x.get(TRASH + id)).catch(() => null));
/** For good; without an id, everything in the trash. */
export async function discard(id) {
  for (const s of await every()) if (s.name.startsWith(TRASH) && (!id || s.name === TRASH + id)) await tx("readwrite", x => x.delete(s.name));
}

/** Takes a song out, here and on the server; with its id in the trash, it can come back. */
export async function forget(name, id) {
  const s = id && await tx("readonly", x => x.get(name));
  await tx("readwrite", x => { if (s) x.put({ ...s, name: TRASH + id, deleted: Date.now() }); return x.delete(name); });
  await fetch(`/api/songs/private/${encodeURIComponent(name)}`, { method: "DELETE" }).catch(() => {});
}
