/* Install and push stay behind a click. Permission is asked only from the enable button.
   This file never reads device location and never probes the local network. */
(function () {
  var deferredInstall = null;
  var subscriptionId = "";

  function deviceId() {
    var key = "lar-device-id";
    try {
      var existing = localStorage.getItem(key);
      if (existing) return existing;
      var created = "pwa-" + Math.random().toString(16).slice(2);
      localStorage.setItem(key, created);
      return created;
    } catch (err) {
      return "pwa-device";
    }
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

  function status(text) {
    var node = document.getElementById("lar-push-status");
    if (node) node.textContent = text;
  }

  function enablePush() {
    if (!("Notification" in window) || !("serviceWorker" in navigator)) {
      status("This browser cannot show notifications.");
      return;
    }
    Notification.requestPermission().then(function (permission) {
      if (permission !== "granted") {
        status("Notifications stay off until you allow them.");
        return;
      }
      return navigator.serviceWorker.ready.then(function (registration) {
        return fetch("/lar/v1/push/vapid-public-key").then(function (response) {
          if (response.status === 401) throw new Error("identity");
          if (!response.ok) throw new Error("vapid");
          return response.json();
        }).then(function (body) {
          return registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(body.public_key)
          });
        });
      }).then(function (subscription) {
        var p256 = subscription.getKey("p256dh");
        var auth = subscription.getKey("auth");
        return fetch("/lar/v1/push/subscribe", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            endpoint: subscription.endpoint,
            keys: {p256dh: encodeKey(p256), auth: encodeKey(auth)},
            device_label: "This device",
            ua: navigator.userAgent
          })
        });
      }).then(function (response) {
        if (response.status === 401) throw new Error("identity");
        if (!response.ok) throw new Error("subscribe");
        return response.json();
      }).then(function (body) {
        subscriptionId = body.subscription_id || "";
        var test = document.getElementById("lar-push-test");
        if (test) test.hidden = false;
        status("Notifications are on for this device.");
        return refreshList();
      });
    }).catch(function () {
      status("Notifications were not enabled.");
    });
  }

  function encodeKey(buffer) {
    var bytes = new Uint8Array(buffer);
    var binary = "";
    var i;
    for (i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]);
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  function refreshList() {
    return fetch("/lar/v1/push/subscriptions").then(function (response) {
      if (!response.ok) return [];
      return response.json();
    }).then(function (rows) {
      var list = document.getElementById("lar-push-list");
      if (!list) return;
      list.textContent = "";
      (rows || []).forEach(function (row) {
        var item = document.createElement("li");
        item.textContent = row.device_label || "device";
        var revoke = document.createElement("button");
        revoke.type = "button";
        revoke.textContent = "Revoke";
        revoke.addEventListener("click", function () { revokePush(row.id); });
        item.appendChild(revoke);
        list.appendChild(item);
      });
    }).catch(function () {});
  }

  function revokePush(id) {
    fetch("/lar/v1/push/subscribe/" + encodeURIComponent(id), {method: "DELETE"}).then(function () {
      if (id === subscriptionId) {
        subscriptionId = "";
        var test = document.getElementById("lar-push-test");
        if (test) test.hidden = true;
      }
      return refreshList();
    });
  }

  function sendTest() {
    if (!subscriptionId) return;
    fetch("/lar/v1/push/test", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({subscription_id: subscriptionId})
    }).then(function (response) {
      status(response.ok ? "Test sent." : "Test was not sent.");
    });
  }

  function switchProfile(event) {
    event.preventDefault();
    var input = document.getElementById("lar-profile-target");
    var node = document.getElementById("lar-profile-status");
    fetch("/lar/v1/ns/switch", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_principal: input.value, device_id: deviceId()})
    }).then(function (response) {
      return response.json().then(function (body) { return body || {}; });
    }).then(function (body) {
      if (body.status === "reauth_required" || body.switched !== true) {
        if (node) node.textContent = "Re-authentication is required before the profile changes.";
        return;
      }
      if (body.cache_clear && "caches" in window) {
        caches.keys().then(function (keys) {
          keys.forEach(function (key) { caches.delete(key); });
        });
      }
      if (node) node.textContent = "Profile switched.";
    }).catch(function () {
      if (node) node.textContent = "Profile switch was refused.";
    });
  }

  var installButton = document.getElementById("lar-install");
  if (installButton) {
    installButton.addEventListener("click", function () {
      if (!deferredInstall) return;
      deferredInstall.prompt();
      deferredInstall.userChoice.then(function (choice) {
        if (choice && choice.outcome === "accepted") {
          fetch("/lar/v1/push/installed", {method: "POST"});
        }
        deferredInstall = null;
        installButton.hidden = true;
      });
    });
  }

  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    deferredInstall = event;
    if (installButton) installButton.hidden = false;
  });

  var enable = document.getElementById("lar-push-enable");
  if (enable) enable.addEventListener("click", function () { enablePush(); });
  var test = document.getElementById("lar-push-test");
  if (test) test.addEventListener("click", function () { sendTest(); });
  var form = document.getElementById("lar-profile-toggle");
  if (form) form.addEventListener("submit", switchProfile);

  function envStatus(text) {
    var node = document.getElementById("lar-env-status");
    if (node) node.textContent = text;
  }

  function probeCaptive() {
    fetch("/lar/v1/env/probe").then(function (response) {
      return response.text().then(function (body) {
        if (response.status === 204 && body.length === 0) return null;
        return fetch("/lar/v1/env/signal", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            device_id: deviceId(),
            kind: "captive",
            value: "present",
            observed_at: new Date().toISOString()
          })
        });
      });
    }).catch(function () {});
  }

  function setEnvironment(profile) {
    fetch("/lar/v1/env/override", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({profile: profile})
    }).then(function (response) {
      return response.json().then(function (body) { return {ok: response.ok, body: body || {}}; });
    }).then(function (result) {
      if (!result.ok) {
        envStatus("Environment was not changed.");
        return;
      }
      envStatus("Environment is " + (result.body.profile || "passive") + ".");
    }).catch(function () {
      envStatus("Environment was not changed.");
    });
  }

  var envButtons = document.querySelectorAll("[data-lar-env]");
  Array.prototype.forEach.call(envButtons, function (button) {
    button.addEventListener("click", function () {
      setEnvironment(button.getAttribute("data-lar-env"));
    });
  });
  probeCaptive();

  var ios = /iPad|iPhone|iPod/.test(navigator.userAgent);
  var standalone = window.matchMedia && window.matchMedia("(display-mode: standalone)").matches;
  var hint = document.getElementById("lar-ios-hint");
  if (hint && ios && !standalone) {
    try {
      if (localStorage.getItem("lar-ios-hint") !== "seen") hint.hidden = false;
    } catch (err) {
      hint.hidden = false;
    }
    hint.addEventListener("click", function () {
      hint.hidden = true;
      try { localStorage.setItem("lar-ios-hint", "seen"); } catch (err) {}
    });
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", {scope: "/"});
  }
})();
