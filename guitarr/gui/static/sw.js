// Service worker: the app's own files come from the server when it answers (always the current version) and from the
// last copy when it doesn't, so the installed app opens and says what's wrong. Your data is never kept here.
const CACHE = "guitarr-1", SHELL = "/static/index.html";
const kept = url => url.origin === location.origin && url.pathname.startsWith("/static/") && !/\/vendor\/(soundfont|mediapipe)/.test(url.pathname);

self.addEventListener("install", e => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then(c => c.add(SHELL)));
});
self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== CACHE) await caches.delete(k);
    await clients.claim();
  })());
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;
  if (e.request.mode === "navigate" && url.origin === location.origin && url.pathname === "/") {
    e.respondWith(fetch(e.request).catch(() => caches.match(SHELL)));
    return;
  }
  if (!kept(url) || e.request.headers.has("range")) return;
  e.respondWith((async () => {
    try {
      const r = await fetch(e.request);
      if (r.ok) { const copy = r.clone(); e.waitUntil(caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {})); }
      return r;
    } catch (err) {
      const old = await caches.match(e.request);
      if (old) return old;
      throw err;
    }
  })());
});
