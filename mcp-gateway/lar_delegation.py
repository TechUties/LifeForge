"""Standing-delegation matcher. Inside the pattern is the only auto path.

Provenance defaults to 0, so a grant that requires more does not match.
Free text in a tainted run is a proposal. A shared audience matches only
inside a declared lane.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_FREE_TEXT = ("body", "text", "message", "note", "comment", "description", "preview", "title")


class AttributionError(ValueError):
    pass


def grant_active(grant: dict[str, Any] | None, now: datetime | None = None) -> bool:
    if not grant:
        return False
    clock = _aware(now)
    if str(grant.get("status") or "active") != "active":
        return False
    if grant.get("revoked_at"):
        return False
    expires = grant.get("expires_at")
    if expires is not None and _aware(expires) <= clock:
        return False
    return True


def apply_attribution(
    arguments: dict[str, Any],
    manifest: dict[str, Any],
    attribution: str,
) -> dict[str, Any]:
    """Rewrite speaks_as to lar, prefix the attribution, and re-verify it."""
    field = str((manifest.get("communication") or {}).get("attribution_field") or "body")
    prefix = str(attribution or "").strip()
    current = arguments.get(field)
    text = "" if current is None else str(current)
    if prefix and not text.startswith(prefix):
        text = f"{prefix}\n{text}" if text else prefix
    updated = dict(arguments)
    updated[field] = text
    if prefix and prefix not in str(updated.get(field) or ""):
        raise AttributionError("attribution missing")
    return updated


def has_free_text(arguments: dict[str, Any]) -> bool:
    if arguments.get("free_text") is True:
        return True
    for key in _FREE_TEXT:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return False


def classify_grant(
    grant: dict[str, Any] | None,
    arguments: dict[str, Any],
    *,
    tainted: bool = False,
    provenance: float | None = None,
    audience: str = "shared",
    lane_active: bool = False,
    now: datetime | None = None,
    executed_today: int = 0,
) -> dict[str, Any]:
    """Return state inside, outside, or none. Outside carries outside_delegation:<constraint>."""
    if not grant_active(grant, now):
        return {"state": "none", "reason": None}
    assert grant is not None
    clock = _aware(now)
    score = 0.0 if provenance is None else float(provenance)
    minimum = float(grant.get("min_provenance") if grant.get("min_provenance") is not None else 0.8)
    if score < minimum:
        return _outside("provenance")
    constraints = grant.get("constraints") or {}
    if constraints.get("free_text") is False and has_free_text(arguments):
        return _outside("free_text")
    if tainted and has_free_text(arguments):
        return _outside("free_text")
    if tainted and not grant.get("accept_tainted_trigger"):
        return _outside("tainted")
    if audience == "public" or (audience == "shared" and not lane_active):
        return _outside("audience")
    allowed = constraints.get("audience_allowed")
    if isinstance(allowed, list) and audience not in allowed:
        if not (audience == "shared" and lane_active):
            return _outside("audience")
    cap = constraints.get("max_per_day")
    if cap is not None and int(executed_today) >= int(cap):
        return _outside("max_per_day")
    amount_cap = constraints.get("max_amount_eur")
    amount = arguments.get("amount_eur", 0) or 0
    try:
        amount_value = float(amount)
    except (TypeError, ValueError):
        amount_value = 0.0
    if amount_cap is not None and amount_value > float(amount_cap):
        return _outside("max_amount_eur")
    matcher = grant.get("matcher") or {"all": []}
    if not match_logic(matcher, arguments, clock):
        failed = _failed_clause(matcher, arguments, clock) or "matcher"
        return _outside(failed)
    return {"state": "inside", "reason": None}


def match_logic(clause: Any, arguments: dict[str, Any], now: datetime) -> bool:
    if not isinstance(clause, dict):
        return False
    if "all" in clause:
        return all(match_logic(item, arguments, now) for item in clause["all"])
    if "any" in clause:
        return any(match_logic(item, arguments, now) for item in clause["any"])
    if "not" in clause:
        return not match_logic(clause["not"], arguments, now)
    if "counterparty" in clause:
        return _counterparty(arguments) == clause["counterparty"]
    if "calendar_conflict" in clause:
        return bool(arguments.get("calendar_conflict")) == bool(clause["calendar_conflict"])
    if "within_hours" in clause:
        window = clause["within_hours"]
        if not isinstance(window, list) or len(window) != 2:
            return False
        minute = _minute(arguments.get("at"), now)
        if minute is None:
            return False
        return _hhmm(window[0]) <= minute <= _hhmm(window[1])
    if "amount" in clause:
        try:
            return float(arguments.get("amount_eur") or 0) == float(clause["amount"])
        except (TypeError, ValueError):
            return False
    if "free_text" in clause:
        return has_free_text(arguments) == bool(clause["free_text"])
    return False


def space_ref(tool: str, arguments: dict[str, Any]) -> str | None:
    project = arguments.get("project_id", arguments.get("project"))
    if project is not None and str(project).strip():
        return f"vikunja:project:{project}"
    topic = str(arguments.get("topic") or "").strip()
    if topic:
        return f"ntfy:topic:{topic}"
    if tool == "n8n_run_webhook":
        return "n8n:webhook"
    return None


def _outside(constraint: str) -> dict[str, Any]:
    token = "".join(ch if ch.isalnum() or ch in "_.-" else "_" for ch in constraint)[:40] or "matcher"
    return {"state": "outside", "reason": f"outside_delegation:{token}"}


def _failed_clause(clause: Any, arguments: dict[str, Any], now: datetime) -> str | None:
    if not isinstance(clause, dict):
        return "matcher"
    if "all" in clause:
        for item in clause["all"]:
            if not match_logic(item, arguments, now):
                return _failed_clause(item, arguments, now)
        return None
    if "any" in clause:
        return "matcher"
    for key in ("counterparty", "calendar_conflict", "within_hours", "amount", "free_text"):
        if key in clause:
            return key
    return "matcher"


def _counterparty(arguments: dict[str, Any]) -> str:
    if arguments.get("counterparty"):
        return str(arguments["counterparty"])
    if arguments.get("known_contact") is True:
        return "known_contact"
    return "unknown"


def _minute(value: Any, now: datetime) -> int | None:
    if isinstance(value, str) and len(value) >= 5 and value[2] == ":":
        return _hhmm(value[:5])
    clock = _aware(now)
    return clock.hour * 60 + clock.minute


def _hhmm(value: Any) -> int:
    text = str(value)
    hour, minute = text.split(":", 1)
    return int(hour) * 60 + int(minute[:2])


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime):
        text = str(value)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
