"""Independent cross-reference for check-band claims.

Independent means the source is not the same message, thread, sender, or
sender domain. Lookups are fixtures (Vikunja, calendar, memory). This module
does not open a network connection. Refuted and expired memory rows go
through Store.supersede as version n+1.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

VERDICTS = ("confirmed", "refuted", "unresolved")
SOURCE_KINDS = ("vikunja", "calendar", "memory", "official_site", "owner", "known_channel")


class CrossRefError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _norm(value: Any) -> str:
    return str(value or "").strip().casefold()


def _domain(value: Any) -> str:
    text = _norm(value)
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    return text.rstrip(".")


def is_independent(source: dict[str, Any], context: dict[str, Any]) -> bool:
    """True only when the source is outside the claim's message, thread, sender, and domain."""
    if not source:
        return False
    message = _norm(context.get("message_id"))
    source_message = _norm(source.get("message_id"))
    if message and source_message and message == source_message:
        return False
    thread = _norm(context.get("thread_id"))
    source_thread = _norm(source.get("thread_id"))
    if thread and source_thread and thread == source_thread:
        return False
    sender = _norm(context.get("sender") or context.get("address"))
    source_sender = _norm(source.get("sender") or source.get("address"))
    if sender and source_sender and sender == source_sender:
        return False
    domain = _domain(context.get("sender_domain") or context.get("domain") or sender)
    source_domain = _domain(source.get("sender_domain") or source.get("domain") or source_sender)
    if domain and source_domain and domain == source_domain:
        return False
    return True


def _matches(source: dict[str, Any], claim: dict[str, Any]) -> bool:
    kind = source.get("claim_kind")
    if kind and kind != claim.get("kind"):
        return False
    needle = source.get("match_text")
    if needle and needle not in str(claim.get("text") or ""):
        return False
    return True


def cross_check(
    claim: dict[str, Any],
    context: dict[str, Any],
    fixtures: dict[str, list[dict[str, Any]]] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verdict confirmed, refuted, or unresolved. No network."""
    book = fixtures or {}
    sources: list[dict[str, Any]] = []
    for kind in SOURCE_KINDS:
        for item in book.get(kind) or []:
            if not _matches(item, claim):
                continue
            independent = is_independent(item, context)
            agrees = item.get("agrees")
            sources.append(
                {
                    "kind": kind,
                    "uri": str(item.get("uri") or f"lar://fixture/{kind}"),
                    "independent": independent,
                    "agrees": agrees if isinstance(agrees, bool) else None,
                    "lineage_id": item.get("lineage_id"),
                }
            )
    independent_sources = [item for item in sources if item["independent"]]
    if any(item["agrees"] is False for item in independent_sources):
        verdict = "refuted"
    elif any(item["agrees"] is True for item in independent_sources):
        verdict = "confirmed"
    else:
        verdict = "unresolved"
    moment = now or datetime.now(timezone.utc)
    return {
        "claim_id": claim.get("claim_id"),
        "sources": sources,
        "verdict": verdict,
        "checked_at": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def confirmed_independent(cross_ref: dict[str, Any] | None) -> bool:
    if not cross_ref or cross_ref.get("verdict") != "confirmed":
        return False
    return any(item.get("independent") and item.get("agrees") is True for item in cross_ref.get("sources") or [])


def commit_allowed(band: str, cross_ref: dict[str, Any] | None) -> bool:
    """Quarantine never commits. Check commits only after an independent confirmation."""
    if band == "quarantine":
        return False
    if band == "check":
        return confirmed_independent(cross_ref)
    return band == "trusted"


def retire_memory(store: Any, ns: str, lineage_id: str, reason: str) -> dict[str, Any]:
    """Version n+1 through the existing supersede path. The prior row is not rewritten."""
    if reason not in {"refuted", "expired"}:
        raise CrossRefError("bad_reason")
    versions = store.history(ns, lineage_id)
    current = next((row for row in reversed(versions) if row["status"] in {"active", "proposed"}), None)
    if current is None:
        raise CrossRefError("not_found")
    return store.supersede(
        ns,
        lineage_id,
        current["statement"],
        reason,
        current["authority"],
        kind=current["kind"],
        content_trust="trusted",
        fields={
            "privacy_class": current["privacy_class"],
            "sensitivity": current["sensitivity"],
            "scope": current["scope"],
            "subject_refs": list(current.get("subject_refs") or []),
            "structured": dict(current.get("structured") or {}),
            "source": {"type": current.get("source", {}).get("type") or "tool"},
            "confidence": current.get("confidence"),
        },
    )
