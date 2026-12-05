"""S2.3 lanes and standing delegation.

No identity is 401. Creating or revoking a lane or grant that changes what
Lar may send requires a direct iss=edge token. act cannot grant itself.
Clawback runs undo_tool only inside the window. A matching trigger starts
through start_run. Missing, expired, and revoked grants do not start a run.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Request
from ulid import ULID

from dispatcher import start_run
from lar_delegation import apply_attribution, classify_grant, grant_active

router = APIRouter()
GROUP = "delegation"
STREAM = "lar:events:v1"
_CATEGORIES = frozenset({"rsvp", "invite_ack", "receipt_filing"})


class FakeCalendar:
    """Stand-in for calendar.rsvp. Records the call and its undo."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"tool": tool, "args": dict(args)})
        return {"ok": True, "tool": tool}


class WindowClosed(Exception):
    pass


class DelegationBook:
    def __init__(
        self,
        *,
        clock: Any = None,
        calendar: FakeCalendar | None = None,
        publish: Any = None,
    ) -> None:
        self.clock = clock
        self.calendar = calendar or FakeCalendar()
        self.publish = publish
        self.lanes: dict[str, dict[str, Any]] = {}
        self.grants: dict[str, dict[str, Any]] = {}
        self.activities: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.display_names: dict[str, str] = {}
        self.run_calls = 0

    def now(self) -> datetime:
        if self.clock is None:
            return datetime.now(timezone.utc)
        value = self.clock()
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def attribution_for(self, ns: str, sub: str) -> str:
        name = self.display_names.get(ns) or sub or ns
        return f"Lar on behalf of {name}"

    def declare_lane(
        self,
        ns: str,
        sub: str,
        space_ref: str,
        allowed_tools: list[str],
        *,
        expires_at: datetime | None = None,
    ) -> dict[str, Any]:
        lane_id = str(ULID())
        lane = {
            "lane_id": lane_id,
            "ns": ns,
            "space_ref": space_ref,
            "attribution": self.attribution_for(ns, sub),
            "allowed_tools": list(allowed_tools),
            "declared_by": sub,
            "declared_at": self.now(),
            "expires_at": expires_at,
            "revoked_at": None,
            "announce_event": None,
        }
        self.lanes[lane_id] = lane
        event = self._emit(ns, "lar.agent.lane.declared", sub, {"lane_id": lane_id, "status": "declared"}, subject=lane_id)
        lane["announce_event"] = event["id"]
        return lane

    def revoke_lane(self, ns: str, sub: str, lane_id: str) -> dict[str, Any]:
        lane = self.lanes.get(lane_id)
        if lane is None or lane["ns"] != ns:
            raise KeyError(lane_id)
        lane["revoked_at"] = self.now()
        self._emit(ns, "lar.agent.lane.revoked", sub, {"lane_id": lane_id, "status": "revoked"}, subject=lane_id)
        return lane

    def active_lane(self, ns: str, space: str | None, tool: str) -> dict[str, Any] | None:
        if not space:
            return None
        clock = self.now()
        for lane in self.lanes.values():
            if lane["ns"] != ns or lane["space_ref"] != space or lane.get("revoked_at"):
                continue
            expires = lane.get("expires_at")
            if expires is not None and _aware(expires) <= clock:
                continue
            if tool not in (lane.get("allowed_tools") or []):
                continue
            return lane
        return None

    def grant(
        self,
        ns: str,
        sub: str,
        body: dict[str, Any],
        *,
        conn: Any = None,
    ) -> dict[str, Any]:
        grant_id = str(body.get("grant_id") or ULID())
        category = str(body.get("category") or "")
        if category not in _CATEGORIES and not _code(category):
            raise ValueError("category")
        expires = body.get("expires_at")
        row = {
            "grant_id": grant_id,
            "ns": ns,
            "sub": sub,
            "status": "active",
            "category": category,
            "tool_ids": list(body.get("tool_ids") or []),
            "description": body.get("description") or "",
            "matcher": body.get("matcher") or {"all": []},
            "constraints": body.get("constraints") or {},
            "min_provenance": body.get("min_provenance", 0.8),
            "accept_tainted_trigger": bool(body.get("accept_tainted_trigger")),
            "mode": body.get("mode") or "auto_with_digest",
            "clawback": body.get("clawback") or {"window_h": 24, "undo_tool": "calendar.rsvp", "undo_args": {}},
            "expires_at": expires,
            "revoked_at": None,
            "stats": {"executed": 0, "escalated": 0, "clawed_back": 0},
            "queued": [],
            "executed_at": [],
        }
        self.grants[grant_id] = row
        if conn is not None:
            self.persist_grant(conn, row)
        self._emit(
            ns,
            "lar.agent.delegation.granted",
            sub,
            {"grant_id": grant_id, "status": "granted", "category": category},
            subject=grant_id,
        )
        return row

    def revoke_grant(self, ns: str, sub: str, grant_id: str, *, conn: Any = None) -> dict[str, Any]:
        row = self.grants.get(grant_id)
        if row is None or row["ns"] != ns:
            raise KeyError(grant_id)
        row["status"] = "revoked"
        row["revoked_at"] = self.now()
        for action in row.get("queued") or []:
            if action.get("status") == "queued":
                action["status"] = "cancelled"
        if conn is not None:
            self.persist_grant(conn, row)
        self._emit(
            ns,
            "lar.agent.delegation.revoked",
            sub,
            {"grant_id": grant_id, "status": "revoked", "category": row.get("category") or "rsvp"},
            subject=grant_id,
        )
        return row

    def matching_grant(self, ns: str, sub: str, category: str, tool: str | None = None) -> dict[str, Any] | None:
        for row in self.grants.values():
            if row["ns"] != ns or row["sub"] != sub:
                continue
            if category and row.get("category") != category:
                continue
            if tool and row.get("tool_ids") and tool not in row["tool_ids"]:
                continue
            return row
        return None

    def enqueue(self, trigger: dict[str, Any]) -> dict[str, Any]:
        row = self._grant_for_trigger(trigger)
        if not grant_active(row, self.now()):
            return {"queued": False, "started": False, "reason": _inactive_reason(row)}
        action = {
            "action_id": str(ULID()),
            "status": "queued",
            "grant_id": row["grant_id"],
            "event_id": trigger.get("event_id"),
            "category": trigger.get("category"),
        }
        row.setdefault("queued", []).append(action)
        return {"queued": True, "started": False, "action": action, "grant_id": row["grant_id"]}

    def drain(self, grant_id: str, *, conn: Any = None) -> list[dict[str, Any]]:
        row = self.grants.get(grant_id)
        if row is None:
            return []
        results = []
        for action in list(row.get("queued") or []):
            if action.get("status") != "queued":
                continue
            if not grant_active(row, self.now()):
                action["status"] = "cancelled"
                results.append({"started": False, "action": action, "reason": _inactive_reason(row)})
                continue
            outcome = self.run_trigger(
                {
                    "ns": row["ns"],
                    "sub": row["sub"],
                    "category": action.get("category") or row.get("category"),
                    "event_id": action.get("event_id") or str(ULID()),
                    "args": {},
                    "provenance": 1,
                    "audience": "private",
                    "tainted": False,
                },
                conn=conn,
            )
            action["status"] = "executed" if outcome.get("executed") else "cancelled"
            results.append(outcome)
        return results

    def run_trigger(self, trigger: dict[str, Any], *, conn: Any = None) -> dict[str, Any]:
        """Start a delegation run only for an active, unexpired, unrevoked grant."""
        row = self._grant_for_trigger(trigger)
        if not grant_active(row, self.now()):
            return {"started": False, "reason": _inactive_reason(row)}
        event_id = str(trigger.get("event_id") or ULID())
        exp = int(self.now().timestamp()) + 900
        self.run_calls += 1
        run = start_run(
            row["ns"],
            {"sub": row["sub"], "exp": exp},
            {"kind": "delegation", "grant_id": row["grant_id"], "event_id": event_id},
            conn=conn,
        )
        if run.get("refused"):
            return {"started": False, "refused": run["refused"], "run": run}
        audience = str(trigger.get("audience") or "private")
        lane = self.active_lane(row["ns"], trigger.get("space_ref"), str((row.get("tool_ids") or ["calendar.rsvp"])[0]))
        decision = classify_grant(
            row,
            dict(trigger.get("args") or {}),
            tainted=bool(trigger.get("tainted")),
            provenance=trigger.get("provenance"),
            audience=audience,
            lane_active=lane is not None,
            now=self.now(),
            executed_today=_today(row, self.now()),
        )
        scope = run["act"]["scope"]
        if decision["state"] != "inside":
            row["stats"]["escalated"] = int(row["stats"].get("escalated") or 0) + 1
            event = self._emit(
                row["ns"],
                "lar.agent.delegation.escalated",
                row["sub"],
                {"grant_id": row["grant_id"], "status": "escalated", "category": row.get("category") or "rsvp"},
                subject=row["grant_id"],
                run_id=run.get("run_id"),
            )
            return {
                "started": True,
                "executed": False,
                "run": run,
                "scope": scope,
                "decision": "allow_as_proposal",
                "reason": decision["reason"],
                "event": event,
            }
        tool = str((row.get("tool_ids") or ["calendar.rsvp"])[0])
        args = dict(trigger.get("args") or {})
        if lane is not None:
            manifest = {"communication": {"attribution_field": trigger.get("attribution_field") or "body"}}
            args = apply_attribution(args, manifest, lane["attribution"])
        self.calendar.call(tool, args)
        activity_id = str(ULID())
        window_h = int((row.get("clawback") or {}).get("window_h") or 24)
        until = self.now() + timedelta(hours=window_h)
        activity = {
            "activity_id": activity_id,
            "ns": row["ns"],
            "grant_id": row["grant_id"],
            "tool": tool,
            "outcome": "succeeded",
            "undo": {"available": True, "until": until.timestamp(), "tool": (row.get("clawback") or {}).get("undo_tool") or tool},
            "undo_args": dict((row.get("clawback") or {}).get("undo_args") or {}),
            "executed_at": self.now(),
        }
        self.activities[activity_id] = activity
        row["stats"]["executed"] = int(row["stats"].get("executed") or 0) + 1
        row.setdefault("executed_at", []).append(self.now())
        event = self._emit(
            row["ns"],
            "lar.agent.delegation.executed",
            row["sub"],
            {
                "grant_id": row["grant_id"],
                "activity_id": activity_id,
                "status": "executed",
                "category": row.get("category") or "rsvp",
                "tool": tool,
            },
            subject=row["grant_id"],
            run_id=run.get("run_id"),
            call_id=activity_id,
        )
        if conn is not None:
            self.persist_grant(conn, row)
        return {
            "started": True,
            "executed": True,
            "run": run,
            "scope": scope,
            "activity": activity,
            "event": event,
            "obligations": ["log_activity", "clawback_ready", "digest"],
        }

    def clawback(self, ns: str, grant_id: str, activity_id: str) -> dict[str, Any]:
        row = self.grants.get(grant_id)
        activity = self.activities.get(activity_id)
        if row is None or row["ns"] != ns or activity is None or activity["grant_id"] != grant_id:
            raise KeyError(activity_id)
        until = float((activity.get("undo") or {}).get("until") or 0)
        if self.now().timestamp() >= until:
            raise WindowClosed(activity_id)
        undo_tool = str((activity.get("undo") or {}).get("tool") or "calendar.rsvp")
        self.calendar.call(undo_tool, dict(activity.get("undo_args") or {}))
        activity["undo"] = {"available": False, "until": until, "tool": undo_tool}
        row["stats"]["clawed_back"] = int(row["stats"].get("clawed_back") or 0) + 1
        event = self._emit(
            ns,
            "lar.agent.delegation.clawed_back",
            row["sub"],
            {"grant_id": grant_id, "activity_id": activity_id, "status": "clawed_back", "category": row.get("category") or "rsvp"},
            subject=grant_id,
            call_id=activity_id,
        )
        return {"status": "clawed_back", "activity": activity, "event": event}

    def persist_grant(self, conn: Any, row: dict[str, Any]) -> None:
        body = {
            "category": row.get("category"),
            "tool_ids": row.get("tool_ids") or [],
            "matcher": row.get("matcher") or {},
            "constraints": row.get("constraints") or {},
            "min_provenance": row.get("min_provenance"),
            "queued": [
                {"action_id": item.get("action_id"), "status": item.get("status")}
                for item in (row.get("queued") or [])
            ],
            "stats": row.get("stats") or {},
        }
        expires = row.get("expires_at")
        revoked = row.get("revoked_at")
        conn.execute(
            """
            INSERT INTO lar.delegations (grant_id, ns, sub, status, body, expires_at, revoked_at)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
            ON CONFLICT (grant_id) DO UPDATE
              SET status = EXCLUDED.status,
                  body = EXCLUDED.body,
                  expires_at = EXCLUDED.expires_at,
                  revoked_at = EXCLUDED.revoked_at
            """,
            (
                row["grant_id"],
                row["ns"],
                row["sub"],
                row["status"],
                json.dumps(body),
                _aware(expires) if expires else None,
                _aware(revoked) if revoked else None,
            ),
        )
        conn.commit()

    def _grant_for_trigger(self, trigger: dict[str, Any]) -> dict[str, Any] | None:
        grant_id = trigger.get("grant_id")
        if grant_id:
            row = self.grants.get(str(grant_id))
            if row is None or row["ns"] != trigger.get("ns"):
                return None
            return row
        return self.matching_grant(
            str(trigger.get("ns") or ""),
            str(trigger.get("sub") or ""),
            str(trigger.get("category") or ""),
            trigger.get("tool"),
        )

    def _emit(
        self,
        ns: str,
        event_type: str,
        sub: str,
        data: dict[str, Any],
        *,
        subject: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
    ) -> dict[str, Any]:
        from lar_bus import new_envelope, validate_envelope

        clean = {key: value for key, value in data.items() if value is not None and _event_value(key, value)}
        correlation = {}
        if run_id:
            correlation["run_id"] = run_id
        if call_id:
            correlation["call_id"] = call_id
        event = new_envelope(
            type=event_type,
            source="lar://core/delegation",
            namespace=ns,
            actor={"kind": "user", "principal": sub},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=clean,
            subject=subject,
            correlation=correlation or None,
        )
        validate_envelope(event)
        self.events.append(event)
        if self.publish is not None:
            self.publish(event)
        return event


