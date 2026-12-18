'use strict';
/* Service worker: network-first for page + data (never serve stale quotes when
   online), cache-first for static shell assets, offline fallback to cache. */
const CACHE = 'tw-stock-v2';
const SHELL = ['./', 'index.html', 'assets/styles.css?v=2', 'assets/app.js?v=2', 'assets/icon.svg', 'manifest.webmanifest'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  const isData = url.pathname.endsWith('/data/latest.json');
  const isNav = event.request.mode === 'navigate';
  if (isData || isNav) {
    // Network-first so fresh post-market data is never masked by cache.
    event.respondWith(
      fetch(event.request)
        .then(res => {
          const copy = res.clone();
          caches.open(CACHE).then(c => c.put(event.request, copy));
          return res;
        })
        .catch(() => caches.match(event.request).then(hit => hit || caches.match('index.html')))
    );
    return;
  }
  event.respondWith(
    caches.match(event.request).then(hit => hit || fetch(event.request).then(res => {
      const copy = res.clone();
      caches.open(CACHE).then(c => c.put(event.request, copy));
      return res;
    }))
  );
});
