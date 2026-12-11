/* Service Worker do NortePDV para instalação PWA, cache de shell e operação offline no Caixa */
const CACHE_NAME = "nortepdv-shell-v18";
const SHELL_ASSETS = [
  "/",
  "/static/styles.css",
  "/static/app.js",
  "/static/gestao.js",
  "/static/icon.svg",
  "/static/manifest.json",
  "/static/img/login-balcao.jpg",
  "/static/img/login-atendimento.jpg",
  "/static/img/login-padaria.jpg",
  "/static/img/login-ambiente.jpg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => null)
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
