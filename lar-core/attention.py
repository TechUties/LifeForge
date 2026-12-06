"""S10.5 interruptibility contract.

Why this exists: every surface should agree on one answer to whether the
owner can be interrupted right now. Deep work stays deep, idle time gets the
news at once, and a manual override wins until it expires.

The gate is that override. Every transition is announced on the activity row.
act never sets it. Location is only a context input: being somewhere never
sends, pushes, or opens a tool by itself. Circadian sleep forces the quiet
routing of in-deep-work and is not a fifth state. Events carry state enums,
ids, and timestamps. Reason prose stays on the activity row.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from lar_bus import new_envelope, validate_envelope

STATES = frozenset({"idle", "focused-on-task", "in-deep-work", "awaiting-user"})
SOURCES = frozenset({"manual", "inferred"})
DISPOSITIONS = frozenset({"queue", "interrupt", "bundle", "push"})
FOCUS_FLOOR = 0.75
ACTIVE_WITHIN = timedelta(minutes=2)
THREAD_OVER = timedelta(minutes=5)
IDLE_AFTER = timedelta(minutes=10)
GENERIC_LINE = "Lar needs you"
_CODE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_KIND = re.compile(r"^[a-z0-9_]{1,32}$")
_EVENT_KEYS = frozenset({
    "state",
    "prior_state",
    "source",
    "reason_code",
    "since",
    "notice_id",
    "disposition",
})
_EVENT_FORBIDDEN = frozenset({
    "reason",
    "summary",
    "line",
    "content",
    "text",
    "title",
    "body",
    "message",
    "preview",
    "statement",
    "transcript",
    "lat",
    "lon",
    "latitude",
    "longitude",
    "asleep",
})


class AttentionError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _now(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        value = datetime.now(timezone.utc)
    else:
        value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _moment(value: Any, now: datetime) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=now.tzinfo or timezone.utc)
    return value.astimezone(timezone.utc)


def interrupt_floor(place_kind: str | None) -> float:
    """Read the scheduler floor, then the hospital baseline when place says so."""
    from interrupt import PUSH_AT

    floor = max(FOCUS_FLOOR, float(PUSH_AT))
    if place_kind == "hospital":
        from place import HOSPITAL_THRESHOLD

        floor = max(floor, float(HOSPITAL_THRESHOLD))
    return floor


def _phase_of(when: datetime, signals: dict[str, Any], last_activity: datetime | None) -> str:
    from circadian import phase

    return phase(when, signals.get("circadian_record"), last_activity, tz=signals.get("tz"))


def _band_of(signals: dict[str, Any], when: datetime) -> str | None:
    score = signals.get("focus_score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        from rhythm import band_of

        return band_of(float(score))
    cells = signals.get("rhythm_cells")
    if isinstance(cells, list) and cells:
        from rhythm import feeds_for

        return str(feeds_for(cells, when=when)["attention_band"])
    return None


def _confirmed_kind(ns: str, signals: dict[str, Any], when: datetime, engine: Any) -> str | None:
    """Confirmed place only. An inferred or switched-off place contributes nothing."""
    reader = signals.get("place_engine") or engine
    if reader is not None:
        ctx = reader.context(ns, now=when)
        if ctx.get("time_only") or not ctx.get("place_kind"):
            return None
        return str(ctx["place_kind"])
    if signals.get("place_confirmed") and signals.get("place_kind"):
        return str(signals["place_kind"])
    return None


def _sensitivity(item: dict[str, Any]) -> str:
    kind = str(item.get("sensitivity") or "personal")
    if kind not in {"public", "personal", "sensitive", "secret"}:
        return "personal"
    return kind


def summary_line(item: dict[str, Any]) -> str:
    """One line for the owner queue. Sensitive and secret stay generic."""
    if _sensitivity(item) in {"sensitive", "secret"}:
        return GENERIC_LINE
    raw = item.get("line")
    if isinstance(raw, str):
        text = " ".join(raw.split())
        if text and len(text) <= 160:
            return text
    kind = str(item.get("kind") or "notice")
    if _KIND.fullmatch(kind):
        return "Queued " + kind.replace("_", " ")
    return GENERIC_LINE


def _classified(item: dict[str, Any]) -> dict[str, Any]:
    """Existing Web Push classifier. The free-text line is not the payload."""
    from pwa_push import classify_payload

    sensitivity = _sensitivity(item)
    raw = item.get("line") if isinstance(item.get("line"), str) else ""
    card: dict[str, Any] = {
        "sensitivity": sensitivity,
        "kind": str(item.get("kind") or "notice"),
        "card_id": str(item.get("card_id") or ""),
        "counts": item.get("counts") if isinstance(item.get("counts"), dict) else {},
    }
    if sensitivity in {"sensitive", "secret"} and raw:
        card["body"] = raw
    return classify_payload(card)


def decide(ns: str, now: datetime, signals: dict[str, Any], prev: dict[str, Any] | None, engine: Any = None) -> dict[str, Any]:
    """First matching §12.6 rule wins. Sleep changes routing, not the state name."""
    moment = _moment(now, now) or _now(None)
    active_at = _moment(signals.get("owner_active_at"), moment)
    recent = active_at is not None and timedelta(0) <= (moment - active_at) <= ACTIVE_WITHIN
    thread_since = _moment(signals.get("thread_since"), moment)
    thread_id = signals.get("thread_id")
    long_thread = bool(
        isinstance(thread_id, str)
        and thread_id
        and thread_since is not None
        and (moment - thread_since) > THREAD_OVER
        and active_at is not None
        and timedelta(0) <= (moment - active_at) <= IDLE_AFTER
    )
    place_kind = _confirmed_kind(ns, signals, moment, engine)
    band = _band_of(signals, moment)
    phase_name = _phase_of(moment, signals, active_at)
    quiet = phase_name == "sleep"
    needs = bool(signals.get("needs_you_open")) and recent
    deep = bool(signals.get("calendar_focus")) or bool(signals.get("deep_work_session")) or (
        band == "high_focus" and bool(signals.get("deep_work_job_open"))
    )
    focused = long_thread or (place_kind == "office" and bool(signals.get("active_task")))
    idle = bool(signals.get("session_ended")) or active_at is None or (moment - active_at) >= IDLE_AFTER
    until = _moment(signals.get("calendar_focus_until"), moment) if signals.get("calendar_focus") else None
    if needs:
        state, code, reason = "awaiting-user", "needs_you_open", "needs_you card open"
    elif deep:
        state = "in-deep-work"
        if signals.get("calendar_focus"):
            code, reason = "calendar_focus_block", "calendar focus block"
        elif signals.get("deep_work_session"):
            code, reason = "deep_work_session", "owner-started deep-work session"
        else:
            code, reason = "high_focus_job", "high_focus plus deep-work job"
    elif focused:
        state = "focused-on-task"
        if long_thread:
            code, reason = "thread_over_5m", "one thread over 5 minutes"
        else:
            code, reason = "office_active_task", "office with an active task"
    elif idle:
        state = "idle"
        if signals.get("session_ended"):
            code, reason = "session_ended", "session ended"
        else:
            code, reason = "idle_10m", "no activity for 10 minutes"
    elif prev is not None and prev.get("state") in STATES:
        state = str(prev["state"])
        code = str(prev.get("reason_code") or "idle_10m")
        reason = str(prev.get("reason") or "no activity for 10 minutes")
        until = prev.get("until")
    else:
        state, code, reason = "idle", "idle_10m", "no activity for 10 minutes"
    since = moment
    if prev is not None and prev.get("state") == state and prev.get("source") != "manual" and prev.get("since") is not None:
        since = prev["since"]
    return {
        "ns": ns,
        "state": state,
        "source": "inferred",
        "since": since,
        "until": until,
        "reason_code": code,
        "reason": reason,
        "quiet": quiet,
        "phase": phase_name,
        "place_kind": place_kind,
        "band": band,
    }


def _public(row: dict[str, Any], queue_len: int, *, source: str, active: bool, set_by: str | None, expires_at: datetime | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ns": row["ns"],
        "state": row["state"],
        "source": source,
        "since": _stamp(row["since"]),
        "until": _stamp(row.get("until")),
        "reason_code": row["reason_code"],
        "override": {
            "active": active,
            "set_by": set_by,
            "expires_at": _stamp(expires_at),
        },
        "queue_len": int(queue_len),
    }
    if payload["state"] not in STATES or payload["source"] not in SOURCES:
        raise AttentionError("BAD_STATE", 500)
    if "asleep" in str(payload["state"]):
        raise AttentionError("BAD_STATE", 500)
    return payload


def attach(queue: Any) -> Attention:
    engine = getattr(queue, "_attention", None)
    if engine is None:
        engine = Attention(clock=queue.clock, conn=queue.conn, queue=queue)
    return engine


class Attention:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        conn: Any = None,
        queue: Any = None,
        place_engine: Any = None,
        push: Callable[[str, dict[str, Any]], None] | None = None,
        publish: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.clock = clock
        self.conn = conn if conn is not None else getattr(queue, "conn", None)
        self.place_engine = place_engine
        self.push = push
        self.publish = publish
        self.signals: dict[str, dict[str, Any]] = {}
        self.rows: dict[str, dict[str, Any]] = {}
        self._manual: dict[str, dict[str, Any]] = {}
        self.activity: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.notices: list[dict[str, Any]] = []
        self.pushes: list[dict[str, Any]] = []
        self._tables: dict[str, bool] = {}
        if queue is None:
            from attention_queue import AttentionQueue

            queue = AttentionQueue(clock=clock, conn=self.conn)
        self.queue = queue
        bound = getattr(queue, "_attention", None)
        if bound is not None and bound is not self:
            raise AttentionError("ATTENTION_BOUND", 500)
        queue._attention = self

    def now(self) -> datetime:
        return _now(self.clock)

    def note(self, ns: str, **signals: Any) -> dict[str, Any]:
        if not ns:
            raise AttentionError("NEEDS_IDENTITY", 401)
        self.signals[ns] = dict(signals)
        return self.public_state(ns)

    def active_override(self, ns: str, now: datetime) -> dict[str, Any] | None:
        manual = self._manual.get(ns)
        if not manual:
            return None
        expires = manual.get("expires_at")
        if expires is not None and expires <= now:
            return None
        return manual

    def public_state(self, ns: str) -> dict[str, Any]:
        if not ns:
            raise AttentionError("NEEDS_IDENTITY", 401)
        moment = self.now()
        manual = self.active_override(ns, moment)
        if manual is not None:
            row = {
                "ns": ns,
                "state": manual["state"],
                "since": manual["since"],
                "until": manual.get("expires_at"),
                "reason_code": "manual_override",
            }
            return _public(
                row,
                self._queue_len(ns, moment),
                source="manual",
                active=True,
                set_by=manual.get("set_by"),
                expires_at=manual.get("expires_at"),
            )
        return self.evaluate(ns, moment)

    def inferred_payload(self, ns: str, now: datetime, queue_len: int) -> dict[str, Any]:
        payload = self.evaluate(ns, now)
        payload["queue_len"] = int(queue_len)
        return payload

    def evaluate(self, ns: str, now: datetime | None = None) -> dict[str, Any]:
        moment = now or self.now()
        signals = dict(self.signals.get(ns) or {})
        if self.conn is not None and not signals:
            loaded = self._load_signals(ns)
            if loaded:
                signals = loaded
                self.signals[ns] = loaded
        prev = self.rows.get(ns)
        row = decide(ns, moment, signals, prev, self.place_engine)
        self.rows[ns] = row
        self._announce(ns, prev, row, moment)
        self._release_if_left(ns, prev, row, moment)
        self._save_state(row)
        return _public(row, self._queue_len(ns, moment), source="inferred", active=False, set_by=None, expires_at=None)

    def override(self, ns: str, state: str, ttl_min: int, *, set_by: str) -> dict[str, Any]:
        if not ns:
            raise AttentionError("NEEDS_IDENTITY", 401)
        if state not in STATES:
            raise AttentionError("BAD_STATE", 400)
        if isinstance(ttl_min, bool) or not isinstance(ttl_min, int) or ttl_min < 1 or ttl_min > 10080:
            raise AttentionError("BAD_TTL", 400)
        if not set_by:
            raise AttentionError("NEEDS_IDENTITY", 401)
        moment = self.now()
        expires = moment + timedelta(minutes=ttl_min)
        prev_state = str((self.rows.get(ns) or {}).get("state") or "idle")
        self._manual[ns] = {"state": state, "set_by": set_by, "expires_at": expires, "since": moment}
        kept = dict(self.rows.get(ns) or {})
        kept.update({
            "ns": ns,
            "state": state,
            "source": "manual",
            "since": moment,
            "until": expires,
            "reason_code": "manual_override",
            "reason": "manual override",
        })
        self.rows[ns] = kept
        self._change(ns, prev_state, state, "manual override", "manual_override", moment)
        if self.queue is not None and state != "idle":
            self.queue.set_override(ns, state, set_by=set_by, expires_at=expires)
        self._save_state(kept)
        return self.public_state(ns)

    def interrupt(self, ns: str, item: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise AttentionError("BAD_ITEM", 400)
        public = self.public_state(ns)
        row = self.rows.get(ns) or {}
        manual = public["source"] == "manual"
        route_as = "in-deep-work" if (not manual and row.get("quiet")) else public["state"]
        score = item.get("S")
        score_f = float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else 0.0
        related = bool(item.get("related"))
        task_id = item.get("task_id")
        active_task = (self.signals.get(ns) or {}).get("active_task_id")
        if task_id and active_task and task_id == active_task:
            related = True
        hard = item.get("kind") == "deadline_hard" or item.get("hard_deadline") is True
        floor = interrupt_floor(row.get("place_kind") if not manual else None)
        if route_as == "in-deep-work":
            disposition = "interrupt" if hard else "queue"
        elif route_as == "focused-on-task":
            disposition = "interrupt" if related or score_f >= floor else "queue"
        elif route_as == "awaiting-user":
            disposition = "bundle"
        else:
            disposition = "push"
        line = summary_line(item)
        notice_id = _ulid()
        created = self.now()
        result = {
            "disposition": disposition,
            "notice_id": notice_id,
            "line": line,
            "state": public["state"],
            "quiet": bool(row.get("quiet")) and not manual,
            "floor": floor,
        }
        if disposition in {"queue", "bundle"}:
            self.notices.append({
                "ns": ns,
                "notice_id": notice_id,
                "line": line,
                "sensitivity": _sensitivity(item),
                "disposition": disposition,
                "card_id": str(item.get("card_id") or (self.signals.get(ns) or {}).get("needs_you_card_id") or ""),
                "kind": str(item.get("kind") or ""),
                "created_at": created,
                "released_at": None,
            })
            self._save_notice(self.notices[-1])
            if self.queue is not None:
                held: dict[str, Any] = {"kind": str(item.get("kind") or "notice"), "state": "queued"}
                card_id = str(item.get("card_id") or "")
                if card_id:
                    held["card_id"] = card_id
                self.queue.enqueue(ns, held)
        if disposition in {"interrupt", "push"}:
            payload = _classified(item)
            self.pushes.append({"ns": ns, "payload": payload, "notice_id": notice_id})
            if self.push is not None:
                self.push(ns, payload)
            result["payload"] = payload
        self._routed_event(ns, public["state"], disposition, notice_id, created)
        return result

    def open_lines(self, ns: str) -> dict[str, Any]:
        items = []
        for notice in self.notices:
            if notice["ns"] == ns and notice["released_at"] is None:
                items.append({
                    "notice_id": notice["notice_id"],
                    "line": notice["line"],
                    "created_at": _stamp(notice["created_at"]),
                })
        if self.conn is not None and self._has("lar.attention_notice") and not items:
            items = self._load_lines(ns)
        return {"items": items}

    def routing_quiet(self, ns: str) -> bool:
        row = self.rows.get(ns) or {}
        if row.get("source") == "manual" or self.active_override(ns, self.now()):
            return False
        return bool(row.get("quiet"))

    def _announce(self, ns: str, prev: dict[str, Any] | None, row: dict[str, Any], moment: datetime) -> None:
        if prev is None:
            if row["state"] != "idle" or row["reason_code"] == "session_ended":
                self._change(ns, "idle", row["state"], row["reason"], row["reason_code"], moment)
            if row["quiet"]:
                self._routing(ns, True, row["state"], moment)
            return
        if prev.get("state") != row["state"] or prev.get("source") != row["source"]:
            reason = "override expired" if prev.get("source") == "manual" else row["reason"]
            code = "override_expired" if prev.get("source") == "manual" else row["reason_code"]
            self._change(ns, str(prev.get("state") or "idle"), row["state"], reason, code, moment)
        if bool(prev.get("quiet")) != bool(row.get("quiet")):
            self._routing(ns, bool(row["quiet"]), row["state"], moment)

    def _change(self, ns: str, prev: str, new: str, reason: str, code: str, moment: datetime) -> None:
        sentence = f"attention changed: {prev} → {new} ({reason})"
        self._activity(ns, sentence, code, new, moment)
        self._event(ns, "lar.attn.changed", {
            "state": new,
            "prior_state": prev,
            "source": "manual" if code == "manual_override" else "inferred",
            "reason_code": code,
            "since": _stamp(moment),
        }, new)

    def _routing(self, ns: str, quiet: bool, state: str, moment: datetime) -> None:
        if quiet:
            sentence = "attention routing: quiet (circadian sleep)"
            code = "circadian_sleep"
        else:
            sentence = "attention routing: open"
            code = "circadian_open"
        self._activity(ns, sentence, code, state, moment)
        self._event(ns, "lar.attn.changed", {
            "state": state,
            "prior_state": state,
            "source": "inferred",
            "reason_code": code,
            "since": _stamp(moment),
        }, state)

    def _activity(self, ns: str, sentence: str, code: str, state: str, moment: datetime) -> None:
        row = {
            "activity_id": _ulid(),
            "ns": ns,
            "time": _stamp(moment),
            "actor": "lar",
            "action": "attention.changed",
            "target": state,
            "side_effect_class": "read",
            "outcome": "succeeded",
            "why": code,
            "kind": sentence,
            "sentence": sentence,
        }
        self.activity.append(row)
        self._save_activity(row)

    def _event(self, ns: str, event_type: str, data: dict[str, Any], subject: str) -> None:
        if set(data) - _EVENT_KEYS or _EVENT_FORBIDDEN.intersection(data):
            raise AttentionError("CONTENT_IN_EVENT", 500)
        if data.get("state") not in STATES:
            raise AttentionError("CONTENT_IN_EVENT", 500)
        blob = json.dumps(data, sort_keys=True)
        if "asleep" in blob or "lat" in data or "lon" in data:
            raise AttentionError("CONTENT_IN_EVENT", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://core/attention",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject,
            idempotency_key=_ulid(),
        )
        validate_envelope(envelope)
        self.events.append(envelope)
        if self.publish is not None:
            self.publish(envelope)

    def _routed_event(self, ns: str, state: str, disposition: str, notice_id: str, moment: datetime) -> None:
        if disposition not in DISPOSITIONS:
            raise AttentionError("BAD_ITEM", 500)
        self._event(ns, "lar.attn.routed", {
            "state": state,
            "prior_state": state,
            "source": "inferred",
            "reason_code": "routed",
            "disposition": disposition,
            "notice_id": notice_id,
            "since": _stamp(moment),
        }, notice_id)

    def _release_if_left(self, ns: str, prev: dict[str, Any] | None, row: dict[str, Any], moment: datetime) -> None:
        if prev is None:
            return
        left_deep = prev.get("state") == "in-deep-work" and row["state"] != "in-deep-work"
        left_quiet = bool(prev.get("quiet")) and not bool(row.get("quiet"))
        if left_deep or left_quiet:
            self._release(ns, moment)

    def _release(self, ns: str, moment: datetime) -> None:
        for notice in self.notices:
            if notice["ns"] == ns and notice["released_at"] is None:
                notice["released_at"] = moment
        if self.queue is not None:
            self.queue.release(ns)

    def _queue_len(self, ns: str, now: datetime) -> int:
        if self.queue is None:
            return sum(1 for notice in self.notices if notice["ns"] == ns and notice["released_at"] is None)
        if self.queue.conn is not None:
            return _sql_queue_len(self.queue.conn, ns, now)
        count = 0
        for item in self.queue.items:
            if item["ns"] != ns or item["released_at"] is not None:
                continue
            deliver = item.get("deliver_after")
            if deliver is not None and deliver > now:
                continue
            count += 1
        return count

    def _has(self, table: str) -> bool:
        if self.conn is None:
            return False
        cached = self._tables.get(table)
        if cached is not None:
            return cached
        with self.conn.transaction():
            row = self.conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()
        found = bool(row and row[0])
        self._tables[table] = found
        return found

    def _load_signals(self, ns: str) -> dict[str, Any]:
        if not self._has("lar.attention_signal"):
            return {}
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self.conn.execute(
                """
                SELECT needs_you_open, needs_you_card_id, owner_active_at, thread_id, thread_since,
                       calendar_focus, calendar_focus_until, deep_work_session, focus_score,
                       deep_work_job_open, active_task, active_task_id, session_ended, place_confirmed, place_kind
                FROM lar.attention_signal
                WHERE ns = %s
                """,
                (ns,),
            ).fetchone()
        if row is None:
            return {}
        return {
            "needs_you_open": bool(row[0]),
            "needs_you_card_id": row[1],
            "owner_active_at": row[2],
            "thread_id": row[3],
            "thread_since": row[4],
            "calendar_focus": bool(row[5]),
            "calendar_focus_until": row[6],
            "deep_work_session": bool(row[7]),
            "focus_score": row[8],
            "deep_work_job_open": bool(row[9]),
            "active_task": bool(row[10]),
            "active_task_id": row[11],
            "session_ended": bool(row[12]),
            "place_confirmed": bool(row[13]),
            "place_kind": row[14],
        }

    def _save_state(self, row: dict[str, Any]) -> None:
        if not self._has("lar.attention_state"):
            return
        with self.conn.transaction():
            _assume(self.conn, row["ns"])
            self.conn.execute(
                """
                INSERT INTO lar.attention_state (
                  ns, state, source, since, until, reason, reason_code, quiet_routing, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (ns) DO UPDATE SET
                  state = EXCLUDED.state,
                  source = EXCLUDED.source,
                  since = EXCLUDED.since,
                  until = EXCLUDED.until,
                  reason = EXCLUDED.reason,
                  reason_code = EXCLUDED.reason_code,
                  quiet_routing = EXCLUDED.quiet_routing,
                  updated_at = now()
                """,
                (
                    row["ns"],
                    row["state"],
                    row.get("source") or "inferred",
                    row["since"],
                    row.get("until"),
                    row.get("reason"),
                    row.get("reason_code"),
                    bool(row.get("quiet")),
                ),
            )

    def _save_notice(self, notice: dict[str, Any]) -> None:
        if not self._has("lar.attention_notice"):
            return
        with self.conn.transaction():
            _assume(self.conn, notice["ns"])
            self.conn.execute(
                """
                INSERT INTO lar.attention_notice (
                  ns, notice_id, line, sensitivity, disposition, card_id, kind, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    notice["ns"],
                    notice["notice_id"],
                    notice["line"],
                    notice["sensitivity"],
                    notice["disposition"],
                    notice.get("card_id"),
                    notice.get("kind"),
                    notice["created_at"],
                ),
            )

    def _save_activity(self, row: dict[str, Any]) -> None:
        if not self._has("lar.activity"):
            return
        with self.conn.transaction():
            _assume(self.conn, row["ns"])
            self.conn.execute(
                """
                INSERT INTO lar.activity (
                  activity_id, ns, time, actor, action, target, side_effect_class, outcome, why, kind
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    row["activity_id"],
                    row["ns"],
                    row["time"],
                    row["actor"],
                    row["action"],
                    row["target"],
                    row["side_effect_class"],
                    row["outcome"],
                    row["why"],
                    row["kind"],
                ),
            )

    def _load_lines(self, ns: str) -> list[dict[str, Any]]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self.conn.execute(
                """
                SELECT notice_id, line, created_at
                FROM lar.attention_notice
                WHERE ns = %s AND released_at IS NULL
                ORDER BY created_at
                """,
                (ns,),
            ).fetchall()
        return [
            {"notice_id": item[0], "line": item[1], "created_at": _stamp(item[2])}
            for item in rows
        ]


def _assume(conn: Any, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def _sql_queue_len(conn: Any, ns: str, now: datetime) -> int:
    with conn.transaction():
        _assume(conn, ns)
        queued = conn.execute(
            """
            SELECT count(*)
            FROM lar.attention_queue
            WHERE ns = %s
              AND kind = 'item'
              AND released_at IS NULL
              AND (deliver_after IS NULL OR deliver_after <= %s)
            """,
            (ns, now),
        ).fetchone()
    return int(queued[0] if queued else 0)
