"""S2.2 connectors with intent. A connector commit is a proposal or a denial."""

from __future__ import annotations

import asyncio
import copy
import json

import pytest

from test_s21 import edge_token, invoke


def test_connector_commit_is_a_proposal_or_a_denial(gate, monkeypatch):
    monkeypatch.delenv("N8N_ALLOWED_WORKFLOW_IDS", raising=False)
    token = edge_token(gate)

    send = invoke(gate, "mail.send", {"to": "a@b.c", "body": "go"}, token)
    book = invoke(gate, "calendar.book", {"title": "meet"}, edge_token(gate))
    assert send.error_status == 403
    assert send.error_detail == {"failure_class": "POLICY_DENIED"}
    assert book.error_status == 403
    assert book.response is None

    outside = invoke(gate, "mcp.filesystem_write", {"path": "/shared/lar-drafts/../secrets.env"}, edge_token(gate))
    assert outside.error_status == 403
    assert outside.response is None

    missing = invoke(gate, "n8n_run_webhook", {"path": "personal-os-ingress"}, edge_token(gate))
    assert missing.error_status == 403
    assert missing.response is None

    monkeypatch.setenv("N8N_ALLOWED_WORKFLOW_IDS", "morning-brief")
    wrong = invoke(
        gate,
        "n8n_run_webhook",
        {"path": "personal-os-ingress", "workflowId": "ingress-webhook-to-task"},
        edge_token(gate),
    )
    assert wrong.error_status == 403

    monkeypatch.setenv("N8N_ALLOWED_WORKFLOW_IDS", "ingress-webhook-to-task")
    webhook = invoke(
        gate,
        "n8n_run_webhook",
        {"path": "personal-os-ingress", "workflowId": "ingress-webhook-to-task"},
        edge_token(gate),
    )
    assert webhook.error_status == 403
    assert webhook.error_detail["failure_class"] == "AUTHORSHIP_BOUNDARY"
    assert webhook.response is None
    assert webhook.authorize is False

    activate = invoke(gate, "n8n_create_and_activate_workflow", {"name": "armed"}, edge_token(gate))
    assert activate.response["status"] == "proposed"

    other_topic = invoke(gate, "notify_publish", {"topic": "not-the-default", "message": "hi"}, edge_token(gate))
    assert other_topic.error_status == 403
    assert other_topic.error_detail["failure_class"] == "AUTHORSHIP_BOUNDARY"
    assert other_topic.response is None

    edit = invoke(
        gate,
        "agent.claude_code.run",
        {"mode": "edit", "workspace": "lar-agent-scratch", "prompt": "rename"},
        edge_token(gate),
    )
    assert edit.response["status"] == "proposed"
    assert edit.authorize is False

    cursor = invoke(
        gate,
        "agent.cursor.run",
        {"mode": "edit", "workspace": "/srv/lar/agent-scratch", "prompt": "rename"},
        edge_token(gate),
    )
    assert cursor.response["status"] == "proposed"

    unknown_workspace = invoke(
        gate,
        "agent.claude_code.run",
        {"mode": "edit", "workspace": "/etc", "prompt": "rename"},
        edge_token(gate),
    )
    assert unknown_workspace.error_status == 403
    assert unknown_workspace.response is None

    owner_commit = invoke(gate, "tasks_create", {"title": "paint"}, edge_token(gate))
    assert owner_commit.error_status == 403
    assert owner_commit.error_detail["failure_class"] == "AUTHORSHIP_BOUNDARY"
    assert owner_commit.response is None


def test_calendar_confirm_is_a_tentative_hold(gate):
    from lar_proposals import open_seal

    title = "SlotTitleZZZ"
    proposed = invoke(
        gate,
        "calendar.propose_slot",
        {"title": title, "start": "20261206T100000Z", "end": "20261206T110000Z"},
        edge_token(gate),
    )
    assert proposed.response["status"] == "proposed"
    assert "not booked" in proposed.response["preview"]
    assert title not in json.dumps(gate.events)

    proposal_id = proposed.response["proposal_id"]
    card = gate.card(proposal_id, identity_header=edge_token(gate), ns_header="sebastian")

    async def execute(arguments, row):
        import lar_connectors

        return lar_connectors.execute(
            row["tool"], arguments, ns=row["ns"], call_id=row["call_id"], store=gate.store
        )

    output = asyncio.run(
        gate.confirm(
            proposal_id,
            identity_header=edge_token(gate),
            ns_header="sebastian",
            nonce=card["nonce"],
            edited=None,
            executor=execute,
        )
    )
    assert output["booked"] is False
    assert output["status"] == "tentative_hold"
    row = gate.store.get(proposal_id)
    sealed = gate.store.parts[("sebastian", row["call_id"], "ics")]["sealed"]
    text = open_seal("sebastian", sealed, gate.store.key).decode("utf-8")
    assert "STATUS:TENTATIVE" in text
    assert "STATUS:CONFIRMED" not in text
    assert title not in json.dumps(gate.events)