def ensure_group(client: Any) -> None:
    """Create the delegation consumer group. BUSYGROUP is ignored. MKSTREAM."""
    try:
        client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def handle_trigger_event(book: DelegationBook, envelope: dict[str, Any], *, conn: Any = None) -> dict[str, Any]:
    """A category-bearing trigger starts a run. Our own events do not."""
    event_type = str(envelope.get("type") or "")
    if event_type.startswith("lar.agent.delegation.") or event_type.startswith("lar.agent.lane."):
        return {"started": False, "reason": "own_event"}
    data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
    if data.get("standing") != "trigger":
        return {"started": False, "reason": "not_trigger"}
    category = data.get("category")
    if not isinstance(category, str) or not _code(category):
        return {"started": False, "reason": "category"}
    return book.run_trigger(
        {
            "ns": envelope.get("namespace"),
            "sub": data.get("sub"),
            "category": category,
            "event_id": envelope.get("id"),
            "grant_id": data.get("grant_id"),
            "args": {},
            "provenance": data.get("provenance", 0),
            "audience": data.get("audience") or "private",
            "tainted": False,
        },
        conn=conn,
    )


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=True)
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    payload = result.get("payload") or {}
    if result.get("iss") != "edge" or payload.get("act") is not None:
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _book(request: Request) -> DelegationBook:
    book = getattr(request.app.state, "delegation_book", None)
    # Router discovery loads this file as its own module, so isinstance
    # against DelegationBook misses a book injected from the imported module.
    if book is None or not hasattr(book, "declare_lane"):
        book = DelegationBook()
        request.app.state.delegation_book = book
    return book


