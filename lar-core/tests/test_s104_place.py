"""S10.4 location context. Ephemeral Postgres on 55830. Not the live database."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ["LAR_SCHEDULER_DISABLE"] = "1"

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from circadian import circ
from identity import IdentityVerifier, sign_token
from interrupt import in_quiet_hours, interrupt_cost
from place import MemoryStore, PlaceEngine, PlaceError, PostgresStore

ROOT = Path(__file__).resolve().parents[2]
NS = "sebastian"
PORT = "55830"
ZURICH = ZoneInfo("Europe/Zurich")
MORNING = datetime(2026, 12, 7, 10, 0, tzinfo=ZURICH)
NIGHT = datetime(2026, 12, 7, 23, 0, tzinfo=ZURICH)
TRAVEL = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
OFFICE = (47.3769, 8.5417)
HOME = (47.4001, 8.5002)
HOSPITAL = (47.3812, 8.5523)
GYM = (46.9480, 7.4474)
OFFICE_LABEL = "North wing desk"
HOSPITAL_LABEL = "Ward twelve east"
ITEMS = [
    {"id": "f1", "lane": "family", "S": 0.95, "urgency": 0.4},
    {"id": "w1", "lane": "work", "S": 0.5, "urgency": 0.2},
    {"id": "p1", "lane": "personal", "S": 0.91, "urgency": 0.3},
]


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _ids(ordered: list[dict]) -> list[str]:
    return [item["id"] for item in ordered]


def _engine(moment: datetime | None = None) -> tuple[PlaceEngine, Clock]:
    clock = Clock(moment or MORNING)
    return PlaceEngine(MemoryStore(), clock), clock


def _visit(engine: PlaceEngine, kind: str, point: tuple[float, float], source: str = "dwell", label: str | None = None, tz: str = "Europe/Zurich"):
    end = engine.now()
    _ctx, events, meta = engine.record_visit(
        NS,
        kind=kind,
        lat=point[0],
        lon=point[1],
        started_at=end - timedelta(minutes=50),
        ended_at=end,
        source=source,
        label=label,
        tz=tz,
        principal="owner",
    )
    return events, meta


def _infer(engine: PlaceEngine, kind: str, point: tuple[float, float], label: str | None = None, tz: str = "Europe/Zurich", calendar: int = 0):
    events = []
    meta = {"place_id": None, "status": None}
    for index in range(4):
        source = "calendar" if index < calendar else "dwell"
        found, meta = _visit(engine, kind, point, source=source, label=label, tz=tz)
        events.extend(found)
    return events, meta


def _confirm(engine: PlaceEngine, place_id: str):
    return engine.confirm(NS, place_id, iss="edge", act=None, principal="owner")


def _enter(engine: PlaceEngine, place_id: str):
    return engine.presence(NS, place_id=place_id, inside=True, observed_at=engine.now(), principal="owner")


def _token(private: Ed25519PrivateKey, iss: str = "edge", act: dict | None = None, sub: str | None = None) -> str:
    from ulid import ULID

    now = int(time.time())
    payload = {
        "sub": sub or ("owner" if iss == "edge" else iss),
        "ns": NS,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": str(ULID()),
    }
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def test_place_term_uses_the_place_zone_only_while_location_is_on():
    assert circ(TRAVEL) == 1.0
    assert circ(TRAVEL, tz="America/Los_Angeles") == 0.2
    assert interrupt_cost(0.1, TRAVEL) == 1.0
    assert interrupt_cost(0.1, TRAVEL, tz="America/Los_Angeles") == 1.0
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind="home", lane="personal") == pytest.approx(0.2)
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind="office", lane="personal") == pytest.approx(0.3)
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind="office", lane="work") == pytest.approx(0.2)
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind="hospital", lane="personal") == pytest.approx(0.8)
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind="gym") == pytest.approx(0.4)
    assert interrupt_cost(0.1, MORNING, location_on=True, place_kind=None) == pytest.approx(0.4)
    home = interrupt_cost(
        0.1,
        TRAVEL,
        location_on=True,
        tz="America/Los_Angeles",
        place_kind="home",
        lane="family",
    )
    assert home == pytest.approx(0.2)
    assert in_quiet_hours(NIGHT) is True
    assert in_quiet_hours(MORNING) is False


def test_office_home_and_hospital_change_order_only_after_confirmation():
    engine, clock = _engine(MORNING)
    short_end = MORNING
    _ctx, _events, short = engine.record_visit(
        NS,
        kind="office",
        lat=OFFICE[0],
        lon=OFFICE[1],
        started_at=short_end - timedelta(minutes=45),
        ended_at=short_end,
        source="dwell",
        label=OFFICE_LABEL,
        tz="Europe/Zurich",
        principal="owner",
    )
    assert short["counted"] is False
    for _ in range(3):
        _events, meta = _visit(engine, "office", OFFICE, label=OFFICE_LABEL)
        assert meta["status"] is None
    assert engine.context(NS)["confirmation_cards"] == []
    assert engine.context(NS)["time_only"] is True
    events, meta = _infer(engine, "office", OFFICE, label=OFFICE_LABEL)
    assert meta["status"] == "inferred"
    assert len(events) == 1
    assert events[0]["type"] == "lar.ctx.place.inferred"
    card = engine.context(NS)["confirmation_cards"][0]
    assert card["state"] == "needs_you"
    assert card["label"] == OFFICE_LABEL
    assert _ids(engine.arrange(NS, ITEMS)) == ["f1", "w1", "p1"]
    with pytest.raises(PlaceError) as early:
        engine.presence(NS, place_id=meta["place_id"], inside=True, observed_at=MORNING, principal="owner")
    assert early.value.code == "PLACE_UNCONFIRMED"
    with pytest.raises(PlaceError):
        engine.confirm(NS, meta["place_id"], iss="svc:lar_core", act={"scope": "turn"}, principal="owner")
    with pytest.raises(PlaceError):
        engine.confirm(NS, meta["place_id"], iss="edge", act={"scope": "turn"}, principal="owner")
    assert engine.store.place(NS, meta["place_id"]).status == "inferred"
    _confirm(engine, meta["place_id"])
    assert engine.context(NS)["time_only"] is True
    _enter(engine, meta["place_id"])
    office = engine.arrange(NS, ITEMS)
    assert _ids(office) == ["w1", "f1", "p1"]
    by_id = {item["id"]: item for item in office}
    assert by_id["w1"]["delivery"] == "queue"
    assert by_id["p1"]["delivery"] == "evening_digest"
    assert by_id["f1"]["delivery"] == "evening_digest"
    assert by_id["p1"]["digest_at"].startswith("2026-12-07T18:00:00")
    assert by_id["p1"]["interrupt_cost"] == pytest.approx(0.3)
    assert by_id["w1"]["interrupt_cost"] == pytest.approx(0.2)
    assert by_id["w1"]["threshold"] == pytest.approx(0.55)
    ctx = engine.context(NS, rhythm_band="high_focus", attention="focused-on-task")
    assert ctx["place_kind"] == "office"
    assert ctx["env_profile"] == "work"
    assert ctx["local_time"] == "10:00"
    assert ctx["circadian_phase"] == "other"
    assert ctx["rhythm_band"] == "high_focus"
    assert ctx["attention"] == "focused-on-task"
    assert ctx["register_hint"] is None
    assert ctx["time_only"] is False

    home_events, home = _infer(engine, "home", HOME, calendar=2)
    assert home["status"] == "inferred"
    assert len(home_events) == 1
    _confirm(engine, home["place_id"])
    clock.moment = NIGHT
    _enter(engine, home["place_id"])
    night = engine.arrange(NS, ITEMS, now=NIGHT)
    assert _ids(night) == ["f1", "p1", "w1"]
    night_by = {item["id"]: item for item in night}
    assert night_by["w1"]["delivery"] == "quiet_hours"
    assert night_by["f1"]["delivery"] == "queue"
    assert night_by["p1"]["delivery"] == "queue"
    assert night_by["f1"]["interrupt_cost"] == pytest.approx(1.0)
    breakthrough = [dict(item) for item in ITEMS]
    breakthrough[1] = {"id": "w1", "lane": "work", "S": 0.9, "urgency": 0.95}
    allowed = engine.arrange(NS, breakthrough, now=NIGHT)
    assert {item["id"]: item["delivery"] for item in allowed}["w1"] == "queue"
    assert _ids(allowed) == ["f1", "p1", "w1"]

    hospital_events, hospital = _infer(engine, "hospital", HOSPITAL, label=HOSPITAL_LABEL)
    assert hospital_events[0]["type"] == "lar.ctx.place.inferred"
    _confirm(engine, hospital["place_id"])
    _enter(engine, hospital["place_id"])
    held = engine.arrange(NS, ITEMS, now=NIGHT)
    assert _ids(held) == ["f1", "w1", "p1"]
    held_by = {item["id"]: item for item in held}
    assert held_by["f1"]["threshold"] == pytest.approx(0.9)
    assert held_by["f1"]["delivery"] == "queue"
    assert held_by["p1"]["delivery"] == "queue"
    assert held_by["w1"]["delivery"] == "held"
    assert held_by["w1"]["interrupt_cost"] == pytest.approx(1.6)
    ward = engine.context(NS)
    assert ward["place_kind"] == "hospital"
    assert ward["env_profile"] == "hospital"
    assert ward["register_hint"] == "terse"
    assert ward["purpose_delta"]["brevity"] == pytest.approx(0.4)
    assert ward["purpose_delta"]["directness"] == pytest.approx(0.2)
    assert ward["purpose_delta"]["formality"] == pytest.approx(0.0)
    assert ward["threshold"] == pytest.approx(0.9)

    switched, _events = engine.set_enabled(NS, False)
    assert switched["location_enabled"] is False
    assert switched["time_only"] is True
    assert switched["place"] is None
    assert switched["register_hint"] is None
    assert switched["threshold"] == pytest.approx(0.55)
    assert _ids(engine.arrange(NS, ITEMS, now=NIGHT)) == ["f1", "w1", "p1"]
    assert engine.arrange(NS, ITEMS, now=NIGHT)[0]["delivery"] == "time_only"
    restored, _events = engine.set_enabled(NS, True)
    assert restored["time_only"] is False
    assert restored["place_kind"] == "hospital"

    gym_engine, _gym_clock = _engine(MORNING)
    _gym_events, gym_meta = _infer(gym_engine, "gym", GYM)
    assert gym_engine.context(NS)["time_only"] is True
    _confirm(gym_engine, gym_meta["place_id"])
    _enter(gym_engine, gym_meta["place_id"])
    gym_order = gym_engine.arrange(NS, ITEMS)
    assert _ids(gym_order) == ["f1", "w1", "p1"]
    assert gym_order[0]["interrupt_cost"] == pytest.approx(0.4)
    assert gym_engine.context(NS)["place_kind"] == "gym"


def test_events_carry_only_place_id_kind_staleness_and_status():
    engine, _clock = _engine(MORNING)
    events, meta = _infer(engine, "office", OFFICE, label=OFFICE_LABEL)
    _ctx, confirmed = _confirm(engine, meta["place_id"])
    events.extend(confirmed)
    _ctx, entered = _enter(engine, meta["place_id"])
    events.extend(entered)
    _ctx, left = engine.presence(NS, place_id=meta["place_id"], inside=False, observed_at=MORNING, principal="owner")
    events.extend(left)
    assert [item["type"] for item in events] == [
        "lar.ctx.place.inferred",
        "lar.ctx.place.confirmed",
        "lar.ctx.place.entered",
        "lar.ctx.place.left",
    ]
    blob = json.dumps(events)
    assert OFFICE_LABEL not in blob
    assert format(OFFICE[0], ".6f") not in blob
    assert format(OFFICE[1], ".6f") not in blob
    assert "ssid" not in blob
    for item in events:
        assert item["namespace"] == NS
        assert set(item["data"]) == {"place_id", "kind", "staleness", "status"}
        assert item["data"]["kind"] == "office"
        assert item["data"]["status"] in {"inferred", "confirmed", "entered", "left"}
        assert isinstance(item["data"]["staleness"], int)
    source = (ROOT / "lar-core/place.py").read_text(encoding="utf-8")
    assert "import redis" not in source
    assert "Redis(" not in source
    for banned in ("pwa_push", "start_run", "import requests", "import socket", "ntfy"):
        assert banned not in source


def test_routes_require_a_direct_edge_token_and_act_never_confirms():
    edge = Ed25519PrivateKey.generate()
    service = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "svc:lar_core": service.public_key()})
    engine, _clock = _engine(MORNING)
    _events, meta = _infer(engine, "school", (47.37, 8.55))
    place_id = meta["place_id"]
    app = create_app(verifier=verifier, start_relay=False)
    published: list[dict] = []
    app.state.publish = published.append
    app.state.place_engine = engine
    client = TestClient(app)
    path = f"/lar/v1/place/{place_id}/confirm"
    assert client.post(path).status_code == 401
    acted = _token(edge, act={"scope": "turn", "sub": "owner", "origin_iss": "edge", "origin_jti": "abc", "exp": 30})
    denied = client.post(path, headers={"X-Lar-Identity": acted, "X-Lar-NS": NS})
    assert denied.status_code in {401, 403}
    relay = _token(
        service,
        iss="svc:lar_core",
        sub="svc:lar_core",
        act={"scope": "turn", "sub": "owner", "origin_iss": "edge", "origin_jti": "abc", "exp": 30},
    )
    relayed = client.post(path, headers={"X-Lar-Identity": relay, "X-Lar-NS": NS})
    assert relayed.status_code == 403
    assert engine.store.place(NS, place_id).status == "inferred"
    queued = client.post(
        "/lar/v1/place/queue",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={"items": ITEMS},
    )
    assert queued.status_code == 200
    assert queued.json()["time_only"] is True
    assert [item["id"] for item in queued.json()["items"]] == ["f1", "w1", "p1"]
    early = client.post(
        "/lar/v1/place/presence",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={"place_id": place_id, "inside": True, "observed_at": "2026-12-07T09:00:00Z"},
    )
    assert early.status_code == 409
    ssid = client.post(
        "/lar/v1/place/visits",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={
            "kind": "school",
            "lat": 47.37,
            "lon": 8.55,
            "started_at": "2026-12-07T08:00:00Z",
            "ended_at": "2026-12-07T09:00:00Z",
            "source": "dwell",
            "ssid": "guest",
        },
    )
    assert ssid.status_code == 400
    confirmed = client.post(path, headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["place_kind"] is None
    assert engine.store.place(NS, place_id).status == "confirmed"
    assert published
    assert all(item["type"].startswith("lar.ctx.place.") for item in published)
    assert "guest" not in json.dumps(published)
    visible = client.get("/lar/v1/place/context", headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS})
    assert visible.status_code == 200
    assert visible.json()["time_only"] is True
    off = client.post(
        "/lar/v1/place/context",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={"enabled": False},
    )
    assert off.status_code == 200
    assert off.json()["location_enabled"] is False
    assert off.json()["time_only"] is True


def test_slice_files_keep_later_slices_absent_and_pass_the_ns_lint():
    copied = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    body = copied.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    assert "place.py" in body
    for name in ("location.py", "envprofile.py", "circadian.py", "interrupt.py", "route_policy.py", "lang.py"):
        assert name in body
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    assert (ROOT / "lar-core" / "attention.py").is_file()
    assert not (ROOT / "lar-core" / "road.py").exists()
    sql = (migrations / "014c_places.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lar.places" in sql
    assert sql.count("ns text NOT NULL") == 3
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 3
    assert sql.count("lar.ns_visible(ns)") == 3
    assert "CREATE TABLE lar.namespaces" not in sql
    down = (migrations / "014c_places.down.sql").read_text(encoding="utf-8")
    assert "DROP TABLE IF EXISTS lar.places" in down
    spec = importlib.util.spec_from_file_location("ns_rls_s104", ROOT / "tests/contracts/test_migration_ns_rls.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.lint(sql) == []
    assert module.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    shell = (ROOT / "nginx/html/pwa/index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "nginx/html/pwa/app.js").read_text(encoding="utf-8")
    dashboard = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    assert 'id="lar-place-context"' in shell
    assert "/lar/v1/place/context" in app_js
    assert "setItem(\"lar-confirmed-place\"" not in app_js
    assert app_js.count("navigator.geolocation.watchPosition") == 1
    region = dashboard.split("<!-- >>> lar:S10 -->", 1)[1].split("<!-- <<< lar:S10 -->", 1)[0]
    assert 'id="lar-place-context"' in region
    assert 'id="lar-install"' in region
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s10_place.py"' in allow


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
def place_pg():
    assert PORT == "55830"
    assert PORT not in {"55442", "5432", "55432"}
    if shutil.which("docker") is None:
        pytest.fail("S10.4 place tests need ephemeral Postgres; docker is not available")
    container = f"lar-s104-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s104_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(started.stderr.strip() or "docker run failed")
    url = f"postgresql://postgres:lar_s104_test@127.0.0.1:{PORT}/lar"
    try:
        if not _ready(url):
            pytest.fail("ephemeral Postgres did not become ready")
        import psycopg

        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in ("000_ledger.sql", "001_bus.sql", "001b_namespaces.sql", "014c_places.sql"):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO lar.namespaces (ns, kind, principals) VALUES ('sebastian', 'person', ARRAY['owner'])"
            )
            conn.execute(
                "INSERT INTO lar.namespaces (ns, kind, principals) VALUES ('other', 'person', ARRAY['other'])"
            )
            conn.commit()
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


def test_postgres_hides_places_from_other_namespaces(place_pg: str):
    import psycopg

    engine = PlaceEngine(PostgresStore(place_pg), Clock(MORNING))
    _events, meta = _infer(engine, "office", OFFICE, label=OFFICE_LABEL)
    _confirm(engine, meta["place_id"])
    with psycopg.connect(place_pg) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden_places = conn.execute("SELECT count(*) FROM lar.places").fetchone()[0]
            hidden_visits = conn.execute("SELECT count(*) FROM lar.place_visits").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'sebastian', true)")
            visible = conn.execute("SELECT count(*) FROM lar.places").fetchone()[0]
            label = conn.execute("SELECT label FROM lar.places").fetchone()[0]
        columns = {
            row[0]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'lar' AND table_name = 'schema_migrations'
                """
            )
        }
    assert hidden_places == 0
    assert hidden_visits == 0
    assert visible == 1
    assert label == OFFICE_LABEL
    assert "ns" not in columns
    assert "55442" not in place_pg
    assert PORT in place_pg
