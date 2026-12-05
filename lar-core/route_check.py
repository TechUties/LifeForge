"""POST /lar/v1/route/check pipeline. Stages are resolved, never imported."""
from __future__ import annotations

from typing import Any

from ulid import ULID


class LarBusy(Exception):
    """The local slot is held. The hook answers 429."""


def check(ns: str, body: dict[str, Any], registry: Any) -> dict[str, Any]:
    if not ns:
        raise ValueError("namespace required")
    spans = body.get("spans") or []
    model = body.get("model") or "lar-local"
    cleared = registry.get("clearance")(spans, model)
    passed = None if registry.is_placeholder("clearance") else cleared
    decision = registry.get("routing")(ns, "chat", spans, model, passed)
    alias = decision.get("alias") or "lar-local"
    decision_id = decision.get("decision_id") or str(ULID())
    canary = registry.get("canary")(ns, decision_id)
    local_slot = None
    if alias == "lar-local":
        queue = registry.get("local_queue")
        lease = queue.lease(ns) if hasattr(queue, "lease") else queue(ns)
        if lease is None:
            raise LarBusy("Lar is busy")
        local_slot = lease
    return {
        "model": alias,
        "redactions": [],
        "decision_id": decision_id,
        "canary_token": canary,
        "local_slot": local_slot,
    }
