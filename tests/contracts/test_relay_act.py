"""Relayed-call and start_run contract (§2.3a, corrected for unconfirmed triggers)."""
from __future__ import annotations

import shutil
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
    """lar.act_scope_valid lives in 001_bus.sql, owned by BUS.1 (§2.4, §17.1b)."""
    if shutil.which("initdb") is None or shutil.which("pg_ctl") is None:
        pytest.skip("no ephemeral Postgres; scope cases against lar.act_scope_valid wait for BUS.1")
    pytest.skip("001_bus.sql is owned by BUS.1; CONTRACT.0 does not apply it")
