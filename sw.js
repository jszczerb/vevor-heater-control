// Keeps this page on the phone, so it opens without internet. It only looks after its own few files and never a box or the heater.
const KEEP = "heater-control-4c36e59c";
const FILES = ["./", "index.html", "protocol.js", "ways.js", "manifest.webmanifest", "icon.svg"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(KEEP).then((c) => c.addAll(FILES.map((f) => new Request(f, { cache: "reload" })))).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => { e.waitUntil(caches.keys().then((all) => Promise.all(all.filter((k) => k.startsWith("heater-control-") && k !== KEEP).map((k) => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || !url.href.startsWith(self.registration.scope)) return;
  // The files belong together, so they come from the same place: all kept ones. A new version comes with a new KEEP above.
  e.respondWith(caches.match(e.request, { ignoreSearch: true, cacheName: KEEP }).then((kept) => kept || fetch(e.request)));
});
