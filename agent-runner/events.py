"""Content-free bus envelopes for runner lifecycle.

`data` is ids, enums and numbers only. Prompts, paths and CLI text stay off
the bus; chunk bodies would be lar:// data_refs.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from ids import new_id

ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
REF = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
SOURCE = "lar://agent_runner"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _origin_ref(kind: str, requested: str | None) -> str:
    if isinstance(requested, str) and REF.fullmatch(requested):
        return requested
    if kind == "scheduler":
        return "schedule:unconfirmed"
    if kind == "delegation":
        return "delegation:unconfirmed"
    return "turn"


def envelope(
    *,
    event_type: str,
    namespace: str,
    data: dict[str, Any],
    run_id: str,
    actor_kind: str,
    principal: str | None = None,
) -> dict[str, Any]:
    if not namespace:
        raise ValueError("namespace required")
    actor: dict[str, Any] = {"kind": actor_kind}
    if principal and PRINCIPAL.fullmatch(principal):
        actor["principal"] = principal
    body: dict[str, Any] = {
        "specversion": "lar.1",
        "id": new_id(),
        "type": event_type,
        "source": SOURCE,
        "time": _now(),
        "namespace": namespace,
        "actor": actor,
        "privacy": {"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted"},
        "correlation": {"run_id": run_id},
        "data_schema": f"lar://schemas/events/{event_type}/1",
        "data": data,
    }
    return body


def run_started(namespace: str, run_id: str, kind: str, origin_ref: str | None, principal: str | None) -> dict[str, Any]:
    safe_kind = kind if kind in {"turn", "scheduler", "delegation"} else "turn"
    return envelope(
        event_type="lar.agent.run.started",
        namespace=namespace,
        run_id=run_id,
        actor_kind="scheduler" if safe_kind == "scheduler" else "agent_runner",
        principal=principal,
        data={"origin_kind": safe_kind, "origin_ref": _origin_ref(safe_kind, origin_ref), "origin_jti": None},
    )


def run_finished(namespace: str, run_id: str, status: str, principal: str | None) -> dict[str, Any]:
    if status not in {"ok", "error", "timeout", "aborted_shutdown", "shed"}:
        status = "error"
    return envelope(
        event_type="lar.agent.run.finished",
        namespace=namespace,
        run_id=run_id,
        actor_kind="agent_runner",
        principal=principal,
        data={"status": status},
    )


def proposal_created(namespace: str, run_id: str, proposal_id: str, principal: str | None) -> dict[str, Any]:
    if not ULID.fullmatch(proposal_id):
        raise ValueError("proposal id")
    return envelope(
        event_type="lar.agent.proposal.created",
        namespace=namespace,
        run_id=run_id,
        actor_kind="agent_runner",
        principal=principal,
        data={"proposal_id": proposal_id, "status": "pending"},
    )


def spend_recorded(namespace: str, run_id: str, principal: str | None) -> dict[str, Any]:
    # The frozen data schema has no properties. Amounts stay off the bus.
    return envelope(
        event_type="lar.budget.spend.recorded",
        namespace=namespace,
        run_id=run_id,
        actor_kind="agent_runner",
        principal=principal,
        data={},
    )
