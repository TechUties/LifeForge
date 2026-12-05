"""route.decide stub. Callers use this; S5.4 replaces the routing stage file."""
from __future__ import annotations

from typing import Any

from stages import current


def decide(ns: str, purpose: str, spans: list[dict[str, Any]] | None, hint: str | None) -> dict[str, Any]:
    if not ns:
        raise ValueError("namespace required")
    registry = current()
    cleared = None
    if not registry.is_placeholder("clearance"):
        cleared = registry.get("clearance")(spans or [], hint)
    return registry.get("routing")(ns, purpose, spans or [], hint, cleared)
