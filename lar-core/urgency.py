"""Urgency override for an owner-confirmed hard deadline (item 33).

Lar records dissents as suppressed_urgency and ships the best draft at
deadline minus 10 minutes. deepwork.stop(job_id, "deadline") is the frozen
stop. Tool calls go through the gate that the caller passes in. Urgency does
not set deadline_hard and does not skip the gate. The review card is due at
deadline plus one hour.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from ulid import ULID

from dissent import DissentStore

SAFETY_MIN = 10
REVIEW_AFTER = timedelta(hours=1)
_IDENT = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")


class UrgencyError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def near_deadline(time_left: float, lead_min: float, est_minutes_remaining: float) -> bool:
    return float(time_left) < max(float(lead_min), 1.2 * float(est_minutes_remaining))


def confirmed_hard(job: dict[str, Any]) -> bool:
    """A deadline is hard only when the owner already confirmed it."""
    if job.get("deadline_hard") is not True:
        return False
    if job.get("owner_confirmed") is True:
        return True
    confirmed_by = job.get("confirmed_by")
    return isinstance(confirmed_by, str) and confirmed_by.strip() != ""


def critique_ids(job: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("open_critique_ids", "open_critiques"):
        for item in job.get(key) or []:
            ident = item.get("id") if isinstance(item, dict) else item
            if isinstance(ident, str) and _IDENT.fullmatch(ident) and ident not in found:
                found.append(ident)
    return found


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _moment(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str) and value.strip():
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    raise UrgencyError("deadline_required", 400)


def stop_refining(job_id: str) -> dict[str, Any]:
    """deepwork.stop(job_id, reason) -> {state, draft_ref, checkpoint_id}."""
    import deepwork

    stopped = deepwork.stop(job_id, "deadline")
    if not isinstance(stopped, dict) or any(key not in stopped for key in ("state", "draft_ref", "checkpoint_id")):
        raise UrgencyError("deepwork_stop", 502)
    return stopped


def _through_gate(gate: Any, request: dict[str, Any]) -> dict[str, Any]:
    if gate is None:
        raise UrgencyError("gate_required", 403)
    body = dict(request)
    body["urgency"] = True
    decision = gate(body)
    if not isinstance(decision, dict):
        raise UrgencyError("gate_required", 403)
    return decision


class Urgency:
    def __init__(self, store: DissentStore) -> None:
        self.store = store

    def enter(self, ns: str, job: dict[str, Any]) -> dict[str, Any]:
        if not ns:
            raise UrgencyError("namespace_required", 401)
        job_id = str(job.get("job_id") or "").strip()
        if not job_id:
            raise UrgencyError("job_required", 400)
        if not confirmed_hard(job):
            return {"entered": False, "reason": "not_hard", "blocks": False}
        time_left = float(job["time_left"])
        lead_min = float(job["lead_min"])
        est = float(job["est_minutes_remaining"])
        if not near_deadline(time_left, lead_min, est):
            return {"entered": False, "reason": "not_near", "blocks": False}
        deadline = _moment(job.get("deadline"))
        now = self.store.now()
        ship_at = deadline - timedelta(minutes=SAFETY_MIN)
        review_at = deadline + REVIEW_AFTER
        critiques = critique_ids(job)
        override_id = str(ULID())
        card_id = str(ULID())
        with self.store.conn.transaction():
            self.store.assume(ns)
            suppressed = self.store.suppress_pending(ns, job_id)
            self.store.insert_override(
                {
                    "override_id": override_id,
                    "ns": ns,
                    "job_id": job_id,
                    "deadline": deadline,
                    "entered_at": now,
                    "reason_code": "hard_deadline",
                    "time_left_min": time_left,
                    "lead_min": lead_min,
                    "est_minutes_remaining": est,
                    "suppressed_dissents": suppressed,
                    "open_critique_ids": critiques,
                    "review_card_id": card_id,
                    "review_due_at": review_at,
                    "ship_at": ship_at,
                }
            )
            card = self.store.insert_review_card(ns, card_id, job_id, suppressed, critiques, review_at)
            self.store.record_event(
                ns,
                "lar.sched.urgency.entered",
                override_id,
                key=f"{override_id}.entered",
                card_id=card_id,
            )
            self.store.record_event(
                ns,
                "lar.sched.urgency.review_due",
                override_id,
                key=f"{override_id}.review_due",
                card_id=card_id,
            )
        return {
            "entered": True,
            "reason": "hard_deadline",
            "override_id": override_id,
            "job_id": job_id,
            "suppressed_dissent_ids": suppressed,
            "open_critique_ids": critiques,
            "review_card_id": card_id,
            "review_card": card,
            "review_due_at": review_at,
            "ship_at": ship_at,
            "blocks": False,
        }

    def ship(self, ns: str, job_id: str, gate: Any) -> dict[str, Any]:
        if not ns:
            raise UrgencyError("namespace_required", 401)
        job_id = str(job_id or "").strip()
        if not job_id:
            raise UrgencyError("job_required", 400)
        if gate is None:
            raise UrgencyError("gate_required", 403)
        stopped = stop_refining(job_id)
        decision = _through_gate(
            gate,
            {
                "ns": ns,
                "tool": "deliver_draft",
                "job_id": job_id,
                "draft_ref": stopped.get("draft_ref"),
            },
        )
        allowed = decision.get("decision") == "allow"
        with self.store.conn.transaction():
            self.store.assume(ns)
            current = self.store.load_override(ns, job_id)
            if current is None:
                raise UrgencyError("not_entered", 409)
            self.store.save_ship(ns, current["override_id"], stopped, allowed)
            self.store.record_event(
                ns,
                "lar.sched.urgency.shipped",
                current["override_id"],
                key=f"{current['override_id']}.shipped",
                card_id=current.get("review_card_id"),
                secrets=(),
            )
            ship_at = current["ship_at"]
            override_id = current["override_id"]
        return {
            "executed": allowed,
            "state": stopped["state"],
            "draft_ref": stopped["draft_ref"],
            "checkpoint_id": stopped["checkpoint_id"],
            "ship_at": ship_at,
            "override_id": override_id,
            "gate": {"decision": decision.get("decision"), "tool": "deliver_draft"},
            "blocks": False,
        }
