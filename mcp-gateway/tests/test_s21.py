"""S2.1 registry, default-deny policy, and draft-then-confirm."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import httpx
import pytest
import respx
import yaml

ROOT = Path(__file__).resolve().parents[2]


def edge_token(gate, sub: str = "tailnet:owner", amr: str = "tailnet") -> str:
    return gate.identity.sign_edge(sub, "sebastian", amr)


def invoke(gate, tool: str, arguments: dict, token: str | None = None, **kwargs):
    return gate.apply(
        tool=tool,
        arguments=arguments,
        request_id=kwargs.get("request_id", "req-1"),
        identity_header=token,
        ns_header="sebastian" if token else kwargs.get("ns_header"),
        internal_sig=kwargs.get("internal_sig"),
        owui_user=kwargs.get("owui_user"),
        authorization=kwargs.get("authorization"),
    )


def test_registry_covers_legacy_and_memory():
    from lar_registry import RegistryError, load

    manifests = load(force=True)
    legacy = {
        line.strip()
        for line in (ROOT / "docs/lar/contracts/legacy_tools.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert legacy <= set(manifests)
    assert {"memory.search", "memory.write_proposal", "memory.correct"} <= set(manifests)
    connectors = {
        "mail.draft_create",
        "calendar.propose_slot",
        "agent.claude_code.run",
        "agent.cursor.run",
        "mcp.filesystem_write",
        "mcp.fetch",
        "mcp.playwright",
        "n8n.workflow.ingress-webhook-to-task",
        "n8n.workflow.morning-brief",
        "n8n.workflow.task-reminder",
        "host.mount_volume",
        "host.unmount_volume",
        "host.own_datadir",
        "host.restart_own",
        "host.container_stats",
        "host.format_disk",
        "host.network_config",
        "host.install_package",
        "host.move_volume",
        "storage.purge",
        "storage.format",
        "storage.cold_tier",
    }
    assert set(manifests) == legacy | {"memory.search", "memory.write_proposal", "memory.correct"} | connectors
    dockerfile = (ROOT / "mcp-gateway/Dockerfile").read_text(encoding="utf-8")
    assert "--workers" not in dockerfile
    with pytest.raises(RegistryError):
        os.environ["LAR_REGISTRY_DIR"] = "/no/such/registry"
        try:
            load(force=True)
        finally:
            os.environ.pop("LAR_REGISTRY_DIR", None)
            load(force=True)


def test_invalid_manifest_refuses(tmp_path: Path):
    from lar_registry import RegistryError, load

    (tmp_path / "bad.yaml").write_text("apiVersion: no\n", encoding="utf-8")
    os.environ["LAR_REGISTRY_DIR"] = str(tmp_path)
    try:
        with pytest.raises(RegistryError):
            load(force=True)
    finally:
        os.environ.pop("LAR_REGISTRY_DIR", None)
        load(force=True)


def test_policy_matches_the_frozen_cases():
    from lar_policy import evaluate, load_policy

    doc = load_policy()
    cases = yaml.safe_load((Path(__file__).parent / "gate_enforce_cases.yaml").read_text(encoding="utf-8"))
    for case in cases:
        decided = evaluate(case["request"], doc)
        assert decided["decision"] == case["decision"]
        if "rule_id" in case:
            assert decided["rule_id"] == case["rule_id"]
        for obligation in case.get("obligations") or []:
            assert obligation in decided["obligations"]


def test_commit_without_confirmation_is_stored_as_a_proposal(gate):
    result = invoke(gate, "tasks_delete", {"id": 42, "confirm": True}, edge_token(gate))
    assert result.error_status is None
    assert result.response["status"] == "proposed"
    assert result.response["proposal_id"]
    assert not any(event["type"] == "lar.agent.proposal.executed" for event in gate.events)
    assert any(event["type"] == "lar.agent.proposal.created" for event in gate.events)


def test_confirm_argument_does_not_authorize_a_commit(gate):
    unsigned = invoke(gate, "tasks_delete", {"id": 42, "confirm": True})
    assert unsigned.error_status == 403
    assert unsigned.error_detail == "NEEDS_IDENTITY"


def test_unknown_tool_is_denied(gate):
    denied = invoke(gate, "affine.search", {}, edge_token(gate))
    assert denied.error_status == 403
    assert denied.error_detail == {"failure_class": "POLICY_DENIED"}


def test_legacy_read_has_no_namespace(gate):
    allowed = invoke(gate, "kb_list_objects", {})
    assert allowed.error_status is None
    assert allowed.ns is None
    assert allowed.response is None


def test_memory_without_identity_is_rejected_in_enforce_and_shadow(gate):
    denied = invoke(gate, "memory.search", {"query": "x"})
    assert denied.error_status == 401
    os.environ["LAR_GATE_MODE"] = "shadow"
    os.environ["LAR_GATE_SHADOW_UNTIL"] = "2099-01-01T00:00:00Z"
    gate.startup()
    gate._values_ok = True
    gate.read_only = False
    gate.mode = "shadow"
    still = invoke(gate, "memory.correct", {"id": "m1"})
    assert still.error_status == 401


def test_shadow_legacy_commit_logs_and_would_execute(gate):
    os.environ["LAR_GATE_MODE"] = "shadow"
    os.environ["LAR_GATE_SHADOW_UNTIL"] = "2099-01-01T00:00:00Z"
    gate.startup()
    gate._values_ok = True
    gate.mode = "shadow"
    gate.read_only = False
    result = invoke(gate, "tasks_delete", {"id": 42, "confirm": True})
    assert result.error_status is None
    assert result.arguments.get("confirm") is True
    assert any(event["type"] == "lar.agent.gate.shadow_would_deny" for event in gate.events)


def test_expired_shadow_resolves_to_enforce(gate):
    os.environ["LAR_GATE_MODE"] = "shadow"
    os.environ["LAR_GATE_SHADOW_UNTIL"] = "2000-01-01T00:00:00Z"
    gate.startup()
    assert gate.mode == "enforce"


def test_non_owner_commit_is_denied(gate):
    denied = invoke(gate, "tasks_create", {"title": "paint"}, edge_token(gate, sub="tailnet:guest", amr="lan"))
    assert denied.error_status == 403
    assert denied.error_detail["failure_class"] == "AUTHORSHIP_BOUNDARY"
    private = invoke(
        gate,
        "tasks_create",
        {"title": "paint", "member_count": 1},
        edge_token(gate, sub="tailnet:guest", amr="lan"),
    )
    assert private.error_status == 403
    assert private.error_detail["failure_class"] == "POLICY_DENIED"


def test_read_only_without_confirm_key_denies_commits(gate):
    gate.confirm_key = None
    gate.read_only = True
    denied = invoke(gate, "tasks_create", {"title": "paint"}, edge_token(gate))
    assert denied.error_status == 403
    allowed = invoke(gate, "kb_list_objects", {}, edge_token(gate))
    assert allowed.error_status is None


def test_owner_allow_carries_turn_act(gate):
    allowed = invoke(
        gate, "tasks_create", {"title": "paint", "member_count": 1}, edge_token(gate, amr="lan")
    )
    assert allowed.error_status is None
    assert allowed.response is None
    assert allowed.authorize is True
    assert allowed.act["scope"] == "turn"
    assert allowed.act["origin_jti"]


def test_confirmed_proposal_deletes_vikunja_once(gate):
    from personal_os import invoke_tasks_tool, vikunja_client

    vikunja_client.base_url = "http://vikunja:3456"
    vikunja_client.static_token = "test-token"
    proposed = invoke(gate, "tasks_delete", {"id": 42}, edge_token(gate))
    proposal_id = proposed.response["proposal_id"]
    card = gate.card(proposal_id, identity_header=edge_token(gate), ns_header="sebastian")
    assert card["nonce"]

    async def execute(arguments, row):
        return await invoke_tasks_tool(row["tool"], arguments, "req-confirm")

    async def run():
        return await gate.confirm(
            proposal_id,
            identity_header=edge_token(gate),
            ns_header="sebastian",
            nonce=card["nonce"],
            edited=None,
            executor=execute,
        )

    with respx.mock(base_url="http://vikunja:3456") as router:
        route = router.delete("/api/v1/tasks/42").mock(return_value=httpx.Response(204))
        output = asyncio.run(run())
    assert route.call_count == 1
    assert output["result"]["deleted"] is True
    assert any(event["type"] == "lar.agent.proposal.executed" for event in gate.events)


def test_bad_nonce_and_non_edge_cannot_confirm(gate):
    proposed = invoke(gate, "tasks_delete", {"id": 7}, edge_token(gate))
    proposal_id = proposed.response["proposal_id"]
    card = gate.card(proposal_id, identity_header=edge_token(gate), ns_header="sebastian")
    async def confirm(*args, **kwargs):
        return await gate.confirm(*args, **kwargs)

    wrong = asyncio.run(confirm(
        proposal_id,
        identity_header=edge_token(gate),
        ns_header="sebastian",
        nonce="not-the-nonce",
        edited=None,
        executor=lambda *_args: None,
    ))
    assert wrong["http_status"] == 403
    reused = asyncio.run(confirm(
        proposal_id,
        identity_header=edge_token(gate),
        ns_header="sebastian",
        nonce=card["nonce"],
        edited=None,
        executor=lambda *_args: {"ok": True},
    ))
    assert reused.get("ok") is True
    again = asyncio.run(confirm(
        proposal_id,
        identity_header=edge_token(gate),
        ns_header="sebastian",
        nonce=card["nonce"],
        edited=None,
        executor=lambda *_args: {"ok": True},
    ))
    assert again["http_status"] == 403
    owui = gate.identity.sign("owui", {
        "sub": "tailnet:owner",
        "ns": "sebastian",
        "joint": [],
        "iss": "owui",
        "aud": "mcp_gateway",
        "iat": int(time.time()),
        "exp": int(time.time()) + 30,
        "jti": "owui-confirm",
        "amr": "tailnet",
    })
    fresh = invoke(gate, "tasks_delete", {"id": 8}, edge_token(gate))
    denied = asyncio.run(confirm(
        fresh.response["proposal_id"],
        identity_header=owui,
        ns_header="sebastian",
        nonce="x",
        edited=None,
        executor=lambda *_args: None,
    ))
    assert denied["http_status"] == 403
    assert denied["detail"] == "CONFIRM_NEEDS_EDGE"


def test_expired_nonce_is_rejected(gate):
    proposed = invoke(gate, "tasks_delete", {"id": 9}, edge_token(gate))
    proposal_id = proposed.response["proposal_id"]
    card = gate.card(proposal_id, identity_header=edge_token(gate), ns_header="sebastian")
    gate.store.nonces[card["nonce"]]["exp"] = time.time() - 5

    async def run():
        return await gate.confirm(
            proposal_id,
            identity_header=edge_token(gate),
            ns_header="sebastian",
            nonce=card["nonce"],
            edited=None,
            executor=lambda *_args: {"ok": True},
        )

    denied = asyncio.run(run())
    assert denied["http_status"] == 403


def test_callback_ticket_matches_act_and_hash(gate):
    from lar_gate import GateResult, arguments_hash

    arguments = {"id": 42}
    digest = arguments_hash(arguments)
    act = {"sub": "tailnet:owner", "origin_iss": "edge", "origin_jti": "edge-jti", "scope": "turn", "exp": int(time.time()) + 30}
    opened = GateResult(
        arguments=arguments,
        request_id="req-ticket",
        tool="tasks_delete",
        arguments_hash=digest,
        ns="sebastian",
        commit=True,
        act=act,
        authorize=True,
    )
    headers = gate.open_ticket(opened)
    body = {
        "sub": "svc:langgraph_supervisor",
        "ns": "sebastian",
        "joint": [],
        "iss": "svc:langgraph_supervisor",
        "aud": "mcp_gateway",
        "iat": int(time.time()),
        "exp": int(time.time()) + 30,
        "jti": "lg-1",
        "act": act,
    }
    token = gate.identity.sign("svc:langgraph_supervisor", body)
    ok = invoke(
        gate,
        "tasks_delete",
        arguments,
        token,
        request_id="req-ticket",
        internal_sig=headers["X-Lar-Internal-Sig"],
    )
    assert ok.callback is True
    assert ok.error_status is None
    reused = invoke(
        gate,
        "tasks_delete",
        arguments,
        token,
        request_id="req-ticket",
        internal_sig=headers["X-Lar-Internal-Sig"],
    )
    assert reused.error_status == 403
    other = dict(act)
    other["origin_jti"] = "other"
    mismatch = gate.identity.sign("svc:langgraph_supervisor", {**body, "jti": "lg-2", "act": other})
    denied = invoke(
        gate,
        "tasks_delete",
        arguments,
        mismatch,
        request_id="req-mismatch",
        internal_sig=gate._sign("req-mismatch", "tasks_delete", digest),
    )
    assert denied.error_status == 403
    assert "req-mismatch" not in gate.tickets or gate.tickets["req-mismatch"].get("used") is not True


def test_origin_jti_is_inserted_for_edge(gate):
    captured = []

    class _Conn:
        def transaction(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, sql, params=None):
            captured.append(sql)
            class _Row:
                def fetchone(self_inner):
                    if "INSERT" in sql:
                        return ("jti",)
                    return None
            return _Row()

        def close(self):
            return None

    gate.identity.conn_factory = lambda: _Conn()
    token = edge_token(gate)
    verified = gate.identity.verify(token, ns_header="sebastian", audience="mcp_gateway")
    assert verified["ok"] is True
    assert any("INSERT INTO lar.origin_jti" in sql for sql in captured)
    replay = gate.identity.verify(token, ns_header="sebastian", audience="mcp_gateway")
    assert replay["ok"] is False


def test_cidr_rejection_keeps_compose_and_gateways_out():
    from lar_gate import cidr_rejection

    assert cidr_rejection("") is None
    assert cidr_rejection("192.168.1.0/24") is None
    assert cidr_rejection("172.20.0.0/16") == "banned_network"
    assert cidr_rejection("172.29.0.0/28") == "banned_network"
    assert cidr_rejection("172.17.0.1/32") == "docker_gateway"


def test_memory_forward_unavailable():
    from lar_memory import MemoryUnavailable, forward

    async def run():
        with respx.mock(base_url="http://172.20.0.40:8000") as router:
            router.post("/lar/v1/memory/search").mock(side_effect=httpx.ConnectError("down"))
            with pytest.raises(MemoryUnavailable):
                await forward("memory.search", {"query": "x"}, token="v1.token.sig", ns="sebastian")

    asyncio.run(run())


def test_invoke_wires_the_gate_after_contract_defaults():
    source = (ROOT / "mcp-gateway/app.py").read_text(encoding="utf-8")
    assert source.index("_apply_contract_defaults") < source.index("lar_gate.gate.apply")
    assert "is_supervised_call" not in source
    services = yaml.safe_load((ROOT / "personal-assistant/lar/services.yaml").read_text(encoding="utf-8"))
    assert services.get("bindings") in ({}, None)
