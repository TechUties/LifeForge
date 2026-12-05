/* Lar PWA shell. Cache name is versioned by the git sha this file shipped with.
   No Background Sync and no Periodic Sync: iOS has neither, and the VM is the engine.
   Card and memory responses are never written into the cache. */
var SHELL = "lar-shell-vdcb7fe42d0ca35eb665568352e4fd6e7282d90e4";
var SHELL_URLS = ["/", "/index.html", "/app.js", "/manifest.webmanifest", "/icons/192.png", "/icons/512.png", "/icons/maskable-512.png"];

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(SHELL).then(function (cache) {
    return cache.addAll(SHELL_URLS).catch(function () { return undefined; });
  }));
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (key) { return key.indexOf("lar-shell-v") === 0 && key !== SHELL; }).map(function (key) {
      return caches.delete(key);
    }));
  }).then(function () { return self.clients.claim(); }));
});

function shellPath(pathname) {
  return SHELL_URLS.indexOf(pathname) !== -1;
}

self.addEventListener("fetch", function (event) {
  var url = new URL(event.request.url);
  if (event.request.method !== "GET") return;
  if (url.origin !== self.location.origin) return;
  if (url.pathname.indexOf("/lar/") === 0 || url.pathname.indexOf("/d/") === 0) {
    event.respondWith(fetch(event.request));
    return;
  }
  event.respondWith(fetch(event.request).then(function (response) {
    if (response && response.ok && shellPath(url.pathname)) {
      var copy = response.clone();
      caches.open(SHELL).then(function (cache) { return cache.put(event.request, copy); });
    }
    return response;
  }).catch(function () {
    return caches.match(event.request);
  }));
});

self.addEventListener("push", function (event) {
  var payload = {title: "Lar", body: "Lar needs you", tag: "", data: {url: "/"}};
  if (event.data) {
    try {
      var parsed = event.data.json();
      if (parsed && typeof parsed === "object") {
        payload.title = typeof parsed.title === "string" ? parsed.title : payload.title;
        payload.body = typeof parsed.body === "string" ? parsed.body : payload.body;
        payload.tag = typeof parsed.tag === "string" ? parsed.tag : "";
        if (parsed.data && typeof parsed.data.url === "string") payload.data = {url: parsed.data.url};
      }
    } catch (err) {}
  }
  event.waitUntil(self.registration.showNotification(payload.title, {
    body: payload.body,
    tag: payload.tag,
    data: payload.data
  }));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var tag = event.notification.tag || "";
  var target = tag ? "/?card=" + encodeURIComponent(tag) : "/";
  event.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(function (clients) {
    var i;
    for (i = 0; i < clients.length; i += 1) {
      if ("focus" in clients[i]) {
        clients[i].navigate(target);
        return clients[i].focus();
      }
    }
    return self.clients.openWindow(target);
  }));
});

self.addEventListener("pushsubscriptionchange", function (event) {
  event.waitUntil(fetch("/lar/v1/push/vapid-public-key").then(function (response) {
    if (!response.ok) return null;
    return response.json();
  }).then(function (body) {
    if (!body || typeof body.public_key !== "string") return null;
    return self.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(body.public_key)
    });
  }).then(function (subscription) {
    if (!subscription) return null;
    return fetch("/lar/v1/push/subscribe", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        endpoint: subscription.endpoint,
        keys: {p256dh: b64(subscription.getKey("p256dh")), auth: b64(subscription.getKey("auth"))},
        device_label: "this device"
      })
    });
  }));
});

function b64(buffer) {
  var bytes = new Uint8Array(buffer);
  var binary = "";
  var i;
  for (i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function urlBase64ToUint8Array(value) {
  var padding = "=".repeat((4 - value.length % 4) % 4);
  var base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
  var raw = atob(base64);
  var output = new Uint8Array(raw.length);
  var i;
  for (i = 0; i < raw.length; i += 1) output[i] = raw.charCodeAt(i);
  return output;
}
