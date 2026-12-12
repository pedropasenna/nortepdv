/* Service Worker do NortePDV (escopo raiz / para controle total e operação offline no Caixa) */
const CACHE_NAME = "nortepdv-shell-v22";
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
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS))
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
  // Intercepta apenas a casca do app (/ e /static/*); chamadas de API nunca passam pelo cache do SW
  const isShell = url.pathname === "/" || url.pathname.startsWith("/static/");
  if (!isShell) return;
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        if (resp && resp.ok && resp.type === "basic") {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, clone)).catch(() => null);
        }
        return resp;
      })
      .catch(async () => {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        if (url.pathname === "/") {
          const rootCached = await caches.match("/");
          if (rootCached) return rootCached;
        }
        return Response.error();
      })
  );
});
