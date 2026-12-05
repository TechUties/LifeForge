"""S10.1 static checks: installability, header restatement, payload classifier, 404/410."""
from __future__ import annotations

import base64
import json
import os
import struct
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import pwa_push
from app import create_app
from attention_queue import AttentionQueue
from identity import IdentityVerifier, sign_token
from pwa_push import MemoryStore, classify_payload, egress_session, note_sse, send

ROOT = Path(__file__).resolve().parents[2]
PWA = ROOT / "nginx/html/pwa"
SECRET = "patient-note-secret-do-not-push"


@pytest.fixture(autouse=True)
def _clear_sse() -> None:
    pwa_push._SSE.clear()
    yield
    pwa_push._SSE.clear()


def _png_size(path: Path) -> tuple[int, int]:
    raw = path.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


def _server_block(text: str) -> str:
    start = text.index("listen 172.29.0.2:8088")
    server = text.rfind("server {", 0, start)
    depth = 0
    for index, char in enumerate(text[server:], server):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[server:index + 1]
    raise AssertionError("8088 server block not closed")


def _location(block: str, header: str) -> str:
    start = block.index(header)
    depth = 0
    for index, char in enumerate(block[start:], start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return block[start:index + 1]
    raise AssertionError(header)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _vapid() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64(private), _b64(public)


def _client_keys() -> dict[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return {"p256dh": _b64(public), "auth": _b64(os.urandom(16))}


class _PushHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.captured.append((dict(self.headers), body))  # type: ignore[attr-defined]
        code = self.server.next_status  # type: ignore[attr-defined]
        self.send_response(code)
        self.end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        return


def _mock_push() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PushHandler)
    server.captured = []  # type: ignore[attr-defined]
    server.next_status = 201  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}/push"


def _token(private: Ed25519PrivateKey, iss: str, ns: str = "sebastian") -> str:
    import time
    from ulid import ULID

    now = int(time.time())
    payload = {
        "sub": iss if iss.startswith("svc:") else "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": str(ULID()),
    }
    return sign_token(private, payload)


def _app() -> tuple[TestClient, Ed25519PrivateKey, Ed25519PrivateKey, MemoryStore]:
    edge = Ed25519PrivateKey.generate()
    service = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "svc:n8n": service.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    store = MemoryStore()
    app.state.push_store = store
    app.state.pwa_events = []
    app.state.publish = app.state.pwa_events.append
    return TestClient(app), edge, service, store


def _headers(private: Ed25519PrivateKey, iss: str = "edge") -> dict[str, str]:
    return {"X-Lar-Identity": _token(private, iss), "X-Lar-NS": "sebastian"}


