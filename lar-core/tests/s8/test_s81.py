"""S8.1 health sampler, diagnosis, and migration.

Live stop of lar_bus (L-S8.1) is parked. These tests use fixtures.
ntfy chart delivery is S8.4. net.protected_ratio classification is S8.5.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from diagnose import DiagnosisEngine, chart_svg
from health import (
    STAGED_SENTENCE,
    container_samples,
    drill_events,
    read_container_stats,
    send_heartbeat,
    staged_card,
)
from identity import IdentityVerifier, sign_token
from model_select import record_outcome, shadow_case

ROOT = Path(__file__).resolve().parents[3]
PORT = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55660")
if PORT in {"55432", "55442", "5432"}:
    PORT = "55660"
START = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _series(metric: str, labels: dict, values: list[float], start: datetime, unit: str) -> list[dict]:
    return [
        {
            "ts": start + timedelta(seconds=30 * index),
            "metric": metric,
            "labels": labels,
            "value": value,
            "unit": unit,
        }
        for index, value in enumerate(values)
    ]


def _engine(**kwargs) -> DiagnosisEngine:
    return DiagnosisEngine(namespace="shared", **kwargs)


def test_three_sample_rule_holds_for_z_and_hard_limits():
    calm = _engine()
    calm.load(_series("bus.group_lag", {"group": "ui"}, [600, 600], START, "count"))
    assert calm.diagnosis is None
    opened = _engine()
    opened.load(_series("bus.group_lag", {"group": "ui"}, [600, 600, 10], START, "count"))
    assert opened.diagnosis is None
    hard = _engine()
    hard.load(_series("bus.group_lag", {"group": "ui"}, [600, 600, 600], START, "count"))
    assert hard.diagnosis is not None
    assert hard.diagnosis["verdict"]
    baseline = _series("container.cpu_pct", {"service": "lar_core"}, [10] * 6 + [100, 100], START, "pct")
    short = _engine()
    short.load(baseline)
    assert short.diagnosis is None
    long = _engine()
    long.load(_series("container.cpu_pct", {"service": "lar_core"}, [10] * 6 + [100, 100, 100], START, "pct"))
    assert long.diagnosis is not None


def test_classifier_classes_and_bus_missing_for_two_minutes():
    start = START
    resource = _engine()
    resource.load(
        _series("container.cpu_pct", {"service": "lar_core"}, [10] * 6 + [95] * 3, start, "pct")
        + _series("container.cpu_pct", {"service": "lar_bus"}, [10] * 6 + [95] * 3, start + timedelta(seconds=1), "pct")
    )
    assert resource.diagnosis["verdict"] == "resource_spike"

    connector = _engine()
    connector.load(
        _series("tool.error_rate", {"tool": "mail"}, [0.01] * 6 + [0.9] * 3, start, "ratio")
        + _series("tool.error_rate", {"tool": "calendar"}, [0.01] * 9, start + timedelta(seconds=1), "ratio")
    )
    assert connector.diagnosis["verdict"] == "connector_misbehaving"

    upstream_rows = (
        _series("container.cpu_pct", {"service": "lar_core"}, [10] * 12, start, "pct")
        + _series("model.ttft_ms", {"alias": "lar-fast", "q": "p95"}, [100] * 6 + [400] * 3, start, "ms")
        + _series("model.ttft_ms", {"alias": "lar-default", "q": "p95"}, [100] * 6 + [400] * 3, start + timedelta(seconds=1), "ms")
    )
    upstream = _engine()
    upstream.load(upstream_rows)
    assert upstream.diagnosis["verdict"] == "upstream_slowdown"

    first_spike = start + timedelta(seconds=30 * 6)
    regression = _engine(migrations=[first_spike - timedelta(minutes=10)])
    regression.load(upstream_rows)
    assert regression.diagnosis["verdict"] == "self_regression"

    network = _engine()
    network.load(_series("net.vpn_up", {}, [0, 0, 0, 0], start, "bool"))
    assert network.diagnosis["verdict"] == "network"

    missing = _series("source.unavailable", {"source": "lar_bus"}, [1, 1, 1, 1, 1], start, "bool")
    recovered = _series("source.unavailable", {"source": "lar_bus"}, [0, 0, 0], start + timedelta(seconds=150), "bool")
    bus = _engine()
    bus.load(missing + recovered)
    diagnosis = bus.diagnosis
    assert diagnosis["verdict"] == "unknown"
    assert diagnosis["severity"] == "crit"
    assert diagnosis["closed_at"]
    assert diagnosis["charts"][0]["baseline_band"] is True
    assert diagnosis["charts"][0]["metric"] == "source.unavailable"
    svg = chart_svg(diagnosis["charts"][0], missing + recovered)
    assert "<svg" in svg and "baseline-band" in svg and "source.unavailable" in svg
    assert "chart.js" not in svg and "plotly" not in svg
    assert (missing[-1]["ts"] - missing[0]["ts"]).total_seconds() == 120
    health_events = [event for event in bus.events if event["type"].startswith("lar.health.")]
    assert {event["type"] for event in health_events} >= {
        "lar.health.anomaly",
        "lar.health.diagnosis.opened",
        "lar.health.diagnosis.closed",
    }
    for event in health_events:
        assert event["data"] == {}
        assert event["subject"] == diagnosis["diagnosis_id"]
    assert bus.cards[0]["state"] == "needs_you"
    assert bus.cards[0]["charts"]
    assert bus.scored[0]["event"]["data"] == {}


def test_hostd_absence_heartbeat_drills_and_staged_card(tmp_path: Path):
    assert read_container_stats(str(tmp_path / "missing.sock")) is None
    skipped = container_samples(START, None, socket_present=False)
    assert skipped[0]["metric"] == "source.unavailable"
    assert skipped[0]["labels"]["source"] == "hostd"

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b""

    seen: list[str] = []

    def opener(request, timeout=5):
        seen.append(request.full_url)
        return _Response()

    disabled = send_heartbeat("", "lar-1", "ok", opener=opener)
    assert disabled["disabled"] is True
    assert seen == []
    sent = send_heartbeat("http://heartbeat.test/hook", "lar-1", "degraded", opener=opener)
    assert sent["sent"] is True
    assert seen == ["http://heartbeat.test/hook/lar-1?status=degraded"]
    with pytest.raises(ValueError):
        send_heartbeat("http://heartbeat.test/hook", "lar-1", "down", opener=opener)

    drills = tmp_path / "drills.jsonl"
    drills.write_text(
        json.dumps({"drill_id": "drill-2026-12-01", "result": "passed"}) + "\n",
        encoding="utf-8",
    )
    known: set[str] = set()
    first = drill_events(drills, known, namespace="shared")
    assert len(first) == 1
    assert first[0]["type"] == "lar.ops.backup.offline_drill_recorded"
    assert first[0]["data"] == {"drill_id": "drill-2026-12-01", "result": "passed"}
    assert drill_events(drills, known, namespace="shared") == []
    with drills.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"drill_id": "drill-2026-12-02", "result": "passed"}) + "\n")
    second = drill_events(drills, known, namespace="shared")
    assert [event["data"]["drill_id"] for event in second] == ["drill-2026-12-02"]

    ready = tmp_path / "READY.json"
    lock = tmp_path / "digests.lock"
    lock.write_text("signed\n", encoding="utf-8")
    ready.write_text("{}\n", encoding="utf-8")
    os.utime(lock, (1_000, 1_000))
    os.utime(ready, (2_000, 2_000))
    cards: list[dict] = []
    raised = staged_card(cards, namespace="shared", ready=ready, lock=lock)
    again = staged_card(cards, namespace="shared", ready=ready, lock=lock)
    assert raised is again
    assert len(cards) == 1
    assert raised["state"] == "needs_you"
    assert raised["body_md"] == STAGED_SENTENCE
    assert "subprocess" not in Path(ROOT / "lar-core/health.py").read_text(encoding="utf-8").split("def staged_card")[1].split("def ")[0]


def test_eval_replay_marks_degraded_and_skips_learning(s81_pg: str):
    case = {"case_id": "s81-replay", "privacy_class": "local_only", "labels": {"outcome": "accepted"}}
    result = shadow_case(
        case,
        "lar-local",
        namespace="shared",
        diagnosis_open=True,
        env={"p95_ttft_alias": 9100, "group_lag": 12, "host_load": 0.2, "vpn_up": True},
    )
    assert result["degraded"] is True
    assert set(result["env"]) == {"p95_ttft_alias", "group_lag", "host_load", "vpn_up"}
    assert result["event"]["data"] == {}
    with psycopg.connect(s81_pg) as conn:
        conn.execute(
            "INSERT INTO lar.model_posteriors (task_type, model, alpha, beta) VALUES ('summarize_mail', 'lar-local', 4, 2)"
        )
        skipped = record_outcome(conn, "summarize_mail", "lar-local", True, degraded=result["degraded"])
        assert skipped["learned"] is False
        stored = conn.execute(
            "SELECT alpha, beta FROM lar.model_posteriors WHERE task_type = 'summarize_mail' AND model = 'lar-local'"
        ).fetchone()
        assert stored == (4, 2)
        record_outcome(conn, "summarize_mail", "lar-local", True, degraded=False)
        stored = conn.execute(
            "SELECT alpha, beta FROM lar.model_posteriors WHERE task_type = 'summarize_mail' AND model = 'lar-local'"
        ).fetchone()
        assert stored[0] == 5
        conn.rollback()


def test_health_routes_require_identity_and_return_rows(s81_pg: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_DATABASE_URL", s81_pg)
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    moment = datetime.now(timezone.utc)
    with psycopg.connect(s81_pg) as conn:
        conn.execute(
            """
            INSERT INTO lar.health_samples (ts, metric, labels, value, unit, grain)
            VALUES (%s, 'bus.group_lag', '{"group":"ui"}', 4, 'count', 'raw')
            """,
            (moment,),
        )
        conn.execute(
            """
            INSERT INTO lar.diagnoses (diagnosis_id, opened_at, closed_at, severity, record)
            VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', %s, NULL, 'warn', %s::jsonb)
            """,
            (moment, json.dumps({"diagnosis_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "verdict": "unknown", "charts": []})),
        )
        conn.commit()
    edge = Ed25519PrivateKey.generate()
    from app import create_app

    app = create_app(verifier=IdentityVerifier({"edge": edge.public_key()}), start_relay=False)
    client = TestClient(app)
    denied = client.get("/lar/v1/health/samples")
    assert denied.status_code == 401
    def headers(jti: str) -> dict[str, str]:
        now = int(time.time())
        token = sign_token(
            edge,
            {
                "sub": "owner",
                "ns": "shared",
                "joint": [],
                "iss": "edge",
                "aud": "lar_core",
                "iat": now,
                "exp": now + 30,
                "jti": jti,
            },
        )
        return {"X-Lar-Identity": token, "X-Lar-NS": "shared"}

    samples = client.get("/lar/v1/health/samples", headers=headers("s81-samples"), params={"metric": "bus.group_lag"})
    assert samples.status_code == 200
    assert samples.json()["samples"][0]["value"] == 4
    body = client.get("/lar/v1/health/diagnoses", headers=headers("s81-diagnoses"))
    assert body.status_code == 200
    assert body.json()["diagnoses"][0]["verdict"] == "unknown"
    text = (ROOT / "lar-core/routers/s8_health.py").read_text(encoding="utf-8")
    assert "/confirm" not in text


def test_static_wiring_keeps_proxy_and_copies_modules():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("health.py", "diagnose.py", "interrupt.py", "scheduler.py", "lar_delegation.py"):
        assert name in copied
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s8_health.py"' in allow
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert nginx.count("proxy_pass http://172.20.0.40:8000;") >= 2
    assert "rewrite " not in nginx.split("location /lar/", 1)[1].split("location /d/", 1)[0]
    page = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    assert "lar-health-tab" in page
    assert "chart.js" not in page and "plotly" not in page and "d3.min" not in page
    compose = (ROOT / "compose/lar/s8.yml").read_text(encoding="utf-8")
    assert "/var/lib/lifeforge/staged:/var/lib/lifeforge/staged:ro" in compose
    assert "/var/log/lar-floor/drills.jsonl:/var/log/lar-floor/drills.jsonl:ro" in compose
    assert "docker.sock" not in compose
    sql = (ROOT / "personal-assistant/lar/migrations/008a_health.sql").read_text(encoding="utf-8")
    assert "CREATE FUNCTION lar.ensure_partitions()" not in sql
    assert "CREATE FUNCTION lar.ensure_partitions_s8()" in sql


def _launch(port: str) -> str:
    if shutil.which("docker") is None:
        pytest.fail("S8.1 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s81-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    url = f"postgresql://postgres:lar_s81_test@127.0.0.1:{port}/lar"
    last_error = ""
    for _attempt in range(2):
        started = subprocess.run(
            [
                "docker", "run", "-d", "--rm", "--name", container,
                "-e", "POSTGRES_PASSWORD=lar_s81_test",
                "-e", "POSTGRES_DB=lar",
                "-p", f"127.0.0.1:{port}:5432",
                "postgres:15-alpine",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if started.returncode != 0:
            last_error = started.stderr.strip()
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
            time.sleep(1)
            continue
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with psycopg.connect(url, connect_timeout=2):
                    return url
            except psycopg.Error:
                time.sleep(0.4)
        last_error = "postgres did not become ready"
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    pytest.fail(last_error or "ephemeral Postgres did not start")


@pytest.fixture(scope="session")
def s81_pg() -> str:
    url = _launch(PORT)
    os.environ["LAR_DATABASE_URL"] = url
    os.environ["LAR_MIGRATIONS_DIR"] = str(ROOT / "personal-assistant/lar/migrations")
    os.environ.pop("LAR_MIGRATE_ALLOW_LIVE", None)
    from lar_migrate.discovery import discover_migrations
    from lar_migrate.runner import up

    migrations = discover_migrations(ROOT / "personal-assistant/lar/migrations")
    up(migrations, "008a_health", None, test_mode=True)
    yield url
    subprocess.run(["docker", "rm", "-f", f"lar-s81-pg-{PORT}"], capture_output=True, check=False)


def test_rollup_and_partition_function(s81_pg: str):
    with psycopg.connect(s81_pg) as conn:
        owner = conn.execute(
            """
            SELECT r.rolname, p.prosecdef, p.proconfig::text
            FROM pg_proc p
            JOIN pg_roles r ON r.oid = p.proowner
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'lar' AND p.proname = 'ensure_partitions_s8'
            """
        ).fetchone()
        assert owner[0] == "lar_migrate"
        assert owner[1] is True
        assert "search_path=lar, pg_temp" in owner[2]
        columns = conn.execute(
            """
            SELECT table_name FROM information_schema.columns
            WHERE table_schema = 'lar' AND column_name = 'ns'
              AND table_name IN ('health_samples', 'diagnoses')
            """
        ).fetchall()
        assert columns == []
        conn.execute("SELECT lar.ensure_partitions_s8()")
        ahead = conn.execute(
            """
            SELECT count(*) FROM pg_class AS child
            JOIN pg_namespace AS ns ON ns.oid = child.relnamespace
            WHERE ns.nspname = 'lar' AND child.relname ~ '^health_samples_[0-9]{4}_[0-9]{2}_[0-9]{2}$'
            """
        ).fetchone()[0]
        assert ahead >= 8
        platform = conn.execute("SELECT pg_get_functiondef('lar.ensure_partitions()'::regprocedure)").fetchone()[0]
        assert "ensure_partitions_s8" in platform
        day = (datetime.now(timezone.utc) - timedelta(days=10)).date()
        part = f"health_samples_{day.strftime('%Y_%m_%d')}"
        start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        conn.execute(
            f"""
            CREATE TABLE lar.{part} PARTITION OF lar.health_samples
            FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')
            """
        )
        conn.execute(f"ALTER TABLE lar.{part} OWNER TO lar_migrate")
        conn.execute(
            """
            INSERT INTO lar.health_samples (ts, metric, labels, value, unit, grain)
            VALUES
              (%s, 'disk.used_pct', '{"volume":"old"}', 10, 'pct', 'raw'),
              (%s, 'disk.used_pct', '{"volume":"old"}', 30, 'pct', 'raw'),
              (now() - interval '31 days', 'disk.used_pct', '{"volume":"ancient"}', 9, 'pct', 'rollup')
            """,
            (start + timedelta(minutes=1), start + timedelta(minutes=2)),
        )
        conn.execute("SELECT lar.ensure_partitions_s8()")
        raw = conn.execute(
            "SELECT count(*) FROM lar.health_samples WHERE metric = 'disk.used_pct' AND grain = 'raw' AND labels->>'volume' = 'old'"
        ).fetchone()[0]
        rolled = conn.execute(
            """
            SELECT value, grain FROM lar.health_samples
            WHERE metric = 'disk.used_pct' AND labels->>'volume' = 'old'
            """
        ).fetchone()
        ancient = conn.execute(
            "SELECT count(*) FROM lar.health_samples WHERE labels->>'volume' = 'ancient'"
        ).fetchone()[0]
        assert raw == 0
        assert rolled[1] == "rollup"
        assert float(rolled[0]) == pytest.approx(20)
        assert ancient == 0
        assert conn.execute("SELECT to_regclass(%s)", (f"lar.{part}",)).fetchone()[0] is None
        conn.rollback()


def test_migration_up_down_up(s81_pg: str):
    from lar_migrate.discovery import discover_migrations
    from lar_migrate.runner import down, up

    migrations = discover_migrations(ROOT / "personal-assistant/lar/migrations")
    try:
        down(migrations, "008a_health", None)
        with psycopg.connect(s81_pg) as conn:
            assert conn.execute("SELECT to_regclass('lar.health_samples')").fetchone()[0] is None
            assert conn.execute("SELECT to_regclass('lar.diagnoses')").fetchone()[0] is None
            assert conn.execute("SELECT to_regprocedure('lar.ensure_partitions_s8()')").fetchone()[0] is None
            assert conn.execute("SELECT to_regprocedure('lar.ensure_partitions()')").fetchone()[0] is not None
    finally:
        up(migrations, "008a_health", None, test_mode=True)
    with psycopg.connect(s81_pg) as conn:
        assert conn.execute("SELECT to_regclass('lar.health_samples')").fetchone()[0] is not None
        assert conn.execute("SELECT to_regclass('lar.diagnoses')").fetchone()[0] is not None