def test_owui_and_act_cannot_confirm_a_connector_proposal(gate):
    import time

    proposed = invoke(gate, "calendar.propose_slot", {"title": "hold"}, edge_token(gate))
    proposal_id = proposed.response["proposal_id"]
    owui = gate.identity.sign(
        "owui",
        {
            "sub": "tailnet:owner",
            "ns": "sebastian",
            "joint": [],
            "iss": "owui",
            "aud": "mcp_gateway",
            "iat": int(time.time()),
            "exp": int(time.time()) + 30,
            "jti": "owui-calendar",
            "amr": "tailnet",
        },
    )
    denied = asyncio.run(
        gate.confirm(
            proposal_id,
            identity_header=owui,
            ns_header="sebastian",
            nonce="x",
            edited=None,
            executor=lambda *_args: {"booked": True},
        )
    )
    assert denied["http_status"] == 403
    acted = gate.identity.sign_svc(
        "mcp_gateway",
        "sebastian",
        {"sub": "tailnet:owner", "origin_iss": "edge", "origin_jti": "j", "scope": "turn", "exp": int(time.time()) + 30},
    )
    acted_denied = asyncio.run(
        gate.confirm(
            proposal_id,
            identity_header=acted,
            ns_header="sebastian",
            nonce="y",
            edited=None,
            executor=lambda *_args: {"booked": True},
        )
    )
    assert acted_denied["http_status"] == 403
    assert gate.store.get(proposal_id)["status"] == "pending"


def test_mail_draft_never_sends_and_needs_identity(gate):
    import lar_connectors

    unsigned = invoke(gate, "mail.draft_create", {"body": "hello"})
    assert unsigned.error_status == 401
    allowed = invoke(gate, "mail.draft_create", {"to": "a@b.c", "body": "hello"}, edge_token(gate))
    assert allowed.response is None
    assert allowed.authorize is True
    drafted = lar_connectors.execute(
        "mail.draft_create",
        {"body": "hello"},
        ns="sebastian",
        call_id=allowed.call_id,
        store=gate.store,
    )
    assert drafted["sent"] is False
    assert "send" not in drafted["status"]


def test_scheduler_cannot_start_an_agent(gate):
    import time

    gate.identity.scope_fn = lambda act, _payload: str(act.get("scope") or "").startswith("schedule:")
    now = int(time.time())
    token = gate.identity.sign(
        "svc:mcp_gateway",
        {
            "sub": "svc:mcp_gateway",
            "ns": "sebastian",
            "joint": [],
            "iss": "svc:mcp_gateway",
            "aud": "mcp_gateway",
            "iat": now,
            "exp": now + 30,
            "jti": "sched-agent-1",
            "act": {
                "sub": "tailnet:owner",
                "origin_iss": "edge",
                "origin_jti": "origin-1",
                "scope": "schedule:run",
                "exp": now + 30,
            },
        },
    )
    denied = invoke(
        gate,
        "agent.claude_code.run",
        {"mode": "edit", "workspace": "lar-agent-scratch", "prompt": "go"},
        token,
    )
    assert denied.error_status == 403
    assert denied.response is None


def test_agent_read_only_does_not_propose_and_does_not_start(gate):
    import lar_connectors

    allowed = invoke(
        gate,
        "agent.claude_code.run",
        {"mode": "read_only", "workspace": "lar-agent-scratch", "prompt": "look"},
        edge_token(gate),
    )
    assert allowed.response is None
    assert allowed.authorize is True
    assert allowed.commit is False
    with pytest.raises(lar_connectors.ConnectorDeferred):
        lar_connectors.execute(
            "agent.claude_code.run",
            {"mode": "read_only"},
            ns="sebastian",
            call_id="c1",
            store=gate.store,
        )


def test_workflow_tool_proposes_and_does_not_arm(gate):
    import lar_connectors

    proposed = invoke(gate, "n8n.workflow.morning-brief", {}, edge_token(gate))
    assert proposed.response["status"] == "proposed"
    result = lar_connectors.execute(
        "n8n.workflow.morning-brief", {}, ns="sebastian", call_id="c2", store=gate.store
    )
    assert result["activated"] is False
    assert result["armed"] is False


def test_draft_connector_rejects_a_commit_manifest():
    from lar_connectors import ConnectorError, validate_catalog
    from lar_registry import load

    manifests = copy.deepcopy(load(force=True))
    manifests["mail.draft_create"]["side_effect"]["class"] = "commit"
    with pytest.raises(ConnectorError, match="draft_never_send"):
        validate_catalog(manifests)
    manifests = copy.deepcopy(load(force=True))
    manifests["calendar.propose_slot"]["side_effect"]["class"] = "commit"
    with pytest.raises(ConnectorError, match="propose_never_book"):
        validate_catalog(manifests)


def test_filesystem_draft_root_and_untrusted_reads(gate):
    import lar_connectors

    drafted = invoke(
        gate,
        "mcp.filesystem_write",
        {"path": "/shared/lar-drafts/note.txt", "body": "note"},
        edge_token(gate),
    )
    assert drafted.response is None
    assert drafted.authorize is True
    stored = lar_connectors.execute(
        "mcp.filesystem_write",
        {"path": "/shared/lar-drafts/note.txt", "body": "note"},
        ns="sebastian",
        call_id=drafted.call_id,
        store=gate.store,
    )
    assert stored["written"] is False
    fetched = invoke(gate, "mcp.fetch", {"url": "https://example.com"}, edge_token(gate))
    assert fetched.authorize is True
    assert fetched.commit is False
    with pytest.raises(lar_connectors.ConnectorDeferred):
        lar_connectors.execute("mcp.fetch", {"url": "https://example.com"}, ns="sebastian", call_id="c3", store=gate.store)
