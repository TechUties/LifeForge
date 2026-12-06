"""S10.2 environment restraint: tighten, loosen, unknown, tags, and lar-envd."""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from envprofile import (
    Engine,
    MemoryStore,
    bind_store,
    clear_destination,
    contacts_lan,
    load_config,
    passive_rule_present,
    policy_first_match,
    stamp_privacy,
)
from identity import IdentityVerifier, sign_token

ROOT = Path(__file__).resolve().parents[2]
NS = "sebastian"
SPAN = {"span_id": "s1", "class": "public", "tags": [], "detector": "given", "confidence": 1.0}
SECRET_SSID = "CafeWiFi-secret-ssid"


@pytest.fixture(autouse=True)
def _memory_store():
    store = MemoryStore()
    bind_store(store)
    yield store
    bind_store(MemoryStore())


def _engine(store: MemoryStore, clock=None) -> Engine:
    return Engine(load_config(), store, clock)


def _signal(engine: Engine, kind: str, value: str, device: str = "laptop-1"):
    return engine.signal(NS, device, kind, value, "owner")


def test_template_profiles_and_policy_rule_region():
    raw = yaml.safe_load((ROOT / "personal-assistant/lar/environments.yaml").read_text(encoding="utf-8"))
    assert raw["default_unknown"] == "passive"
    assert raw["signals_min_confidence"] == 0.7
    assert raw["manual_override_ttl_h"] == 12
    home = raw["profiles"]["home"]
    work = raw["profiles"]["work"]
    hospital = raw["profiles"]["hospital"]
    travel = raw["profiles"]["travel"]
    assert home["stance"] == "normal" and home["discovery"] == "allowed" and home["restricted_tag"] is None
    assert work["stance"] == "passive" and work["discovery"] == "none"
    assert work["clearance_override"]["max_class_to_cloud"] == "personal"
    assert hospital["stance"] == "passive" and hospital["restricted_tag"] == "hospital"
    assert hospital["clearance_override"]["max_class_to_cloud"] == "public"
    assert travel["stance"] == "passive" and travel["discovery"] == "none" and travel["restricted_tag"] == "travel"
    text = (ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8")
    start = text.index("# >>> lar:S10")
    end = text.index("# <<< lar:S10")
    region = text[start:end]
    assert "id: env-passive-no-lan" in region
    assert text.count("env-passive-no-lan") == 1
    assert passive_rule_present() is True
    sql = (ROOT / "personal-assistant/lar/migrations/014_env.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "lar.ns_visible(ns)" in sql
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    env_015 = importlib.util.spec_from_file_location(
        "ns_rls_env_015", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert env_015 and env_015.loader
    env_015_mod = importlib.util.module_from_spec(env_015)
    env_015.loader.exec_module(env_015_mod)
    assert env_015_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []


def test_fixtures_score_home_work_hospital_and_travel(_memory_store: MemoryStore):
    config = load_config(ROOT / "lar-core/tests/fixtures/env_profiles.yaml")
    engine = Engine(config, _memory_store)
    scored = {
        "home": engine._score("ssid", "home-net"),
        "work": engine._score("ssid", "work-net"),
        "hospital": engine._score("dhcp", "hospital.example"),
        "travel": engine._score("ssid", "hotel-net"),
    }
    assert scored["home"][0] == "home"
    assert scored["work"][0] == "work"
    assert scored["hospital"][0] == "hospital"
    assert scored["travel"][0] == "travel"
    for _name, (_profile, confidence) in scored.items():
        assert confidence >= 0.7


def test_tighten_is_automatic_and_loosen_needs_a_card(_memory_store: MemoryStore):
    engine = _engine(_memory_store)
    assert engine.view(NS)["profile"] == "passive"
    assert engine.view(NS)["stance"] == "passive"
    assert engine.view(NS)["source"] == "default"
    view, events = _signal(engine, "ssid", "work")
    assert view["profile"] == "work"
    assert view["confirmation_card"] is None
    assert events[-1]["type"] == "lar.env.profile_applied"
    assert SECRET_SSID not in json.dumps(events)
    stayed, _events = _signal(engine, "ssid", "home")
    assert stayed["profile"] == "work"
    assert stayed["confirmation_card"] is None
    still, detected = _signal(engine, "ssid", "home")
    assert still["profile"] == "work"
    card = still["confirmation_card"]
    assert card["state"] == "needs_you"
    assert card["profile"] == "home"
    assert detected[-1]["data"]["confirm_required"] is True
    assert detected[-1]["data"]["profile"] == "home"
    assert "ssid" not in detected[-1]["data"]


def test_unknown_network_is_passive_and_tightens_without_a_card(_memory_store: MemoryStore):
    moment = [datetime(2026, 12, 5, tzinfo=timezone.utc)]
    engine = _engine(_memory_store, clock=lambda: moment[0])
    view, events = _signal(engine, "ssid", SECRET_SSID)
    assert view["profile"] == "passive"
    assert view["stance"] == "passive"
    assert view["source"] == "default"
    blob = json.dumps(events)
    assert SECRET_SSID not in blob
    engine.override(NS, "home", 12, "owner")
    moment[0] = moment[0] + timedelta(hours=13)
    tightened, applied = _signal(engine, "ssid", SECRET_SSID)
    assert tightened["profile"] == "passive"
    assert tightened["stance"] == "passive"
    assert tightened["confirmation_card"] is None
    assert applied[-1]["type"] == "lar.env.profile_applied"
    assert SECRET_SSID not in json.dumps(applied)


def test_manual_override_wins_until_ttl(_memory_store: MemoryStore):
    moment = [datetime(2026, 12, 5, tzinfo=timezone.utc)]
    engine = _engine(_memory_store, clock=lambda: moment[0])
    view, events = engine.override(NS, "home", 12, "owner")
    assert view["profile"] == "home"
    assert view["override_active"] is True
    assert events[0]["type"] == "lar.env.override"
    assert events[0]["data"]["confidence"] == 1.0
    held, _events = _signal(engine, "ssid", "hospital")
    assert held["profile"] == "home"
    moment[0] = moment[0] + timedelta(hours=13)
    assert engine.view(NS)["override_active"] is False
    moved, _events = _signal(engine, "ssid", "hospital")
    assert moved["profile"] == "hospital"
    assert moved["restricted_tag"] == "hospital"


def test_restricted_tag_blocks_an_uncleared_route(_memory_store: MemoryStore):
    engine = _engine(_memory_store)
    engine.override(NS, "hospital", None, "owner")
    privacy = stamp_privacy(NS, {"class": "local_only", "sensitivity": "public", "content_trust": "trusted"})
    assert privacy["tags"] == ["restricted:hospital"]
    assert clear_destination(NS, [SPAN], "cloud_llm_default") == "block"
    assert clear_destination(NS, [SPAN], "external_delivery") == "block"
    assert clear_destination(NS, [SPAN], "lar-local") == "local_only"
    assert clear_destination(NS, [SPAN], "tailnet_surface") == "tailnet"
    engine.override(NS, "travel", None, "owner")
    travel = stamp_privacy(NS, {"class": "local_only", "sensitivity": "personal"})
    assert "restricted:travel" in travel["tags"]
    assert engine.clear(NS, [{"span_id": "s2", "class": "personal", "tags": [], "detector": "given", "confidence": 1}], "cloud_llm_default") == "block"


def test_passive_profile_denies_lan_tools(_memory_store: MemoryStore):
    engine = _engine(_memory_store)
    fresh = engine.consider_tool(NS, "mdns.browse", network="lan", side_effect="read")
    assert fresh["decision"] == "deny"
    assert fresh["rule_id"] == "env-passive-no-lan"
    engine.override(NS, "home", None, "owner")
    assert engine.consider_tool(NS, "mdns.browse", side_effect="read")["decision"] == "allow"
    engine.override(NS, "work", None, "owner")
    for tool in ("ssdp.discover", "port_scan.lan", "taildrive.mount", "lan_enum.neighbors"):
        assert contacts_lan(tool)
        assert engine.consider_tool(NS, tool)["rule_id"] == "env-passive-no-lan"
    assert engine.consider_tool(NS, "mail.draft")["decision"] == "allow"
    lan_commit = {"env_stance": "passive", "network": "lan", "side_effect": "commit", "tool": "port_scan.lan"}
    assert policy_first_match(lan_commit)["rule_id"] == "external-or-irreversible"
    decided = engine.decide_request(lan_commit)
    assert decided["rule_id"] == "env-passive-no-lan"
    assert decided["decision"] == "deny"
    scheduler = {
        "env_stance": "passive",
        "network": "lan",
        "tool": "port_scan.lan",
        "side_effect": "commit",
        "actor_kind": "scheduler",
        "provider": "claude_code",
        "tainted": False,
        "external": False,
        "reversible": True,
        "is_ns_owner": False,
        "autonomy_level": 0,
    }
    assert policy_first_match(scheduler)["rule_id"] == "scheduler-no-subscription-runners"
    kept = engine.decide_request(scheduler)
    assert kept["rule_id"] == "scheduler-no-subscription-runners"
    assert kept["decision"] == "deny"
    sys.path.insert(0, str(ROOT / "tests/contracts"))
    from fakes.policy import evaluate

    assert evaluate(lan_commit)["rule_id"] == "external-or-irreversible"
    assert evaluate(scheduler)["rule_id"] == "scheduler-no-subscription-runners"


def test_lar_envd_source_has_no_lan_request():
    text = (ROOT / "tools/lar-envd/lar_envd.py").read_text(encoding="utf-8")
    folded = text.lower()
    for banned in ("mdns", "ssdp", "nmap", "avahi", "masscan", "192.168.", "socket.connect", "port scan"):
        assert banned not in folded
    assert "urllib.request" in text
    assert "LAR_ENV_URL" in text
    assert "X-Lar-Identity" in text
    assert "iwgetid" in text
    assert "domain-name" in text


def test_pwa_probe_and_quick_switch_keep_s10_1_gates():
    app_js = (ROOT / "nginx/html/pwa/app.js").read_text(encoding="utf-8")
    shell = (ROOT / "nginx/html/pwa/index.html").read_text(encoding="utf-8")
    assert app_js.count("Notification.requestPermission") == 1
    assert app_js.count("enablePush();") == 1
    assert 'addEventListener("click", function () { enablePush(); })' in app_js
    assert "/lar/v1/ns/switch" in app_js
    assert "/lar/v1/env/probe" in app_js
    assert "response.status === 204" in app_js
    assert "/lar/v1/env/override" in app_js
    assert "data-lar-env" in shell
    for banned in ("mdns", "ssdp", "nmap", "192.168."):
        assert banned not in app_js
    assert 'id="lar-location-share"' in shell
    assert "Share location with Lar" in shell
    assert app_js.count("navigator.geolocation.watchPosition") == 1
    assert "getCurrentPosition" not in app_js
    assert 'addEventListener("click", function () { shareLocation(); })' in app_js
    for line in app_js.splitlines():
        if "navigator.geolocation" in line:
            assert line.startswith("    ")
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copy = [line for line in dockerfile.splitlines() if line.startswith("COPY app.py")][0]
    for name in (
        "pwa_push.py",
        "classify.py",
        "redact.py",
        "memory.py",
        "persona.py",
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "canary.py",
        "capture.py",
        "onboard_source.py",
        "envprofile.py",
        "location.py",
    ):
        assert name in copy
    assert "COPY stages /app/stages" in dockerfile
    assert "COPY routers /app/routers" in dockerfile


def _token(private: Ed25519PrivateKey, iss: str = "edge", ns: str = NS) -> str:
    import time
    from ulid import ULID

    now = int(time.time())
    payload = {
        "sub": "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": str(ULID()),
    }
    return sign_token(private, payload)


def test_env_routes_require_identity_and_probe_is_204(_memory_store: MemoryStore):
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    events: list[dict] = []
    app.state.publish = events.append
    app.state.env_engine = _engine(_memory_store)
    client = TestClient(app)

    def headers() -> dict[str, str]:
        return {"X-Lar-Identity": _token(edge), "X-Lar-NS": NS}

    assert client.get("/lar/v1/env").status_code == 401
    assert client.get("/lar/v1/env/probe").status_code == 401
    probe = client.get("/lar/v1/env/probe", headers=headers())
    assert probe.status_code == 204
    assert probe.content == b""
    current = client.get("/lar/v1/env", headers=headers())
    assert current.status_code == 200
    assert current.json()["profile"] == "passive"
    signal = client.post(
        "/lar/v1/env/signal",
        headers=headers(),
        json={"device_id": "pwa-1", "kind": "ssid", "value": "hospital", "observed_at": "2026-12-05T12:00:00Z"},
    )
    assert signal.status_code == 200
    assert signal.json()["profile"] == "hospital"
    assert SECRET_SSID not in signal.text
    blob = json.dumps(events)
    assert "hospital" in blob
    assert events[0]["type"] == "lar.env.detected"
    assert events[0]["data"]["confidence"] == 0.95
    leaked = client.post(
        "/lar/v1/env/signal",
        headers=headers(),
        json={"device_id": "pwa-1", "kind": "ssid", "value": SECRET_SSID, "observed_at": "2026-12-05T12:01:00Z"},
    )
    assert leaked.status_code == 200
    assert SECRET_SSID not in leaked.text
    assert SECRET_SSID not in json.dumps(events)
