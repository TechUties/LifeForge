"""S10.3 location grant, staleness, and the hospital shift."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from envprofile import Engine, MemoryStore as EnvMemoryStore, load_config, restrictiveness
from identity import IdentityVerifier, sign_token
from location import (
    DESKTOP_MOVE_M,
    HOSPITAL_WINDOW_S,
    HEARTBEAT_S,
    LocationEngine,
    LocationError,
    MemoryStore,
    OTHER_WINDOW_S,
    PHONE_MOVE_M,
    PostgresStore,
    distance_m,
    should_push,
)

ROOT = Path(__file__).resolve().parents[2]
NS = "sebastian"
LAT = 47.376901
LON = 8.541701


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _pair(moment: datetime | None = None) -> tuple[LocationEngine, Engine, Clock]:
    clock = Clock(moment or datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc))
    env = Engine(load_config(), EnvMemoryStore(), clock)
    return LocationEngine(MemoryStore(), env, clock), env, clock


def _fix(engine: LocationEngine, moment: datetime, **overrides: object) -> dict:
    body = {
        "device_id": "phone-1",
        "lat": LAT,
        "lon": LON,
        "accuracy_m": 12.0,
        "source": "gps",
        "observed_at": moment,
        "reason": "place_enter",
        "place_id": "hospital_main",
    }
    body.update(overrides)
    view, _events = engine.store_fix(NS, "owner", **body)  # type: ignore[arg-type]
    return view


def test_push_rules_keep_the_foreground_thresholds() -> None:
    assert PHONE_MOVE_M == 250
    assert DESKTOP_MOVE_M == 1000
    assert HEARTBEAT_S == 600
    assert HOSPITAL_WINDOW_S == 45 * 60
    assert OTHER_WINDOW_S == 20 * 60
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    base = {"lat": 0.0, "lon": 0.0, "accuracy_m": 30.0, "place_id": None}
    phone_short = {"lat": 0.0, "lon": 0.002, "accuracy_m": 30.0, "place_id": None}
    phone_long = {"lat": 0.0, "lon": 0.003, "accuracy_m": 30.0, "place_id": None}
    desktop_long = {"lat": 0.0, "lon": 0.01, "accuracy_m": 30.0, "place_id": None}
    assert distance_m(0, 0, 0, 0.002) < PHONE_MOVE_M
    assert distance_m(0, 0, 0, 0.003) > PHONE_MOVE_M
    assert distance_m(0, 0, 0, 0.008) < DESKTOP_MOVE_M
    assert distance_m(0, 0, 0, 0.01) > DESKTOP_MOVE_M
    assert should_push(base, phone_short, client="phone", confirmed_place_id=None, now=now, last_push=now) == (False, "")
    pushed, reason = should_push(base, phone_long, client="phone", confirmed_place_id=None, now=now, last_push=now)
    assert pushed and reason == "moved"
    assert should_push(base, phone_long, client="desktop", confirmed_place_id=None, now=now, last_push=now) == (False, "")
    pushed, reason = should_push(base, desktop_long, client="desktop", confirmed_place_id=None, now=now, last_push=now)
    assert pushed and reason == "moved"
    sharper = {"lat": 0.0, "lon": 0.0, "accuracy_m": 10.0, "place_id": None}
    pushed, reason = should_push(base, sharper, client="phone", confirmed_place_id=None, now=now, last_push=now)
    assert pushed and reason == "accuracy"
    same = {"lat": 0.0, "lon": 0.0, "accuracy_m": 15.0, "place_id": None}
    assert should_push(base, same, client="phone", confirmed_place_id=None, now=now, last_push=now) == (False, "")
    assert should_push(base, same, client="phone", confirmed_place_id=None, now=now, last_push=now - timedelta(seconds=599)) == (False, "")
    pushed, reason = should_push(base, same, client="phone", confirmed_place_id=None, now=now, last_push=now - timedelta(seconds=600))
    assert pushed and reason == "heartbeat"
    entered = {"lat": 0.0, "lon": 0.0, "accuracy_m": 30.0, "place_id": "hospital_main"}
    pushed, reason = should_push(base, entered, client="phone", confirmed_place_id="hospital_main", now=now, last_push=now)
    assert pushed and reason == "place_enter"
    assert should_push(base, entered, client="phone", confirmed_place_id=None, now=now, last_push=now) == (False, "")
    left = {"lat": 0.0, "lon": 0.0, "accuracy_m": 30.0, "place_id": None}
    known = {"lat": 0.0, "lon": 0.0, "accuracy_m": 30.0, "place_id": "hospital_main"}
    pushed, reason = should_push(known, left, client="phone", confirmed_place_id="hospital_main", now=now, last_push=now)
    assert pushed and reason == "place_leave"


def test_grant_is_required_and_revoke_stops_stores() -> None:
    engine, _env, clock = _pair()
    with pytest.raises(LocationError) as missing:
        _fix(engine, clock.moment)
    assert missing.value.code == "GRANT_REQUIRED"
    engine.grant(NS, "phone-1", "owner")
    view = _fix(engine, clock.moment)
    assert view["env_profile"] == "passive"
    assert view["place_id"] == "hospital_main"
    engine.revoke(NS, "phone-1", "owner")
    with pytest.raises(LocationError) as revoked:
        _fix(engine, clock.moment + timedelta(minutes=1), reason="heartbeat")
    assert revoked.value.code == "GRANT_REQUIRED"


def test_named_hospital_baseline_tightens_and_a_desktop_fix_does_not() -> None:
    engine, env, clock = _pair()
    engine.seed_baseline(NS, "hospital_main", "hospital")
    engine.seed_baseline(NS, "home_main", "home")
    engine.grant(NS, "phone-1", "owner")
    engine.grant(NS, "desk-1", "owner")
    view = _fix(engine, clock.moment)
    assert view["env_profile"] == "hospital"
    assert env.view(NS)["profile"] == "hospital"
    assert env.view(NS)["confirmation_card"] is None
    clock.moment = clock.moment + timedelta(minutes=5)
    desktop = _fix(
        engine,
        clock.moment,
        device_id="desk-1",
        source="wifi",
        reason="place_enter",
        place_id="home_main",
        lat=46.204401,
        lon=6.143201,
        accuracy_m=1800,
    )
    assert desktop["env_profile"] == "hospital"
    assert env.view(NS)["profile"] == "hospital"
    denied = env.consider_tool(NS, "browser", network="lan")
    assert denied["decision"] == "deny"
    assert denied["rule_id"] == "env-passive-no-lan"
    engine.grant(NS, "phone-2", "owner")
    lone = LocationEngine(MemoryStore(), Engine(load_config(), EnvMemoryStore(), clock), clock)
    lone.seed_baseline(NS, "hospital_main", "hospital")
    lone.grant(NS, "desk-1", "owner")
    held = _fix(lone, clock.moment, device_id="desk-1", source="wifi", place_id="hospital_main")
    assert held["env_profile"] == "passive"


def test_unknown_place_is_not_inferred() -> None:
    engine, env, clock = _pair()
    engine.grant(NS, "phone-1", "owner")
    view = _fix(engine, clock.moment, place_id="guessed_place", reason="place_enter")
    assert engine.store.baseline(NS, "guessed_place") is None
    assert view["env_profile"] == "passive"
    assert env.view(NS)["profile"] == "passive"


def test_stale_hospital_fix_falls_back_to_the_more_restrictive_profile() -> None:
    engine, env, clock = _pair()
    engine.seed_baseline(NS, "hospital_main", "hospital")
    engine.grant(NS, "phone-1", "owner")
    _fix(engine, clock.moment)
    clock.moment = clock.moment + timedelta(minutes=46)
    report, events = engine.assess(NS)
    assert report["stale"] is True
    assert report["fallback"] is True
    assert report["guessed"] is False
    assert report["place_id"] == "hospital_main"
    picked = engine.more_restrictive("hospital", None)
    assert picked == "hospital"
    assert restrictiveness(env.config.profiles["hospital"]) > restrictiveness(None)
    assert report["profile"] == picked
    assert env.view(NS)["profile"] == "hospital"
    stale = [item for item in events if item["type"] == "lar.ctx.location.stale"]
    assert stale
    assert set(stale[0]["data"]) == {"place_id", "staleness_s"}
    assert stale[0]["data"]["staleness_s"] >= HOSPITAL_WINDOW_S
    blob = json.dumps(engine.events)
    assert format(LAT, ".6f") not in blob
    assert format(LON, ".6f") not in blob


def test_stale_home_fix_tightens_to_passive_after_the_override_ends() -> None:
    engine, env, clock = _pair()
    engine.seed_baseline(NS, "home_main", "home")
    engine.grant(NS, "phone-1", "owner")
    env.override(NS, "home", 1, "owner")
    _fix(engine, clock.moment, place_id="home_main")
    assert env.view(NS)["profile"] == "home"
    clock.moment = clock.moment + timedelta(minutes=61)
    report, _events = engine.assess(NS)
    assert report["stale"] is True
    assert report["fallback"] is True
    assert report["guessed"] is False
    assert report["profile"] == engine.more_restrictive("home", None)
    assert report["profile"] == "passive"


def test_confirmed_leave_does_not_loosen_by_itself() -> None:
    engine, env, clock = _pair()
    engine.seed_baseline(NS, "hospital_main", "hospital")
    engine.grant(NS, "phone-1", "owner")
    _fix(engine, clock.moment)
    later = clock.moment + timedelta(hours=2)
    clock.moment = later
    view = _fix(engine, later, reason="place_leave", place_id="hospital_main", lat=47.400001, lon=8.550001)
    assert view["env_profile"] == "hospital"
    assert env.view(NS)["profile"] == "hospital"
    assert engine.store.shift(NS) is None


def test_routes_require_a_grant_and_do_not_offer_a_query() -> None:
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key()})
    engine, _env, clock = _pair()
    engine.seed_baseline(NS, "hospital_main", "hospital")
    app = create_app(verifier=verifier, start_relay=False)
    events: list[dict] = []
    app.state.publish = events.append
    app.state.location_engine = engine
    client = TestClient(app)
    paths = client.app.openapi()["paths"]
    assert "/lar/v1/location" in paths
    assert "get" not in paths["/lar/v1/location"]
    assert not any("query" in path for path in paths)
    assert client.get("/lar/v1/location").status_code in {404, 405}

    def headers() -> dict[str, str]:
        from ulid import ULID

        now = int(time.time())
        payload = {
            "sub": "owner",
            "ns": NS,
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": str(ULID()),
        }
        return {"X-Lar-Identity": sign_token(edge, payload), "X-Lar-NS": NS}

    assert client.post("/lar/v1/location/grant", json={"device_id": "phone-1"}).status_code == 401
    granted = client.post("/lar/v1/location/grant", headers=headers(), json={"device_id": "phone-1"})
    assert granted.status_code == 200
    assert granted.json()["granted"] is True
    body = {
        "device_id": "phone-1",
        "lat": LAT,
        "lon": LON,
        "accuracy_m": 12,
        "source": "gps",
        "observed_at": clock.moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason": "place_enter",
        "place_id": "hospital_main",
    }
    stored = client.post("/lar/v1/location", headers=headers(), json=body)
    assert stored.status_code == 200
    assert stored.json() == {"place_id": "hospital_main", "env_profile": "hospital"}
    assert format(LAT, ".6f") not in stored.text
    assert format(LAT, ".6f") not in json.dumps(events)
    assert events[0]["type"] == "lar.ctx.location.granted"
    location_events = [item for item in events if item["type"].startswith("lar.ctx.location.")]
    for item in location_events:
        assert set(item["data"]) == {"place_id", "staleness_s"}
    revoked = client.delete("/lar/v1/location/grant/phone-1", headers=headers())
    assert revoked.status_code == 204
    again = client.post("/lar/v1/location", headers=headers(), json=body)
    assert again.status_code == 403
    text = (ROOT / "lar-core/location.py").read_text(encoding="utf-8").lower()
    for banned in ("redis", "socket", "mdns", "ssdp", "nmap"):
        assert banned not in text
    app_js = (ROOT / "nginx/html/pwa/app.js").read_text(encoding="utf-8")
    assert "setItem(\"lar-confirmed-place\"" not in app_js
    assert "/lar/v1/location/grant" in app_js
    assert "600000" in app_js
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = [line for line in dockerfile.splitlines() if line.startswith("COPY app.py")][0]
    for name in ("location.py", "envprofile.py", "pwa_push.py"):
        assert name in copied


def test_migration_declares_ns_and_rls_without_a_track() -> None:
    sql = (ROOT / "personal-assistant/lar/migrations/014b_location.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lar.location_state" in sql
    assert "ns text NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "sensitivity" in sql
    assert "location_history" not in sql
    assert "location_track" not in sql
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    import importlib.util

    lint_path = ROOT / "tests/contracts/test_migration_ns_rls.py"
    spec = importlib.util.spec_from_file_location("migration_ns_rls", lint_path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    assert module.lint(sql) == []
    assert module.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55630")
    if chosen in {"55432", "5432", "55442", "55540", "55560"}:
        chosen = "55630"
    if chosen == "55631":
        return ["55631"]
    return [chosen, "55631"]


def _ready(url: str) -> bool:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            import psycopg

            with psycopg.connect(url, connect_timeout=2):
                return True
        except Exception:
            time.sleep(0.4)
    return False


@pytest.fixture(scope="module")
def location_pg():
    if shutil.which("docker") is None:
        pytest.fail("S10.3 location tests need ephemeral Postgres; docker is not available")
    errors: list[str] = []
    for port in _ports():
        container = f"lar-s103-pg-{port}"
        existing = subprocess.run(
            ["docker", "ps", "-a", "--filter", f"name=^{container}$", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if container in existing.stdout.split():
            errors.append(f"{port}: container name taken")
            continue
        started = subprocess.run(
            [
                "docker", "run", "-d", "--rm", "--name", container,
                "-e", "POSTGRES_PASSWORD=lar_s103_test",
                "-e", "POSTGRES_DB=lar",
                "-p", f"127.0.0.1:{port}:5432",
                "postgres:15-alpine",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if started.returncode != 0:
            errors.append(f"{port}: {started.stderr.strip() or 'docker run failed'}")
            continue
        url = f"postgresql://postgres:lar_s103_test@127.0.0.1:{port}/lar"
        if not _ready(url):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
            errors.append(f"{port}: postgres did not become ready")
            continue
        try:
            import psycopg

            mig = ROOT / "personal-assistant/lar/migrations"
            with psycopg.connect(url) as conn:
                for name in ("000_ledger.sql", "001_bus.sql", "001b_namespaces.sql", "014b_location.sql"):
                    conn.execute((mig / name).read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO lar.namespaces (ns, kind, principals) VALUES ('sebastian', 'person', ARRAY['owner'])"
                )
                conn.commit()
            yield url
        finally:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        return
    pytest.fail("ephemeral Postgres did not start: " + "; ".join(errors))


def test_postgres_keeps_one_sensitive_row_and_hides_other_namespaces(location_pg: str) -> None:
    import psycopg

    clock = Clock(datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc))
    env = Engine(load_config(), EnvMemoryStore(), clock)
    engine = LocationEngine(PostgresStore(location_pg), env, clock)
    engine.seed_baseline(NS, "hospital_main", "hospital")
    with pytest.raises(LocationError):
        _fix(engine, clock.moment)
    engine.grant(NS, "phone-1", "owner")
    _fix(engine, clock.moment, lat=47.376901, lon=8.541701)
    _fix(engine, clock.moment + timedelta(minutes=1), lat=47.376902, lon=8.541702, reason="heartbeat")
    engine.revoke(NS, "phone-1", "owner")
    with pytest.raises(LocationError):
        _fix(engine, clock.moment + timedelta(minutes=2), reason="heartbeat")
    with psycopg.connect(location_pg) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'lar' AND tablename LIKE 'location%'"
            ).fetchall()
        }
        assert "location_history" not in tables
        assert "location_tracks" not in tables
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'sebastian', true)")
            count, lat, sensitivity = conn.execute(
                "SELECT count(*), max(lat), max(sensitivity) FROM lar.location_state"
            ).fetchone()
        assert count == 1
        assert math.isclose(float(lat), 47.376902)
        assert sensitivity == "sensitive"
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden = conn.execute("SELECT count(*) FROM lar.location_state").fetchone()[0]
        assert hidden == 0
        blob = json.dumps(engine.events)
        assert "47.376902" not in blob
        assert "47.376901" not in blob
