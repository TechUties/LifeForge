"""S8.4 delivery links against a fake object store. Live tailnet open is L-S8.4."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from delivery import (
    DeliveryService,
    ObjectStore,
    age_argv,
    event_namespace,
    hash_token,
    issue_token,
    load_vendors,
    vendor_decision,
)
from identity import IdentityVerifier, sign_token

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
PORT = 55742


def _policy():
    spec = importlib.util.spec_from_file_location("policy_eval", ROOT / "tests/contracts/fakes/policy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _client(service: DeliveryService, edge: Ed25519PrivateKey, extra: dict | None = None):
    keys = {"edge": edge.public_key()}
    if extra:
        keys.update(extra)
    app = create_app(verifier=IdentityVerifier(keys), start_relay=False)
    app.state.delivery = service
    return TestClient(app)


def _headers(edge: Ed25519PrivateKey, jti: str, iss: str = "edge") -> dict[str, str]:
    now = int(time.time())
    token = sign_token(
        edge,
        {
            "sub": "owner",
            "ns": "shared",
            "joint": [],
            "iss": iss,
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": jti,
        },
    )
    return {"X-Lar-Identity": token, "X-Lar-NS": "shared"}


def _store() -> ObjectStore:
    store = ObjectStore()
    store.put("lar-delivery", "note.bin", b"hello-delivery")
    return store


def test_token_is_32_bytes_and_only_the_hash_is_kept():
    token, digest = issue_token()
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    assert len(raw) == 32
    assert digest == hashlib.sha256(raw).hexdigest()
    assert hash_token(token) == digest
    assert token not in digest


def test_unknown_audience_stays_shared_and_vendor_rules():
    assert event_namespace("") == "shared"
    assert event_namespace("unknown") == "shared"
    assert event_namespace("household") == "household"
    assert vendor_decision(None) == "self_hosted"
    assert vendor_decision({"id": "us", "jurisdiction": "US", "dpa": True}) == "deny"
    assert vendor_decision({"id": "ch", "jurisdiction": "CH", "dpa": False}) == "deny"
    assert vendor_decision({"id": "eea", "jurisdiction": "EEA", "dpa": True}) == "allow"
    vendors = load_vendors(ROOT / "personal-assistant/lar/vendors.yaml")
    assert vendors == []


def test_policy_rule_is_allow_as_proposal_after_the_hard_prefix():
    policy = _policy()
    doc = policy.load_policy()
    ids = [rule["id"] for rule in doc["rules"]]
    assert ids.index("declared-lane") < ids.index("delivery-share-external") < ids.index("standing-delegation")
    hit = policy.evaluate({"side_effect": "commit", "delivery.share_external": "external"}, doc)
    assert hit["rule_id"] == "delivery-share-external"
    assert hit["decision"] == "allow_as_proposal"
    assert policy.evaluate({"side_effect": "read"}, doc)["rule_id"] == "reads"


def test_one_time_link_returns_token_once_then_410(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    clock = {"now": NOW}
    service = DeliveryService(store=_store(), now=lambda: clock["now"])
    edge = Ed25519PrivateKey.generate()
    client = _client(service, edge)
    created = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-create"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin", "content_type": "text/plain"}, "audience": "owner", "one_time_view": True},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    token = body["token"]
    assert body["url"] == f"/d/{body['link_id']}?t={token}"
    assert body["expires_at"] == (NOW + timedelta(hours=72)).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    assert len(raw) == 32
    stored = json.dumps(service.links[body["link_id"]].__dict__, default=str)
    assert token not in stored
    first = client.get(f"/d/{body['link_id']}", params={"t": token})
    assert first.status_code == 200
    assert first.content == b"hello-delivery"
    assert first.headers["content-type"].startswith("text/plain")
    second = client.get(f"/d/{body['link_id']}", params={"t": token})
    assert second.status_code == 410
    types = [event["type"] for event in service.events]
    assert types == ["lar.delivery.link.created", "lar.delivery.link.viewed", "lar.delivery.link.expired"]
    assert all(event["data"] == {} for event in service.events)
    assert all(event["subject"] == body["link_id"] for event in service.events)


def test_expiry_revoke_identity_and_vendor_deny(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    clock = {"now": NOW}
    vendors = [
        {"id": "us", "jurisdiction": "US", "dpa": True, "purpose": "sync"},
        {"id": "ch", "jurisdiction": "CH", "dpa": True, "purpose": "archive"},
        {"id": "nodpa", "jurisdiction": "EU", "dpa": False, "purpose": "sync"},
    ]
    service = DeliveryService(store=_store(), now=lambda: clock["now"], vendors=vendors)
    edge = Ed25519PrivateKey.generate()
    other = Ed25519PrivateKey.generate()
    client = _client(service, edge, {"owui": other.public_key()})
    too_long = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-long"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "expires_in": 30 * 24 * 3600 + 1},
    )
    assert too_long.status_code == 400
    denied = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-us"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "audience": "external", "vendor_id": "us"},
    )
    assert denied.status_code == 403
    nodpa = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-nodpa"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "audience": "external", "vendor_id": "nodpa"},
    )
    assert nodpa.status_code == 403
    missing = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-missing"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "vendor_id": "nope"},
    )
    assert missing.status_code == 403
    external = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-ext"),
        json={
            "object": {"bucket": "lar-delivery", "key": "note.bin"},
            "audience": "external",
            "vendor_id": "ch",
            "expires_in": 3600,
            "require_identity": "tailnet",
        },
    )
    assert external.status_code == 200
    assert external.json()["decision"] == "allow_as_proposal"
    link_id = external.json()["link_id"]
    token = external.json()["token"]
    bare = client.get(f"/d/{link_id}", params={"t": token}, headers={"Tailscale-User-Login": "owner@example"})
    assert bare.status_code == 401
    wrong = client.get(f"/d/{link_id}", params={"t": token}, headers=_headers(other, "s84-owui", iss="owui"))
    assert wrong.status_code == 401
    opened = client.get(f"/d/{link_id}", params={"t": token}, headers=_headers(edge, "s84-edge"))
    assert opened.status_code == 200
    revoked = client.post(f"/lar/v1/delivery/links/{link_id}/revoke", headers=_headers(edge, "s84-revoke"))
    assert revoked.status_code == 200
    again = client.get(f"/d/{link_id}", params={"t": token}, headers=_headers(edge, "s84-after"))
    assert again.status_code == 410
    assert any(event["type"] == "lar.delivery.link.revoked" and event["data"] == {} for event in service.events)
    clock["now"] = NOW + timedelta(hours=2)
    short = client.post(
        "/lar/v1/delivery/links",
        headers=_headers(edge, "s84-short"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "expires_in": 60},
    )
    clock["now"] = NOW + timedelta(hours=2, seconds=61)
    expired = client.get(f"/d/{short.json()['link_id']}", params={"t": short.json()["token"]})
    assert expired.status_code == 410
    assert service.events[-1]["type"] == "lar.delivery.link.expired"


def test_fallback_uses_a_recipient_or_a_passphrase_card(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    calls: list[tuple] = []

    def encrypt(data: bytes, *, recipient: str | None, passphrase: str | None) -> bytes:
        calls.append((recipient, passphrase, age_argv(recipient=recipient, passphrase=passphrase)))
        return b"ciphertext:" + data

    store = _store()
    service = DeliveryService(store=store, edges={"person:ada": "age1recipient"}, encrypt=encrypt)
    edge = Ed25519PrivateKey.generate()
    client = _client(service, edge)
    keyed = client.post(
        "/lar/v1/delivery/fallback",
        headers=_headers(edge, "s84-key"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "recipient_ref": "person:ada"},
    )
    assert keyed.status_code == 200
    body = keyed.json()
    assert body["bucket"] == "kb-private"
    assert body["key"].startswith("lar/outbox/")
    assert "passphrase" not in body["card"]
    assert "Signal" in body["card"]["sentence"]
    assert calls[0][0] == "age1recipient"
    assert "-R" not in calls[0][2]
    plain = client.post(
        "/lar/v1/delivery/fallback",
        headers=_headers(edge, "s84-pass"),
        json={"object": {"bucket": "lar-delivery", "key": "note.bin"}, "recipient_ref": "person:no-key"},
    )
    assert plain.status_code == 200
    words = plain.json()["card"]["passphrase"].split()
    assert len(words) == 6
    assert "lar-docs" not in store.buckets
    prepared = [event for event in service.events if event["type"] == "lar.delivery.fallback.prepared"]
    assert len(prepared) == 2
    dumped = json.dumps(prepared)
    assert plain.json()["card"]["passphrase"] not in dumped
    assert all(event["data"] == {} for event in prepared)
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "WATCH_BUCKETS=tika-pipe,n8n-workflows,kb-public" in compose
    assert "lar-docs" not in compose.split("WATCH_BUCKETS=", 1)[1].splitlines()[0]


def test_setup_script_prints_one_secret_and_does_not_write_env(tmp_path: Path):
    script = ROOT / "scripts/lar-minio-delivery-setup.sh"
    text = script.read_text(encoding="utf-8")
    assert ">> " not in text or ".env" not in text.split(">> ", 1)[-1][:8]
    assert "> .env" not in text and ">>.env" not in text
    state = tmp_path / "state"
    fake = tmp_path / "mc"
    fake.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"$*\" >> \"$MC_LOG\"\n"
        "case \"$*\" in\n"
        "  *'admin user info'*)\n"
        "    if [ -f \"$MC_STATE\" ]; then exit 0; fi\n"
        "    exit 1\n"
        "    ;;\n"
        "  *'admin user add'*)\n"
        "    touch \"$MC_STATE\"\n"
        "    exit 0\n"
        "    ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = os.environ.copy()
    env.update({
        "LAR_MC": str(fake),
        "LAR_DELIVERY_ACCESS_KEY": "lar-delivery-svc",
        "MC_LOG": str(tmp_path / "mc.log"),
        "MC_STATE": str(state),
        "MINIO_ROOT_USER": "minioadmin",
    })
    env.pop("MINIO_ROOT_PASSWORD", None)
    first = subprocess.run(["bash", str(script)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    secret_lines = [line for line in first.stdout.splitlines() if line.startswith("LAR_DELIVERY_SECRET=")]
    assert len(secret_lines) == 1
    secret = secret_lines[0].split("=", 1)[1]
    assert len(secret) >= 32
    assert not (tmp_path / ".env").exists()
    assert secret not in (ROOT / "scripts/lar-minio-delivery-setup.sh").read_text(encoding="utf-8")
    second = subprocess.run(["bash", str(script)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip() == "unchanged"
    assert secret not in second.stdout
    refused = subprocess.run(
        ["bash", str(script)],
        cwd=tmp_path,
        env={**env, "LAR_DELIVERY_ACCESS_KEY": "minioadmin"},
        capture_output=True,
        text=True,
    )
    assert refused.returncode == 2
    log = (tmp_path / "mc.log").read_text(encoding="utf-8")
    assert "172.20.0.21" not in log
    assert "lar-docs" not in log


def test_repo_wiring_keeps_the_proxy_and_the_module():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    assert "delivery.py" in dockerfile
    assert "health.py" in dockerfile
    router = (ROOT / "lar-core/routers/s8_delivery.py").read_text(encoding="utf-8")
    assert "/confirm" not in router
    assert "Tailscale-User-Login" not in router
    app_py = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    assert "reset()" in app_py
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    assert "funnel" not in nginx.lower()
    argv = age_argv(recipient="age1abc", passphrase=None)
    assert argv == ["age", "-r", "age1abc"]
    assert "-R" not in argv
    vendors = yaml.safe_load((ROOT / "personal-assistant/lar/vendors.yaml").read_text(encoding="utf-8"))
    assert vendors == []


def test_migration_up_down_up_on_55742():
    name = "lar-s84-pg-55742"
    subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True)
    subprocess.run(
        [
            "docker", "run", "-d", "--name", name,
            "-e", "POSTGRES_PASSWORD=lar_s84_test",
            "-p", f"{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    try:
        last = None
        for _ in range(40):
            try:
                conn = psycopg.connect(f"postgresql://postgres:lar_s84_test@127.0.0.1:{PORT}/postgres", connect_timeout=2)
                conn.close()
                last = None
                break
            except Exception as exc:
                last = exc
                time.sleep(1)
        if last:
            raise last
        sql = (ROOT / "personal-assistant/lar/migrations/008c_delivery.sql").read_text(encoding="utf-8")
        down = (ROOT / "personal-assistant/lar/migrations/008c_delivery.down.sql").read_text(encoding="utf-8")
        with psycopg.connect(f"postgresql://postgres:lar_s84_test@127.0.0.1:{PORT}/postgres") as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS lar")
            for role in ("lar_migrate", "lar_app", "lar_worker", "lar_backup"):
                conn.execute(f"DO $$ BEGIN CREATE ROLE {role}; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
            conn.execute("CREATE OR REPLACE FUNCTION lar.ns_visible(ns text) RETURNS boolean LANGUAGE sql AS $$ SELECT true $$")
            conn.execute(sql)
            row = conn.execute(
                """
                SELECT c.relrowsecurity, a.attname
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'ns'
                WHERE n.nspname = 'lar' AND c.relname = 'delivery_links'
                """
            ).fetchone()
            assert row[0] is True
            assert row[1] == "ns"
            conn.execute(
                """
                INSERT INTO lar.delivery_links (
                  link_id, ns, bucket, object_key, sha256, bytes, content_type, audience,
                  token_hash, expires_at, require_identity
                ) VALUES (
                  'link1', 'shared', 'lar-delivery', 'note.bin', 'abc', 5, 'text/plain', 'owner',
                  'hash', now() + interval '1 hour', 'none'
                )
                """
            )
            assert conn.execute("SELECT ns FROM lar.delivery_links").fetchone()[0] == "shared"
            conn.execute(down)
            missing = conn.execute("SELECT to_regclass('lar.delivery_links')").fetchone()[0]
            assert missing is None
            conn.execute(sql)
            assert conn.execute("SELECT to_regclass('lar.delivery_links')").fetchone()[0] is not None
    finally:
        subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True)
