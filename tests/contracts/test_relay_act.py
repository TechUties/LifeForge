"""Relayed-call and start_run contract (§2.3a, corrected for unconfirmed triggers)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from fakes.dispatcher import call_decision, start_run
from fakes.relay import Relay

ROOT = Path(__file__).resolve().parents[2]
SENTENCE = "An unconfirmed trigger's run carries no act and its commits become proposals"
S5 = "an unconfirmed trigger's task runs without act; its commit fixture becomes a proposal"


def test_wording_is_frozen_in_roadmap_and_contract():
    roadmap = (ROOT / "docs/lar/LIFEFORGE_ROADMAP.md").read_text(encoding="utf-8")
    contract = (ROOT / "docs/lar/contracts/start_run.yaml").read_text(encoding="utf-8")
    assert SENTENCE in roadmap
    assert S5 in roadmap
    assert "starts the run without `act`" in contract
    assert "Refuse to start only for `turn` and `delegation`" in contract
    assert "unconfirmed trigger) starts no run" not in roadmap
    assert "an unconfirmed trigger's act is rejected" not in roadmap


def test_start_run_derives_scope_and_rejects_caller_scope():
    turn = start_run("sebastian", {"sub": "owner", "exp": 100}, {"kind": "turn", "token": {"iss": "edge", "jti": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "sub": "owner"}})
    assert turn["act"]["scope"] == "turn"
    assert turn["act"]["origin_iss"] == "edge"
    assert turn["signer"] == "svc:lar_core"
    scheduled = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "scheduler", "trigger_id": "trig", "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        scope_valid=lambda *args: True,
    )
    assert scheduled["act"]["scope"] == "schedule:trig"
    assert scheduled["act"]["origin_iss"] == "schedule"
    delegated = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "delegation", "grant_id": "grant", "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        scope_valid=lambda *args: True,
    )
    assert delegated["act"]["scope"] == "delegation:grant"
    with pytest.raises(ValueError):
        start_run("sebastian", {"sub": "owner", "scope": "turn"}, {"kind": "turn", "token": {"iss": "edge", "jti": "x"}})


def test_unconfirmed_trigger_runs_without_act_and_commit_is_a_proposal():
    run = start_run(
        "sebastian",
        {"sub": None, "exp": 100},
        {"kind": "scheduler", "trigger_id": "unconfirmed", "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        scope_valid=lambda *args: False,
    )
    assert "run_id" in run
    assert run["act"] is None
    assert run["signer"] == "svc:lar_core"
    decision = call_decision(run, "commit")
    assert decision["act"] is None
    assert decision["decision"] == "allow_as_proposal"
    assert call_decision(run, "read")["decision"] == "allow"


def test_not_yet_hooked_confirmed_trigger_also_starts_without_act():
    run = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "scheduler", "trigger_id": "new", "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        scope_valid=lambda *args: False,
    )
    assert run["act"] is None
    assert call_decision(run, "commit")["decision"] == "allow_as_proposal"


def test_turn_and_delegation_refuse_when_scope_fails():
    refused = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "turn", "token": {"iss": "edge", "jti": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "sub": "owner"}},
        scope_valid=lambda *args: False,
    )
    assert refused == {"refused": "scope_invalid"}
    assert "run_id" not in refused
    revoked = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "delegation", "grant_id": "gone", "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        scope_valid=lambda *args: False,
    )
    assert revoked == {"refused": "scope_invalid"}


def test_supervisor_ticket_executes_once_and_rejects_mismatches():
    relay = Relay()
    act = {"sub": "owner", "scope": "turn", "origin_jti": "j1"}
    opened = relay.delegate(
        request_id="r1", tool="tasks_delete", arguments_hash="h1", ns="sebastian",
        decision="confirmed", act=act, proposal_id="p1", now=100,
    )
    assert opened["token_iss"] == "svc:mcp_gateway"
    ok = relay.callback(request_id="r1", tool="tasks_delete", arguments_hash="h1", act=act, iss="svc:langgraph_supervisor", now=110)
    assert ok["executed"] == 1
    again = relay.callback(request_id="r1", tool="tasks_delete", arguments_hash="h1", act=act, iss="svc:langgraph_supervisor", now=111)
    assert again["status"] == 403
    assert len(relay.executions) == 1
    allow = relay.delegate(
        request_id="r2", tool="kb_search", arguments_hash="h2", ns="sebastian",
        decision="allow", act=act, proposal_id=None, now=100,
    )
    assert allow["ok"]
    assert relay.callback(request_id="r2", tool="kb_search", arguments_hash="h2", act=act, iss="svc:langgraph_supervisor", now=101)["ok"]
    for kwargs in (
        dict(request_id="missing", tool="tasks_delete", arguments_hash="h1", act=act),
        dict(request_id="r2", tool="tasks_delete", arguments_hash="other", act=act),
        dict(request_id="r2", tool="kb_search", arguments_hash="h2", act={"sub": "other"}),
    ):
        denied = relay.callback(iss="svc:langgraph_supervisor", now=101, **kwargs)
        assert denied["status"] == 403
    assert relay.proposals == [] and relay.legacy_rows == []
    expired = relay.delegate(
        request_id="r3", tool="tasks_delete", arguments_hash="h1", ns="sebastian",
        decision="allow", act=act, proposal_id=None, now=0, timeout_s=1,
    )
    assert expired["ok"]
    assert relay.callback(request_id="r3", tool="tasks_delete", arguments_hash="h1", act=act, iss="svc:langgraph_supervisor", now=100)["status"] == 403
    assert relay.callback(request_id="r3", tool="tasks_delete", arguments_hash="h1", act=act, iss=None, now=1, marker=False)["status"] == 403


def test_real_postgres_scope_cases_deferred_to_bus1():
    """lar.act_scope_valid in 001_bus.sql, against ephemeral Postgres, never a fake."""
    if shutil.which("docker") is None and (shutil.which("initdb") is None or shutil.which("pg_ctl") is None):
        pytest.fail("scope cases need ephemeral Postgres (docker or initdb/pg_ctl); the test is never skipped")
    url, container = _start_scope_postgres()
    try:
        _apply_bus(url)
        _assert_scope_cases(url)
    finally:
        if container:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


def _start_scope_postgres() -> tuple[str, str | None]:
    import time

    import psycopg

    port = "55441"
    container = f"lar-bus1-scope-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_scope_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_scope_test@127.0.0.1:{port}/lar"
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return url, container
        except psycopg.Error:
            time.sleep(0.5)
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    pytest.fail("ephemeral Postgres did not become ready")


def _apply_bus(url: str) -> None:
    import psycopg

    mig = ROOT / "personal-assistant/lar/migrations"
    with psycopg.connect(url) as conn:
        for name in ("000_ledger.sql", "001_bus.sql"):
            conn.execute((mig / name).read_text(encoding="utf-8"))
        conn.commit()


def _scope(conn, scope, sub, ns, origin_jti, act_exp_sql: str) -> bool:
    row = conn.execute(
        f"SELECT lar.act_scope_valid(%s, %s, %s, %s, {act_exp_sql})",
        (scope, sub, ns, origin_jti),
    ).fetchone()
    return bool(row[0])


def _assert_scope_cases(url: str) -> None:
    import psycopg

    run_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    origin = "01ARZ3NDEKTSV4RRFFQ69G5FB0"
    with psycopg.connect(url) as conn:
        assert _scope(conn, None, "owner", "sebastian", origin, "now()") is False
        assert _scope(conn, "turn", None, "sebastian", origin, "now()") is False
        assert _scope(conn, "delegation:grant", "owner", "sebastian", origin, "now()") is False
        assert _scope(conn, "schedule:trig", "owner", "sebastian", origin, "now()") is False
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now()") is False

        conn.execute(
            """
            INSERT INTO lar.events (
              id, type, source, time, ns, run_id, privacy_class, sensitivity, envelope
            ) VALUES (
              %s, 'lar.agent.run.started', 'lar://core/test', now(), 'sebastian', %s,
              'local_only', 'personal', %s::jsonb
            )
            """,
            (run_id, run_id, '{"data":{"origin_jti":"%s","origin_kind":"turn","origin_ref":"%s"}}' % (origin, origin)),
        )
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now() + interval '10 minutes'") is True
        assert _scope(conn, "turn", "other", "sebastian", origin, "now()") is True
        assert _scope(conn, "turn", "owner", "other", origin, "now()") is False

        conn.execute(
            """
            INSERT INTO lar.events (
              id, type, source, time, ns, run_id, privacy_class, sensitivity, envelope
            ) VALUES (
              '01ARZ3NDEKTSV4RRFFQ69G5FB1', 'lar.agent.run.finished', 'lar://core/test', now(),
              'sebastian', %s, 'local_only', 'personal', '{}'::jsonb
            )
            """,
            (run_id,),
        )
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now()") is False

        conn.execute(
            """
            INSERT INTO lar.origin_jti (jti, aud, ns, sub, iss, exp)
            VALUES (%s, 'lar_core', 'sebastian', 'owner', 'edge', now() + interval '1 minute')
            """,
            (origin,),
        )
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now() + interval '10 minutes'") is True
        assert _scope(conn, "turn", "other", "sebastian", origin, "now() + interval '10 minutes'") is False
        assert _scope(conn, "turn", "owner", "other", origin, "now() + interval '10 minutes'") is False
        assert _scope(conn, "turn", "owner", "sebastian", "unknown-jti", "now() + interval '1 minute'") is False
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now() + interval '20 minutes'") is False
        assert _scope(conn, "turn", "owner", "sebastian", origin, "now() - interval '1 minute'") is False
        assert _scope(conn, "delegation:grant", "owner", "sebastian", origin, "now() + interval '1 minute'") is False
        conn.execute(
            """
            INSERT INTO lar.origin_jti (jti, aud, ns, sub, iss, exp)
            VALUES ('owui-jti', 'mcp_gateway', 'sebastian', 'owner', 'owui', now() + interval '1 minute')
            """
        )
        assert _scope(conn, "turn", "owner", "sebastian", "owui-jti", "now() + interval '10 minutes'") is True
        replay = conn.execute(
            """
            INSERT INTO lar.origin_jti (jti, aud, ns, sub, iss, exp)
            VALUES (%s, 'lar_core', 'sebastian', 'owner', 'edge', now() + interval '1 minute')
            ON CONFLICT DO NOTHING
            RETURNING jti
            """,
            (origin,),
        ).fetchone()
        assert replay is None
        conn.rollback()
