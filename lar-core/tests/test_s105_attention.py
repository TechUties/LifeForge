"""S10.5 interruptibility. Ephemeral Postgres on 55870. Not the live database."""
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
from jsonschema import Draft202012Validator

from app import create_app
from attention import Attention, decide, interrupt_floor, summary_line
from attention_queue import AttentionQueue
from identity import IdentityVerifier, sign_token
from loadshed import REQUIRED_NEVER, LoadShed, load_policy
from place import HOSPITAL_THRESHOLD, MemoryStore, PlaceEngine
from interrupt import PUSH_AT

ROOT = Path(__file__).resolve().parents[2]
NS = "sebastian"
PORT = "55870"
ZURICH = ZoneInfo("Europe/Zurich")
DAY = datetime(2026, 12, 7, tzinfo=ZURICH)
SECRET = "ward twelve diagnosis"
SCHEMA = json.loads((ROOT / "personal-assistant/lar/schemas/attention.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _at(hour: int, minute: int = 0) -> datetime:
    return DAY.replace(hour=hour, minute=minute)


def _engine(moment: datetime | None = None) -> tuple[Attention, Clock]:
    clock = Clock(moment or _at(10, 0))
    return Attention(clock=clock), clock


def _check(payload: dict) -> None:
    errors = sorted(VALIDATOR.iter_errors(payload), key=lambda item: list(item.path))
    assert errors == [], [item.message for item in errors]
    assert payload["state"] != "asleep"
    assert "reason" not in payload
    assert "lat" not in json.dumps(payload)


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


def test_queue_interface_stays_idle_until_an_override():
    clock = Clock(datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc))
    queue = AttentionQueue(clock=clock)
    assert queue.state(NS)["state"] == "idle"
    assert queue.state(NS)["source"] == "inferred"
    assert queue.state(NS)["override"]["active"] is False
    _check(queue.state(NS))
    item = queue.enqueue(NS, {"card_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "kind": "notice"}, None)
    assert item
    assert queue.state(NS)["queue_len"] == 1
    assert queue.release(NS) == 1
    assert queue.state(NS)["queue_len"] == 0
    queue.set_override(NS, "in-deep-work", set_by="owner")
    current = queue.state(NS)
    assert current["state"] == "in-deep-work"
    assert current["source"] == "manual"
    assert current["override"]["active"] is True
    with pytest.raises(ValueError):
        queue.set_override(NS, "idle")
    with pytest.raises(ValueError):
        queue.enqueue(NS, {"text": "a note"})


@pytest.mark.parametrize(
    ("signals", "state", "reason"),
    [
        ({"needs_you_open": True, "owner_active_at": _at(10, 0)}, "awaiting-user", "needs_you card open"),
        ({"calendar_focus": True}, "in-deep-work", "calendar focus block"),
        ({"deep_work_session": True}, "in-deep-work", "owner-started deep-work session"),
        ({"focus_score": 0.15, "deep_work_job_open": True}, "in-deep-work", "high_focus plus deep-work job"),
        (
            {"thread_id": "thread-1", "thread_since": _at(9, 50), "owner_active_at": _at(10, 0)},
            "focused-on-task",
            "one thread over 5 minutes",
        ),
        (
            {"place_confirmed": True, "place_kind": "office", "active_task": True, "owner_active_at": _at(10, 0)},
            "focused-on-task",
            "office with an active task",
        ),
        ({"owner_active_at": _at(9, 49)}, "idle", "no activity for 10 minutes"),
        ({"session_ended": True, "owner_active_at": _at(10, 0)}, "idle", "session ended"),
    ],
)
def test_transition_table(signals: dict, state: str, reason: str):
    engine, _clock = _engine(_at(10, 0))
    view = engine.note(NS, **signals)
    _check(view)
    assert view["state"] == state
    assert view["source"] == "inferred"
    assert view["state"] != "asleep"
    sentence = f"attention changed: idle → {state} ({reason})"
    if state == "idle" and reason == "no activity for 10 minutes":
        assert engine.activity == []
    else:
        assert engine.activity[-1]["sentence"] == sentence
        assert engine.activity[-1]["kind"] == sentence
        assert reason not in json.dumps(engine.events[-1]["data"])
        assert set(engine.events[-1]["data"]) <= {
            "state",
            "prior_state",
            "source",
            "reason_code",
            "since",
            "notice_id",
            "disposition",
        }
        assert engine.events[-1]["data"]["state"] == state


def test_rules_keep_priority_and_boundaries():
    moment = _at(10, 0)
    both = decide(NS, moment, {"needs_you_open": True, "owner_active_at": moment, "calendar_focus": True}, None)
    assert both["state"] == "awaiting-user"
    deep = decide(
        NS,
        moment,
        {"calendar_focus": True, "place_confirmed": True, "place_kind": "office", "active_task": True, "owner_active_at": moment},
        None,
    )
    assert deep["state"] == "in-deep-work"
    office = decide(NS, moment, {"place_confirmed": True, "place_kind": "office", "owner_active_at": moment}, None)
    assert office["state"] == "idle"
    exact = decide(
        NS,
        moment,
        {"thread_id": "thread-1", "thread_since": moment - timedelta(minutes=5), "owner_active_at": moment},
        None,
    )
    assert exact["state"] == "idle"
    over = decide(
        NS,
        moment,
        {"thread_id": "thread-1", "thread_since": moment - timedelta(minutes=5, seconds=1), "owner_active_at": moment},
        None,
    )
    assert over["state"] == "focused-on-task"
    edge = decide(NS, moment, {"needs_you_open": True, "owner_active_at": moment - timedelta(minutes=2)}, None)
    assert edge["state"] == "awaiting-user"
    late = decide(NS, moment, {"needs_you_open": True, "owner_active_at": moment - timedelta(minutes=2, seconds=1)}, None)
    assert late["state"] == "idle"
    steady = decide(NS, moment, {"focus_score": 0.149, "deep_work_job_open": True, "owner_active_at": moment}, {"state": "idle", "source": "inferred", "since": moment})
    assert steady["state"] == "idle"
    assert steady["band"] != "high_focus"


def test_override_wins_until_it_expires_and_sleep_is_not_a_state():
    engine, clock = _engine(_at(10, 0))
    engine.note(NS, calendar_focus=True)
    held = engine.override(NS, "idle", 20, set_by="owner")
    assert held["state"] == "idle"
    assert held["source"] == "manual"
    assert held["override"]["active"] is True
    _check(held)
    assert engine.activity[-1]["sentence"] == "attention changed: in-deep-work → idle (manual override)"
    still = engine.note(NS, calendar_focus=True, owner_active_at=_at(10, 5))
    assert still["source"] == "manual"
    assert still["state"] == "idle"
    clock.moment = _at(10, 21)
    resumed = engine.note(NS, calendar_focus=True)
    assert resumed["state"] == "in-deep-work"
    assert resumed["source"] == "inferred"
    assert any("override expired" in row["sentence"] for row in engine.activity)

    night, night_clock = _engine(_at(23, 0))
    view = night.note(NS)
    assert view["state"] == "idle"
    assert "asleep" not in json.dumps([item["data"] for item in night.events])
    assert night.routing_quiet(NS) is True
    assert any(row["sentence"] == "attention routing: quiet (circadian sleep)" for row in night.activity)
    queued = night.interrupt(NS, {"kind": "notice", "line": "Night mail", "sensitivity": "personal", "S": 0.99})
    assert queued["disposition"] == "queue"
    assert night.pushes == []
    night_clock.moment = _at(23, 10)
    night.override(NS, "idle", 30, set_by="owner")
    awake = night.interrupt(NS, {"kind": "notice", "line": "Owner is idle", "sensitivity": "personal", "S": 0.4})
    assert awake["disposition"] == "push"
    assert night.routing_quiet(NS) is False


def test_external_interruptions_follow_the_state():
    assert interrupt_floor(None) == max(0.75, float(PUSH_AT))
    assert interrupt_floor("hospital") == max(0.75, float(PUSH_AT), float(HOSPITAL_THRESHOLD))
    engine, _clock = _engine(_at(10, 0))
    engine.note(NS, calendar_focus=True)
    dissent = engine.interrupt(NS, {"kind": "dissent", "line": "A dissent", "sensitivity": "personal", "S": 0.99})
    assert dissent["disposition"] == "queue"
    hard = engine.interrupt(NS, {"kind": "deadline_hard", "line": "Ship the draft", "sensitivity": "personal", "S": 0.1})
    assert hard["disposition"] == "interrupt"
    assert hard["payload"]["body"] != "Ship the draft"
    lines = engine.open_lines(NS)["items"]
    assert [item["line"] for item in lines] == ["A dissent"]
    assert SECRET not in json.dumps(engine.events)

    focused, _clock = _engine(_at(11, 0))
    focused.note(
        NS,
        thread_id="thread-1",
        thread_since=_at(10, 0),
        owner_active_at=_at(11, 0),
        place_confirmed=True,
        place_kind="office",
        active_task=True,
        active_task_id="task-1",
    )
    assert focused.public_state(NS)["state"] == "focused-on-task"
    low = focused.interrupt(NS, {"kind": "notice", "line": "Unrelated", "sensitivity": "personal", "S": 0.74})
    high = focused.interrupt(NS, {"kind": "notice", "line": "Worth it", "sensitivity": "personal", "S": 0.75})
    related = focused.interrupt(NS, {"kind": "notice", "line": "Same task", "sensitivity": "personal", "S": 0.1, "task_id": "task-1"})
    assert low["disposition"] == "queue"
    assert high["disposition"] == "interrupt"
    assert related["disposition"] == "interrupt"

    hospital, _clock = _engine(_at(11, 0))
    hospital.note(
        NS,
        thread_id="thread-1",
        thread_since=_at(10, 0),
        owner_active_at=_at(11, 0),
        place_confirmed=True,
        place_kind="hospital",
        active_task=True,
    )
    assert hospital.public_state(NS)["state"] == "focused-on-task"
    below = hospital.interrupt(NS, {"kind": "notice", "line": "Ward update", "sensitivity": "personal", "S": 0.89})
    above = hospital.interrupt(NS, {"kind": "notice", "line": "Ward page", "sensitivity": "personal", "S": 0.9})
    assert below["disposition"] == "queue"
    assert above["disposition"] == "interrupt"
    assert below["floor"] == float(HOSPITAL_THRESHOLD)

    waiting, _clock = _engine(_at(12, 0))
    waiting.note(NS, needs_you_open=True, needs_you_card_id="card-1", owner_active_at=_at(12, 0))
    bundled = waiting.interrupt(NS, {"kind": "notice", "line": "With the card", "sensitivity": "personal", "S": 0.99})
    assert bundled["disposition"] == "bundle"
    assert waiting.pushes == []

    idle, _clock = _engine(_at(18, 0))
    idle.note(NS, session_ended=True, owner_active_at=_at(18, 0))
    hidden = idle.interrupt(NS, {"kind": "notice", "line": SECRET, "sensitivity": "secret", "S": 0.2})
    assert hidden["disposition"] == "push"
    assert hidden["line"] == "Lar needs you"
    blob = json.dumps(idle.pushes) + json.dumps(idle.events) + json.dumps(idle.open_lines(NS))
    assert SECRET not in blob
    assert summary_line({"sensitivity": "sensitive", "line": SECRET}) == "Lar needs you"
    assert "Lar needs you" == hidden["payload"]["body"] or SECRET not in hidden["payload"]["body"]


def test_location_does_not_trigger_an_outward_action():
    clock = Clock(_at(10, 0))
    place = PlaceEngine(MemoryStore(), clock)
    point = (47.3769, 8.5417)
    meta = {"place_id": None}
    for _index in range(4):
        _view, _events, meta = place.record_visit(
            NS,
            kind="office",
            lat=point[0],
            lon=point[1],
            started_at=clock.moment - timedelta(minutes=50),
            ended_at=clock.moment,
            source="dwell",
            label="North wing desk",
            tz="Europe/Zurich",
            principal="owner",
        )
    place.confirm(NS, meta["place_id"], iss="edge", act=None, principal="owner")
    place.presence(NS, place_id=meta["place_id"], inside=True, observed_at=clock.moment, principal="owner")
    engine = Attention(clock=clock, place_engine=place)
    alone = engine.note(NS, owner_active_at=clock.moment)
    assert alone["state"] != "focused-on-task"
    assert engine.pushes == []
    with_task = engine.note(NS, owner_active_at=clock.moment, active_task=True)
    assert with_task["state"] == "focused-on-task"
    assert engine.pushes == []
    assert "North wing desk" not in json.dumps(engine.events)
    assert "47.3769" not in json.dumps(engine.events)


def test_day_long_fixture():
    clock = Clock(_at(2, 0))
    engine = Attention(clock=clock)
    night = engine.note(NS)
    assert night["state"] == "idle"
    assert engine.routing_quiet(NS) is True
    held = engine.interrupt(NS, {"kind": "notice", "line": "Overnight mail", "sensitivity": "personal", "S": 0.95})
    assert held["disposition"] == "queue"
    assert engine.pushes == []

    clock.moment = _at(10, 0)
    morning = engine.note(
        NS,
        owner_active_at=_at(10, 0),
        place_confirmed=True,
        place_kind="office",
        active_task=True,
        active_task_id="task-1",
    )
    assert morning["state"] == "focused-on-task"
    assert engine.routing_quiet(NS) is False
    assert engine.open_lines(NS)["items"] == []

    clock.moment = _at(11, 0)
    deep = engine.note(
        NS,
        owner_active_at=_at(11, 0),
        calendar_focus=True,
        place_confirmed=True,
        place_kind="office",
        active_task=True,
        thread_id="thread-1",
        thread_since=_at(9, 50),
    )
    assert deep["state"] == "in-deep-work"
    mail = engine.interrupt(NS, {"kind": "notice", "line": "Mail from the registrar", "sensitivity": "personal", "S": 0.8})
    assert mail["disposition"] == "queue"
    assert engine.open_lines(NS)["items"][-1]["line"] == "Mail from the registrar"
    page = engine.interrupt(NS, {"kind": "deadline_hard", "line": "Hard deadline", "sensitivity": "personal", "S": 0.2})
    assert page["disposition"] == "interrupt"

    clock.moment = _at(12, 0)
    task = engine.note(
        NS,
        owner_active_at=_at(12, 0),
        place_confirmed=True,
        place_kind="office",
        active_task=True,
        thread_id="thread-1",
        thread_since=_at(9, 50),
    )
    assert task["state"] == "focused-on-task"
    assert engine.interrupt(NS, {"kind": "notice", "line": "Low", "sensitivity": "personal", "S": 0.74})["disposition"] == "queue"
    assert engine.interrupt(NS, {"kind": "notice", "line": "High", "sensitivity": "personal", "S": 0.75})["disposition"] == "interrupt"
    assert engine.interrupt(NS, {"kind": "notice", "line": "Related", "sensitivity": "personal", "S": 0.2, "related": True})["disposition"] == "interrupt"

    clock.moment = _at(13, 0)
    waiting = engine.note(NS, needs_you_open=True, needs_you_card_id="card-1", owner_active_at=_at(12, 59))
    assert waiting["state"] == "awaiting-user"
    assert engine.interrupt(NS, {"kind": "notice", "line": "Bundle me", "sensitivity": "personal", "S": 0.99})["disposition"] == "bundle"

    clock.moment = _at(15, 0)
    rhythm = engine.note(NS, owner_active_at=_at(15, 0), focus_score=0.2, deep_work_job_open=True)
    assert rhythm["state"] == "in-deep-work"
    assert rhythm["reason_code"] == "high_focus_job"

    clock.moment = _at(17, 0)
    ended = engine.note(NS, session_ended=True, owner_active_at=_at(16, 58))
    assert ended["state"] == "idle"
    assert engine.routing_quiet(NS) is False
    surfaced = engine.interrupt(NS, {"kind": "notice", "line": SECRET, "sensitivity": "secret", "S": 0.99})
    assert surfaced["disposition"] == "push"
    leaked = json.dumps(engine.pushes) + json.dumps(engine.events) + json.dumps(engine.open_lines(NS))
    assert SECRET not in leaked

    clock.moment = _at(21, 30)
    wind = engine.note(NS)
    assert wind["state"] == "idle"
    assert engine.routing_quiet(NS) is False
    assert engine.interrupt(NS, {"kind": "notice", "line": "Evening", "sensitivity": "personal", "S": 0.4})["disposition"] == "push"

    clock.moment = _at(23, 0)
    asleep = engine.note(NS)
    assert asleep["state"] == "idle"
    assert engine.routing_quiet(NS) is True
    assert engine.interrupt(NS, {"kind": "notice", "line": "Late ping", "sensitivity": "personal", "S": 0.99})["disposition"] == "queue"
    text = "\n".join(row["sentence"] for row in engine.activity)
    assert "attention changed: idle → focused-on-task (office with an active task)" in text
    assert "attention changed: focused-on-task → in-deep-work (calendar focus block)" in text
    assert "attention changed: focused-on-task → awaiting-user (needs_you card open)" in text
    assert "attention changed: awaiting-user → in-deep-work (high_focus plus deep-work job)" in text
    assert "attention changed: in-deep-work → idle (session ended)" in text
    assert "attention routing: quiet (circadian sleep)" in text
    assert "asleep" not in json.dumps([item["data"]["state"] for item in engine.events])


def test_routes_require_edge_for_override_and_act_never_confirms():
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    clock = Clock(_at(10, 0))
    engine = Attention(clock=clock)
    app = create_app(verifier=verifier, start_relay=False)
    app.state.attention = engine
    client = TestClient(app)
    assert client.get("/lar/v1/attention").status_code == 401
    def headers() -> dict[str, str]:
        return {"X-Lar-Identity": _token(edge), "X-Lar-NS": NS}

    current = client.get("/lar/v1/attention", headers=headers())
    assert current.status_code == 200, current.text
    _check(current.json())
    assert current.json()["state"] == "idle"
    stream = client.get("/lar/v1/attention/stream", headers=headers())
    assert stream.status_code == 200
    assert "event: attention" in stream.text
    assert "idle" in stream.text
    acted = _token(edge, act={"scope": "turn", "sub": "owner", "origin_iss": "edge", "origin_jti": "abc", "exp": 30})
    denied = client.put(
        "/lar/v1/attention/override",
        headers={"X-Lar-Identity": acted, "X-Lar-NS": NS},
        json={"state": "in-deep-work", "ttl_min": 15},
    )
    assert denied.status_code in {401, 403}
    foreign = client.put(
        "/lar/v1/attention/override",
        headers={"X-Lar-Identity": _token(owui, iss="owui", sub="owner"), "X-Lar-NS": NS},
        json={"state": "in-deep-work", "ttl_min": 15},
    )
    assert foreign.status_code == 403
    updated = client.put("/lar/v1/attention/override", headers=headers(), json={"state": "in-deep-work", "ttl_min": 15})
    assert updated.status_code == 200, updated.text
    body = updated.json()
    _check(body)
    assert body["state"] == "in-deep-work"
    assert body["source"] == "manual"
    assert body["override"]["set_by"] == "owner"
    engine.note(NS, calendar_focus=True)
    assert engine.public_state(NS)["source"] == "manual"
    engine.interrupt(NS, {"kind": "notice", "line": "Held line", "sensitivity": "personal", "S": 0.2})
    queued = client.get("/lar/v1/attention/queue", headers=headers())
    assert queued.status_code == 200
    assert queued.json()["items"][0]["line"] == "Held line"
    paths = set(app.openapi()["paths"])
    assert "/lar/v1/attention" in paths
    assert "/lar/v1/attention/stream" in paths
    assert "/lar/v1/attention/override" in paths
    assert "/lar/v1/attention/queue" in paths
    assert not any(path.endswith("/confirm") and "attention" in path for path in paths)


def test_attention_stays_never_shed_and_later_files_stay_put():
    policy = load_policy()
    assert policy_problems_clear(policy)
    for name in ("human_gates", "conversation_loop", "proposals", "canary_echo", "attention_queue", "attention", "attention_override"):
        assert name in policy["never_shed"]
        assert name in REQUIRED_NEVER
    shed = LoadShed(policy=policy, namespaces=[NS])
    shed.level = 3
    assert shed.allowed("attention")
    assert shed.allowed("attention_override")
    assert shed.allowed("attention_queue")
    copied = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    body = copied.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("attention.py", "net.py", "place.py", "simulate.py", "prep.py", "attention_queue.py"):
        assert name in body
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    sql = (migrations / "015_attention.sql").read_text(encoding="utf-8")
    spec = importlib.util.spec_from_file_location("ns_rls_s105", ROOT / "tests/contracts/test_migration_ns_rls.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.lint(sql) == []
    assert "CREATE FUNCTION" not in sql
    assert "CREATE TABLE lar.namespaces" not in sql
    down = (migrations / "015_attention.down.sql").read_text(encoding="utf-8")
    assert "DROP TABLE IF EXISTS lar.attention_state" in down
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s10_attention.py"' in allow
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert nginx.count("proxy_pass http://172.20.0.40:8000;") >= 2
    assert "rewrite " not in nginx.split("location /lar/", 1)[1].split("}", 1)[0]
    dashboard = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    region = dashboard.split("<!-- >>> lar:S10 -->", 1)[1].split("<!-- <<< lar:S10 -->", 1)[0]
    assert 'id="lar-attention-chip"' in region
    assert 'id="lar-place-context"' in region
    assert 'id="lar-install"' in region
    assert "/lar/v1/attention/override" in region
    shell = (ROOT / "nginx/html/pwa/index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "nginx/html/pwa/app.js").read_text(encoding="utf-8")
    assert 'id="lar-attention-chip"' in shell
    assert 'id="lar-place-context"' in shell
    assert "/lar/v1/attention" in app_js
    assert app_js.count("navigator.geolocation.watchPosition") == 1
    route = (ROOT / "lar-core/route_policy.py").read_text(encoding="utf-8")
    assert "An empty catalog is not a scored choice. A cleared explicit alias stays;" in route
    router = (ROOT / "lar-core/routers/s10_attention.py").read_text(encoding="utf-8")
    assert not any(path.endswith("/confirm") for path in __import__("re").findall(r'"(/lar/v1/[^"]+)"', router))


def policy_problems_clear(policy: dict) -> bool:
    from loadshed import policy_problems

    return policy_problems(policy) == []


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
def attention_pg():
    assert PORT == "55870"
    assert PORT not in {"55442", "5432", "55432"}
    if shutil.which("docker") is None:
        pytest.fail("S10.5 attention tests need ephemeral Postgres; docker is not available")
    container = f"lar-s105-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s105_test",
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
    url = f"postgresql://postgres:lar_s105_test@127.0.0.1:{PORT}/lar"
    try:
        if not _ready(url):
            pytest.fail("ephemeral Postgres did not become ready")
        import psycopg

        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001b_namespaces.sql",
                "003b_attention_queue.sql",
                "015_attention.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO lar.namespaces (ns, kind, principals) VALUES ('sebastian', 'person', ARRAY['owner'])")
            conn.execute("INSERT INTO lar.namespaces (ns, kind, principals) VALUES ('other', 'person', ARRAY['other'])")
            conn.commit()
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


def test_postgres_hides_attention_rows_from_other_namespaces(attention_pg: str):
    import psycopg

    with psycopg.connect(attention_pg) as conn:
        engine = Attention(clock=Clock(_at(10, 0)), conn=conn)
        view = engine.note(NS, calendar_focus=True, owner_active_at=_at(10, 0))
        assert view["state"] == "in-deep-work"
        engine.interrupt(NS, {"kind": "notice", "line": "Queued in postgres", "sensitivity": "personal", "S": 0.2})
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden_state = conn.execute("SELECT count(*) FROM lar.attention_state").fetchone()[0]
            hidden_notice = conn.execute("SELECT count(*) FROM lar.attention_notice").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'sebastian', true)")
            visible = conn.execute("SELECT count(*) FROM lar.attention_state").fetchone()[0]
            reason = conn.execute("SELECT reason FROM lar.attention_state").fetchone()[0]
            line = conn.execute("SELECT line FROM lar.attention_notice").fetchone()[0]
        columns = {
            row[0]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'lar' AND table_name = 'schema_migrations'
                """
            )
        }
        conn.execute((ROOT / "personal-assistant/lar/migrations/015_attention.down.sql").read_text(encoding="utf-8"))
        conn.commit()
        gone = conn.execute("SELECT to_regclass('lar.attention_state')").fetchone()[0]
    assert hidden_state == 0
    assert hidden_notice == 0
    assert visible == 1
    assert reason == "calendar focus block"
    assert line == "Queued in postgres"
    assert "ns" not in columns
    assert "55442" not in attention_pg
    assert PORT in attention_pg
    assert gone is None
