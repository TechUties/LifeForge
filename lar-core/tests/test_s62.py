"""S6.2 one-shot dissent and hard-deadline urgency. No live stack."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

import lar_bus
from app import create_app
from dissent import (
    DissentStore,
    apply_weight,
    dissent_triggered,
    evaluate,
    outcome_due,
)
from identity import IdentityVerifier, sign_token
from urgency import Urgency, confirmed_hard, critique_ids, near_deadline

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "003_cards.sql",
    "007_trust.sql",
    "012_dissent.sql",
)
CONCERN = "The price list is stale and should wait for review."
QUOTE = "price list v3 superseded 2 Dec"
SUMMARY = "SECRET_SUMMARY_SHOULD_NOT_LEAK_9912"
WHEN = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


class FakeMemory:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.lineage_id = str(ULID())
        self.version = 0

    def propose(self, ns: str, fields: dict) -> dict:
        assert fields["kind"] == "preference"
        assert fields["authority"] == "inferred"
        self.version = 1
        self.calls.append(("propose", fields["kind"], fields["authority"], fields["structured"]["tolerance"]))
        return {"status": "proposed", "version": 1, "lineage_id": self.lineage_id, "proposal": True}

    def supersede(self, ns, lineage_id, statement, reason, authority, kind=None, content_trust="trusted", fields=None):
        assert lineage_id == self.lineage_id
        assert authority == "inferred"
        assert kind == "preference"
        assert reason == "changed_in_world"
        self.version += 1
        tolerance = (fields or {}).get("structured", {}).get("tolerance")
        self.calls.append(("supersede", self.version, authority, kind, tolerance))
        return {"status": "proposed", "version": self.version, "lineage_id": lineage_id, "proposal": True}


def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    lar_bus._SCHEMA_CACHE = None


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55600")
    if chosen in {"55432", "55442", "5432"}:
        chosen = "55600"
    if chosen == "55601":
        return ["55601"]
    return [chosen, "55601"]


def _ready(url: str) -> bool:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return True
        except psycopg.Error:
            time.sleep(0.4)
    return False


def _launch(port: str) -> tuple[str, str]:
    if shutil.which("docker") is None:
        pytest.fail("S6.2 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s62-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s62_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if started.returncode != 0:
        raise RuntimeError(started.stderr.strip() or "docker run failed")
    url = f"postgresql://postgres:lar_s62_test@127.0.0.1:{port}/lar"
    if not _ready(url):
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("ephemeral Postgres did not become ready")
    return url, container


@pytest.fixture(scope="module")
def s62_pg():
    errors: list[str] = []
    for port in _ports():
        try:
            url, container = _launch(port)
        except RuntimeError as exc:
            errors.append(f"{port}: {exc}")
            continue
        try:
            mig = ROOT / "personal-assistant/lar/migrations"
            with psycopg.connect(url) as conn:
                for name in MIGRATIONS:
                    conn.execute((mig / name).read_text(encoding="utf-8"))
                conn.commit()
            yield url
        finally:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        return
    pytest.fail("ephemeral Postgres did not start: " + "; ".join(errors))


@pytest.fixture
def conn(s62_pg: str):
    with psycopg.connect(s62_pg) as connection:
        yield connection


def _ns() -> str:
    return "n" + uuid.uuid4().hex[:12]


def _id() -> str:
    return str(ULID())


def rubric(**overrides) -> dict:
    body = {
        "p_harm": 0.5,
        "severity": 0.4,
        "concern": CONCERN,
        "weakness_kind": "assumption",
        "cite": {"uri": "memory:price-v3", "quote": QUOTE},
    }
    body.update(overrides)
    return body


def scripted(payloads: list[dict]):
    queue = list(payloads)

    def fake(ns, purpose, route_hint, messages, spans):
        fake.calls.append({"purpose": purpose, "messages": messages, "route_hint": route_hint})
        body = queue.pop(0) if queue else payloads[-1]
        return {
            "text": json.dumps(body),
            "stream": False,
            "route": "lar-local",
            "clearance_decision": "local_only",
        }

    fake.calls = []
    return fake


def _store(conn, llm, clock: Clock | None = None, memory=None) -> DissentStore:
    return DissentStore(conn, clock=clock or Clock(WHEN), llm_call=llm, memory=memory)


def _subject(ns_decision: str, **extra) -> dict:
    body = {
        "domain": "finance",
        "decision_ref": {"kind": "proposal", "id": ns_decision},
        "summary": SUMMARY,
        "revise_change": "replace attachment",
    }
    body.update(extra)
    return body


def _card(conn, ns: str, card_id: str) -> None:
    payload = {"card_id": card_id, "ns": ns, "kind": "proposal", "state": "open", "motion": "none"}
    conn.execute(
        """
        INSERT INTO lar.cards (card_id, ns, run_id, state, card, updated_seq, updated_at)
        VALUES (%s, %s, NULL, 'open', %s::jsonb, 1, now())
        """,
        (card_id, ns, json.dumps(payload)),
    )
    conn.commit()


def _load_card(conn, ns: str, card_id: str) -> dict:
    row = conn.execute("SELECT card FROM lar.cards WHERE ns = %s AND card_id = %s", (ns, card_id)).fetchone()
    card = row[0]
    if isinstance(card, str):
        return json.loads(card)
    return card


def _token(private, *, iss: str = "edge", ns: str = "sebastian") -> str:
    now = int(time.time())
    payload = {
        "sub": "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": _id(),
    }
    return sign_token(private, payload)


def test_weight_rules_include_the_permanent_floor():
    lowered, floor = apply_weight(1.0, 0.2, "proceed", "no_harm", 0.0)
    assert lowered == pytest.approx(0.9)
    assert floor == pytest.approx(0.2)

    raised, floor = apply_weight(1.0, 0.2, "proceed", "harm", 1.0)
    assert raised == pytest.approx(2.0)
    assert floor == pytest.approx(0.8)

    paid, floor = apply_weight(1.0, 0.2, "revise", "benefit", 0.0)
    assert paid == pytest.approx(1.05)
    assert floor == pytest.approx(0.2)

    capped, floor = apply_weight(2.5, 0.2, "proceed", "harm", 1.0)
    assert capped == pytest.approx(3.0)
    assert floor == pytest.approx(2.0)

    weight, floor = apply_weight(1.0, 0.2, "proceed", "harm", 0.0)
    assert weight == pytest.approx(1.0)
    assert floor == pytest.approx(0.8)
    for _ in range(12):
        weight, floor = apply_weight(weight, floor, "proceed", "no_harm", 0.0)
    assert floor == pytest.approx(0.8)
    assert weight == pytest.approx(0.8)

    same_w, same_floor = apply_weight(weight, floor, "proceed", "unknown", 1.0)
    assert same_w == weight
    assert same_floor == floor
    untouched_w, untouched_floor = apply_weight(1.0, 0.2, "revise", "harm", 1.0)
    assert untouched_w == pytest.approx(1.0)
    assert untouched_floor == pytest.approx(0.2)
    assert dissent_triggered(1.0, 0.15, 1.0)
    assert not dissent_triggered(1.0, 0.14, 1.0)
    assert not dissent_triggered(0.5, 0.2, 1.0)
    assert near_deadline(29, 30, 10) is True
    assert near_deadline(30, 30, 10) is False
    assert near_deadline(119, 10, 100) is True
    assert near_deadline(120, 10, 100) is False
    assert confirmed_hard({"deadline_hard": True, "owner_confirmed": False}) is False
    assert confirmed_hard({"deadline_hard": False, "owner_confirmed": True}) is False
    assert confirmed_hard({"deadline_hard": True, "owner_confirmed": True}) is True
    assert critique_ids({"open_critiques": [{"id": "crit-1", "claim": "a long claim"}]}) == ["crit-1"]
    created = WHEN
    assert outcome_due("comms", created) == created + timedelta(days=3)
    assert outcome_due("finance", created) == created + timedelta(days=30)
    assert outcome_due("infra", created) == created + timedelta(days=7)
    event_at = created + timedelta(days=2)
    assert outcome_due("schedule", created, event_at) == event_at + timedelta(days=1)


def test_evaluate_returns_risk_from_llm_call():
    fake = scripted([rubric(p_harm=0.25, severity=0.5)])
    risk = evaluate("alpha", _subject(_id()), llm_call=fake)
    assert risk == {"p_harm": 0.25, "severity": 0.5}
    assert fake.calls[0]["purpose"] == "dissent_rubric"
    assert fake.calls[0]["messages"]


def test_threshold_citation_and_card_attachment(conn, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    ns = _ns()
    card_id = _id()
    _card(conn, ns, card_id)
    before = conn.execute("SELECT count(*) FROM lar.cards WHERE ns = %s", (ns,)).fetchone()[0]
    clock = Clock(WHEN)
    store = _store(
        conn,
        scripted(
            [
                rubric(p_harm=0.14, severity=1.0),
                rubric(cite={"uri": "", "quote": QUOTE}, p_harm=0.9, severity=1.0),
                rubric(concern="y" * 250, p_harm=0.15, severity=1.0),
            ]
        ),
        clock,
    )
    low = store.consider(ns, _subject(_id(), card_id=card_id))
    assert low["dissent"] is None
    assert low["blocks"] is False
    quiet = store.consider(ns, _subject(_id(), card_id=card_id))
    assert quiet["dissent"] is None
    shown = store.consider(ns, _subject(_id(), card_id=card_id, domain="comms"))
    assert shown["pushed"] is False
    assert shown["blocks"] is False
    assert shown["attached"] is True
    assert shown["dissent"]["state"] == "shown"
    assert len(shown["dissent"]["concern"]) == 200
    assert [path["id"] for path in shown["dissent"]["paths"]] == ["proceed", "revise"]
    assert shown["dissent"]["outcome_due_at"] == "2026-06-04T12:00:00Z"
    after = conn.execute("SELECT count(*) FROM lar.cards WHERE ns = %s", (ns,)).fetchone()[0]
    assert after == before
    card = _load_card(conn, ns, card_id)
    assert card["dissent"]["concern"] == "y" * 200
    assert card["dissent"]["weakness"]["kind"] == "assumption"
    assert card["dissent"]["weakness"]["cite"]["uri"] == "memory:price-v3"
    assert card.get("motion") != "push"
    blob = json.dumps(store.events)
    assert CONCERN not in blob
    assert SUMMARY not in blob
    assert QUOTE not in blob
    assert store.events[0]["data"] == {}
    assert store.events[0]["type"] == "lar.trust.dissent.raised"
    activity = json.dumps(store.activity)
    assert "y" * 200 not in activity
    assert SUMMARY not in activity


def test_single_shot_and_seven_day_collapse(conn, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    ns = _ns()
    clock = Clock(WHEN)
    store = _store(conn, scripted([rubric(), rubric(), rubric(), rubric()]), clock)
    decision = _id()
    first = store.consider(ns, _subject(decision))
    again = store.consider(ns, _subject(decision))
    assert again["deduped"] is True
    assert again["dissent"]["dissent_id"] == first["dissent"]["dissent_id"]
    assert again["dissent"]["repeat_count"] == 1
    assert [event["type"] for event in store.events] == ["lar.trust.dissent.raised"]
    other = store.consider(ns, _subject(_id()))
    assert other["collapsed"] is True
    assert other["dissent"]["dissent_id"] == first["dissent"]["dissent_id"]
    assert other["dissent"]["repeat_count"] == 2
    rows = conn.execute("SELECT count(*) FROM lar.dissents WHERE ns = %s", (ns,)).fetchone()[0]
    assert rows == 1

    later = _ns()
    clock.moment = WHEN
    fresh = _store(conn, scripted([rubric(), rubric()]), clock)
    original = fresh.consider(later, _subject(_id()))
    clock.moment = WHEN + timedelta(days=8)
    opened = fresh.consider(later, _subject(_id()))
    assert opened["collapsed"] is False
    assert opened["dissent"]["dissent_id"] != original["dissent"]["dissent_id"]
    assert opened["dissent"]["repeat_count"] == 0
    clock.moment = WHEN + timedelta(days=8)
    repeated = fresh.consider(later, _subject(original["dissent"]["decision_ref"]["id"]))
    assert repeated["deduped"] is True
    assert repeated["dissent"]["repeat_count"] == 0


def test_stored_weights_unknown_and_proposed_tolerance(conn, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    ns = _ns()
    clock = Clock(WHEN)
    memory = FakeMemory()
    store = _store(conn, scripted([rubric(p_harm=0.5, severity=1.0)]), clock, memory)
    created = store.consider(ns, _subject(_id()))
    store.choose(ns, created["dissent"]["dissent_id"], "proceed")
    harm = store.score(ns, created["dissent"]["dissent_id"], "harm")
    assert harm["weight"]["w"] == pytest.approx(2.0)
    assert harm["weight"]["floor"] == pytest.approx(0.8)
    assert harm["tolerance"]["status"] == "proposed"
    assert harm["tolerance"]["value"] == pytest.approx(0.15 / 2.0)
    assert harm["tolerance"]["version"] == 1
    assert memory.calls[0][0] == "propose"
    stored = store.weight(ns, "finance", "assumption")
    assert stored["w"] == pytest.approx(2.0)
    assert stored["floor"] == pytest.approx(0.8)
    unknown = store.score(ns, created["dissent"]["dissent_id"], "unknown")
    assert unknown["changed"] is False
    assert unknown["weight"]["w"] == pytest.approx(2.0)
    assert unknown["weight"]["floor"] == pytest.approx(0.8)
    assert len(memory.calls) == 1
    store.choose(ns, created["dissent"]["dissent_id"], "revise")
    benefit = store.score(ns, created["dissent"]["dissent_id"], "benefit")
    assert benefit["weight"]["w"] == pytest.approx(2.1)
    assert benefit["weight"]["floor"] == pytest.approx(0.8)
    assert benefit["tolerance"]["status"] == "proposed"
    assert benefit["tolerance"]["version"] == 2
    assert memory.calls[1][0] == "supersede"
    assert memory.calls[1][1] == 2

    quiet = _ns()
    other = _store(conn, scripted([rubric()]), clock)
    row = other.consider(quiet, _subject(_id(), domain="comms"))
    other.choose(quiet, row["dissent"]["dissent_id"], "proceed")
    other.score(quiet, row["dissent"]["dissent_id"], "no_harm")
    assert other.weight(quiet, "comms", "assumption")["w"] == pytest.approx(0.9)


def test_urgency_suppresses_schedules_review_and_ships_through_the_gate(conn, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    ns = _ns()
    card_id = _id()
    job_id = _id()
    critique = _id()
    _card(conn, ns, card_id)
    clock = Clock(WHEN)
    store = _store(
        conn,
        scripted(
            [
                rubric(),
                rubric(weakness_kind="cost", concern="A second concern that stays on the row."),
            ]
        ),
        clock,
    )
    urgency = Urgency(store)
    created = store.consider(ns, _subject(_id(), card_id=card_id, job_id=job_id))
    dissent_id = created["dissent"]["dissent_id"]
    deadline = WHEN + timedelta(hours=2)
    job = {
        "job_id": job_id,
        "deadline": deadline,
        "deadline_hard": True,
        "owner_confirmed": True,
        "time_left": 20,
        "lead_min": 30,
        "est_minutes_remaining": 40,
        "open_critiques": [{"id": critique, "claim": "would fix the citation with more time"}],
    }
    snapshot = json.dumps(job, default=str)
    missed = dict(job, time_left=1000)
    assert urgency.enter(ns, missed)["entered"] is False
    unconfirmed = dict(job, owner_confirmed=False, confirmed_by=None)
    assert urgency.enter(ns, unconfirmed)["reason"] == "not_hard"
    soft = dict(job, deadline_hard=False)
    assert urgency.enter(ns, soft)["reason"] == "not_hard"
    entered = urgency.enter(ns, job)
    assert json.dumps(job, default=str) == snapshot
    assert entered["entered"] is True
    assert entered["ship_at"] == deadline - timedelta(minutes=10)
    assert entered["review_due_at"] == deadline + timedelta(hours=1)
    assert entered["suppressed_dissent_ids"] == [dissent_id]
    assert entered["open_critique_ids"] == [critique]
    assert entered["review_card"]["suppressed_dissent_ids"] == [dissent_id]
    assert entered["review_card"]["open_critique_ids"] == [critique]
    assert "claim" not in json.dumps(entered["review_card"])
    state = conn.execute(
        "SELECT state, concern FROM lar.dissents WHERE ns = %s AND dissent_id = %s",
        (ns, dissent_id),
    ).fetchone()
    assert state[0] == "suppressed_urgency"
    assert state[1] == CONCERN
    proposal = _load_card(conn, ns, card_id)
    assert "dissent" not in proposal
    review = _load_card(conn, ns, entered["review_card_id"])
    assert review["kind"] == "urgency_review"
    assert review["due_at"] == "2026-06-01T15:00:00Z"
    second = store.consider(ns, _subject(_id(), job_id=job_id, card_id=card_id))
    assert second["dissent"]["state"] == "suppressed_urgency"
    assert second["dissent"]["dissent_id"] != dissent_id
    listed = conn.execute(
        "SELECT suppressed_dissents FROM lar.urgency_overrides WHERE ns = %s AND job_id = %s",
        (ns, job_id),
    ).fetchone()[0]
    assert dissent_id in listed
    assert second["dissent"]["dissent_id"] in listed

    import deepwork

    monkeypatch.delenv("LAR_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAR_DB_URL", raising=False)
    jobs = dict(deepwork.JOBS)
    jobs[job_id] = {"job_id": job_id, "ns": ns, "drafts": [], "status": "drafting"}
    monkeypatch.setattr(deepwork, "JOBS", jobs)
    calls: list[tuple[str, str]] = []
    real = deepwork.stop

    def wrapped(stopped_job, reason):
        calls.append((stopped_job, reason))
        return real(stopped_job, reason)

    monkeypatch.setattr(deepwork, "stop", wrapped)
    gate_calls: list[dict] = []

    def allow(request):
        gate_calls.append(request)
        assert request["urgency"] is True
        assert request["tool"] == "deliver_draft"
        return {"decision": "allow"}

    shipped = urgency.ship(ns, job_id, allow)
    assert calls == [(job_id, "deadline")]
    assert gate_calls and gate_calls[0]["job_id"] == job_id
    assert shipped["state"] == "stopped"
    assert shipped["draft_ref"] is None
    assert isinstance(shipped["checkpoint_id"], str) and shipped["checkpoint_id"]
    assert shipped["executed"] is True
    assert shipped["ship_at"] == deadline - timedelta(minutes=10)
    types = [event["type"] for event in store.events]
    assert "lar.trust.dissent.suppressed" in types
    assert "lar.sched.urgency.entered" in types
    assert "lar.sched.urgency.shipped" in types
    assert "lar.sched.urgency.review_due" in types
    leaked = json.dumps(store.events) + json.dumps(store.activity)
    assert CONCERN not in leaked
    assert QUOTE not in leaked
    assert SUMMARY not in leaked
    assert "would fix the citation" not in leaked
    actions = {row["action"] for row in store.activity}
    assert "lar.trust.dissent.suppressed" in actions
    assert "lar.sched.urgency.entered" in actions
    assert "lar.sched.urgency.shipped" in actions
    assert "lar.sched.urgency.review_due" in actions

    denied: list[dict] = []

    def deny(request):
        denied.append(request)
        return {"decision": "deny"}

    other_job = _id()
    jobs[other_job] = {"job_id": other_job, "ns": ns, "drafts": [], "status": "drafting"}
    other = dict(job, job_id=other_job)
    urgency.enter(ns, other)
    blocked = urgency.ship(ns, other_job, deny)
    assert denied
    assert blocked["executed"] is False
    assert blocked["state"] == "stopped"
    assert (ROOT / "lar-core/deepwork.py").is_file()


def test_namespace_isolation_for_dissents(conn, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    ns = _ns()
    other = _ns()
    store = _store(conn, scripted([rubric()]))
    store.consider(ns, _subject(_id()))
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (other,))
        conn.execute("SELECT set_config('lar.ns_joint', '', true)")
        hidden = conn.execute("SELECT count(*) FROM lar.dissents").fetchone()[0]
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
        conn.execute("SELECT set_config('lar.ns_joint', '', true)")
        visible = conn.execute("SELECT count(*) FROM lar.dissents").fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_migration_012_passes_ns_rls_lint():
    path = ROOT / "tests/contracts/test_migration_ns_rls.py"
    spec = importlib.util.spec_from_file_location("migration_ns_rls", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    sql = (ROOT / "personal-assistant/lar/migrations/012_dissent.sql").read_text(encoding="utf-8")
    assert module.lint(sql) == []
    for name in ("dissents", "dissent_weights", "urgency_overrides"):
        assert f"CREATE TABLE lar.{name}" in sql
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 3
    assert sql.count("lar.ns_visible(ns)") == 3
    down = (ROOT / "personal-assistant/lar/migrations/012_dissent.down.sql").read_text(encoding="utf-8")
    assert "DROP TABLE IF EXISTS lar.dissents" in down
    assert "DROP FUNCTION" not in down
    migrations = ROOT / "personal-assistant/lar/migrations"
    delegation = (migrations / "009_lanes_delegation.sql").read_text(encoding="utf-8")
    assert module.lint(delegation) == []
    for name in ("lanes", "delegations"):
        table = delegation.split(f"CREATE TABLE lar.{name}", 1)[1].split(");", 1)[0]
        assert "ns text NOT NULL" in table
        assert f"ALTER TABLE lar.{name} ENABLE ROW LEVEL SECURITY" in delegation
        policy = delegation.split(f"ON lar.{name}", 1)[1].split("CREATE ", 1)[0]
        assert "lar.ns_visible(ns)" in policy
    from lar_migrate.manifest import load_manifest

    manifest = load_manifest(migrations / "012_dissent.manifest.yaml")
    assert manifest.id == "012_dissent"
    assert "001_bus" in manifest.depends_on
    urgency = (ROOT / "lar-core/urgency.py").read_text(encoding="utf-8")
    assert "deadline_hard = True" not in urgency
    assert '["deadline_hard"] =' not in urgency
    assert "lar.tasks" not in urgency
    copied = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    body = copied.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "scheduler.py",
        "interrupt.py",
        "budget.py",
        "intake.py",
        "provenance.py",
        "crossref.py",
        "envprofile.py",
        "export.py",
        "correction.py",
        "memory.py",
        "persona.py",
        "classify.py",
        "redact.py",
        "canary.py",
        "dissent.py",
        "urgency.py",
        "deepwork.py",
        "model_select.py",
        "lar_delegation.py",
        "location.py",
        "artifacts.py",
    ):
        assert name in body
    assert "COPY stages /app/stages" in copied
    assert "COPY routers /app/routers" in copied


def test_routes_require_identity(s62_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    monkeypatch.setenv("LAR_DATABASE_URL", s62_pg)
    edge = Ed25519PrivateKey.generate()
    app = create_app(verifier=IdentityVerifier({"edge": edge.public_key()}), start_relay=False)
    app.state.dissent_llm = scripted([rubric()])
    client = TestClient(app)
    bodies = {
        "/lar/v1/dissent/evaluate": {
            "domain": "finance",
            "decision_kind": "proposal",
            "decision_id": _id(),
            "summary": SUMMARY,
        },
        "/lar/v1/dissent/choice": {"dissent_id": _id(), "choice": "proceed"},
        "/lar/v1/dissent/outcome": {"dissent_id": _id(), "status": "unknown"},
        "/lar/v1/urgency/enter": {
            "job_id": _id(),
            "deadline": "2026-06-01T12:00:00Z",
            "deadline_hard": True,
            "owner_confirmed": True,
            "time_left": 10,
            "lead_min": 30,
            "est_minutes_remaining": 40,
        },
        "/lar/v1/urgency/ship": {"job_id": _id()},
    }
    for path, payload in bodies.items():
        assert client.post(path, json=payload).status_code == 401
        assert client.post(path, json=payload, headers={"X-Lar-NS": "sebastian"}).status_code == 401
    def headers() -> dict[str, str]:
        return {"X-Lar-Identity": _token(edge), "X-Lar-NS": "sebastian"}

    recorded = client.post("/lar/v1/dissent/evaluate", json=bodies["/lar/v1/dissent/evaluate"], headers=headers())
    assert recorded.status_code == 200
    assert recorded.json()["blocks"] is False
    assert recorded.json()["dissent"]["state"] == "shown"
    assert SUMMARY not in json.dumps(recorded.json()["dissent"]["decision_ref"])
    denied = client.post("/lar/v1/urgency/ship", json=bodies["/lar/v1/urgency/ship"], headers=headers())
    assert denied.status_code == 403
