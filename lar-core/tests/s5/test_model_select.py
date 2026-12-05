"""S5.3 priors, hardware gate, offline shadow evals, and promotion patches."""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest
from ulid import ULID

from budget import SUBSCRIPTION_RUNNERS, scheduled_route
from interrupt import in_quiet_hours
from model_select import (
    LIVE_ROUTES,
    beta_counts,
    live_model_call,
    load_cases,
    load_hardware,
    load_priors,
    local_fits,
    memory_cap_mb,
    promote,
    record_outcome,
    select_model,
    shadow_case,
)
from scheduler import start_scheduled

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001b_namespaces.sql",
    "006_sched.sql",
)
PHRASES = (
    "SYNTHETIC-PUBLIC-MEETING-NOTE",
    "SYNTHETIC-LOCAL-ONLY-PHRASE",
    "SYNTHETIC-CLOUD-OK-NOTE",
)
COPY_NAMES = (
    "scheduler.py",
    "interrupt.py",
    "budget.py",
    "model_select.py",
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


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55620")
    if chosen in {"55432", "5432", "55442"}:
        chosen = "55620"
    if chosen == "55621":
        return ["55621"]
    return [chosen, "55621"]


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
        pytest.fail("S5.3 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s53-pg-{port}"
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
            "-e", "POSTGRES_PASSWORD=lar_s53_test",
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
    url = f"postgresql://postgres:lar_s53_test@127.0.0.1:{port}/lar"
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
def s53_pg():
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


def _board() -> dict:
    return {
        "n0": 10,
        "priors": [
            {
                "task_type": "summarize_mail",
                "model": "lar-default",
                "p": 0.75,
                "privacy": "cloud_ok",
                "latency_ms": 900,
                "cost_eur": 0.002,
                "local": False,
                "size_mb": None,
            },
            {
                "task_type": "summarize_mail",
                "model": "lar-deep",
                "p": 0.75,
                "privacy": "cloud_ok",
                "latency_ms": 2500,
                "cost_eur": 0.05,
                "local": False,
                "size_mb": None,
            },
            {
                "task_type": "summarize_mail",
                "model": "lar-local",
                "p": 0.5,
                "privacy": "local_only",
                "latency_ms": 2000,
                "cost_eur": 0,
                "local": True,
                "size_mb": 900,
            },
        ],
    }


def test_beta_prior_math_matches_the_yaml():
    assert beta_counts(0.75, 10) == (8.5, 3.5)
    assert beta_counts(0.5, 10) == (6.0, 6.0)
    loaded = load_priors()
    assert loaded["n0"] == 10
    assert loaded["priors"]
    for row in loaded["priors"]:
        alpha, beta = beta_counts(row["p"], loaded["n0"])
        assert alpha == 1 + row["p"] * loaded["n0"]
        assert beta == 1 + (1 - row["p"]) * loaded["n0"]


def test_thompson_stays_inside_privacy_budget_and_latency():
    fitting = {"ollama_mem_mb": 2048, "models": [{"name": "lar-local", "size_mb": 900}]}
    first = select_model(
        "summarize_mail",
        privacy="local_only",
        budget_eur=1,
        latency_ms=10_000,
        hardware=fitting,
        rng=random.Random(1),
        priors=_board(),
        posteriors={"lar-deep": (1000.0, 1.0), "lar-default": (1000.0, 1.0)},
    )
    again = select_model(
        "summarize_mail",
        privacy="local_only",
        budget_eur=1,
        latency_ms=10_000,
        hardware=fitting,
        rng=random.Random(1),
        priors=_board(),
        posteriors={"lar-deep": (1000.0, 1.0), "lar-default": (1000.0, 1.0)},
    )
    assert first == again
    assert first["alias"] == "lar-local"
    assert first["rejected"]["lar-deep"] == "privacy"
    assert first["rejected"]["lar-default"] == "privacy"
    assert first["hot_swap"] is False
    tight = select_model(
        "summarize_mail",
        privacy="cloud_ok",
        budget_eur=0.01,
        latency_ms=1000,
        hardware={"ollama_mem_mb": 2048, "models": []},
        rng=random.Random(2),
        priors=_board(),
    )
    assert tight["alias"] == "lar-default"
    assert tight["rejected"]["lar-deep"] == "budget"
    assert tight["rejected"]["lar-local"] == "hardware"
    slow = select_model(
        "summarize_mail",
        privacy="cloud_ok",
        budget_eur=1,
        latency_ms=500,
        hardware=fitting,
        rng=random.Random(3),
        priors=_board(),
    )
    assert slow["alias"] is None
    assert slow["rejected"]["lar-default"] == "latency"
    assert slow["rejected"]["lar-deep"] == "latency"


def test_hardware_refuses_a_local_model_over_the_cap():
    hardware = load_hardware()
    assert hardware["ollama_mem_mb"] == 2048
    assert hardware["models"] == []
    cap = memory_cap_mb(hardware)
    assert cap == 0.8 * 2048
    assert local_fits("lar-local", hardware, 900) is False
    over = {"ollama_mem_mb": 2048, "models": [{"name": "lar-local", "size_mb": 2000}]}
    assert 2000 > cap
    assert local_fits("lar-local", over, 900) is False
    fitting = {"ollama_mem_mb": 2048, "models": [{"name": "lar-local", "size_mb": cap}]}
    assert local_fits("lar-local", fitting) is True
    refused = select_model(
        "summarize_mail",
        privacy="local_only",
        budget_eur=1,
        latency_ms=10_000,
        hardware=over,
        rng=random.Random(4),
        priors=_board(),
    )
    assert refused["alias"] is None
    assert refused["rejected"]["lar-local"] == "hardware"


def test_promotion_writes_a_patch_and_does_not_edit_litellm(tmp_path: Path):
    config = ROOT / "litellm/config.yaml"
    before = hashlib.sha256(config.read_bytes()).hexdigest()
    routes = dict(LIVE_ROUTES)
    held = promote(
        "summarize_mail",
        "lar-default",
        "lar-fast",
        16,
        30,
        0,
        patch_path=tmp_path / "held.json",
        namespace="sebastian",
    )
    assert held["promoted"] is False
    assert held["hot_swap"] is False
    assert not (tmp_path / "held.json").exists()
    short = promote(
        "summarize_mail",
        "lar-default",
        "lar-fast",
        29,
        29,
        0,
        patch_path=tmp_path / "short.json",
        namespace="sebastian",
    )
    assert short["promoted"] is False
    regressed = promote(
        "summarize_mail",
        "lar-default",
        "lar-fast",
        30,
        30,
        1,
        patch_path=tmp_path / "regressed.json",
        namespace="sebastian",
    )
    assert regressed["promoted"] is False
    ready = promote(
        "summarize_mail",
        "lar-default",
        "lar-fast",
        17,
        30,
        0,
        patch_path=tmp_path / "ready.json",
        namespace="sebastian",
    )
    assert ready["promoted"] is True
    assert ready["hot_swap"] is False
    assert ready["config_unchanged"] is True
    patch = json.loads((tmp_path / "ready.json").read_text(encoding="utf-8"))
    assert patch["status"] == "pending"
    assert patch["challenger"] == "lar-fast"
    assert ready["event"]["data"] == {}
    assert ready["event"]["type"] == "lar.model.selection.promoted"
    assert LIVE_ROUTES == routes == {}
    after = hashlib.sha256(config.read_bytes()).hexdigest()
    assert after == before


def test_shadow_result_does_not_send_local_only_to_cloud(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []

    def boom(*_args, **_kwargs):
        calls.append("live")
        raise AssertionError("live call")

    monkeypatch.setattr("model_select.live_model_call", boom)
    cases = {row["case_id"]: row for row in load_cases()}
    blocked = shadow_case(cases["route-0002"], "lar-default", namespace="sebastian")
    assert blocked["sent"] is False
    assert blocked["skipped"] == "local_only"
    assert blocked["event"]["data"] == {}
    local = shadow_case(cases["route-0002"], "lar-local", namespace="sebastian")
    assert local["sent"] is False
    assert local["offline"] is True
    assert local["event"]["data"] == {}
    public = shadow_case(cases["route-0001"], "lar-default", namespace="sebastian")
    assert public["sent"] is False
    assert public["offline"] is True
    assert calls == []
    blob = json.dumps({"blocked": blocked, "local": local, "public": public})
    for phrase in PHRASES:
        assert phrase not in blob
    with pytest.raises(RuntimeError):
        live_model_call("lar-default", cases["route-0002"])


def test_posterior_updates_alpha_beta_in_place(s53_pg: str):
    alpha, beta = beta_counts(0.75, 10)
    with psycopg.connect(s53_pg) as conn:
        conn.execute(
            """
            INSERT INTO lar.model_posteriors (task_type, model, alpha, beta)
            VALUES (%s, %s, %s, %s)
            """,
            ("summarize_mail", "lar-default", alpha, beta),
        )
        conn.commit()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            success = record_outcome(conn, "summarize_mail", "lar-default", True)
        assert success["alpha"] == alpha + 1
        assert success["beta"] == beta
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            failure = record_outcome(conn, "summarize_mail", "lar-default", False)
        assert failure["alpha"] == alpha + 1
        assert failure["beta"] == beta + 1
        columns = {
            row[0]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'lar' AND table_name = 'model_posteriors'
                """
            )
        }
        assert "ns" not in columns
        count = conn.execute("SELECT count(*) FROM lar.model_posteriors").fetchone()
        assert count is not None and count[0] == 1


def test_unconfirmed_scheduler_still_proposes(s53_pg: str):
    with psycopg.connect(s53_pg) as conn:
        result = start_scheduled(
            "sebastian",
            {"id": "trig_s53", "ns": "sebastian", "confirmed_by": None},
            str(ULID()),
            conn=conn,
            exp=2_000_000_000,
        )
    assert result["run"]["act"] is None
    assert result["run"].get("refused") in (None, False)
    assert result["commit"]["decision"] == "allow_as_proposal"
    assert result["commit"]["executed"] is False
    assert result["executed"] is False


def test_quiet_hours_and_subscription_runners_still_hold():
    zone = ZoneInfo("Europe/Zurich")
    assert in_quiet_hours(datetime(2026, 12, 5, 22, 0, tzinfo=zone)) is True
    assert in_quiet_hours(datetime(2026, 12, 5, 6, 59, tzinfo=zone)) is True
    assert in_quiet_hours(datetime(2026, 12, 5, 7, 0, tzinfo=zone)) is False
    assert in_quiet_hours(datetime(2026, 12, 5, 21, 59, tzinfo=zone)) is False
    for runner in SUBSCRIPTION_RUNNERS:
        chosen = scheduled_route(runner, {"ratio": 0})
        assert chosen["route"] not in SUBSCRIPTION_RUNNERS
    text = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    assert 'os.environ.get("LAR_SCHEDULER_DISABLE") == "1"' in text


def test_dockerfile_keeps_existing_modules():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    for name in COPY_NAMES:
        assert name in text
    assert "COPY stages /app/stages" in text
    assert "COPY routers /app/routers" in text
    assert not (ROOT / "lar-core/routers/s5_select.py").exists()
