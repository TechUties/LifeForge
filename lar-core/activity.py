"""Activity log. A projection of the bus into rows the owner can review.

Human gate (item 23): every terminal action is listed with its failure class
and an undo proposal id when one exists. The owner reviews it on the dashboard.
Rows store identifiers, hashes, enums, and failure classes. Sentences are
rendered at read time. Event data stays empty of person and model text.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

from confidence import accept, force_sentence

FAILURE_CLASSES = (
    "POLICY_DENIED",
    "NEEDS_CONFIRMATION",
    "TOOL_UNAVAILABLE",
    "TIMEOUT",
    "RATE_LIMITED",
    "BUDGET_EXHAUSTED",
    "PROVIDER_ERROR",
    "VERIFICATION_FAILED",
    "PRIVACY_BLOCKED",
    "INPUT_INVALID",
    "PROMPT_INJECTION_SUSPECTED",
    "PRIVILEGE_FORBIDDEN",
    "NETWORK_UNPROTECTED",
    "MIGRATION_BLOCKED",
    "STORAGE_PRESSURE",
    "AUTHORSHIP_BOUNDARY",
    "CONTEXT_INSUFFICIENT",
    "UNKNOWN",
)
OUTCOMES = ("succeeded", "failed", "proposed", "confirmed", "rejected", "cancelled", "skipped")
SIDE_EFFECTS = ("read", "draft", "propose", "commit")
ACTORS = ("lar", "owner", "scheduler", "agent_runner")
GROUP = "activity"
_CLASS = set(FAILURE_CLASSES)
_CODE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_HASH = re.compile(r"^sha256:[0-9a-f]{64}$")
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_IDENT = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_ROUTE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_FORBIDDEN = {"content", "text", "title", "body", "message", "preview", "statement", "transcript", "summary", "arguments", "result"}

WHY_SENTENCE = {
    "policy_denied": "Policy denied that action.",
    "needs_confirmation": "That action needs your confirmation.",
    "tool_unavailable": "That tool is unavailable.",
    "timeout": "That call timed out.",
    "rate_limited": "That call was rate limited.",
    "budget_exhausted": "The budget for that call is exhausted.",
    "provider_error": "The provider returned an error.",
    "verification_failed": "The result could not be verified.",
    "privacy_blocked": "Privacy rules blocked that call.",
    "input_invalid": "The input was not valid.",
    "prompt_injection_suspected": "That call looked like prompt injection.",
    "privilege_forbidden": "That privilege is forbidden.",
    "network_unprotected": "The network path is unprotected.",
    "migration_blocked": "A migration check blocked that call.",
    "storage_pressure": "Storage pressure blocked that call.",
    "authorship_boundary": "The authorship boundary blocked that call.",
    "context_insufficient": "There is not enough context for that call.",
    "unknown": "That call failed.",
    "kill_switch_on": "Kill switch on.",
}

FIX_CODE = {
    "POLICY_DENIED": "review_policy",
    "NEEDS_CONFIRMATION": "confirm_or_dismiss",
    "TOOL_UNAVAILABLE": "check_tool",
    "TIMEOUT": "move_later",
    "RATE_LIMITED": "lower_rate",
    "BUDGET_EXHAUSTED": "raise_budget_with_owner",
    "PROVIDER_ERROR": "retry_provider",
    "VERIFICATION_FAILED": "check_source",
    "PRIVACY_BLOCKED": "keep_local",
    "INPUT_INVALID": "fix_input",
    "PROMPT_INJECTION_SUSPECTED": "drop_untrusted",
    "PRIVILEGE_FORBIDDEN": "stay_in_tier",
    "NETWORK_UNPROTECTED": "use_protected_path",
    "MIGRATION_BLOCKED": "review_migration",
    "STORAGE_PRESSURE": "review_storage",
    "AUTHORSHIP_BOUNDARY": "leave_the_lane",
    "CONTEXT_INSUFFICIENT": "ask_owner",
    "UNKNOWN": "review_unknown",
}

_ACTOR = {
    "lar": "lar",
    "user": "owner",
    "owner": "owner",
    "scheduler": "scheduler",
    "agent_runner": "agent_runner",
    "system": "lar",
    "device": "owner",
}


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock_value(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def sentence_for(code: str | None) -> str:
    if not code:
        return ""
    return WHY_SENTENCE.get(code, WHY_SENTENCE["unknown"])


def _code(value: Any) -> str | None:
    if isinstance(value, str) and _CODE.fullmatch(value):
        return value
    return None


def _class(value: Any) -> str:
    if isinstance(value, str) and value in _CLASS:
        return value
    return "UNKNOWN"


def _blanked(data: dict[str, Any], paths: list[Any]) -> dict[str, Any]:
    hidden = {path for path in paths if isinstance(path, str)}
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key in _FORBIDDEN or key in hidden:
            continue
        cleaned[key] = value
    return cleaned


def owner_view(row: dict[str, Any], *, force_sentence_display: bool = False) -> dict[str, Any]:
    confidence = row.get("confidence")
    if force_sentence_display and isinstance(confidence, dict):
        confidence = force_sentence(confidence)
    return {
        "activity_id": row["activity_id"],
        "ns": row["ns"],
        "time": row["time"],
        "run_id": row.get("run_id"),
        "actor": row.get("actor"),
        "action": row.get("action"),
        "target": row.get("target"),
        "side_effect_class": row.get("side_effect_class"),
        "outcome": row.get("outcome"),
        "failure_class": row.get("failure_class"),
        "retryable": row.get("retryable"),
        "why": sentence_for(row.get("why")),
        "cost_eur": row.get("cost_eur"),
        "route": row.get("route"),
        "confidence": confidence,
        "undo": row.get("undo") or {"available": False},
    }


def struggle_digest(rows: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """Top failure classes by count, then cost. One fix code each. No person text."""
    totals: dict[str, dict[str, float]] = {}
    for row in rows:
        name = row.get("failure_class")
        if name not in _CLASS:
            continue
        bucket = totals.setdefault(name, {"count": 0, "cost_eur": 0.0})
        bucket["count"] += 1
        cost = row.get("cost_eur")
        if isinstance(cost, (int, float)):
            bucket["cost_eur"] += float(cost)
    ordered = sorted(totals.items(), key=lambda item: (-item[1]["count"], -item[1]["cost_eur"], item[0]))
    return [
        {
            "failure_class": name,
            "count": int(stats["count"]),
            "cost_eur": stats["cost_eur"],
            "fix_code": FIX_CODE[name],
        }
        for name, stats in ordered[:limit]
    ]


class ActivityLog:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.clock = clock
        self.publish = publish
        self.rows: dict[str, dict[str, Any]] = {}
        self.by_call: dict[tuple[str, str], str] = {}
        self.by_proposal: dict[tuple[str, str], str] = {}
        self.seen: set[str] = set()
        self.audit: list[dict[str, Any]] = []

    def now(self) -> str:
        return _stamp(_clock_value(self.clock))

    def apply(self, envelope: dict[str, Any]) -> dict[str, Any] | None:
        if not envelope.get("namespace"):
            raise ValueError("namespace required")
        event_id = str(envelope.get("id") or "")
        if event_id and event_id in self.seen:
            stored = self._by_event(event_id)
            return owner_view(stored) if stored and stored.get("outcome") else None
        if event_id:
            self.seen.add(event_id)
        ns = str(envelope["namespace"])
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        paths = (envelope.get("privacy") or {}).get("redact_paths") or []
        data = _blanked(data, paths if isinstance(paths, list) else [])
        event_type = str(envelope.get("type") or "")
        row = self._touch(ns, envelope, data, event_id)
        if row is None:
            return None
        self._apply_type(row, event_type, data, envelope)
        self._scrub(row, paths if isinstance(paths, list) else [])
        if not row.get("outcome"):
            return None
        self._audit(row, envelope)
        return owner_view(row)

    def query(
        self,
        ns: str,
        *,
        outcome: str | None = None,
        failure_class: str | None = None,
        since: str | None = None,
        force_sentence_display: bool = False,
    ) -> list[dict[str, Any]]:
        if not ns:
            raise ValueError("namespace required")
        found = [row for row in self.rows.values() if row["ns"] == ns and row.get("outcome")]
        if outcome:
            found = [row for row in found if row.get("outcome") == outcome]
        if failure_class:
            found = [row for row in found if row.get("failure_class") == failure_class]
        if since:
            found = [row for row in found if str(row.get("time") or "") > since]
        found.sort(key=lambda row: (row.get("time") or "", row["activity_id"]))
        return [owner_view(row, force_sentence_display=force_sentence_display) for row in found]

    def handle(self, redis: Any, msg_id: str, envelope: dict[str, Any], *, conn: Any = None) -> dict[str, Any] | None:
        """Project one stream message. XACK only after the row is stored."""
        from lar_bus import STREAM

        view = self.apply(envelope)
        if conn is not None:
            event_id = str(envelope.get("id") or "")
            for row in self.rows.values():
                if event_id and row.get("event_id") == event_id:
                    self.persist(conn, row)
                    break
        redis.xack(STREAM, GROUP, msg_id)
        return view

    def persist(self, conn: Any, row: dict[str, Any]) -> None:
        payload_confidence = json.dumps(row.get("confidence"), separators=(",", ":"), sort_keys=True) if row.get("confidence") else None
        payload_undo = json.dumps(row.get("undo") or {"available": False}, separators=(",", ":"), sort_keys=True)
        with conn.transaction():
            _assume(conn, row["ns"])
            conn.execute(
                """
                INSERT INTO lar.activity (
                  activity_id, ns, time, run_id, actor, action, target, side_effect_class,
                  outcome, failure_class, retryable, why, cost_eur, route, confidence, undo,
                  call_id, event_id
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                  %s, %s
                )
                ON CONFLICT (activity_id) DO UPDATE SET
                  outcome = EXCLUDED.outcome,
                  failure_class = EXCLUDED.failure_class,
                  retryable = EXCLUDED.retryable,
                  why = EXCLUDED.why,
                  cost_eur = EXCLUDED.cost_eur,
                  route = EXCLUDED.route,
                  confidence = EXCLUDED.confidence,
                  undo = EXCLUDED.undo,
                  event_id = EXCLUDED.event_id,
                  time = EXCLUDED.time
                """,
                (
                    row["activity_id"],
                    row["ns"],
                    row["time"],
                    row.get("run_id"),
                    row.get("actor"),
                    row.get("action"),
                    row.get("target"),
                    row.get("side_effect_class"),
                    row.get("outcome"),
                    row.get("failure_class"),
                    row.get("retryable"),
                    row.get("why"),
                    row.get("cost_eur"),
                    row.get("route"),
                    payload_confidence,
                    payload_undo,
                    row.get("call_id"),
                    row.get("event_id"),
                ),
            )

    def _by_event(self, event_id: str) -> dict[str, Any] | None:
        for row in self.rows.values():
            if row.get("event_id") == event_id:
                return row
        return None

    def _touch(self, ns: str, envelope: dict[str, Any], data: dict[str, Any], event_id: str) -> dict[str, Any] | None:
        call_id = data.get("call_id") if _ULID.fullmatch(str(data.get("call_id") or "")) else None
        proposal_id = data.get("proposal_id") if _ULID.fullmatch(str(data.get("proposal_id") or "")) else None
        correlation = envelope.get("correlation") if isinstance(envelope.get("correlation"), dict) else {}
        if call_id is None and _ULID.fullmatch(str(correlation.get("call_id") or "")):
            call_id = str(correlation["call_id"])
        activity_id = None
        if call_id and (ns, call_id) in self.by_call:
            activity_id = self.by_call[(ns, call_id)]
        elif proposal_id and (ns, proposal_id) in self.by_proposal:
            activity_id = self.by_proposal[(ns, proposal_id)]
        if activity_id is None:
            if not self._opens(str(envelope.get("type") or ""), data):
                return None
            activity_id = _ulid()
            run_id = correlation.get("run_id") if _ULID.fullmatch(str(correlation.get("run_id") or "")) else None
            self.rows[activity_id] = {
                "activity_id": activity_id,
                "ns": ns,
                "time": str(envelope.get("time") or self.now()),
                "run_id": run_id,
                "actor": _ACTOR.get(str((envelope.get("actor") or {}).get("kind") or "")),
                "action": None,
                "target": None,
                "side_effect_class": None,
                "outcome": None,
                "failure_class": None,
                "retryable": None,
                "why": None,
                "cost_eur": None,
                "route": None,
                "confidence": None,
                "undo": {"available": False},
                "call_id": call_id,
                "event_id": event_id or None,
            }
        row = self.rows[activity_id]
        if call_id:
            row["call_id"] = call_id
            self.by_call[(ns, call_id)] = activity_id
        if proposal_id:
            self.by_proposal[(ns, proposal_id)] = activity_id
        row["event_id"] = event_id or row.get("event_id")
        row["time"] = str(envelope.get("time") or row.get("time") or self.now())
        budget = envelope.get("budget") if isinstance(envelope.get("budget"), dict) else {}
        if isinstance(budget.get("cost_eur"), (int, float)):
            row["cost_eur"] = float(budget["cost_eur"])
        if _ROUTE.fullmatch(str(budget.get("route") or "")):
            row["route"] = str(budget["route"])
        trust = accept(envelope.get("trust"))
        if trust is not None:
            row["confidence"] = trust
        return row

    def _opens(self, event_type: str, data: dict[str, Any]) -> bool:
        if event_type.startswith("lar.agent.tool.call.") or event_type.startswith("lar.agent.proposal."):
            return True
        if event_type in {"lar.agent.delegation.executed", "lar.agent.delegation.clawed_back"}:
            return True
        if event_type == "lar.trust.confidence.signalled" and (data.get("call_id") or True):
            return bool(data.get("call_id"))
        return False

    def _apply_type(self, row: dict[str, Any], event_type: str, data: dict[str, Any], envelope: dict[str, Any]) -> None:
        tool = _code(data.get("tool"))
        if tool and "action" not in self._hidden(envelope):
            row["action"] = tool
        side = data.get("side_effect")
        if side in SIDE_EFFECTS:
            row["side_effect_class"] = side
        target = data.get("target")
        if isinstance(target, str) and (_IDENT.fullmatch(target) or _HASH.fullmatch(target)):
            row["target"] = target
        elif _HASH.fullmatch(str(data.get("arguments_hash") or "")):
            row["target"] = str(data["arguments_hash"])
        external = row.get("side_effect_class") == "commit"
        if event_type == "lar.agent.tool.call.decided":
            decision = data.get("decision")
            if decision == "deny":
                self._fail(row, "POLICY_DENIED", False, "policy_denied")
            elif decision in {"allow_as_proposal", "require_confirmation"}:
                self._outcome(row, "proposed", "needs_confirmation")
                proposal = data.get("proposal_id")
                if _ULID.fullmatch(str(proposal or "")):
                    row["undo"] = {"available": True, "proposal_id": proposal}
                    self.by_proposal[(row["ns"], str(proposal))] = row["activity_id"]
        elif event_type == "lar.agent.tool.call.failed":
            failure = _class(data.get("failure_class"))
            code = _code(data.get("code")) or failure.lower()
            why = "kill_switch_on" if code == "execution_kill_switch_active" else failure.lower()
            retryable = data.get("retryable")
            self._fail(row, failure, bool(retryable) if isinstance(retryable, bool) else False, why)
        elif event_type == "lar.agent.tool.call.completed":
            verification = data.get("verification") if isinstance(data.get("verification"), dict) else {}
            verified = verification.get("verified")
            if verified is False:
                self._fail(row, "VERIFICATION_FAILED", False, "verification_failed")
            else:
                row["outcome"] = "succeeded"
                if row.get("failure_class") is None:
                    row["why"] = None
            if row.get("confidence") is None and isinstance(verified, bool):
                from confidence import tool_verified_signal

                row["confidence"] = tool_verified_signal(verified, external=external)
        elif event_type == "lar.agent.tool.call.cancelled":
            row["outcome"] = "cancelled"
            why = "timeout" if data.get("by") == "timeout" else None
            row["why"] = why
            if data.get("by") == "timeout":
                row["failure_class"] = "TIMEOUT"
                row["retryable"] = True
        elif event_type == "lar.agent.proposal.created":
            self._outcome(row, "proposed", "needs_confirmation")
            proposal = data.get("proposal_id")
            if _ULID.fullmatch(str(proposal or "")):
                row["undo"] = {"available": True, "proposal_id": proposal}
        elif event_type == "lar.agent.proposal.confirmed":
            row["outcome"] = "confirmed"
            row["undo"] = {"available": False}
        elif event_type == "lar.agent.proposal.rejected":
            row["outcome"] = "rejected"
            row["undo"] = {"available": False}
        elif event_type == "lar.agent.proposal.expired":
            row["outcome"] = "skipped"
        elif event_type == "lar.agent.proposal.executed":
            if row.get("outcome") != "failed":
                row["outcome"] = "succeeded"
        elif event_type == "lar.agent.delegation.executed":
            row["outcome"] = "succeeded"
            row["side_effect_class"] = "commit"
            row["actor"] = row.get("actor") or "lar"
            tool = _code(data.get("tool"))
            if tool:
                row["action"] = tool
            row["undo"] = {"available": True}
        elif event_type == "lar.agent.delegation.clawed_back":
            if row.get("outcome") is None:
                row["outcome"] = "succeeded"
            row["undo"] = {"available": False}
        elif event_type == "lar.trust.confidence.signalled":
            report = accept(envelope.get("trust"))
            if report is not None:
                if external and report["show"] != "sentence":
                    report = dict(report)
                    report["show"] = "sentence" if external else report["show"]
                row["confidence"] = report
                if report["abstain"] and row.get("outcome") is None:
                    self._outcome(row, "proposed", "context_insufficient")
                    row["failure_class"] = "CONTEXT_INSUFFICIENT"

    def _fail(self, row: dict[str, Any], failure: str, retryable: bool, why: str) -> None:
        row["outcome"] = "failed"
        row["failure_class"] = failure if failure in _CLASS else "UNKNOWN"
        row["retryable"] = retryable
        row["why"] = why if why in WHY_SENTENCE else failure.lower()

    def _outcome(self, row: dict[str, Any], outcome: str, why: str) -> None:
        row["outcome"] = outcome
        row["why"] = why if why in WHY_SENTENCE else "unknown"
        if outcome == "proposed" and row.get("failure_class") is None:
            row["failure_class"] = "NEEDS_CONFIRMATION"

    def _hidden(self, envelope: dict[str, Any]) -> set[str]:
        paths = (envelope.get("privacy") or {}).get("redact_paths") or []
        return {path for path in paths if isinstance(path, str)}

    def _scrub(self, row: dict[str, Any], paths: list[Any]) -> None:
        hidden = {path for path in paths if isinstance(path, str)}
        for key in ("action", "target", "route", "run_id"):
            if key in hidden:
                row[key] = None
        for word in _FORBIDDEN:
            if word in row:
                row.pop(word, None)

    def _audit(self, row: dict[str, Any], envelope: dict[str, Any]) -> None:
        from lar_bus import new_envelope

        event = new_envelope(
            type="lar.ui.thread.appended",
            source="lar://core/activity",
            namespace=row["ns"],
            actor={"kind": "system", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted", "tags": []},
            data={},
            subject=row["activity_id"],
        )
        event["ui"] = {"render": "log_only", "priority": "low"}
        self.audit.append(event)
        if self.publish is not None:
            self.publish(event)


def _assume(conn: Any, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def query_postgres(
    conn: Any,
    ns: str,
    *,
    outcome: str | None = None,
    failure_class: str | None = None,
    since: str | None = None,
    force_sentence_display: bool = False,
) -> list[dict[str, Any]]:
    if not ns:
        raise ValueError("namespace required")
    clauses = ["ns = %s", "outcome IS NOT NULL"]
    args: list[Any] = [ns]
    if outcome:
        clauses.append("outcome = %s")
        args.append(outcome)
    if failure_class:
        clauses.append("failure_class = %s")
        args.append(failure_class)
    if since:
        clauses.append("time > %s")
        args.append(since)
    sql = (
        "SELECT activity_id, ns, time, run_id, actor, action, target, side_effect_class, "
        "outcome, failure_class, retryable, why, cost_eur, route, confidence, undo "
        "FROM lar.activity WHERE " + " AND ".join(clauses) + " ORDER BY time, activity_id"
    )
    with conn.transaction():
        _assume(conn, ns)
        fetched = conn.execute(sql, args).fetchall()
    views = []
    for item in fetched:
        confidence = item[14]
        undo = item[15]
        if isinstance(confidence, str):
            confidence = json.loads(confidence)
        if isinstance(undo, str):
            undo = json.loads(undo)
        stamp = item[2]
        if hasattr(stamp, "strftime"):
            stamp = _stamp(stamp)
        views.append(owner_view({
            "activity_id": item[0],
            "ns": item[1],
            "time": stamp,
            "run_id": item[3],
            "actor": item[4],
            "action": item[5],
            "target": item[6],
            "side_effect_class": item[7],
            "outcome": item[8],
            "failure_class": item[9],
            "retryable": item[10],
            "why": item[11],
            "cost_eur": item[12],
            "route": item[13],
            "confidence": confidence,
            "undo": undo,
        }, force_sentence_display=force_sentence_display))
    return views
