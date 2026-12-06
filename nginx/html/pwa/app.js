/* Install and push stay behind a click. Permission is asked only from the enable button.
   Geolocation is requested only from the Share location switch. The watch runs
   only while this page is in the foreground. This file never probes the local network. */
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

  var locationWatch = null;
  var lastFix = null;
  var lastSentAt = 0;

  function locationStatus(text) {
    var node = document.getElementById("lar-location-status");
    if (node) node.textContent = text;
  }

  function locationClient() {
    var ua = navigator.userAgent || "";
    if (/Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return "phone";
    return "desktop";
  }

  function knownPlace() {
    try {
      return localStorage.getItem("lar-confirmed-place") || "";
    } catch (err) {
      return "";
    }
  }

  function distanceM(aLat, aLon, bLat, bLon) {
    var radius = 6371000;
    var p1 = aLat * Math.PI / 180;
    var p2 = bLat * Math.PI / 180;
    var dPhi = (bLat - aLat) * Math.PI / 180;
    var dLam = (bLon - aLon) * Math.PI / 180;
    var h = Math.sin(dPhi / 2) * Math.sin(dPhi / 2) + Math.cos(p1) * Math.cos(p2) * Math.sin(dLam / 2) * Math.sin(dLam / 2);
    return 2 * radius * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
  }

  function sharingLocation() {
    var button = document.getElementById("lar-location-share");
    return button && button.getAttribute("aria-pressed") === "true";
  }

  function stopWatch() {
    if (locationWatch !== null && navigator.geolocation) {
      navigator.geolocation.clearWatch(locationWatch);
      locationWatch = null;
    }
  }

  function postLocation(coords, reason, placeId) {
    var source = locationClient() === "phone" ? "gps" : "wifi";
    return fetch("/lar/v1/location", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        device_id: deviceId(),
        lat: coords.latitude,
        lon: coords.longitude,
        accuracy_m: coords.accuracy,
        source: source,
        observed_at: new Date().toISOString(),
        reason: reason,
        place_id: placeId || null
      })
    });
  }

  function chooseReason(coords) {
    var confirmed = knownPlace();
    var now = Date.now();
    var currentPlace = confirmed || null;
    if (!lastFix) {
      lastFix = {lat: coords.latitude, lon: coords.longitude, accuracy: coords.accuracy, placeId: currentPlace};
      lastSentAt = now;
      if (confirmed && currentPlace === confirmed) return "place_enter";
      return "moved";
    }
    var reason = "";
    if (confirmed && currentPlace === confirmed && lastFix.placeId !== confirmed) reason = "place_enter";
    if (confirmed && lastFix.placeId === confirmed && currentPlace !== confirmed) reason = "place_leave";
    if (!reason && lastFix.accuracy && coords.accuracy > 0 && lastFix.accuracy / coords.accuracy > 2) reason = "accuracy";
    var limit = locationClient() === "phone" ? 250 : 1000;
    if (!reason && distanceM(lastFix.lat, lastFix.lon, coords.latitude, coords.longitude) > limit) reason = "moved";
    if (!reason && lastSentAt && now - lastSentAt >= 600000) reason = "heartbeat";
    if (!reason) return "";
    lastFix = {lat: coords.latitude, lon: coords.longitude, accuracy: coords.accuracy, placeId: currentPlace};
    lastSentAt = now;
    return reason;
  }

  function onPosition(position) {
    if (!sharingLocation()) return;
    if (document.visibilityState && document.visibilityState !== "visible") return;
    var coords = position.coords;
    var reason = chooseReason(coords);
    if (!reason) return;
    postLocation(coords, reason, knownPlace()).then(function (response) {
      if (response.status === 401) {
        stopLocation();
        return;
      }
      if (!response.ok) locationStatus("Location was not saved.");
      else locationStatus("Location sharing is on.");
    }).catch(function () {
      locationStatus("Location was not saved.");
    });
  }

  function armWatch() {
    if (!sharingLocation()) return;
    if (document.visibilityState && document.visibilityState !== "visible") return;
    if (!navigator.geolocation || locationWatch !== null) return;
    locationWatch = navigator.geolocation.watchPosition(onPosition, function () {
      locationStatus("Location stays off until you allow it.");
    }, {enableHighAccuracy: true, maximumAge: 10000});
  }

  function watchPermission() {
    if (!navigator.permissions || !navigator.permissions.query) return;
    navigator.permissions.query({name: "geolocation"}).then(function (status) {
      if (status.state === "denied") stopLocation();
      status.onchange = function () {
        if (status.state === "denied") stopLocation();
      };
    }).catch(function () {});
  }

  function stopLocation() {
    stopWatch();
    var button = document.getElementById("lar-location-share");
    if (button) button.setAttribute("aria-pressed", "false");
    fetch("/lar/v1/location/grant/" + encodeURIComponent(deviceId()), {method: "DELETE"}).catch(function () {});
    locationStatus("Location sharing is off.");
  }

  function shareLocation() {
    var button = document.getElementById("lar-location-share");
    if (!button) return;
    if (button.getAttribute("aria-pressed") === "true") {
      stopLocation();
      return;
    }
    if (!navigator.geolocation) {
      locationStatus("This browser has no location service.");
      return;
    }
    button.setAttribute("aria-pressed", "true");
    fetch("/lar/v1/location/grant", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({device_id: deviceId()})
    }).then(function (response) {
      if (response.status === 401) throw new Error("identity");
      if (!response.ok) throw new Error("grant");
      watchPermission();
      armWatch();
    }).catch(function () {
      if (button) button.setAttribute("aria-pressed", "false");
      locationStatus("Location stays off until you allow it.");
    });
  }

  var locationButton = document.getElementById("lar-location-share");
  if (locationButton) locationButton.addEventListener("click", function () { shareLocation(); });

  function showPlaceContext(body) {
    var node = document.getElementById("lar-place-context");
    var button = document.getElementById("lar-place-context-toggle");
    if (!body) {
      if (node) node.textContent = "Location context is time only.";
      return;
    }
    var off = body.location_enabled === false;
    if (button) {
      button.setAttribute("aria-pressed", off ? "false" : "true");
      button.textContent = off ? "Turn location context on" : "Turn location context off";
    }
    if (!node) return;
    if (off) {
      node.textContent = "Location context is switched off. Time only.";
      return;
    }
    if (body.confirmation_cards && body.confirmation_cards.length) {
      node.textContent = "Confirm the inferred place before Lar uses it.";
      return;
    }
    if (body.time_only || !body.place_kind) {
      node.textContent = "Location context is time only until a place is confirmed.";
      return;
    }
    node.textContent = "Location context: " + body.place_kind;
  }

  function refreshPlaceContext() {
    fetch("/lar/v1/place/context").then(function (response) {
      if (!response.ok) {
        showPlaceContext(null);
        return null;
      }
      return response.json();
    }).then(function (body) {
      if (body) showPlaceContext(body);
    }).catch(function () {
      showPlaceContext(null);
    });
  }

  function togglePlaceContext() {
    var button = document.getElementById("lar-place-context-toggle");
    var enabled = !(button && button.getAttribute("aria-pressed") === "true");
    fetch("/lar/v1/place/context", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({enabled: enabled})
    }).then(function (response) {
      if (!response.ok) {
        showPlaceContext(null);
        return null;
      }
      return response.json();
    }).then(function (body) {
      if (body) showPlaceContext(body);
    }).catch(function () {
      showPlaceContext(null);
    });
  }

  var placeContextButton = document.getElementById("lar-place-context-toggle");
  if (placeContextButton) placeContextButton.addEventListener("click", function () { togglePlaceContext(); });
  refreshPlaceContext();

  function showAttention(body) {
    var chip = document.getElementById("lar-attention-chip");
    var status = document.getElementById("lar-attention-status");
    if (!chip) return;
    if (!body || !body.state) {
      chip.textContent = "Attention is idle.";
      return;
    }
    var manual = body.override && body.override.active ? " Override is on." : "";
    chip.textContent = "Attention: " + body.state + "." + manual;
    if (status && body.override && body.override.active) status.textContent = "Override is set.";
  }

  function refreshAttention() {
    fetch("/lar/v1/attention").then(function (response) {
      if (!response.ok) {
        showAttention(null);
        return null;
      }
      return response.json();
    }).then(function (body) {
      if (body) showAttention(body);
    }).catch(function () {
      showAttention(null);
    });
  }

  var attentionForm = document.getElementById("lar-attention-override");
  if (attentionForm) attentionForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var state = document.getElementById("lar-attention-state");
    var ttl = document.getElementById("lar-attention-ttl");
    var status = document.getElementById("lar-attention-status");
    fetch("/lar/v1/attention/override", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        state: state ? state.value : "idle",
        ttl_min: ttl ? Number(ttl.value) : 30
      })
    }).then(function (response) {
      if (!response.ok) {
        if (status) status.textContent = "Override was refused.";
        return null;
      }
      return response.json();
    }).then(function (body) {
      if (body) showAttention(body);
    }).catch(function () {
      if (status) status.textContent = "Override was refused.";
    });
  });
  refreshAttention();
  document.addEventListener("visibilitychange", function () {
    if (!sharingLocation()) return;
    if (document.visibilityState !== "visible") {
      stopWatch();
      return;
    }
    watchPermission();
    armWatch();
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", {scope: "/"});
  }
})();