def _conn(request: Request) -> Any:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return None
    import psycopg

    return psycopg.connect(url)


@router.post("/lar/v1/lanes")
def create_lane(
    request: Request,
    payload: dict[str, Any] = Body(...),
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    space = str(payload.get("space_ref") or "")
    tools = payload.get("allowed_tools")
    if not space or not isinstance(tools, list) or not tools:
        raise HTTPException(status_code=400, detail="INPUT_INVALID")
    sub = str((result.get("payload") or {}).get("sub") or "")
    lane = _book(request).declare_lane(str(result["ns"]), sub, space, [str(item) for item in tools])
    return {"lane_id": lane["lane_id"], "attribution": lane["attribution"], "status": "declared"}


@router.delete("/lar/v1/lanes/{lane_id}")
def delete_lane(
    lane_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    sub = str((result.get("payload") or {}).get("sub") or "")
    try:
        _book(request).revoke_lane(str(result["ns"]), sub, lane_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    return {"lane_id": lane_id, "status": "revoked"}


@router.post("/lar/v1/delegations")
def create_delegation(
    request: Request,
    payload: dict[str, Any] = Body(...),
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    sub = str((result.get("payload") or {}).get("sub") or "")
    conn = _conn(request)
    try:
        try:
            row = _book(request).grant(str(result["ns"]), sub, payload, conn=conn)
        except ValueError:
            raise HTTPException(status_code=400, detail="INPUT_INVALID") from None
    finally:
        if conn is not None:
            conn.close()
    return {"grant_id": row["grant_id"], "status": "granted", "category": row["category"]}


@router.delete("/lar/v1/delegations/{grant_id}")
def delete_delegation(
    grant_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    sub = str((result.get("payload") or {}).get("sub") or "")
    conn = _conn(request)
    try:
        try:
            row = _book(request).revoke_grant(str(result["ns"]), sub, grant_id, conn=conn)
        except KeyError:
            raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    finally:
        if conn is not None:
            conn.close()
    cancelled = [item["action_id"] for item in row.get("queued") or [] if item.get("status") == "cancelled"]
    return {"grant_id": grant_id, "status": "revoked", "cancelled": cancelled}


@router.post("/lar/v1/delegations/{grant_id}/clawback/{activity_id}")
def clawback(
    grant_id: str,
    activity_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    try:
        body = _book(request).clawback(str(result["ns"]), grant_id, activity_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    except WindowClosed:
        raise HTTPException(status_code=409, detail="clawback_window_closed") from None
    return {
        "status": "clawed_back",
        "activity_id": activity_id,
        "undo": body["activity"]["undo"],
    }


def _inactive_reason(row: dict[str, Any] | None) -> str:
    if row is None:
        return "missing"
    if row.get("revoked_at") or row.get("status") == "revoked":
        return "revoked"
    if row.get("status") == "expired":
        return "expired"
    expires = row.get("expires_at")
    if expires is not None:
        return "expired"
    return "missing"


def _today(row: dict[str, Any], now: datetime) -> int:
    day = now.date()
    count = 0
    for stamp in row.get("executed_at") or []:
        if _aware(stamp).date() == day:
            count += 1
    return count


def _aware(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _code(value: str) -> bool:
    if not value or len(value) > 32:
        return False
    return all(ch.islower() or ch.isdigit() or ch == "_" for ch in value)


def _event_value(key: str, value: Any) -> bool:
    if key in {"content", "text", "title", "body", "message", "preview", "description", "summary"}:
        return False
    if key in {"grant_id", "lane_id", "activity_id"}:
        return isinstance(value, str) and len(value) == 26 and value.isalnum()
    if key == "status":
        return value in {"declared", "revoked", "granted", "executed", "escalated", "clawed_back"}
    if key == "category":
        return isinstance(value, str) and _code(value)
    if key == "tool":
        return isinstance(value, str) and 1 <= len(value) <= 64 and all(ch.islower() or ch.isdigit() or ch in "._" for ch in value)
    return False
