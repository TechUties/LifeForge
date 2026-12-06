"""S8.5 privacy network. Live Gluetun-down (L-S8.5) is parked.

These tests use a fake probe. They do not open port 55442 or the live database.
The slice's ephemeral port, if a database is needed, is 55820. This file does
not start one.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from dispatcher import dispatch_turn, net_ok_hold
from identity import IdentityVerifier, sign_token
from net import (
    note_classification,
    protected_ratio,
    reset,
    set_observed,
    snapshot,
    state_from_public_ip,
    watch,
)
from scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[3]
PORT = "55820"
os.environ["LAR_SCHEDULER_DISABLE"] = "1"
FORBIDDEN = {"body", "path", "url", "uri", "payload", "query", "content", "text", "message"}
ZURICH = __import__("zoneinfo").ZoneInfo("Europe/Zurich")
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=ZURICH)


def setup_function() -> None:
    reset()
    assert PORT == "55820"
    assert PORT not in {"55442", "55432", "5432"}


def _load_egress():
    egress = str(ROOT / "lar-egress")
    names = ("policy", "events", "proxy", "detect")
    saved = {name: sys.modules.get(name) for name in names}
    sys.path.insert(0, egress)
    for name in names:
        sys.modules.pop(name, None)
    import detect as egress_detect
    import events as egress_events
    import policy as egress_policy

    for name in names:
        sys.modules.pop(name, None)
        if saved[name] is not None:
            sys.modules[name] = saved[name]
    sys.path.pop(0)
    return egress_policy, egress_events, egress_detect


def _policy(tmp_path: Path, service: str, **kwargs):
    policy_mod, _, _ = _load_egress()
    secret = tmp_path / "secrets"
    secret.mkdir(exist_ok=True)
    (secret / service).write_text("s3cret-value\n", encoding="utf-8")
    return policy_mod.Policy.load(
        ROOT / "personal-assistant/lar/network_policy.yaml",
        secret_dirs=[secret],
        extra_ip_map={"127.0.0.1": service},
        probe=kwargs.get("probe", lambda: "203.0.113.9"),
        baseline=kwargs.get("baseline", "198.51.100.8"),
        resolve=kwargs.get("resolve", lambda host: ["8.8.8.8"]),
    )


def _decide(policy, service: str, host: str, *, scheme: str = "https", port: int = 443, initiator: str | None = None):
    return policy.decide(
        peer_ip="127.0.0.1",
        username=service,
        password="s3cret-value",
        host=host,
        port=port,
        scheme=scheme,
        initiator=initiator,
    )


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def _headers(edge: Ed25519PrivateKey, jti: str) -> dict[str, str]:
    now = int(datetime.now(timezone.utc).timestamp())
    token = sign_token(
        edge,
        {
            "sub": "owner",
            "ns": "sebastian",
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": jti,
        },
    )
    return {"X-Lar-Identity": token, "X-Lar-NS": "sebastian"}


def _trigger(route: str) -> dict:
    return {
        "id": "trig_net",
        "ns": "sebastian",
        "kind": "deadline",
        "confirmed_by": None,
        "enabled": True,
        "created_at": NOW - timedelta(hours=2),
        "spec": {
            "deadline": "2026-12-05T18:00:00+01:00",
            "lead_time_h": 24,
            "importance": 1,
            "actionability": 1,
            "confidence": 1,
            "interrupt_cost": 0.1,
            "route_hint": route,
            "task_kind": "reminder",
        },
    }


def test_policy_matching_table_and_push_hosts(tmp_path: Path):
    doc = yaml.safe_load((ROOT / "personal-assistant/lar/network_policy.yaml").read_text(encoding="utf-8"))
    assert doc["push_service"]["hosts"] == [
        "fcm.googleapis.com",
        "web.push.apple.com",
        "updates.push.services.mozilla.com",
    ]
    rows = [
        ("litellm", "evil.example", "https", 443, None, "deny", "service-allowlist", False),
        ("mcp_fetch", "example.com", "http", 80, None, "deny", "no-cleartext", False),
        ("litellm", "node.example.ts.net", "https", 443, None, "allow", "tailnet-direct", True),
        ("litellm", "api.openai.com", "https", 443, None, "warn", "non-eu-vendor", True),
        ("mcp_fetch", "example.com", "https", 443, None, "allow", "default", True),
        ("lar_core", "fcm.googleapis.com", "https", 443, None, "allow", "default", True),
        ("lar_core", "web.push.apple.com", "https", 443, None, "allow", "default", True),
        ("lar_core", "updates.push.services.mozilla.com", "https", 443, None, "allow", "default", True),
    ]
    for service, host, scheme, port, initiator, decision, rule_id, opens in rows:
        got = _decide(_policy(tmp_path, service), service, host, scheme=scheme, port=port, initiator=initiator)
        assert got.decision == decision, (service, host)
        assert got.rule_id == rule_id, (service, host)
        assert got.open_route is opens, (service, host)
    down = _policy(tmp_path, "litellm", probe=lambda: None)
    held = _decide(down, "litellm", "api.openai.com")
    assert held.decision == "hold" and held.open_route is False and held.protection == "unprotected"
    owner = _decide(down, "litellm", "api.openai.com", initiator="owner")
    assert owner.decision == "warn" and owner.rule_id == "owner-turn-degrade" and owner.open_route is True
    clear = _decide(_policy(tmp_path, "mcp_fetch"), "mcp_fetch", "example.com", scheme="http", port=80)
    assert clear.protection == "cleartext"
    protected = _decide(_policy(tmp_path, "mcp_fetch"), "mcp_fetch", "example.com")
    assert protected.protection == "protected" and protected.egress_path == "vpn_tunnel"


def test_classification_records_have_no_body_or_path(tmp_path: Path):
    policy_mod, events_mod, _detect = _load_egress()
    policy = _policy(tmp_path, "litellm")
    decision = _decide(policy, "litellm", "api.openai.com")
    record = events_mod.classification_record(decision)
    assert record["protection"] == "protected"
    assert record["dest_host"] == "api.openai.com"
    assert record["dest_port"] == 443
    assert FORBIDDEN.isdisjoint(record)
    assert all("/" not in value for value in record.values() if isinstance(value, str))
    audit = events_mod.Audit(tmp_path / "connections.log", "sebastian")
    audit.record(decision)
    audit.record(decision)
    assert len(audit.records) == 2
    assert len(audit.events) == 1
    assert audit.events[0]["type"] == "lar.net.request.classified"
    assert audit.events[0]["data"] == {}
    assert FORBIDDEN.isdisjoint(_walk_keys(audit.events[0]))
    assert policy_mod.classify_protection("http", "vpn_tunnel") == "cleartext"
    assert policy_mod.classify_protection("https", "isp_direct") == "unprotected"


def test_provider_detection_raises_a_card_and_does_not_edit_config():
    config = ROOT / "litellm/config.yaml"
    before = hashlib.sha256(config.read_bytes()).hexdigest()
    signals = (
        {"status": 403},
        {"status": 451},
        {"captcha": True},
        {"connect_failed": True},
    )
    for signal in signals:
        reset()
        raised = None
        for _ in range(3):
            raised = watch.observe(ns="sebastian", provider="openai", egress_path="vpn_tunnel", **signal)
        assert raised is not None and raised["raised"] is True
        assert raised["event"]["type"] == "lar.net.provider.unprotected"
        assert raised["event"]["data"] == {}
        assert raised["event"]["failure"]["class"] == "NETWORK_UNPROTECTED"
        assert raised["failure_class"] == "NETWORK_UNPROTECTED"
        assert FORBIDDEN.isdisjoint(_walk_keys(raised["events"]))
        assert [item["id"] for item in raised["card"]["options"]] == ["switch_alias", "allow_direct", "lar_local"]
        assert all(item["applied"] is False for item in raised["card"]["options"])
    reset()
    for _ in range(3):
        quiet = watch.observe(ns="sebastian", provider="openai", egress_path="isp_direct", status=403, captcha=True, connect_failed=True)
        assert quiet["raised"] is False
    reset()
    once = None
    for _ in range(2):
        once = watch.observe(ns="sebastian", provider="openai", egress_path="vpn_tunnel", connect_failed=True)
    assert once is not None and once["raised"] is False
    draft = watch.choose("openai", "switch_alias")
    logged = watch.choose("openai", "allow_direct")
    local = watch.choose("openai", "lar_local")
    assert draft["applied"] is False and draft["draft"]["target"] == "litellm/config.yaml"
    assert draft["draft"]["applied"] is False
    assert logged["logged"]["revocable"] is True
    assert local["route"] == "lar-local"
    assert hashlib.sha256(config.read_bytes()).hexdigest() == before
    assert not (ROOT / "litellm/config.yaml.bak").exists()


def test_scheduled_cloud_is_held_when_the_probe_is_down_and_recorded_when_up():
    down = state_from_public_ip(None, "198.51.100.8")
    assert down == {"vpn_up": False, "egress_path": "unavailable"}
    direct = state_from_public_ip("198.51.100.8", "198.51.100.8")
    assert direct["egress_path"] == "isp_direct" and direct["vpn_up"] is False
    up = state_from_public_ip("203.0.113.9", "198.51.100.8")
    assert up == {"vpn_up": True, "egress_path": "vpn_tunnel"}

    held = net_ok_hold("sebastian", "lar-default", origin_kind="scheduler", net_state=down)
    assert held["held"] is True and held["proceed"] is False
    assert held["failure_class"] == "NETWORK_UNPROTECTED"
    assert held["card"]["state"] == "needs_you"
    assert [item["id"] for item in held["card"]["options"]] == ["switch_alias", "allow_direct", "lar_local"]
    assert any(event["type"] == "lar.net.policy.held" and event["data"] == {} for event in held["events"])
    assert snapshot()["held_requests"] == 1

    owner = net_ok_hold("sebastian", "lar-default", origin_kind="turn", net_state=down)
    assert owner["held"] is False and owner["proceed"] is True
    local = net_ok_hold("sebastian", "lar-local", origin_kind="scheduler", net_state=down)
    assert local["held"] is False and local["proceed"] is True
    opened = net_ok_hold("sebastian", "lar-default", origin_kind="scheduler", net_state=up)
    assert opened["held"] is False and opened["egress_path"] == "vpn_tunnel"
    assert snapshot()["held_requests"] == 0

    stopped = Scheduler(budgets={}, topic="lar-topic")
    stopped.net_state = down
    stopped.add_trigger(_trigger("lar-default"))
    fired = stopped.tick(NOW)
    task = fired[0]["task"]
    assert task["route"] == "lar-default"
    assert task["status"] == "held"
    assert task["executed"] is False
    assert any(card["title_code"] == "net.tunnel_down" for card in stopped.cards)

    running = Scheduler(budgets={}, topic="lar-topic")
    running.net_state = up
    running.add_trigger(_trigger("lar-default"))
    again = running.tick(NOW)
    assert again[0]["task"]["route"] == "lar-default"
    assert again[0]["task"]["egress_path"] == "vpn_tunnel"
    assert again[0]["task"]["status"] != "held"

    nearby = Scheduler(budgets={}, topic="lar-topic")
    nearby.net_state = down
    nearby.add_trigger(_trigger("lar-local"))
    local_task = nearby.tick(NOW)[0]["task"]
    assert local_task["route"] == "lar-local"
    assert local_task["status"] != "held"


def test_owner_turn_still_runs_while_the_tunnel_is_down():
    assert "net_ok_hold" not in inspect.getsource(dispatch_turn)
    calls: list[str] = []

    def llm(ns: str, purpose: str, route: str, messages, spans) -> dict:
        calls.append(route)
        return {"ok": True}

    result = dispatch_turn(
        "sebastian",
        {"sub": "owner", "exp": 10**12},
        {"sub": "owner", "iss": "edge", "jti": "j-turn"},
        text="hello",
        scope_valid=lambda *_args: True,
        llm=llm,
        clearance=lambda spans, hint: "cloud_ok",
        decide=lambda *args, **kwargs: {"alias": "lar-default"},
    )
    assert calls
    assert result["route"]["route"] == "lar-default"
    assert "lar-default" in calls


def test_net_state_route_reports_ratio_without_a_body(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    moment = datetime.now(timezone.utc)
    for _ in range(3):
        note_classification({"protection": "protected", "dest_port": 443, "tls": True}, now=moment)
    note_classification({"protection": "unprotected", "dest_port": 443, "tls": True}, now=moment)
    assert protected_ratio(moment) == 0.75
    set_observed({"vpn_up": True, "egress_path": "vpn_tunnel"})
    edge = Ed25519PrivateKey.generate()
    app = create_app(verifier=IdentityVerifier({"edge": edge.public_key()}), start_relay=False)
    client = TestClient(app)
    denied = client.get("/lar/v1/net/state")
    assert denied.status_code == 401
    body = client.get("/lar/v1/net/state", headers=_headers(edge, "s85-state"))
    assert body.status_code == 200, body.text
    payload = body.json()
    assert set(payload) == {"vpn_up", "egress_path", "protected_ratio_1h", "held_requests"}
    assert payload["vpn_up"] is True
    assert payload["egress_path"] == "vpn_tunnel"
    assert payload["protected_ratio_1h"] == 0.75
    assert FORBIDDEN.isdisjoint(payload)
    blob = json.dumps(payload)
    assert "/secret" not in blob and "body" not in payload


def test_static_wiring_keeps_earlier_modules_and_the_proxy_pass():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "net.py",
        "circadian.py",
        "route_policy.py",
        "storage.py",
        "backup.py",
        "delivery.py",
        "loadshed.py",
        "witness.py",
        "dispatcher.py",
    ):
        assert name in copied
    egress = (ROOT / "lar-egress/Dockerfile").read_text(encoding="utf-8")
    assert "detect.py" in egress
    assert "policy.py" in egress and "proxy.py" in egress
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s8_net.py"' in allow
    assert "s5_select.py" not in allow
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert nginx.count("proxy_pass http://172.20.0.40:8000;") >= 2
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ipv4_address: 172.20.0.42" in compose
    playbook = (ROOT / "docs/playbooks/lar-egress.md").read_text(encoding="utf-8")
    assert "86.54.11.13" in playbook
    assert "DOCKER-USER" in playbook
    assert "L-S8.5" in playbook
