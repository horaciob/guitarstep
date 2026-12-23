// Service worker: the app's own files come from the server when it answers (always the current version) and from the
// last copy when it doesn't, so the installed app opens and says what's wrong. Your data is never kept here, and its
// requests must not even pass through: what a page saves while it closes gets lost on the way (tests/e2e). So they're
// routed straight to the network, and a browser that can't do that goes without the copy.
const CACHE = "guitarr-1", SHELL = "/static/index.html";
const DIRECT = "InstallEvent" in self && "addRoutes" in InstallEvent.prototype;
const kept = url => url.origin === location.origin && url.pathname.startsWith("/static/") && !/\/vendor\/(soundfont|mediapipe)/.test(url.pathname);

self.addEventListener("install", e => {
  self.skipWaiting();
  if (DIRECT) e.addRoutes({ condition: { not: { or: [{ urlPattern: "/static/*" }, { urlPattern: "/" }] } }, source: "network" });
  e.waitUntil(caches.open(CACHE).then(c => c.add(SHELL)));
});
self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== CACHE) await caches.delete(k);
    await clients.claim();
  })());
});
if (DIRECT) self.addEventListener("fetch", e => {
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
