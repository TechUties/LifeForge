"""006_sched on ephemeral Postgres. Not the live stack database."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

from app import create_app
from dispatcher import start_run
from identity import IdentityVerifier, sign_token
from interrupt import persist_weights
from scheduler import confirm_trigger, start_scheduled

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001b_namespaces.sql",
    "006_sched.sql",
)


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55540")
    if chosen in {"55432", "5432"}:
        chosen = "55540"
    if chosen == "55541":
        return ["55541"]
    return [chosen, "55541"]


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
        pytest.fail("S5.1 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s5-pg-{port}"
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
            "-e", "POSTGRES_PASSWORD=lar_s5_test",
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
    url = f"postgresql://postgres:lar_s5_test@127.0.0.1:{port}/lar"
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
def s5_pg():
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


def _token(private, *, iss: str, ns: str = "sebastian", act: dict | None = None) -> str:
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


def test_migration_rls_guard_and_unconfirmed_proposal(s5_pg: str, monkeypatch: pytest.MonkeyPatch):
    ns = "sebastian"
    trigger_id = "trig_confirm"
    with psycopg.connect(s5_pg) as conn:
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
        hard = conn.execute(
            """
            SELECT column_default FROM information_schema.columns
            WHERE table_schema = 'lar' AND table_name = 'tasks' AND column_name = 'deadline_hard'
            """
        ).fetchone()
        assert hard is not None and "false" in str(hard[0])
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (ns, ["owner"]),
        )
        conn.execute(
            """
            INSERT INTO lar.triggers (id, ns, kind, spec, enabled)
            VALUES (%s, %s, 'deadline', %s::jsonb, true)
            """,
            (trigger_id, ns, '{"deadline":"2026-12-05T18:00:00+01:00","lead_time_h":24}'),
        )
        conn.commit()
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
                conn.execute(
                    "UPDATE lar.triggers SET confirmed_by = 'owner' WHERE id = %s",
                    (trigger_id,),
                )
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden = conn.execute("SELECT id FROM lar.triggers").fetchall()
        assert hidden == []
        unconfirmed = start_scheduled(
            ns,
            {"id": trigger_id, "ns": ns, "confirmed_by": None},
            str(ULID()),
            conn=conn,
            exp=2_000_000_000,
        )
        assert "run_id" in unconfirmed["run"]
        assert unconfirmed["run"].get("refused") in (None, False)
        assert unconfirmed["run"]["act"] is None
        assert unconfirmed["commit"]["decision"] == "allow_as_proposal"
        assert unconfirmed["commit"]["executed"] is False

    monkeypatch.setenv("LAR_DATABASE_URL", s5_pg)
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    missing = client.post(f"/lar/v1/triggers/{trigger_id}/confirm")
    assert missing.status_code == 401
    acted = client.post(
        f"/lar/v1/triggers/{trigger_id}/confirm",
        headers={
            "X-Lar-Identity": _token(edge, iss="edge", act={"sub": "owner", "exp": int(time.time()) + 30}),
            "X-Lar-NS": ns,
        },
    )
    assert acted.status_code == 401
    assert acted.json()["detail"] == "ACT_ABUSE"
    other = client.post(
        f"/lar/v1/triggers/{trigger_id}/confirm",
        headers={"X-Lar-Identity": _token(owui, iss="owui"), "X-Lar-NS": ns},
    )
    assert other.status_code == 403
    confirmed = client.post(
        f"/lar/v1/triggers/{trigger_id}/confirm",
        headers={"X-Lar-Identity": _token(edge, iss="edge"), "X-Lar-NS": ns},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["confirmed_by"] == "owner"

    with psycopg.connect(s5_pg) as conn:
        scope = conn.execute(
            "SELECT lar.act_scope_schedule(%s, %s, %s)",
            (trigger_id, "owner", ns),
        ).fetchone()
        assert scope[0] is True
        stranger = conn.execute(
            "SELECT lar.act_scope_schedule(%s, %s, %s)",
            (trigger_id, "mallory", ns),
        ).fetchone()
        assert stranger[0] is False
        event_id = str(ULID())
        valid = conn.execute(
            "SELECT lar.act_scope_valid(%s, %s, %s, %s, %s)",
            (f"schedule:{trigger_id}", "owner", ns, event_id, datetime(2033, 5, 18, tzinfo=timezone.utc)),
        ).fetchone()
        assert valid[0] is True
        started = start_run(
            ns,
            {"sub": "owner", "exp": 2_000_000_000},
            {"kind": "scheduler", "trigger_id": trigger_id, "event_id": event_id},
            conn=conn,
        )
        assert started["act"]["scope"] == f"schedule:{trigger_id}"
        assert started["act"]["origin_iss"] == "schedule"
        assert started["act"]["sub"] == "owner"
        persist_weights(conn, ns, [0.4, 0.25, 0.15, 0.10, 0.25, 0.15, 0.05])
        stored = conn.execute(
            "SELECT settings->'interrupt_weights' FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
        assert stored[0][0] == 0.4
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
            conn.execute("UPDATE lar.triggers SET enabled = false WHERE id = %s", (trigger_id,))
        disabled = conn.execute(
            "SELECT lar.act_scope_schedule(%s, %s, %s)",
            (trigger_id, "owner", ns),
        ).fetchone()
        assert disabled[0] is False
        still = start_scheduled(
            ns,
            {"id": trigger_id, "ns": ns, "confirmed_by": "owner"},
            str(ULID()),
            conn=conn,
            exp=2_000_000_000,
        )
        assert "run_id" in still["run"]
        assert still["run"]["act"] is None
        assert still["commit"]["decision"] == "allow_as_proposal"
