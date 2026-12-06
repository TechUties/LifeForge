"""S12.1 shutdown ritual. Ephemeral Postgres only. Not the live stack database."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

import canary
import deepwork
import ritual
from app import create_app
from identity import IdentityVerifier, sign_token
from scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[3]
NS = "sebastian"
SUMMARY = "SECTION-THREE-DRAFT-s121"
SECRET = "COMMIT-CLASS-SECRET-s121"
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001b_namespaces.sql",
    "002_registry_proposals.sql",
    "003_cards.sql",
    "006_sched.sql",
    "006b_deepwork.sql",
    "007_trust.sql",
    "021_resilience.sql",
)
COPY_NAMES = (
    "classify.py",
    "redact.py",
    "memory.py",
    "persona.py",
    "activity.py",
    "confidence.py",
    "calibrate.py",
    "pwa_push.py",
    "canary.py",
    "capture.py",
    "onboard_source.py",
    "scheduler.py",
    "interrupt.py",
    "budget.py",
    "intake.py",
    "provenance.py",
    "crossref.py",
    "envprofile.py",
    "export.py",
    "correction.py",
    "deepwork.py",
    "model_select.py",
    "dissent.py",
    "urgency.py",
    "lar_delegation.py",
    "location.py",
    "artifacts.py",
    "ritual.py",
)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    monkeypatch.setenv("LAR_HANDOFF_DIR", str(tmp_path / "handoff"))
    monkeypatch.setenv("LAR_FLOOR_STATE_FILE", str(tmp_path / "floor-state"))
    monkeypatch.delenv("LAR_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAR_DB_URL", raising=False)
    ritual.reset()
    deepwork.JOBS.clear()
    canary._open.clear()
    yield
    ritual.reset()


def _port() -> str:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55670")
    if chosen in {"55432", "55442", "5432"}:
        chosen = "55670"
    return chosen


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
        pytest.fail("S12.1 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s121-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s121_test",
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
    url = f"postgresql://postgres:lar_s121_test@127.0.0.1:{port}/lar"
    if not _ready(url):
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("ephemeral Postgres did not become ready")
    return url, container


@pytest.fixture(scope="module")
def s121_pg():
    port = _port()
    try:
        url, container = _launch(port)
    except RuntimeError as exc:
        pytest.fail(f"ephemeral Postgres on {port} did not start: {exc}")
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


def _wipe(url: str) -> None:
    with psycopg.connect(url) as conn:
        for table in (
            "handoff_notes",
            "scheduler_checkpoints",
            "deep_work_jobs",
            "proposals",
            "cards",
            "activity",
            "event_dedupe",
            "events",
            "tasks",
        ):
            conn.execute(f"DELETE FROM lar.{table}")
        conn.commit()


def _use_db(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("LAR_DATABASE_URL", url)
    monkeypatch.setenv("LAR_MIGRATE_TEST_PG_PORT", "55670")


def _job(url: str, *, rounds: int = 4, status: str = "drafting") -> str:
    job_id = str(ULID())
    with psycopg.connect(url) as conn:
        conn.execute(
            """
            INSERT INTO lar.deep_work_jobs (
              job_id, ns, standing, route_hint, privacy_class, rounds, max_rounds,
              stop_score, est_cost_eur, spent_eur, status
            ) VALUES (
              %s, %s, false, 'lar-deep', 'tailnet', %s, 3,
              0.8, 0, 0, %s
            )
            """,
            (job_id, NS, rounds, status),
        )
        conn.commit()
    return job_id


def _envelopes(url: str) -> list[dict]:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope FROM lar.events").fetchall()
    found = []
    for (envelope,) in rows:
        if isinstance(envelope, str):
            envelope = json.loads(envelope)
        found.append(envelope)
    return found


def _token(private: Ed25519PrivateKey) -> str:
    now = int(time.time())
    return sign_token(
        private,
        {
            "sub": "owner",
            "ns": NS,
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": str(ULID()),
        },
    )


def test_static_contracts():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in COPY_NAMES:
        assert name in copied
    assert "COPY stages /app/stages" in dockerfile
    assert "COPY routers /app/routers" in dockerfile
    assert "canaryd" not in (ROOT / "host/systemd/lar-shutdown.service").read_text(encoding="utf-8")
    assert "canaryd" not in (ROOT / "host/libexec/lar-shutdown-hook").read_text(encoding="utf-8")
    assert list((ROOT / "host/systemd").glob("*canaryd*")) == []

    compose = yaml.safe_load((ROOT / "compose/lar/s12.yml").read_text(encoding="utf-8"))
    service = compose["services"]["lar_core"]
    assert service["stop_grace_period"] == "90s"
    assert service["init"] is True
    assert "lar_handoff:/data/lar/handoff" in service["volumes"]
    assert "networks" not in service
    root = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ipv4_address: 172.20.0.40" in root

    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert nginx.count("proxy_pass http://172.20.0.40:8000;") >= 2
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s12_shutdown.py"' in allow
    router = (ROOT / "lar-core/routers/s12_shutdown.py").read_text(encoding="utf-8")
    assert "/confirm" not in router

    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "021_resilience.sql").read_text(encoding="utf-8")
    spec = importlib.util.spec_from_file_location(
        "ns_rls_s121", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.lint(sql) == []
    assert (migrations / "021_resilience.down.sql").is_file()
    assert (migrations / "021_resilience.manifest.yaml").is_file()
    assert "handoff_notes" not in (migrations / "006_sched.sql").read_text(encoding="utf-8")
    health_sql = (migrations / "008a_health.sql").read_text(encoding="utf-8")
    assert module.lint(health_sql) == []
    assert sorted(path.name for path in migrations.glob("011*")) == [
        "011_circadian.down.sql",
        "011_circadian.manifest.yaml",
        "011_circadian.sql",
    ]
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    assert module.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []

    unit = (ROOT / "host/systemd/lar-shutdown.service").read_text(encoding="utf-8")
    assert "Before=docker.service" in unit
    assert "ExecStop=/bin/bash /usr/local/libexec/lar/lar-shutdown-hook" in unit
    assert "L-S12.1" in unit
    hook = ROOT / "host/libexec/lar-shutdown-hook"
    assert hook.is_file()
    assert "L-S12.1" in hook.read_text(encoding="utf-8")
    subprocess.run(["bash", "-n", str(hook)], check=True)
    verified = subprocess.run(
        ["systemd-analyze", "verify", str(ROOT / "host/systemd/lar-shutdown.service")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    enabled = subprocess.run(
        ["systemctl", "is-enabled", "lar-shutdown.service"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert enabled.returncode != 0


def test_canary_echo_before_exit(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple] = []

    def fake_echo(run_id: str, token: str, status: str) -> str:
        calls.append((run_id, token, status, list(ritual._state["trace"])))
        return "OK"

    monkeypatch.setattr(canary, "echo", fake_echo)
    canary._open["run-s121"] = "ABCDEFGH"
    packed = ritual.shutdown(reason="SIGTERM")
    assert calls == [("run-s121", "ABCDEFGH", "shutdown", ["handoff"])]
    assert packed["trace"].index("handoff") < packed["trace"].index("canary")
    assert "run-s121" not in canary._open
    assert packed["canary_echoed"] == [{"run_id": "run-s121"}]


def test_stop_intake_and_close_leases(monkeypatch: pytest.MonkeyPatch):
    fired: list[str] = []

    def boom(self, trigger, now):
        fired.append("leased")
        return {}

    monkeypatch.setattr(Scheduler, "_fire", boom)
    sched = Scheduler(now=lambda: datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc))
    sched.add_trigger(
        {
            "id": "trig-s121",
            "ns": NS,
            "kind": "event",
            "spec": {"pattern": "lar.test.due"},
            "pending_events": ["lar.test.due"],
        }
    )
    packed = ritual.shutdown(reason="SIGTERM", scheduler=sched)
    assert sched.tick() == []
    assert fired == []
    held = ritual.hold_turn(NS, "please keep this sentence")
    assert held is not None
    assert held["message"] == "shutting down; your message is queued"
    assert held["executed"] is False
    blob = json.dumps(packed["note"])
    assert "please keep this sentence" not in blob
    assert ritual.queued_turns() == [{"ns": NS, "text": "please keep this sentence"}]


def test_shutdown_route_queues_turns():
    edge = Ed25519PrivateKey.generate()
    app = create_app(verifier=IdentityVerifier({"edge": edge.public_key()}), start_relay=False)
    client = TestClient(app)
    missing = client.post("/lar/v1/ops/shutdown", json={"reason": "host_shutdown"})
    assert missing.status_code == 401
    shut = client.post(
        "/lar/v1/ops/shutdown",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={"reason": "host_shutdown"},
    )
    assert shut.status_code == 200, shut.text
    assert shut.json()["executed"] is False
    assert shut.json()["reason"] == "host_shutdown"
    turn = client.post(
        "/lar/v1/turns",
        headers={"X-Lar-Identity": _token(edge), "X-Lar-NS": NS},
        json={"text": "queued during shutdown"},
    )
    assert turn.status_code == 200, turn.text
    assert turn.json()["message"] == "shutting down; your message is queued"
    assert turn.json()["executed"] is False
    paths = [getattr(route, "path", "") for route in app.routes]
    assert not any(path.endswith("/confirm") and "ops" in path for path in paths)


def test_kill_during_deep_work_resumes_plan_step(s121_pg: str, monkeypatch: pytest.MonkeyPatch):
    _wipe(s121_pg)
    _use_db(monkeypatch, s121_pg)
    calls: list[tuple] = []
    real = deepwork.stop

    def wrapped(job_id, reason):
        calls.append((job_id, reason))
        return real(job_id, reason)

    monkeypatch.setattr(deepwork, "stop", wrapped)
    job_id = _job(s121_pg, rounds=4)
    ref = deepwork.STORE.draft_ref(job_id, 4)
    deepwork.STORE.put(ref, "draft-body")
    deepwork.JOBS[job_id] = {
        "job_id": job_id,
        "ns": NS,
        "status": "drafting",
        "rounds": 4,
        "plan_step": 4,
        "max_rounds": 3,
        "stop_score": 0.8,
        "drafts": [{"version": 4, "ref": ref, "score": 0.4, "body": "draft-body"}],
        "best_draft_ref": ref,
        "summary": SUMMARY,
    }
    ritual.track(
        {
            "thread_id": job_id,
            "job_id": job_id,
            "ns": NS,
            "kind": "deep_work",
            "commit_class": False,
            "expected_s": 120,
            "plan_step": 4,
            "summary": SUMMARY,
            "mid_thought": SUMMARY,
        }
    )
    packed = ritual.shutdown(reason="SIGTERM")
    assert calls == [(job_id, "shutdown")]
    thread = packed["note"]["threads"][0]
    assert thread["state"] == "paused"
    assert thread["resume_hint_code"] == "plan_step_4"
    assert SUMMARY not in json.dumps(packed["note"])
    handoff = list(Path(os.environ["LAR_HANDOFF_DIR"]).glob("*.json"))
    assert handoff
    file_text = handoff[0].read_text(encoding="utf-8")
    assert SUMMARY in file_text
    with psycopg.connect(s121_pg) as conn:
        mid = conn.execute("SELECT mid_thought FROM lar.handoff_notes WHERE ns = %s", (NS,)).fetchone()
        kind = conn.execute(
            "SELECT kind FROM lar.activity WHERE ns = %s AND kind = 'shutdown'",
            (NS,),
        ).fetchone()
    assert mid is not None and mid[0] == SUMMARY
    assert kind is not None
    review = ritual.boot()
    assert review["title"] == "While I was down"
    assert review["executed"] is False
    decision = next(item for item in review["decisions"] if item["thread_id"] == job_id)
    assert decision["decision"] == "resume"
    assert decision["reason_code"] == "still_valid"
    assert decision["reason_line"] == "Still valid."
    assert decision["resume_hint_code"] == "plan_step_4"
    blob = json.dumps(_envelopes(s121_pg))
    assert SUMMARY not in blob
    assert any(item["type"] == "lar.ops.boot.resumed" and item["data"]["reason_code"] == "still_valid" for item in _envelopes(s121_pg))
    with psycopg.connect(s121_pg) as conn:
        count = conn.execute("SELECT count(*) FROM lar.cards WHERE ns = %s", (NS,)).fetchone()
    assert count is not None and count[0] == 1


def test_commit_class_returns_as_proposal(s121_pg: str, monkeypatch: pytest.MonkeyPatch):
    _wipe(s121_pg)
    _use_db(monkeypatch, s121_pg)
    thread_id = str(ULID())
    ritual.track(
        {
            "thread_id": thread_id,
            "ns": NS,
            "kind": "tool_call",
            "commit_class": True,
            "expected_s": 5,
            "summary": SECRET,
            "cancellable": True,
        }
    )
    packed = ritual.shutdown(reason="SIGTERM")
    assert packed["note"]["threads"][0]["commit_class"] is True
    assert packed["note"]["threads"][0]["state"] == "paused"
    assert SECRET not in json.dumps(packed["note"])
    review = ritual.boot()
    decision = next(item for item in review["decisions"] if item["thread_id"] == thread_id)
    assert decision["decision"] == "proposal"
    assert decision["reason_code"] == "commit_class"
    assert decision["executed"] is False
    assert decision["proposal_id"]
    with psycopg.connect(s121_pg) as conn:
        status = conn.execute(
            "SELECT status FROM lar.proposals WHERE id = %s",
            (decision["proposal_id"],),
        ).fetchone()
    assert status is not None and status[0] == "pending"
    types = [
        (item["type"], item.get("data"))
        for item in _envelopes(s121_pg)
        if (item.get("data") or {}).get("thread_id") == thread_id
    ]
    assert ("lar.ops.boot.abandoned", {"thread_id": thread_id, "reason_code": "commit_class"}) in types
    assert not any(name == "lar.ops.boot.resumed" for name, _data in types)
    assert SECRET not in json.dumps(_envelopes(s121_pg))
    flipped = ritual.flip(NS, thread_id, "resume")
    assert flipped["decision"] == "proposal"
    assert flipped["executed"] is False
    with psycopg.connect(s121_pg) as conn:
        again = conn.execute(
            "SELECT status FROM lar.proposals WHERE id = %s",
            (decision["proposal_id"],),
        ).fetchone()
    assert again is not None and again[0] == "pending"


def test_unclean_boot_reconstructs_crash(s121_pg: str, monkeypatch: pytest.MonkeyPatch):
    _wipe(s121_pg)
    _use_db(monkeypatch, s121_pg)
    job_id = _job(s121_pg, rounds=4, status="drafting")
    review = ritual.boot()
    assert review["reason"] == "crash"
    assert review["title"] == "While I was down"
    assert review["executed"] is False
    decision = next(item for item in review["decisions"] if item["thread_id"] == job_id)
    assert decision["resume_hint_code"] == "plan_step_4"
    assert decision["decision"] == "resume"
    assert ritual._state["result"] is None


def test_freeze_boot_reconstructs_floor_freeze(s121_pg: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _wipe(s121_pg)
    _use_db(monkeypatch, s121_pg)
    state = tmp_path / "frozen"
    state.write_text("state=FROZEN\ntrigger=console\n", encoding="utf-8")
    monkeypatch.setenv("LAR_FLOOR_STATE_FILE", str(state))
    job_id = _job(s121_pg, rounds=2, status="drafting")
    review = ritual.boot()
    assert review["reason"] == "floor_freeze"
    assert review["title"] == "While I was down"
    assert review["executed"] is False
    decision = next(item for item in review["decisions"] if item["thread_id"] == job_id)
    assert decision["resume_hint_code"] == "plan_step_2"
    assert ritual._state["result"] is None
    note = review["note_id"]
    with psycopg.connect(s121_pg) as conn:
        reason = conn.execute("SELECT reason FROM lar.handoff_notes WHERE id = %s", (note,)).fetchone()
    assert reason is not None and reason[0] == "floor_freeze"
