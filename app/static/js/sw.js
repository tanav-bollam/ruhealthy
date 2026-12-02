// RUHealthy service worker: makes the site installable and readable offline.
// - static files: cache-first (versioned cache, bump VERSION when they change)
// - menu / item / about pages: network-first, falling back to the last copy, then /offline
// - everything else (log, dashboard, account, API, any POST): network only, never cached,
//   so one person's data is never served from a shared cache.
const VERSION = "ruhealthy-v1";
const STATIC = [
  "/static/vendor/pico.min.css", "/static/css/app.css", "/static/js/app.js",
  "/static/icons/icon.svg", "/static/icons/icon-192.png", "/offline",
];
const PAGE_PREFIXES = ["/menus", "/items/", "/about", "/plate"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(STATIC)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
      return res;
    })));
    return;
  }

  if (req.mode === "navigate" && PAGE_PREFIXES.some((p) => url.pathname.startsWith(p))) {
    event.respondWith(fetch(req).then((res) => {

      // Pages carry this browser's nav and CSRF token; the Cache Storage is per browser profile,
      // never shared, and a logged-in user's log/dashboard pages are not in PAGE_PREFIXES.
      if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req).then((hit) => hit || caches.match("/offline"))));
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/offline")));
  }
});
