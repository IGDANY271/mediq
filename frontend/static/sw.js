const CACHE_NAME = "mediq-pwa-v1";
const STATIC_ASSETS = [
  "/static/manifest.json",
  "/static/css/style.css",
  "/static/js/app.js",
  "/static/js/qrcode.js",
  "/static/js/pwa.js",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => Promise.allSettled(STATIC_ASSETS.map((url) => cache.add(url))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

function offlinePage() {
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>MediQ — Offline</title>
  <style>
    body { margin: 0; font-family: system-ui, sans-serif; background: #f8fafc; color: #0f172a;
           display: grid; place-items: center; min-height: 100vh; padding: 1.5rem; text-align: center; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 2rem; max-width: 360px; }
    button { margin-top: 1rem; background: #0d9488; color: #fff; border: none; border-radius: 8px;
             padding: 0.7rem 1.2rem; font-weight: 700; cursor: pointer; }
  </style>
</head>
<body>
  <div class="card">
    <h2 style="margin:0 0 0.5rem;">You're Offline</h2>
    <p style="color:#475569;margin:0;">Reconnect to Wi-Fi or mobile data to check your live OPD queue position.</p>
    <button onclick="location.reload()">Try Again</button>
  </div>
</body>
</html>`;
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } });
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never intercept API calls, SSE streams, or FastAPI docs
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/health" ||
    url.pathname === "/docs" ||
    url.pathname === "/openapi.json"
  ) {
    return;
  }

  // Page navigations: network-first with clean offline fallback
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => offlinePage()));
    return;
  }

  // Static files: network-first, fall back to cache when offline
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});