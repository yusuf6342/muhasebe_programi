"use strict";
const ONBELLEK = "cin-mobil-kabuk-1.2.1";
const DOSYALAR = ["/", "/index.html", "/style.css", "/depo.js", "/app.js", "/formlar.js", "/alti.js", "/servis.js",
  "/baslat.js", "/zxing.min.js", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/logo.png"];
self.addEventListener("install", e => {
  e.waitUntil(caches.open(ONBELLEK).then(c => c.addAll(DOSYALAR)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== ONBELLEK).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || !DOSYALAR.includes(u.pathname)) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) {
      const kopya = r.clone();
      caches.open(ONBELLEK).then(c => c.put(e.request, kopya));
    }
    return r;
  }).catch(() => caches.match(e.request)));
});
