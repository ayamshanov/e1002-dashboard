// PWA service worker: the app opens offline (shell + last shown screen), but data is always fresh when online:
// network first, cache as fallback. Non-GET requests and the token API are never cached.
// The "/" shell is served with a CSP whose nonce is new on every response. The Cache API stores the whole response, body
// and headers, so offline the "body + CSP" pair comes from one and the same response and the nonce matches. Never rebuild
// the response (new Response(body) without the original headers): the page would lose its CSP.
// v2: shell with nonce; only the shell itself is cached as "/", not the screen HTML of the iframe (/page/*).
// v3: UI strings come from the locale files, injected into the shell.
// v4: screen pictures are requested without a timestamp, so there is one cached picture per tab and settings (offline
//     shows the last one); v3 collected a new entry per request, the version bump drops them.
const CACHE = "e1002-pwa-v5";
const SHELL = ["/", "/icons/icon-192.png", "/icons/icon-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.startsWith("/api/") || u.pathname === "/frames.bin" || u.pathname === "/screen.bin" || u.pathname.startsWith("/firmware")) return;
  const shell = r.mode === "navigate" && u.pathname === "/";          // an iframe with /page/* is a navigation too, but not the shell
  e.respondWith(fetch(r).then((resp) => {
    if (resp.ok && (shell || u.pathname === "/screen.png" || u.pathname.startsWith("/icons/") || u.pathname === "/manifest.webmanifest")) {
      const copy = resp.clone();
      caches.open(CACHE).then((c) => c.put(shell ? "/" : r, copy));
    }
    return resp;
  }).catch(() => caches.match(shell ? "/" : r).then((hit) => hit || Response.error())));
});
