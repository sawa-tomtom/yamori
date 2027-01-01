self.addEventListener("push", (e) => {
  e.waitUntil(self.registration.showNotification("yamori", {
    body: e.data ? e.data.text() : "", icon: "/static/icon-192.png"}));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(clients.matchAll({type: "window"}).then((w) => w.length ? w[0].focus() : clients.openWindow("/")));
});
