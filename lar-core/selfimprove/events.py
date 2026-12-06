"""Content-free self-improvement events.

The frozen event schemas allow an empty data object until a contract PR.
The case id rides on the envelope subject. Counts, hashes, and the strip
result stay on the case row. No failure prose, memory text, or names.
"""

from __future__ import annotations

from typing import Any, Callable


def emit(
    publish: Callable[[dict[str, Any]], Any],
    *,
    type: str,
    namespace: str,
    case_id: str,
    kind: str,
    actor_kind: str = "lar",
) -> dict[str, Any]:
    from lar_bus import new_envelope

    principal = "svc:lar_core" if actor_kind == "lar" else "owner"
    envelope = new_envelope(
        type=type,
        source="lar://selfimprove",
        namespace=namespace,
        actor={"kind": actor_kind, "principal": principal},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
        subject=case_id,
        idempotency_key=f"si-{case_id}-{kind}",
    )
    publish(envelope)
    return envelope
