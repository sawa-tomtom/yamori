// オフラインでも開けるようにする。つながる時は新しい版を取り、だめなら保存した版を使う
const CACHE = "yamori-v17";
const FILES = ["./", "manifest.webmanifest", "gecko-180.png", "gecko-192.png", "gecko-512.png"];
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES.map((f) => new Request(f, {cache: "reload"})))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;
  e.respondWith(fetch(e.request, {cache: "no-cache"}).then((res) => {
    if (res.ok && !res.redirected) {
      const copy = res.clone();
      e.waitUntil(caches.open(CACHE).then((c) => c.put(e.request, copy)));
    }
    return res;
  }).catch(() => caches.match(e.request, {ignoreSearch: true}).then((hit) => hit || Response.error())));
});
// Mac版のプッシュ通知
self.addEventListener("push", (e) => {
  e.waitUntil(self.registration.showNotification("yamori", {
    body: e.data ? e.data.text() : "", icon: "gecko-192.png"}));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(clients.matchAll({type: "window"}).then((w) => w.length ? w[0].focus() : clients.openWindow("./")));
});
