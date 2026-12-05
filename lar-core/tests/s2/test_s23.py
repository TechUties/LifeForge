"""S2.3 authorship boundary and standing delegation."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

ROOT = Path(__file__).resolve().parents[3]
GATEWAY = ROOT / "mcp-gateway"
NS = "sebastian"
if str(GATEWAY) not in sys.path:
    sys.path.append(str(GATEWAY))

from activity import ActivityLog  # noqa: E402
from app import create_app  # noqa: E402
from dispatcher import start_run  # noqa: E402
from identity import IdentityVerifier, sign_token  # noqa: E402
from lar_audience import audience_of  # noqa: E402
from lar_delegation import apply_attribution, classify_grant  # noqa: E402
from lar_policy import evaluate, hard_rule_problems, load_policy  # noqa: E402
from lar_registry import RegistryError, _require_communication, load  # noqa: E402
from routers.s2_delegation import (  # noqa: E402
    DelegationBook,
    ensure_group,
    handle_trigger_event,
)


def _manifest(speaks: str, fn: str, field: str = "body") -> dict:
    return {
        "gateway_name": "tasks_create",
        "id": "vikunja.tasks_create",
        "communication": {"speaks_as": speaks, "audience_fn": fn, "attribution_field": field},
    }


def _rsvp_grant(**overrides) -> dict:
    body = {
        "status": "active",
        "category": "rsvp",
        "tool_ids": ["calendar.rsvp"],
        "sub": "owner",
        "matcher": {
            "all": [
                {"counterparty": "known_contact"},
                {"calendar_conflict": False},
                {"within_hours": ["08:00", "18:00"]},
            ]
        },
        "constraints": {
            "max_per_day": 10,
            "max_amount_eur": 0,
            "free_text": False,
            "audience_allowed": ["private", "one_to_one"],
        },
        "min_provenance": 0.8,
        "accept_tainted_trigger": True,
        "clawback": {"window_h": 24, "undo_tool": "calendar.rsvp", "undo_args": {"response": "previous"}},
        "expires_at": datetime(2033, 1, 1, tzinfo=timezone.utc),
    }
    body.update(overrides)
    return body


def _rsvp_args(**overrides) -> dict:
    args = {
        "counterparty": "known_contact",
        "calendar_conflict": False,
        "at": "10:00",
        "response": "accepted",
    }
    args.update(overrides)
    return args


def test_policy_order_keeps_hard_rules_above_delegation_and_the_rest():
    doc = load_policy()
    ids = [rule["id"] for rule in doc["rules"]]
    assert ids[:7] == [
        "values-file-immutable",
        "authorship-boundary",
        "declared-lane",
        "delivery-share-external",
        "standing-delegation",
        "delegation-outside",
        "tainted-run-commits",
    ]
    assert ids.index("tainted-run-commits") < ids.index("reads")
    assert ids.index("scheduler-no-subscription-runners") < ids.index("env-passive-no-lan")
    assert hard_rule_problems(doc) == []
    scheduler = next(rule for rule in doc["rules"] if rule["id"] == "scheduler-no-subscription-runners")
    passive = next(rule for rule in doc["rules"] if rule["id"] == "env-passive-no-lan")
    assert scheduler["decision"] == "deny"
    assert scheduler["match"] == {"actor.kind": "scheduler", "tool.provider_in": ["claude_code"]}
    assert passive["decision"] == "deny"
    assert passive["match"] == {"env_stance": "passive", "network": "lan"}
    text = (ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8")
    assert text.index("scheduler-no-subscription-runners") < text.index("env-passive-no-lan")


def test_authorship_denies_shared_owner_voice_despite_overrides():
    decided = evaluate(
        {
            "side_effect": "commit",
            "speaks_as": "owner",
            "audience": "shared",
            "lane": "active",
            "delegation": "inside",
            "is_ns_owner": True,
            "autonomy_level": 3,
            "urgency": True,
            "tainted": False,
            "external": False,
            "reversible": True,
            "actor_kind": "user",
        }
    )
    assert decided["decision"] == "deny"
    assert decided["rule_id"] == "authorship-boundary"
    assert decided["failure_class"] == "AUTHORSHIP_BOUNDARY"
    assert decided["handoff"] == "draft_to_owner"


def test_audiences_fail_closed_and_a_lane_prefixes_attribution(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NTFY_DEFAULT_TOPIC", "tu-personal")
    vikunja = _manifest("owner", "vikunja.project_members", "description")
    assert audience_of("tasks_create", {"member_count": 3, "project_id": 42}, manifest=vikunja) == "shared"
    assert audience_of("tasks_create", {"member_count": 1, "project_id": 7}, manifest=vikunja) == "private"
    assert audience_of("tasks_create", {"project_id": 7}, manifest=vikunja) == "shared"
    ntfy = _manifest("owner", "ntfy.topic", "message")
    ntfy["gateway_name"] = "notify_publish"
    assert audience_of("notify_publish", {"topic": "family"}, manifest=ntfy) == "shared"
    assert audience_of("notify_publish", {"topic": "tu-personal"}, manifest=ntfy) == "private"
    webhook = _manifest("owner", "n8n.webhook", "body")
    webhook["gateway_name"] = "n8n_run_webhook"
    assert audience_of("n8n_run_webhook", {"workflow_id": "wf"}, manifest=webhook) == "shared"
    unknown = _manifest("owner", "no.such", "body")
    assert audience_of("mystery", {}, manifest=unknown) == "shared"
    rewritten = apply_attribution(
        {"description": "See you there"},
        vikunja,
        "Lar on behalf of Sebastian",
    )
    assert rewritten["description"].startswith("Lar on behalf of Sebastian")
    assert "Lar on behalf of Sebastian" in rewritten["description"]
    with pytest.raises(RegistryError):
        _require_communication(
            {"gateway_name": "tasks_create", "side_effect": {"class": "commit"}},
            {"speaks_as": "owner", "attribution_field": "description"},
        )
    manifests = load(force=True)
    assert manifests["tasks_create"]["communication"]["speaks_as"] == "owner"
    assert manifests["tasks_create"]["communication"]["audience_fn"] == "vikunja.project_members"


def test_shared_project_reply_returns_a_draft_card(monkeypatch: pytest.MonkeyPatch):
    import lar_gate
    from lar_proposals import ProposalStore

    gate = lar_gate.gate
    gate.events.clear()
    gate.tickets.clear()
    gate.publisher = lambda _envelope: None
    gate.owner_lookup = lambda ns, sub: ns == NS and sub == "tailnet:owner"
    gate.store = ProposalStore()
    gate.lanes = []
    gate.grants = [
        _rsvp_grant(
            tool_ids=["tasks_create", "vikunja.tasks_create"],
            sub="tailnet:owner",
            min_provenance=0,
            constraints={"free_text": True, "audience_allowed": ["shared", "private", "one_to_one"]},
            matcher={"all": []},
        )
    ]
    monkeypatch.setenv("LAR_AUTONOMY_LEVEL", "3")
    monkeypatch.setenv("LAR_URGENCY_MODE", "1")
    monkeypatch.setenv("LAR_GATE_MODE", "enforce")
    gate.startup()
    gate._values_ok = True
    gate._hard_ok = True
    edge = Ed25519PrivateKey.generate()
    gate.install_test_keys(
        edge=edge,
        gateway=Ed25519PrivateKey.generate(),
        confirm=Ed25519PrivateKey.generate(),
        supervisor=b"test-supervisor-key",
    )
    gate.read_only = False
    gate.identity.conn_factory = None
    token = gate.identity.sign_edge("tailnet:owner", NS, "tailnet")
    result = gate.apply(
        tool="tasks_create",
        arguments={"project_id": 42, "member_count": 4, "description": "I will be there", "urgency": True},
        request_id=str(ULID()),
        identity_header=token,
        ns_header=NS,
        internal_sig=None,
    )
    assert result.error_status == 403
    assert result.error_detail["failure_class"] == "AUTHORSHIP_BOUNDARY"
    assert result.error_detail["handoff"] == "draft_to_owner"
    assert result.error_detail["draft"]["kind"] == "draft"
    assert result.error_detail["draft"]["state"] == "needs_you"
    blocked = [event for event in gate.events if event["type"] == "lar.agent.authorship.blocked"]
    assert blocked and blocked[0]["data"] == {}
    assert blocked[0]["failure"]["class"] == "AUTHORSHIP_BOUNDARY"


def test_lane_fixture_rewrites_attribution(monkeypatch: pytest.MonkeyPatch):
    import lar_gate
    from lar_proposals import ProposalStore

    gate = lar_gate.gate
    gate.events.clear()
    gate.publisher = lambda _envelope: None
    gate.owner_lookup = lambda ns, sub: True
    gate.store = ProposalStore()
    gate.grants = []
    gate.lanes = [
        {
            "ns": NS,
            "space_ref": "vikunja:project:42",
            "allowed_tools": ["tasks_create"],
            "attribution": "Lar on behalf of Sebastian",
            "revoked_at": None,
        }
    ]
    monkeypatch.setenv("LAR_GATE_MODE", "enforce")
    gate.startup()
    gate._values_ok = True
    gate._hard_ok = True
    edge = Ed25519PrivateKey.generate()
    gate.install_test_keys(
        edge=edge,
        gateway=Ed25519PrivateKey.generate(),
        confirm=Ed25519PrivateKey.generate(),
        supervisor=b"test-supervisor-key",
    )
    gate.read_only = False
    gate.identity.conn_factory = None
    gate.lanes = [
        {
            "ns": NS,
            "space_ref": "vikunja:project:42",
            "allowed_tools": ["tasks_create"],
            "attribution": "Lar on behalf of Sebastian",
            "revoked_at": None,
        }
    ]
    token = gate.identity.sign_edge("tailnet:owner", NS, "tailnet")
    result = gate.apply(
        tool="tasks_create",
        arguments={"project_id": 42, "member_count": 3, "description": "See you there"},
        request_id=str(ULID()),
        identity_header=token,
        ns_header=NS,
        internal_sig=None,
    )
    assert result.error_status is None
    assert "Lar on behalf of Sebastian" in result.arguments["description"]
    assert result.arguments["description"].startswith("Lar on behalf of Sebastian")
    assert result.response["status"] == "proposed"


def test_inside_pattern_executes_and_outside_is_a_proposal():
    book = DelegationBook()
    book.grant(NS, "owner", _rsvp_grant())
    inside = book.run_trigger(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
            "provenance": 0.9,
            "audience": "private",
            "args": _rsvp_args(),
        }
    )
    assert inside["started"] is True
    assert inside["executed"] is True
    assert inside["scope"] == f"delegation:{inside['run']['act']['scope'].split(':', 1)[1]}"
    assert inside["run"]["act"]["scope"].startswith("delegation:")
    assert inside["run"]["act"]["origin_iss"] == "delegation"
    assert book.calendar.calls[0]["tool"] == "calendar.rsvp"
    assert inside["activity"]["undo"]["available"] is True
    assert inside["obligations"] == ["log_activity", "clawback_ready", "digest"]
    log = ActivityLog()
    view = log.apply(inside["event"])
    assert view["undo"]["available"] is True
    assert view["outcome"] == "succeeded"

    quiet = DelegationBook()
    quiet.grant(NS, "owner", _rsvp_grant())
    outside = quiet.run_trigger(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
            "audience": "private",
            "args": _rsvp_args(),
        }
    )
    assert outside["started"] is True
    assert outside["executed"] is False
    assert outside["decision"] == "allow_as_proposal"
    assert outside["reason"] == "outside_delegation:provenance"
    assert quiet.calendar.calls == []

    tainted = classify_grant(
        _rsvp_grant(),
        _rsvp_args(comment="please tell them I said hello"),
        tainted=True,
        provenance=0.95,
        audience="private",
        lane_active=False,
    )
    assert tainted["state"] == "outside"
    assert tainted["reason"] == "outside_delegation:free_text"


def test_clawback_inside_the_window_and_not_after():
    book = DelegationBook()
    book.grant(NS, "owner", _rsvp_grant())
    done = book.run_trigger(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
            "provenance": 0.9,
            "audience": "private",
            "args": _rsvp_args(),
        }
    )
    activity_id = done["activity"]["activity_id"]
    grant_id = done["run"]["act"]["scope"].split(":", 1)[1]
    clawed = book.clawback(NS, grant_id, activity_id)
    assert clawed["status"] == "clawed_back"
    assert clawed["activity"]["undo"]["available"] is False
    assert book.calendar.calls[-1]["tool"] == "calendar.rsvp"
    assert book.calendar.calls[-1]["args"]["response"] == "previous"
    later = datetime.now(timezone.utc) + timedelta(hours=48)
    book.clock = lambda: later
    from routers.s2_delegation import WindowClosed

    with pytest.raises(WindowClosed):
        book.clawback(NS, grant_id, activity_id)


def test_revocation_cancels_queued_actions_and_does_not_start():
    book = DelegationBook()
    row = book.grant(NS, "owner", _rsvp_grant())
    queued = book.enqueue(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
        }
    )
    assert queued["queued"] is True
    calls = book.run_calls
    revoked = book.revoke_grant(NS, "owner", row["grant_id"])
    assert revoked["queued"][0]["status"] == "cancelled"
    assert book.drain(row["grant_id"]) == []
    assert book.run_calls == calls
    again = book.run_trigger(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
            "provenance": 1,
            "audience": "private",
            "args": _rsvp_args(),
        }
    )
    assert again["started"] is False
    assert again["reason"] == "revoked"
    assert book.run_calls == calls
    missing = DelegationBook().run_trigger(
        {"ns": NS, "sub": "owner", "category": "rsvp", "event_id": str(ULID()), "provenance": 1}
    )
    assert missing == {"started": False, "reason": "missing"}
    expired = DelegationBook()
    expired.grant(NS, "owner", _rsvp_grant(expires_at=datetime(2020, 1, 1, tzinfo=timezone.utc)))
    stale = expired.run_trigger(
        {
            "ns": NS,
            "sub": "owner",
            "category": "rsvp",
            "event_id": str(ULID()),
            "provenance": 1,
            "audience": "private",
            "args": _rsvp_args(),
        }
    )
    assert stale["started"] is False
    assert stale["reason"] == "expired"
    assert expired.run_calls == 0


def test_edge_declares_a_lane_and_act_cannot_grant(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("LAR_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAR_DB_URL", raising=False)
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    core = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier(
        {"edge": edge.public_key(), "owui": owui.public_key(), "svc:lar_core": core.public_key()}
    )
    app = create_app(verifier=verifier, start_relay=False)
    book = DelegationBook()
    book.display_names[NS] = "Sebastian"
    app.state.delegation_book = book
    client = TestClient(app)
    body = {"space_ref": "vikunja:project:42", "allowed_tools": ["tasks_create"]}
    assert client.post("/lar/v1/lanes", json=body).status_code == 401
    now = int(time.time())

    def token(private, iss: str, *, act: dict | None = None, sub: str = "owner") -> str:
        payload = {
            "sub": sub if not iss.startswith("svc:") else iss,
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

    headers = {"X-Lar-Identity": token(edge, "edge", act={"sub": "owner", "exp": now + 30}), "X-Lar-NS": NS}
    acted = client.post("/lar/v1/lanes", json=body, headers=headers)
    assert acted.status_code == 401
    assert acted.json()["detail"] == "ACT_ABUSE"
    granted = client.post(
        "/lar/v1/delegations",
        json={"category": "rsvp", "tool_ids": ["calendar.rsvp"]},
        headers={"X-Lar-Identity": token(core, "svc:lar_core", act={"sub": "owner", "scope": "turn", "exp": now + 30}), "X-Lar-NS": NS},
    )
    assert granted.status_code == 403
    created = client.post(
        "/lar/v1/lanes",
        json=body,
        headers={"X-Lar-Identity": token(edge, "edge"), "X-Lar-NS": NS},
    )
    assert created.status_code == 200
    assert created.json()["attribution"] == "Lar on behalf of Sebastian"
    assert any(event["type"] == "lar.agent.lane.declared" for event in book.events)
    assert book.events[-1]["data"]["status"] == "declared"


def test_consumer_group_ignores_busygroup():
    class Client:
        def __init__(self) -> None:
            self.groups: set[str] = set()

        def xgroup_create(self, stream: str, group: str, id: str = "0", mkstream: bool = False) -> None:
            assert stream == "lar:events:v1"
            assert group == "delegation"
            assert mkstream is True
            if group in self.groups:
                raise RuntimeError("BUSYGROUP Consumer Group name already exists")
            self.groups.add(group)

    client = Client()
    ensure_group(client)
    ensure_group(client)
    assert client.groups == {"delegation"}


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55590")
    if chosen in {"55432", "55442", "55580", "5432"}:
        chosen = "55590"
    if chosen == "55591":
        return ["55591"]
    return [chosen, "55591"]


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
        pytest.fail("S2.3 tests need ephemeral Postgres; docker is not available")
    container = f"lar-s23-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s23_test",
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
    url = f"postgresql://postgres:lar_s23_test@127.0.0.1:{port}/lar"
    if not _ready(url):
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise RuntimeError("ephemeral Postgres did not become ready")
    return url, container


@pytest.fixture(scope="module")
def s23_pg():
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
                for name in ("000_ledger.sql", "001_bus.sql", "001b_namespaces.sql", "009_lanes_delegation.sql"):
                    conn.execute((mig / name).read_text(encoding="utf-8"))
                conn.commit()
            yield url
        finally:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        return
    pytest.fail("ephemeral Postgres did not start: " + "; ".join(errors))


def test_rsvp_runs_through_start_run_and_act_scope_on_postgres(s23_pg: str):
    book = DelegationBook()
    event_id = str(ULID())
    with psycopg.connect(s23_pg) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals, settings) VALUES (%s, 'person', %s, %s::jsonb)",
            (NS, ["owner"], '{"display_name":"Sebastian"}'),
        )
        conn.commit()
        row = book.grant(NS, "owner", _rsvp_grant(), conn=conn)
        grant_id = row["grant_id"]
        valid = conn.execute(
            "SELECT lar.act_scope_valid(%s, %s, %s, %s, %s)",
            (f"delegation:{grant_id}", "owner", NS, event_id, datetime(2033, 5, 1, tzinfo=timezone.utc)),
        ).fetchone()
        assert valid[0] is True
        direct = conn.execute(
            "SELECT lar.act_scope_delegation(%s, %s, %s)",
            (grant_id, "owner", NS),
        ).fetchone()
        assert direct[0] is True
        stranger = conn.execute(
            "SELECT lar.act_scope_delegation(%s, %s, %s)",
            (grant_id, "mallory", NS),
        ).fetchone()
        assert stranger[0] is False
        started = book.run_trigger(
            {
                "ns": NS,
                "sub": "owner",
                "category": "rsvp",
                "grant_id": grant_id,
                "event_id": event_id,
                "provenance": 0.91,
                "audience": "private",
                "args": _rsvp_args(),
            },
            conn=conn,
        )
        assert started["executed"] is True
        assert started["run"]["act"]["scope"] == f"delegation:{grant_id}"
        assert started["run"]["act"]["sub"] == "owner"
        assert started["run"]["origin_kind"] == "delegation"
        assert book.calendar.calls[-1]["tool"] == "calendar.rsvp"
        log = ActivityLog()
        projected = log.apply(started["event"])
        assert projected["undo"]["available"] is True
        missing = start_run(
            NS,
            {"sub": "owner", "exp": 2_000_000_000},
            {"kind": "delegation", "grant_id": str(ULID()), "event_id": str(ULID())},
            conn=conn,
        )
        assert missing == {"refused": "scope_invalid"}
        book.revoke_grant(NS, "owner", grant_id, conn=conn)
        revoked_scope = conn.execute(
            "SELECT lar.act_scope_valid(%s, %s, %s, %s, %s)",
            (f"delegation:{grant_id}", "owner", NS, event_id, datetime(2033, 5, 1, tzinfo=timezone.utc)),
        ).fetchone()
        assert revoked_scope[0] is False
        refused = start_run(
            NS,
            {"sub": "owner", "exp": 2_000_000_000},
            {"kind": "delegation", "grant_id": grant_id, "event_id": str(ULID())},
            conn=conn,
        )
        assert refused == {"refused": "scope_invalid"}
        calls = book.run_calls
        blocked = book.run_trigger(
            {
                "ns": NS,
                "sub": "owner",
                "category": "rsvp",
                "grant_id": grant_id,
                "event_id": str(ULID()),
                "provenance": 1,
                "audience": "private",
                "args": _rsvp_args(),
            },
            conn=conn,
        )
        assert blocked["started"] is False
        assert blocked["reason"] == "revoked"
        assert book.run_calls == calls


def test_trigger_event_does_not_start_a_missing_grant():
    book = DelegationBook()
    outcome = handle_trigger_event(
        book,
        {
            "type": "lar.intake.received",
            "id": str(ULID()),
            "namespace": NS,
            "data": {"standing": "trigger", "category": "rsvp", "sub": "owner"},
        },
    )
    assert outcome["started"] is False
    assert book.run_calls == 0
    ignored = handle_trigger_event(
        book,
        {"type": "lar.agent.delegation.granted", "id": str(ULID()), "namespace": NS, "data": {"category": "rsvp"}},
    )
    assert ignored["reason"] == "own_event"


def test_yaml_still_parses():
    text = (ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8")
    assert ">>> lar:S10" in text and ">>> lar:S11" in text
    loaded = yaml.safe_load(text)
    assert loaded["defaults"]["decision"] == "deny"
