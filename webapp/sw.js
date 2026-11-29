// Afterglow's offline cache (a service worker). Built into the site by webapp/build.py,
// which fills in the version.
//
// - The site's own files: always fetched fresh when online, so an update arrives at once;
//   the saved copy is only used when there is no connection.
// - Python (Pyodide) from the CDN: its address contains its version and never changes,
//   so the saved copy is used straight away.
"use strict";
const SITE = "afterglow-site-__VERSION__";
const PYTHON = "afterglow-python";
const CDN = "https://cdn.jsdelivr.net/pyodide/";

// The files the page needs to start. Saved at install, so the very next visit works offline.
const SHELL = __SHELL__;

self.addEventListener("install", event => event.waitUntil((async () => {
  try { await (await caches.open(SITE)).addAll(SHELL); } catch (e) { /* they are saved as they are used instead */ }
  await self.skipWaiting();
})()));
self.addEventListener("activate", event => event.waitUntil((async () => {
  for (const name of await caches.keys()) {
    if (name.startsWith("afterglow-site-") && name !== SITE) await caches.delete(name);
  }
  await self.clients.claim();
})()));

async function fresh(request) {
  const cache = await caches.open(SITE);
  try {
    const response = await fetch(request);
    if (response.ok && response.type === "basic") cache.put(request, response.clone());
    return response;
  } catch (e) {
    const copy = await cache.match(request, { ignoreSearch: request.mode === "navigate" });
    if (copy) return copy;
    throw e;
  }
}

async function saved(request) {
  const cache = await caches.open(PYTHON);
  const hit = await cache.match(request.url);
  if (hit) return hit;
  const response = await fetch(request);
  // "cors" only: an opaque response can't be checked and counts as megabytes against the storage limit.
  if (response.ok && response.type === "cors") cache.put(request.url, response.clone());
  return response;
}

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  if (request.url.startsWith(CDN)) event.respondWith(saved(request));
  else if (new URL(request.url).origin === self.location.origin) event.respondWith(fresh(request));
});
