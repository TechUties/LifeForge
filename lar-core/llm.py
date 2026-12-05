"""The only Lar model call. The clearance placeholder fails closed to lar-local."""
from __future__ import annotations

from typing import Any

from stages import current


def call(
    ns: str,
    purpose: str,
    route_hint: str | None,
    messages: Any,
    spans: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """llm.call(ns, purpose, route_hint, messages, spans) -> route result.

    Message text is not stored and is not placed on the bus.
    """
    if not ns:
        raise ValueError("namespace required")
    registry = current()
    decision = registry.get("clearance")(spans or [], route_hint)
    if registry.is_placeholder("clearance"):
        decision = "local_only"
    route = "lar-local"
    if decision == "cloud_ok":
        chosen = registry.get("routing")(ns, purpose, spans or [], route_hint, decision)
        route = (chosen or {}).get("alias") or "lar-local"
    _ = messages
    return {
        "text": None,
        "stream": False,
        "route": route,
        "clearance_decision": decision,
    }
