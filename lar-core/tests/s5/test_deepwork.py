"""S5.2 deep work on ephemeral Postgres. Not the live stack database."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

import deepwork
import llm
from app import create_app
from budget import SUBSCRIPTION_RUNNERS, scheduled_route
from identity import IdentityVerifier, sign_token
from interrupt import in_quiet_hours
from scheduler import start_scheduled

ROOT = Path(__file__).resolve().parents[3]
NS = "sebastian"
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001b_namespaces.sql",
    "002_registry_proposals.sql",
    "003_cards.sql",
    "006_sched.sql",
    "006b_deepwork.sql",
)
COPY_NAMES = (
    "scheduler.py",
    "interrupt.py",
    "budget.py",
    "deepwork.py",
    "intake.py",
    "provenance.py",
    "crossref.py",
    "envprofile.py",
    "export.py",
    "correction.py",
    "activity.py",
    "confidence.py",
    "calibrate.py",
    "memory.py",
    "persona.py",
    "classify.py",
    "redact.py",
    "canary.py",
)
GOAL = "GOAL-PHRASE-s52-alpha"
INVENTED = "invented profit 999"
SOURCE_TEXT = "The board note says revenue 10 for Q1."


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55610")
    if chosen in {"55432", "5432"}:
        chosen = "55610"
    if chosen == "55611":
        return ["55611"]
    return [chosen, "55611"]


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
        pytest.fail("S5.2 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s52-pg-{port}"
    existing = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{container}$", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if container in existing.stdout.split():
        raise RuntimeError(f"container name taken: {container}")
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s52_test",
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
    url = f"postgresql://postgres:lar_s52_test@127.0.0.1:{port}/lar"
    if not _ready(url):
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("ephemeral Postgres did not become ready")
    with psycopg.connect(url) as conn:
        exists = conn.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'lar'"
        ).fetchone()
    if exists:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("schema lar already exists")
    return url, container


@pytest.fixture(scope="module")
def s52_pg():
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
                conn.execute(
                    "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
                    (NS, ["owner"]),
                )
                conn.commit()
            yield url
        finally:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        return
    pytest.fail("ephemeral Postgres did not start: " + "; ".join(errors))


def _token(private, *, iss: str, ns: str = NS, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": "owner" if not iss.startswith("svc:") else iss,
        "ns": ns,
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


def _client(url: str, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Ed25519PrivateKey, Ed25519PrivateKey]:
    monkeypatch.setenv("LAR_DATABASE_URL", url)
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    return TestClient(app), edge, owui


def _headers(private, iss: str = "edge", act: dict | None = None) -> dict[str, str]:
    return {"X-Lar-Identity": _token(private, iss=iss, act=act), "X-Lar-NS": NS}


def _envelopes(url: str) -> list[dict]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT envelope FROM lar.events WHERE ns = %s",
            (NS,),
        ).fetchall()
    found = []
    for (envelope,) in rows:
        if isinstance(envelope, str):
            envelope = json.loads(envelope)
        found.append(envelope)
    return found


def _blob(url: str) -> str:
    return json.dumps(_envelopes(url))


def _fake(score: float, cost: float, *, draft: str, issues: list | None = None, calls: list | None = None):
    def fake(ns, purpose, route_hint, messages, spans):
        if calls is not None:
            calls.append({"ns": ns, "purpose": purpose, "route_hint": route_hint, "spans": spans})
        if purpose == "deepwork.critique":
            text = json.dumps({"score": score, "issues": issues or []})
        else:
            text = json.dumps({"draft": draft})
        return {
            "text": text,
            "stream": False,
            "route": "lar-local",
            "clearance_decision": "local_only",
            "cost_eur": cost,
        }

    return fake


def _post_job(client, edge, body: dict) -> dict:
    response = client.post("/lar/v1/deepwork/jobs", headers=_headers(edge), json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_dockerfile_allowlist_and_migration_shape():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in COPY_NAMES:
        assert name in copied
    assert "COPY stages /app/stages" in dockerfile
    assert "COPY routers /app/routers" in dockerfile
    nginx = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s5_deepwork.py"' in nginx
    conf = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000" in conf
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "006b_deepwork.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lar.deep_work_jobs" in sql
    assert "CREATE TABLE lar.model_posteriors" not in sql
    assert "ns text NOT NULL" in sql
    assert "USING (lar.ns_visible(ns))" in sql
    assert (migrations / "006b_deepwork.down.sql").is_file()
    assert (migrations / "006b_deepwork.manifest.yaml").is_file()
    assert sorted(path.name for path in migrations.glob("011*")) == [
        "011_circadian.down.sql",
        "011_circadian.manifest.yaml",
        "011_circadian.sql",
    ]
    assert "deep_work_jobs" not in (migrations / "006_sched.sql").read_text(encoding="utf-8")


def test_quiet_hours_and_subscription_runners_still_hold():
    zurich = ZoneInfo("Europe/Zurich")
    assert in_quiet_hours(datetime(2026, 12, 5, 22, 0, tzinfo=zurich))
    assert in_quiet_hours(datetime(2026, 12, 5, 23, 30, tzinfo=zurich))
    assert in_quiet_hours(datetime(2026, 12, 6, 6, 59, tzinfo=zurich))
    assert not in_quiet_hours(datetime(2026, 12, 6, 7, 0, tzinfo=zurich))
    assert not in_quiet_hours(datetime(2026, 12, 5, 12, 0, tzinfo=zurich))
    for runner in ("claude_code", "cursor", "cursor_cli"):
        chosen = scheduled_route(runner, {"ratio": 0.0, "soft_pct": 0.8, "hard_pct": 1.0})
        assert chosen["route"] not in SUBSCRIPTION_RUNNERS


def test_hard_deadline_stays_false_until_edge_confirm(s52_pg: str, monkeypatch: pytest.MonkeyPatch):
    client, edge, owui = _client(s52_pg, monkeypatch)
    missing = client.post(
        "/lar/v1/deepwork/deadlines",
        json={"text": "due 2026-12-11T17:00:00+01:00", "urgency": 1},
    )
    assert missing.status_code == 401
    created = client.post(
        "/lar/v1/deepwork/deadlines",
        headers=_headers(edge),
        json={
            "text": "Board pack due 2026-12-11T17:00:00+01:00. This is a hard deadline.",
            "urgency": 0.99,
            "deadline_hard": True,
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["deadline_hard"] is False
    assert body["deadline"] == "2026-12-11T17:00:00+01:00"
    task_id = body["task_id"]
    with psycopg.connect(s52_pg) as conn:
        stored = conn.execute(
            "SELECT deadline_hard FROM lar.tasks WHERE task_id = %s",
            (task_id,),
        ).fetchone()
        assert stored[0] is False
        with pytest.raises(psycopg.Error, match="deadline_confirm_guard"):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
                conn.execute(
                    "UPDATE lar.tasks SET deadline_hard = true WHERE task_id = %s",
                    (task_id,),
                )
    acted = client.post(
        f"/lar/v1/deepwork/deadlines/{task_id}/decision",
        headers=_headers(edge, act={"sub": "owner", "exp": int(time.time()) + 30}),
    )
    assert acted.status_code == 401
    other = client.post(
        f"/lar/v1/deepwork/deadlines/{task_id}/decision",
        headers=_headers(owui, iss="owui"),
    )
    assert other.status_code == 403
    confirmed = client.post(
        f"/lar/v1/deepwork/deadlines/{task_id}/decision",
        headers=_headers(edge),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["deadline_hard"] is True
    with psycopg.connect(s52_pg) as conn:
        stored = conn.execute(
            "SELECT deadline_hard FROM lar.tasks WHERE task_id = %s",
            (task_id,),
        ).fetchone()
    assert stored[0] is True


def test_over_cap_and_standing_jobs_are_proposals(s52_pg: str, monkeypatch: pytest.MonkeyPatch):
    client, edge, _owui = _client(s52_pg, monkeypatch)

    def boom(*_args, **_kwargs):
        raise AssertionError("a gated job must not call a model")

    monkeypatch.setattr(llm, "call", boom)
    over = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 2.0,
            "budget_cap_eur": 1.0,
            "urgency": 1,
            "deadline_hard": True,
            "goal": GOAL,
            "route_hint": "lar-deep",
        },
    )
    assert over["status"] == "proposed"
    assert over["ran"] is False
    assert over["rounds"] == 0
    assert over["proposal_id"]
    assert over["deadline_hard"] is False
    assert over["draft_ref"] is None
    standing = _post_job(
        client,
        edge,
        {
            "standing": True,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 5,
            "urgency": 1,
            "goal": "standing memo " + GOAL,
            "route_hint": "lar-deep",
        },
    )
    assert standing["status"] == "proposed"
    assert standing["stop_reason"] == "standing"
    assert standing["ran"] is False
    assert standing["rounds"] == 0
    with psycopg.connect(s52_pg) as conn:
        row = conn.execute(
            "SELECT status, preview FROM lar.proposals WHERE id = %s",
            (over["proposal_id"],),
        ).fetchone()
    assert row[0] == "pending"
    assert GOAL not in row[1]
    assert GOAL not in _blob(s52_pg)


def test_stop_score_max_rounds_and_budget_cap(s52_pg: str, monkeypatch: pytest.MonkeyPatch):
    client, edge, _owui = _client(s52_pg, monkeypatch)
    sources = [{"source_id": "s1", "text": SOURCE_TEXT}]
    calls: list[dict] = []
    monkeypatch.setattr(
        llm,
        "call",
        _fake(
            0.91,
            0.0,
            draft="revenue 10 [s1] [made_up]",
            issues=[
                {"severity": "minor", "claim": "revenue 10", "kind": "unsupported", "citation": "s1"},
                {"severity": "major", "claim": INVENTED, "kind": "unsupported", "citation": "made_up"},
            ],
            calls=calls,
        ),
    )
    scored = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 5,
            "stop_score": 0.8,
            "max_rounds": 3,
            "route_hint": "lar-deep",
            "goal": GOAL,
            "sources": sources,
        },
    )
    assert scored["stop_reason"] == "stop_score"
    assert scored["rounds"] == 1
    assert scored["route"] == "lar-local"
    assert scored["route_hint"] == "lar-deep"
    assert scored["ran"] is True
    assert scored["card"]["state"] == "needs_you"
    assert scored["card"]["draft_ref"].startswith("s3://kb-private/lar/deepwork/")
    assert scored["card"]["critique_ids"]
    issue_rows = scored["critiques"][0]["issues"]
    by_citation = {item["citation"]: item for item in issue_rows}
    assert by_citation["s1"]["citation"] == "s1"
    assert any(item["citation"] is None and item["kind"] == "unsupported" for item in issue_rows)
    draft = deepwork.STORE.objects[scored["draft_ref"]]
    assert "[s1]" in draft
    assert "made_up" not in draft
    assert INVENTED not in draft
    critique_id = scored["critiques"][0]["critique_id"]
    stored_claim = deepwork.STORE.objects[f"{deepwork.STORE.prefix}{scored['job_id']}/critique/{critique_id}.json"]
    assert INVENTED in stored_claim
    assert calls and {item["route_hint"] for item in calls} == {"lar-deep"}
    assert {item["purpose"] for item in calls} == {"deepwork.draft", "deepwork.critique"}

    rounds: list[dict] = []
    monkeypatch.setattr(llm, "call", _fake(0.1, 0.0, draft="still open [s1]", calls=rounds))
    limited = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 5,
            "stop_score": 0.8,
            "max_rounds": 3,
            "route_hint": "lar-deep",
            "sources": sources,
            "goal": "rounds " + GOAL,
        },
    )
    assert limited["stop_reason"] == "max_rounds"
    assert limited["rounds"] == 3
    assert len(rounds) == 6

    spent: list[dict] = []
    monkeypatch.setattr(llm, "call", _fake(0.1, 0.4, draft="partial [s1]", calls=spent))
    capped = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 0.5,
            "stop_score": 0.8,
            "max_rounds": 3,
            "route_hint": "lar-deep",
            "sources": sources,
            "goal": "budget " + GOAL,
        },
    )
    assert capped["stop_reason"] == "budget_cap"
    assert capped["rounds"] == 1
    assert capped["spent_eur"] >= 0.5
    assert len(spent) == 2
    blob = _blob(s52_pg)
    for banned in (GOAL, INVENTED, SOURCE_TEXT, "revenue 10"):
        assert banned not in blob
    progressed = [item for item in _envelopes(s52_pg) if item["type"] == "lar.sched.deepwork.progressed"]
    raised = [item for item in _envelopes(s52_pg) if item["type"] == "lar.sched.critique.raised"]
    assert progressed and raised
    for event in progressed + raised:
        assert event["data"] == {}
        assert event["subject"]


def test_stop_returns_the_best_draft_and_does_not_send(s52_pg: str, monkeypatch: pytest.MonkeyPatch):
    client, edge, _owui = _client(s52_pg, monkeypatch)
    # Draft then critique, twice. The second draft scores higher, so stop
    # must return that ref and must not send.
    scores = iter([0.2, 0.2, 0.55, 0.55])

    def rising(ns, purpose, route_hint, messages, spans):
        score = next(scores)
        if purpose == "deepwork.critique":
            text = json.dumps({"score": score, "issues": []})
            body = None
        else:
            body = f"draft-{score} [s1]"
            text = json.dumps({"draft": body})
        return {
            "text": text,
            "stream": False,
            "route": "lar-local",
            "clearance_decision": "local_only",
            "cost_eur": 0,
        }

    monkeypatch.setattr(llm, "call", rising)
    created = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 5,
            "stop_score": 0.8,
            "max_rounds": 2,
            "route_hint": "lar-deep",
            "sources": [{"source_id": "s1", "text": SOURCE_TEXT}],
            "goal": "stop " + GOAL,
        },
    )
    assert created["rounds"] == 2
    sent: list = []
    monkeypatch.setattr(deepwork, "_deliver_external", lambda *args, **kwargs: sent.append((args, kwargs)))
    before = len(deepwork.OUTBOUND)
    stopped = deepwork.stop(created["job_id"], "owner")
    assert stopped["state"] == "stopped"
    assert stopped["draft_ref"] == created["draft_ref"]
    assert stopped["draft_ref"]
    assert stopped["checkpoint_id"]
    assert "mail" not in stopped
    assert "calendar" not in stopped
    assert sent == []
    assert len(deepwork.OUTBOUND) == before
    via_route = client.post(
        f"/lar/v1/deepwork/jobs/{created['job_id']}/stop",
        headers=_headers(edge),
        json={"reason": "urgency"},
    )
    assert via_route.status_code == 200, via_route.text
    assert via_route.json()["draft_ref"] == created["draft_ref"]
    assert sent == []
    with psycopg.connect(s52_pg) as conn:
        status = conn.execute(
            "SELECT status FROM lar.deep_work_jobs WHERE job_id = %s",
            (created["job_id"],),
        ).fetchone()
    assert status[0] == "stopped"


def test_clearance_keeps_the_route_a_hint(s52_pg: str, monkeypatch: pytest.MonkeyPatch):
    client, edge, _owui = _client(s52_pg, monkeypatch)
    seen: list[dict] = []
    real = llm.call

    def wrapped(ns, purpose, route_hint, messages, spans):
        seen.append({"purpose": purpose, "route_hint": route_hint, "spans": list(spans or [])})
        return real(ns, purpose, route_hint, messages, spans)

    monkeypatch.setattr(llm, "call", wrapped)
    created = _post_job(
        client,
        edge,
        {
            "standing": False,
            "est_cost_eur": 0.1,
            "budget_cap_eur": 5,
            "stop_score": 0.8,
            "max_rounds": 1,
            "route_hint": "lar-deep",
            "goal": "clearance " + GOAL,
        },
    )
    assert seen
    assert {item["route_hint"] for item in seen} == {"lar-deep"}
    assert created["route"] == "lar-local"
    assert created["clearance_decision"] == "local_only"
    assert created["route"] != "lar-deep"


def test_unconfirmed_scheduler_still_proposes(s52_pg: str):
    with psycopg.connect(s52_pg) as conn:
        unconfirmed = start_scheduled(
            NS,
            {"id": "trig_s52_open", "ns": NS, "confirmed_by": None},
            str(ULID()),
            conn=conn,
            exp=2_000_000_000,
        )
    assert unconfirmed["run"].get("refused") in (None, False)
    assert unconfirmed["run"]["act"] is None
    assert unconfirmed["commit"]["decision"] == "allow_as_proposal"
    assert unconfirmed["commit"]["executed"] is False