def test_manifest_service_worker_and_icons() -> None:
    manifest = json.loads((PWA / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "Lar"
    assert manifest["short_name"] == "Lar"
    assert manifest["id"] == "/"
    assert manifest["start_url"] == "/?src=pwa"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["background_color"] == "#0b0d10"
    assert manifest["theme_color"] == "#0b0d10"
    assert manifest["icons"][0]["src"] == "/icons/192.png"
    assert manifest["icons"][2]["purpose"] == "maskable"
    assert {item["url"] for item in manifest["shortcuts"]} == {"/?capture=1", "/?filter=needs_you"}
    assert _png_size(PWA / "icons/192.png") == (192, 192)
    assert _png_size(PWA / "icons/512.png") == (512, 512)
    assert _png_size(PWA / "icons/maskable-512.png") == (512, 512)
    shell = (PWA / "index.html").read_text(encoding="utf-8")
    app_js = (PWA / "app.js").read_text(encoding="utf-8")
    worker = (PWA / "sw.js").read_text(encoding="utf-8")
    assert 'src="/app.js"' in shell
    assert 'rel="manifest"' in shell
    assert 'serviceWorker.register("/sw.js"' in app_js
    assert "lar-shell-vdcb7fe42d0ca35eb665568352e4fd6e7282d90e4" in worker
    lar_branch = worker.split('indexOf("/lar/")', 1)[1].split("return;", 1)[0]
    assert "cache.put" not in lar_branch
    assert "cache.put" in worker
    assert 'addEventListener("push"' in worker
    assert 'addEventListener("notificationclick"' in worker
    assert 'addEventListener("pushsubscriptionchange"' in worker
    assert 'addEventListener("sync"' not in worker
    assert "periodicsync" not in worker.lower()


def test_notification_permission_stays_on_a_click() -> None:
    app_js = (PWA / "app.js").read_text(encoding="utf-8")
    worker = (PWA / "sw.js").read_text(encoding="utf-8")
    assert app_js.count("Notification.requestPermission") == 1
    assert app_js.count("enablePush();") == 1
    assert 'addEventListener("click", function () { enablePush(); })' in app_js
    assert app_js.count("navigator.geolocation.watchPosition") == 1
    assert "getCurrentPosition" not in app_js
    assert 'addEventListener("click", function () { shareLocation(); })' in app_js
    for line in app_js.splitlines():
        if "navigator.geolocation" in line:
            assert line.startswith("    ")
    assert "requestPermission" not in worker
    assert "/lar/v1/ns/switch" in app_js
    assert "reauth_required" in app_js
    dashboard = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    start = dashboard.index("<!-- >>> lar:S10 -->")
    end = dashboard.index("<!-- <<< lar:S10 -->")
    region = dashboard[start:end]
    assert 'id="lar-install"' in region
    assert "Install Lar" in region
    assert "/lar/v1/ns/switch" in region
    assert "reauth_required" in region


def test_header_restatement_and_sw_cache_and_proxy_pass() -> None:
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    block = _server_block(nginx)
    required = [
        'add_header X-Frame-Options "SAMEORIGIN" always;',
        'add_header X-Content-Type-Options "nosniff" always;',
        'add_header Referrer-Policy "strict-origin-when-cross-origin" always;',
        "script-src 'self'",
        'add_header Permissions-Policy "geolocation=(self), microphone=(), camera=(), display-capture=()" always;',
    ]
    for line in required:
        assert line in block
    assert "geolocation=()" not in block
    sw = _location(block, "location = /sw.js")
    assert "expires off;" in sw
    assert 'add_header Cache-Control "no-cache" always;' in sw
    assert 'add_header Service-Worker-Allowed "/" always;' in sw
    for line in required:
        assert line in sw
    manifest = _location(block, "location = /manifest.webmanifest")
    assert "application/manifest+json" in manifest
    assert "expires 1h;" in manifest
    assert "root /usr/share/nginx/html/pwa;" in block
    for prefix in ("/lar/", "/d/"):
        body = _location(block, f"location {prefix}")
        assert "rewrite " not in body
        assert "proxy_pass http://172.20.0.40:8000;" in body
        assert "proxy_pass http://172.20.0.40:8000/" not in body
    stream = _location(nginx, "location = /assistant/stream")
    assert "proxy_pass http://172.20.0.40:8000/lar/v1/stream;" in stream


def test_compose_slice_does_not_join_egress_net() -> None:
    text = (ROOT / "compose/lar/s10.yml").read_text(encoding="utf-8")
    assert "lar_egress_net" not in text
    loaded = yaml.safe_load(text)
    assert loaded["services"] == {}
    completed = subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "compose/lar/s10.yml"), "config"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("memory.py", "namespaces.py", "attention_queue.py", "pwa_push.py"):
        assert name in copied


def test_payload_classifier_hides_sensitive_and_secret_text() -> None:
    public = classify_payload({
        "card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "kind": "dissent",
        "sensitivity": "personal",
        "counts": {"dissent": 1, "deadline": 1},
        "text": SECRET,
    })
    assert public["body"] == "Lar needs you: 1 dissent, 1 deadline"
    assert SECRET not in json.dumps(public)
    assert public["data"]["card_id"] == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    for kind in ("sensitive", "secret"):
        hidden = classify_payload({
            "card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "kind": "notice",
            "sensitivity": kind,
            "text": SECRET,
            "message": "bring the file to the ward",
            "counts": {"dissent": 4},
        })
        assert hidden["title"] == "Lar"
        assert hidden["body"] == "Lar needs you"
        blob = json.dumps(hidden)
        assert SECRET not in blob
        assert "ward" not in blob
        assert "4 dissent" not in blob
    tagged = classify_payload({
        "card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "kind": "notice",
        "sensitivity": "public",
        "tags": ["restricted:hospital"],
        "text": SECRET,
        "counts": {"dissent": 2},
    })
    assert tagged["body"] == "Lar needs you"
    assert SECRET not in json.dumps(tagged)
    assert len(json.dumps(public).encode()) <= 3072


def test_notifier_order_and_push_revokes_on_404_and_410(monkeypatch: pytest.MonkeyPatch) -> None:
    private, public = _vapid()
    monkeypatch.setenv("LAR_VAPID_PRIVATE_KEY", private)
    monkeypatch.setenv("LAR_VAPID_PUBLIC_KEY", public)
    monkeypatch.setenv("LAR_VAPID_SUBJECT", "mailto:owner@example.invalid")
    server, endpoint = _mock_push()
    try:
        store = MemoryStore()
        keys = _client_keys()
        subscription_id, _created = store.subscribe("sebastian", "owner", {
            "endpoint": endpoint,
            "p256dh": keys["p256dh"],
            "auth": keys["auth"],
            "device_label": "phone",
        })
        card = {
            "card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "kind": "dissent",
            "state": "needs_you",
            "sensitivity": "personal",
            "ui": {"priority": "interrupt"},
            "text": SECRET,
        }
        note_sse("sebastian", True)
        called: list[str] = []
        assert send("sebastian", card, store=store, ntfy=lambda *_args: called.append("ntfy"))["channel"] == "sse"
        assert called == []
        assert server.captured == []  # type: ignore[attr-defined]
        note_sse("sebastian", False)
        import requests

        session = requests.Session()
        session.trust_env = False
        published: list[dict] = []
        result = send("sebastian", card, store=store, ntfy=lambda *_args: called.append("ntfy"), session=session, publish=published.append)
        assert result["channel"] == "web_push"
        assert result["sent"] == 1
        assert called == []
        captured = server.captured  # type: ignore[attr-defined]
        assert captured
        headers, body = captured[-1]
        folded = {key.lower(): value for key, value in headers.items()}
        assert folded["content-encoding"] == "aes128gcm"
        assert folded["ttl"] == "3600"
        assert folded["urgency"] == "high"
        assert folded["authorization"].startswith("vapid t=")
        assert SECRET.encode() not in body
        assert b"Lar needs you" not in body
        quiet = {"card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "kind": "notice", "state": "settled", "sensitivity": "public"}
        assert send("sebastian", quiet, store=store)["channel"] == "skipped"
        queue = AttentionQueue()
        queue.set_override("sebastian", "in-deep-work", set_by="owner")
        held = send("sebastian", card | {"kind": "urgency_review", "ui": {"priority": "interrupt"}}, store=store, attention=queue, session=session)
        assert held["channel"] == "queued"
        assert queue.state("sebastian")["queue_len"] == 1
        for status in (404, 410):
            fresh = MemoryStore()
            sub_id, _created = fresh.subscribe("sebastian", "owner", {
                "endpoint": endpoint,
                "p256dh": keys["p256dh"],
                "auth": keys["auth"],
                "device_label": "phone",
            })
            server.next_status = status  # type: ignore[attr-defined]
            events: list[dict] = []
            gone = send(
                "sebastian",
                card,
                store=fresh,
                session=session,
                ntfy=lambda *_args: called.append(str(status)),
                publish=events.append,
            )
            assert gone["channel"] == "ntfy"
            assert fresh.get("sebastian", "owner", sub_id)["revoked_at"] is not None
            assert events[-1]["namespace"] == "sebastian"
            assert events[-1]["data"] == {"subscription_id": sub_id, "status": "revoked", "reason": "gone"}
            assert SECRET not in json.dumps(events[-1])
        assert subscription_id
        assert egress_session().trust_env is True
        assert egress_session().proxies == {}
    finally:
        server.shutdown()


def test_push_routes_require_identity_and_keep_payloads_content_free(monkeypatch: pytest.MonkeyPatch) -> None:
    private, public = _vapid()
    monkeypatch.setenv("LAR_VAPID_PRIVATE_KEY", private)
    monkeypatch.setenv("LAR_VAPID_PUBLIC_KEY", public)
    monkeypatch.setenv("LAR_VAPID_SUBJECT", "mailto:owner@example.invalid")
    client, edge, service, store = _app()
    assert client.get("/lar/v1/push/subscriptions").status_code == 401
    assert client.post("/lar/v1/push/subscribe", json={}).status_code == 401
    denied = client.get("/lar/v1/push/vapid-public-key", headers=_headers(service, "svc:n8n"))
    assert denied.status_code == 403
    keys = _client_keys()
    created = client.post(
        "/lar/v1/push/subscribe",
        headers=_headers(edge),
        json={"endpoint": "https://updates.push.services.mozilla.com/w/test", "keys": keys, "device_label": "phone", "ua": "secret-ua"},
    )
    assert created.status_code == 200, created.text
    subscription_id = created.json()["subscription_id"]
    listed = client.get("/lar/v1/push/subscriptions", headers=_headers(edge))
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == subscription_id
    assert "endpoint" not in listed.json()[0]
    assert "secret-ua" not in listed.text
    assert "mozilla.com" not in listed.text
    event = client.app.state.pwa_events[-1]
    assert event["namespace"] == "sebastian"
    assert event["data"] == {"subscription_id": subscription_id, "status": "subscribed"}
    assert set(event["data"]) <= {"subscription_id", "status", "reason"}
    missing = client.delete(f"/lar/v1/push/subscribe/{subscription_id}")
    assert missing.status_code == 401
    removed = client.delete(f"/lar/v1/push/subscribe/{subscription_id}", headers=_headers(edge))
    assert removed.status_code == 204
    assert client.get("/lar/v1/push/subscriptions", headers=_headers(edge)).json() == []
    assert client.app.state.pwa_events[-1]["data"]["reason"] == "owner"
    installed = client.post("/lar/v1/push/installed", headers=_headers(edge))
    assert installed.status_code == 204
    assert client.app.state.pwa_events[-1]["type"] == "lar.ui.pwa.installed"
    assert client.app.state.pwa_events[-1]["data"] == {"status": "installed"}
    assert store.get("sebastian", "owner", subscription_id)["revoked_at"] is not None


def test_keygen_prints_keys_without_writing_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("KEEP\n", encoding="utf-8")
    completed = subprocess.run(
        ["bash", str(ROOT / "scripts/lar-vapid-keygen.sh")],
        check=False,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    assert "LAR_VAPID_PUBLIC_KEY=" in completed.stdout
    assert "LAR_VAPID_PRIVATE_KEY=" in completed.stdout
    assert "mailto:owner@example.invalid" in completed.stdout
    assert env_file.read_text(encoding="utf-8") == "KEEP\n"
    script = (ROOT / "scripts/lar-vapid-keygen.sh").read_text(encoding="utf-8")
    assert "open(" not in script
    sql = (ROOT / "personal-assistant/lar/migrations/013_pwa.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "set_config('lar.ns'" in (ROOT / "lar-core/pwa_push.py").read_text(encoding="utf-8")
