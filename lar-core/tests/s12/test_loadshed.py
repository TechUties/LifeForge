"""S12.2 load shedding. Ephemeral Postgres only. Not the live stack database."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
import yaml
from ulid import ULID

import canary
import deepwork
import dispatcher
import llm
import loadshed
from app import create_app
from attention_queue import AttentionQueue
from dispatcher import dispatch_turn
from loadshed import FAILURE, REQUIRED_NEVER, ROADMAP_ORDER, LoadShed, load_policy, policy_problems
from projector import Projector
from pwa_push import MemoryStore, note_sse, send

ROOT = Path(__file__).resolve().parents[3]
NS = "sebastian"
T0 = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
COPY_BEFORE = (
    "app.py",
    "classify.py",
    "identity.py",
    "lar_bus.py",
    "llm.py",
    "redact.py",
    "route_check.py",
    "route_decide.py",
    "secrets.py",
    "projector.py",
    "dispatcher.py",
    "attention_queue.py",
    "memory.py",
    "namespaces.py",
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
    "deepwork.py",
    "model_select.py",
    "intake.py",
    "provenance.py",
    "crossref.py",
    "envprofile.py",
    "location.py",
    "export.py",
    "artifacts.py",
    "correction.py",
    "dissent.py",
    "urgency.py",
    "lar_delegation.py",
    "values.py",
    "limits.py",
    "health.py",
    "diagnose.py",
    "ritual.py",
    "rhythm.py",
    "semdiff.py",
    "lang.py",
)
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001b_namespaces.sql",
    "002_registry_proposals.sql",
    "003_cards.sql",
    "006_sched.sql",
    "006b_deepwork.sql",
    "007_trust.sql",
)
FORBIDDEN_DATA = {"content", "text", "title", "body", "message", "preview", "statement", "transcript", "summary"}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    monkeypatch.delenv("LAR_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAR_DB_URL", raising=False)
    loadshed.reset()
    deepwork.JOBS.clear()
    yield
    loadshed.reset()
    deepwork.JOBS.clear()


def _port() -> str:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55750")
    if chosen in {"55432", "55442", "5432"}:
        chosen = "55750"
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
        pytest.fail("S12.2 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s122-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s122_test",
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
    url = f"postgresql://postgres:lar_s122_test@127.0.0.1:{port}/lar"
    if not _ready(url):
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("ephemeral Postgres did not become ready")
    return url, container


@pytest.fixture(scope="module")
def s122_pg():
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


def _feed(shed: LoadShed, moment: datetime, *, cpu: float = 0.2, ram: float = 0.2, budget: float = 1.0) -> int:
    shed.ingest(now=moment, cpu=cpu, ram=ram, budget=budget)
    return shed.evaluate(moment)


def _controller(**kwargs: object) -> LoadShed:
    shed = LoadShed(namespaces=[NS], **kwargs)  # type: ignore[arg-type]
    loadshed.bind(shed)
    return shed


def test_policy_order_and_never_shed_check():
    policy = load_policy()
    assert policy_problems(policy) == []
    assert policy_problems() == []
    assert [tuple(group) for group in loadshed.shed_order(policy)] == list(ROADMAP_ORDER)
    never = set(policy["never_shed"])
    for name in REQUIRED_NEVER:
        assert name in never
    for name in (
        "confirm_tokens",
        "activity_log",
        "bus_relay",
        "floor_spool",
    ):
        assert name in never
    flat = [item for group in ROADMAP_ORDER for item in group]
    assert never.isdisjoint(flat)


def test_ci_check_fails_when_a_gate_can_be_shed():
    policy = load_policy()
    broken = {
        "triggers": policy["triggers"],
        "order": [
            {"level": 1, "shed": ["deep_work_background_passes", "human_gates", "conversation_loop"]},
            {"level": 2, "shed": ["proposals"]},
            {"level": 3, "shed": ["canary_echo", "attention_queue"]},
        ],
        "never_shed": ["conversation_loop"],
    }
    problems = policy_problems(broken)
    for name in REQUIRED_NEVER:
        assert any(name in item for item in problems)
    shed = LoadShed(policy=broken, namespaces=[NS])
    shed.level = 3
    for name in REQUIRED_NEVER:
        assert shed.allowed(name)


def test_cpu_ram_and_budget_traces_shed_in_order_and_restore_with_hysteresis():
    shed = _controller()
    assert shed.evaluate(T0) == 0
    assert shed.events == []

    cpu_at = T0 + timedelta(seconds=61)
    assert _feed(shed, cpu_at, cpu=0.90) == 1
    assert shed.shed_classes() == list(ROADMAP_ORDER[0])
    assert shed.events[-1]["type"] == "lar.ops.load.shed"
    assert shed.events[-1]["data"]["trigger"] == "cpu"
    assert shed.events[-1]["data"]["level"] == 1
    assert not shed.allowed("deep_work_background_passes")
    assert not shed.allowed("self_critique_extra_rounds")
    assert shed.allowed("non_urgent_notifications")
    assert shed.allowed("parallel_subagents")

    ram_at = cpu_at + timedelta(seconds=61)
    assert _feed(shed, ram_at, cpu=0.90, ram=0.95) == 2
    assert shed.shed_classes() == list(ROADMAP_ORDER[0] + ROADMAP_ORDER[1])
    assert shed.events[-1]["data"]["trigger"] == "ram"
    assert shed.events[-1]["data"]["level"] == 2
    assert not shed.allowed("non_urgent_notifications")
    assert not shed.allowed("rhythm_recompute")
    assert shed.allowed("parallel_subagents")
    assert shed.allowed("speculative_quick_lane")

    budget_at = ram_at + timedelta(seconds=61)
    assert _feed(shed, budget_at, cpu=0.90, ram=0.95, budget=1.8) == 3
    assert shed.shed_classes() == [name for group in ROADMAP_ORDER for name in group]
    assert shed.events[-1]["data"]["trigger"] == "budget"
    assert not shed.allowed("prefetch")
    assert not shed.allowed("speculative_quick_lane")
    for name in REQUIRED_NEVER:
        assert shed.allowed(name)
    for name in shed.policy["never_shed"]:
        assert shed.allowed(name)

    cool = budget_at + timedelta(seconds=70)
    assert _feed(shed, cool, cpu=0.40, ram=0.40, budget=1.0) == 3
    assert _feed(shed, cool + timedelta(minutes=9), cpu=0.40, ram=0.40, budget=1.0) == 3
    assert _feed(shed, cool + timedelta(minutes=10), cpu=0.40, ram=0.40, budget=1.0) == 2
    assert shed.events[-1]["type"] == "lar.ops.load.restored"
    assert shed.events[-1]["data"]["level"] == 2
    assert not shed.allowed("place_inference")
    step = cool + timedelta(minutes=10)
    assert _feed(shed, step + timedelta(minutes=10), cpu=0.40, ram=0.40, budget=1.0) == 1
    assert _feed(shed, step + timedelta(minutes=20), cpu=0.40, ram=0.40, budget=1.0) == 0
    assert shed.events[-1]["type"] == "lar.ops.load.restored"
    assert shed.events[-1]["data"]["level"] == 0
    assert shed.allowed("deep_work_background_passes")
    assert shed.allowed("parallel_subagents")

    for event in shed.events:
        data = event["data"]
        assert set(data) <= {"level", "trigger", "value", "paused_jobs"}
        assert set(data) == {"level", "trigger", "value", "paused_jobs"}
        assert data["trigger"] in {"cpu", "ram", "budget"}
        assert isinstance(data["level"], int)
        assert isinstance(data["value"], float)
        assert isinstance(data["paused_jobs"], int)
        assert not FORBIDDEN_DATA.intersection(data)
        assert event["namespace"] == NS
        blob = json.dumps(data)
        assert "paused 2" not in blob
        assert "%" not in blob
    shed_rows = [row for row in shed.activity if row["action"] == "load.shed"]
    assert [row["failure_class"] for row in shed_rows] == [
        FAILURE["cpu"],
        FAILURE["ram"],
        FAILURE["budget"],
    ]
    for row in shed.activity:
        assert row["why"] is None
        assert row["target"]
        assert " " not in row["action"]
        assert row["failure_class"] in set(FAILURE.values()) | {None}
        assert row["ns"] == NS


def test_one_hot_trigger_keeps_stepping_until_the_top():
    shed = _controller()
    moment = T0
    assert shed.evaluate(moment) == 0
    for level in (1, 2, 3):
        moment += timedelta(seconds=15)
        assert _feed(shed, moment, cpu=0.92, ram=0.2, budget=1.0) == level
        assert shed.events[-1]["data"]["trigger"] == "cpu"
    assert not shed.allowed("shadow_evals")
    assert not shed.allowed("parallel_subagents")


def test_band_between_bounds_does_not_flap():
    shed = _controller()
    assert shed.evaluate(T0) == 0
    raised = T0 + timedelta(seconds=15)
    assert _feed(shed, raised, cpu=0.90) == 1
    band = raised + timedelta(seconds=61)
    assert _feed(shed, band, cpu=0.70, ram=0.2, budget=1.0) == 1
    assert _feed(shed, band + timedelta(minutes=10), cpu=0.70, ram=0.2, budget=1.0) == 1
    assert shed.events[-1]["type"] == "lar.ops.load.shed"


def test_paused_deep_work_checkpoints_and_resumes_after_hysteresis():
    shed = _controller()
    job_id = str(ULID())
    deepwork.JOBS[job_id] = {
        "job_id": job_id,
        "ns": NS,
        "status": "drafting",
        "drafts": [],
    }
    assert shed.evaluate(T0) == 0
    raised = T0 + timedelta(seconds=15)
    assert _feed(shed, raised, cpu=0.91) == 1
    job = deepwork.JOBS[job_id]
    assert job["status"] == "stopped"
    assert job["stop_reason"] == "shed"
    assert job["checkpoint_id"]
    assert shed.events[-1]["data"]["paused_jobs"] == 1
    cool = raised + timedelta(seconds=70)
    assert _feed(shed, cool, cpu=0.4, ram=0.4, budget=1.0) == 1
    assert _feed(shed, cool + timedelta(minutes=10), cpu=0.4, ram=0.4, budget=1.0) == 0
    assert job["shed_resume"] is True
    assert shed.allowed("deep_work_background_passes")
    assert job_id in shed.resumed


def test_static_contracts_keep_the_copy_union_and_the_upstream():
    import inspect

    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = [line for line in dockerfile.splitlines() if line.startswith("COPY app.py")][0]
    for name in (*COPY_BEFORE, "loadshed.py"):
        assert name in copied
    source = inspect.getsource(create_app)
    assert source.find("from ritual import reset") < source.find("reset_loadshed")
    assert source.find("reset()") < source.find("reset_loadshed")
    create_app()
    assert not (ROOT / "lar-core/routers/s12_loadshed.py").exists()
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    compose = yaml.safe_load((ROOT / "compose/lar/s12.yml").read_text(encoding="utf-8"))
    service = compose["services"]["lar_core"]
    assert service["stop_grace_period"] == "90s"
    assert service["init"] is True
    assert "lar_handoff:/data/lar/handoff" in service["volumes"]
    assert "networks" not in service
    migrations = ROOT / "personal-assistant/lar/migrations"
    expected = {
        "008b": [
            "008b_storage.down.sql",
            "008b_storage.manifest.yaml",
            "008b_storage.sql",
        ],
        "008c": [
            "008c_delivery.down.sql",
            "008c_delivery.manifest.yaml",
            "008c_delivery.sql",
        ],
        "011": [
            "011_circadian.down.sql",
            "011_circadian.manifest.yaml",
            "011_circadian.sql",
        ],
        "026": [
            "026_witness.down.sql",
            "026_witness.manifest.yaml",
            "026_witness.sql",
        ],
        "015": [
            "015_attention.down.sql",
            "015_attention.manifest.yaml",
            "015_attention.sql",
        ],
    }
    spec = importlib.util.spec_from_file_location(
        "ns_rls_loadshed", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    for stem, names in expected.items():
        assert sorted(path.name for path in migrations.glob(f"{stem}*")) == names
        up = next(name for name in names if name.endswith(".sql") and ".down." not in name)
        assert lint_mod.lint((migrations / up).read_text(encoding="utf-8")) == []
    for prefix in ("021b",):
        assert list(migrations.glob(f"{prefix}*")) == []
    assert not (migrations / "021_reflection.sql").exists()
    for name in ("road.py",):
        assert not (ROOT / "lar-core" / name).exists()
    resilience = (migrations / "021_resilience.sql").read_text(encoding="utf-8")
    assert "loadshed" not in resilience


def test_notifier_holds_non_urgent_and_still_sends_interrupts():
    shed = _controller()
    store = MemoryStore()
    card_id = str(ULID())
    quiet = {"card_id": card_id, "kind": "urgency_review", "state": "needs_you", "sensitivity": "personal"}
    loud = {
        "card_id": str(ULID()),
        "kind": "dissent",
        "state": "needs_you",
        "sensitivity": "personal",
        "ui": {"priority": "interrupt"},
    }
    note_sse(NS, True)
    try:
        assert send(NS, quiet, store=store)["channel"] == "sse"
        shed.level = 1
        assert send(NS, quiet, store=store)["channel"] == "sse"
        shed.level = 2
        held = send(NS, quiet, store=store)
        assert held == {"channel": "queued", "gate": "loadshed"}
        assert shed.holds[-1]["task_class"] == "non_urgent_notifications"
        assert shed.holds[-1]["ref"] == card_id
        assert shed.attention.state(NS)["queue_len"] == 1
        assert send(NS, loud, store=store)["channel"] == "sse"
    finally:
        note_sse(NS, False)


def test_sub_agent_pool_holds_and_the_turn_still_runs(monkeypatch: pytest.MonkeyPatch):
    shed = _controller()
    shed.level = 3
    calls: list[str] = []
    seen: list[str] = []

    def _llm(ns: str, purpose: str, *args: object, **kwargs: object) -> dict[str, str]:
        calls.append(purpose)
        return {"route": "lar-local"}

    monkeypatch.setattr(canary, "stage", lambda ns, run_id: seen.append("stage"))
    monkeypatch.setattr(
        canary,
        "on_run_finished",
        lambda event: seen.append("echo:" + event["data"]["status"]),
    )
    token = {"iss": "edge", "sub": "owner", "jti": str(ULID())}
    branches = [
        {"tool": "lookup", "delay_s": 0, "call_id": str(ULID())},
        {"tool": "lookup", "delay_s": 0, "call_id": str(ULID())},
    ]
    board = Projector()
    result = dispatch_turn(
        NS,
        {"sub": "owner", "exp": 100},
        token,
        text="list tasks",
        scope_valid=lambda *args: True,
        projector=board,
        branches=branches,
        deadline_s=1,
        llm=_llm,
        clearance=lambda *args, **kwargs: "cloud_ok",
        decide=lambda *args, **kwargs: {"alias": "lar-deep", "decision_id": str(ULID())},
    )
    assert result["executed"] is False
    assert result["quick"] is None
    assert result["branches"]["held"] is True
    assert result["branches"]["done"] == []
    assert calls == ["turn"]
    assert seen == ["stage", "echo:ok"]
    assert {item["task_class"] for item in shed.holds} >= {"parallel_subagents", "speculative_quick_lane"}
    answer = board._run_card(NS, result["run"]["run_id"])
    assert answer["state"] == "settled"

    published: list[dict] = []
    committed = dispatch_turn(
        NS,
        {"sub": "owner", "exp": 100},
        token,
        text="delete the overdue task",
        scope_valid=lambda *args: True,
        projector=Projector(),
        publish=published.append,
        llm=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("commit must not call a model")),
        clearance=lambda *args, **kwargs: "local_only",
        decide=lambda *args, **kwargs: {"alias": "lar-local"},
    )
    assert committed["executed"] is False
    assert committed["effect"]["decision"] == "allow_as_proposal"
    assert committed["effect"]["executed"] is False


def test_deep_work_holds_and_proposals_and_edge_confirm_still_run(
    s122_pg: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LAR_DATABASE_URL", s122_pg)
    monkeypatch.setenv("LAR_MIGRATE_TEST_PG_PORT", "55750")
    calls: list[str] = []

    def _call(ns: str, purpose: str, *args: object, **kwargs: object) -> dict[str, object]:
        calls.append(purpose)
        return {"route": "lar-local", "text": json.dumps({"score": 0.1, "issues": []}), "cost_eur": 0}

    monkeypatch.setattr(llm, "call", _call)
    shed = _controller()
    shed.level = 3
    with psycopg.connect(s122_pg) as conn:
        held = deepwork.create_job(conn, NS, "owner", {"standing": False, "goal": "draft", "sources": []})
    assert calls == []
    assert held["ran"] is False
    assert held["status"] == "stopped"
    assert held["stop_reason"] == "shed"
    stored = deepwork.JOBS[held["job_id"]]
    assert stored["checkpoint_id"]
    assert shed.holds[-1]["task_class"] == "deep_work_background_passes"
    assert shed.holds[-1]["ref"] == held["job_id"]

    calls.clear()
    with psycopg.connect(s122_pg) as conn:
        proposed = deepwork.create_job(conn, NS, "owner", {"standing": True, "goal": "standing"})
    assert proposed["status"] == "proposed"
    assert proposed["proposal_id"]
    assert calls == []

    policy = load_policy()
    narrowed = {
        "triggers": policy["triggers"],
        "order": [
            {"level": 1, "shed": ["self_critique_extra_rounds"]},
            {"level": 2, "shed": []},
            {"level": 3, "shed": []},
        ],
        "never_shed": list(policy["never_shed"]),
    }
    extra = LoadShed(policy=narrowed, namespaces=[NS])
    extra.level = 1
    loadshed.bind(extra)
    calls.clear()
    with psycopg.connect(s122_pg) as conn:
        partial = deepwork.create_job(
            conn,
            NS,
            "owner",
            {
                "standing": False,
                "max_rounds": 3,
                "stop_score": 0.99,
                "sources": [{"source_id": "s1", "text": "revenue 10"}],
                "goal": "revise",
            },
        )
    assert partial["rounds"] == 1
    assert partial["stop_reason"] == "shed"
    assert calls == ["deepwork.draft", "deepwork.critique"]
    assert extra.holds[-1]["task_class"] == "self_critique_extra_rounds"
    assert deepwork.JOBS[partial["job_id"]]["checkpoint_id"]

    loadshed.bind(shed)
    with psycopg.connect(s122_pg) as conn:
        recorded = deepwork.record_deadline(conn, NS, "by 2026-12-20", urgency=0.9)
        confirmed = deepwork.confirm_deadline(conn, NS, recorded["task_id"], "owner")
    assert recorded["deadline_hard"] is False
    assert confirmed["deadline_hard"] is True


def test_activity_and_events_persist_on_the_ephemeral_database(
    s122_pg: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LAR_DATABASE_URL", s122_pg)
    monkeypatch.setenv("LAR_MIGRATE_TEST_PG_PORT", "55750")
    shed = LoadShed(namespaces=[NS], persist=True)
    loadshed.bind(shed)
    assert shed.evaluate(T0) == 0
    assert _feed(shed, T0 + timedelta(seconds=15), cpu=0.93) == 1
    with psycopg.connect(s122_pg) as conn:
        activity = conn.execute(
            "SELECT action, target, failure_class, why, kind FROM lar.activity WHERE ns = %s",
            (NS,),
        ).fetchall()
        envelopes = conn.execute("SELECT envelope FROM lar.events").fetchall()
    assert len(activity) == 1
    action, target, failure, why, kind = activity[0]
    assert action == "load.shed"
    assert failure == "RATE_LIMITED"
    assert why is None
    assert kind == "load"
    assert target
    found = []
    for (envelope,) in envelopes:
        if isinstance(envelope, str):
            envelope = json.loads(envelope)
        if envelope.get("type") == "lar.ops.load.shed":
            found.append(envelope)
    assert len(found) == 1
    assert found[0]["namespace"] == NS
    assert found[0]["data"]["level"] == 1
    assert found[0]["data"]["trigger"] == "cpu"
    assert found[0]["data"]["paused_jobs"] == 0
    assert found[0]["data"]["value"] == pytest.approx(0.93)
    assert set(found[0]["data"]) == {"level", "trigger", "value", "paused_jobs"}
    assert found[0]["id"] == target


def test_callers_use_the_attention_queue_they_were_given():
    shed = _controller()
    shed.level = 3
    queue = AttentionQueue()
    ref = str(ULID())
    held = shed.hold(NS, "parallel_subagents", ref, attention=queue)
    assert held["held"] is True
    assert queue.state(NS)["queue_len"] == 1
    assert dispatcher._start_pool(NS, ref, [{"tool": "lookup", "delay_s": 0}], 1.0)["held"] is True
