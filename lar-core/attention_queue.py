"""Attention queue. A manual override wins until it expires.

S10.5 replaced the idle stub inside state(). The signature is unchanged.
Inference lives in attention.py. This module still owns enqueue, release,
and the override row.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

STATES = frozenset({"idle", "focused-on-task", "in-deep-work", "awaiting-user"})
FORBIDDEN = frozenset({
    "content",
    "text",
    "title",
    "body",
    "message",
    "preview",
    "statement",
    "transcript",
    "summary",
    "reason",
})


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _now(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_item(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("item")
    found = FORBIDDEN.intersection(item)
    if found:
        raise ValueError("item content")
    return item


class AttentionQueue:
    def __init__(self, *, conn: Any = None, clock: Callable[[], datetime] | None = None) -> None:
        self.conn = conn
        self.clock = clock
        self.items: list[dict[str, Any]] = []
        self.overrides: dict[str, dict[str, Any]] = {}

    def enqueue(self, ns: str, item: dict[str, Any], deliver_after: datetime | None = None) -> str:
        if not ns:
            raise ValueError("namespace required")
        checked = _check_item(item)
        row_id = _ulid()
        created = _now(self.clock)
        if self.conn is not None:
            _insert_item(self.conn, row_id, ns, checked, deliver_after, created)
        else:
            self.items.append({
                "id": row_id,
                "ns": ns,
                "item": checked,
                "deliver_after": deliver_after,
                "released_at": None,
                "created_at": created,
            })
        return row_id

    def release(self, ns: str) -> int:
        if not ns:
            raise ValueError("namespace required")
        if self.conn is not None:
            return _release(self.conn, ns, _now(self.clock))
        count = 0
        now = _now(self.clock)
        for row in self.items:
            if row["ns"] == ns and row["released_at"] is None:
                row["released_at"] = now
                count += 1
        return count

    def set_override(
        self,
        ns: str,
        state: str,
        *,
        set_by: str | None = None,
        expires_at: datetime | None = None,
    ) -> None:
        if not ns:
            raise ValueError("namespace required")
        if state not in STATES or state == "idle":
            raise ValueError("override state")
        created = _now(self.clock)
        if self.conn is not None:
            _set_override(self.conn, ns, state, set_by, expires_at, created)
            return
        self.overrides[ns] = {
            "state": state,
            "set_by": set_by,
            "expires_at": expires_at,
            "since": created,
        }

    def state(self, ns: str) -> dict[str, Any]:
        if not ns:
            raise ValueError("namespace required")
        now = _now(self.clock)
        if self.conn is not None:
            found, queue_len = _state_sql(self.conn, ns, now)
        else:
            found, queue_len = _state_memory(self, ns, now)
        from attention import attach

        engine = attach(self)
        manual = engine.active_override(ns, now)
        if manual is not None:
            payload = _payload(
                ns,
                manual["state"],
                "manual",
                manual["since"],
                manual.get("expires_at"),
                True,
                manual.get("set_by"),
                manual.get("expires_at"),
                queue_len,
            )
            payload["reason_code"] = "manual_override"
            return payload
        if found is not None:
            return found
        return engine.inferred_payload(ns, now, queue_len)


def _payload(
    ns: str,
    state: str,
    source: str,
    since: datetime,
    until: datetime | None,
    active: bool,
    set_by: str | None,
    expires_at: datetime | None,
    queue_len: int,
) -> dict[str, Any]:
    return {
        "ns": ns,
        "state": state,
        "source": source,
        "since": _stamp(since),
        "until": _stamp(until) if until is not None else None,
        "override": {
            "active": active,
            "set_by": set_by,
            "expires_at": _stamp(expires_at) if expires_at is not None else None,
        },
        "queue_len": queue_len,
    }


def _assume(conn: Any, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def _insert_item(conn: Any, row_id: str, ns: str, item: dict[str, Any], deliver_after: datetime | None, created: datetime) -> None:
    import json

    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.attention_queue (id, ns, kind, item, deliver_after, created_at)
            VALUES (%s, %s, 'item', %s::jsonb, %s, %s)
            """,
            (row_id, ns, json.dumps(item, separators=(",", ":"), sort_keys=True), deliver_after, created),
        )


def _release(conn: Any, ns: str, now: datetime) -> int:
    with conn.transaction():
        _assume(conn, ns)
        result = conn.execute(
            """
            UPDATE lar.attention_queue
            SET released_at = %s
            WHERE ns = %s AND kind = 'item' AND released_at IS NULL
            """,
            (now, ns),
        )
        return int(result.rowcount or 0)


def _set_override(
    conn: Any,
    ns: str,
    state: str,
    set_by: str | None,
    expires_at: datetime | None,
    created: datetime,
) -> None:
    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            UPDATE lar.attention_queue
            SET released_at = %s
            WHERE ns = %s AND kind = 'override' AND released_at IS NULL
            """,
            (created, ns),
        )
        conn.execute(
            """
            INSERT INTO lar.attention_queue
              (id, ns, kind, override_state, set_by, expires_at, created_at)
            VALUES (%s, %s, 'override', %s, %s, %s, %s)
            """,
            (_ulid(), ns, state, set_by, expires_at, created),
        )


def _state_memory(queue: AttentionQueue, ns: str, now: datetime) -> tuple[dict[str, Any] | None, int]:
    override = queue.overrides.get(ns)
    queue_len = 0
    for row in queue.items:
        if row["ns"] != ns or row["released_at"] is not None:
            continue
        deliver = row.get("deliver_after")
        if deliver is not None and deliver > now:
            continue
        queue_len += 1
    if override is None:
        return None, queue_len
    expires = override.get("expires_at")
    if expires is not None and expires <= now:
        return None, queue_len
    return _payload(
        ns,
        override["state"],
        "manual",
        override["since"],
        expires,
        True,
        override.get("set_by"),
        expires,
        queue_len,
    ), queue_len


def _state_sql(conn: Any, ns: str, now: datetime) -> tuple[dict[str, Any] | None, int]:
    with conn.transaction():
        _assume(conn, ns)
        override = conn.execute(
            """
            SELECT override_state, set_by, expires_at, created_at
            FROM lar.attention_queue
            WHERE ns = %s AND kind = 'override' AND released_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (ns,),
        ).fetchone()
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
    queue_len = int(queued[0] if queued else 0)
    if override is None:
        return None, queue_len
    state, owner, expires, created = override
    if state not in STATES or (expires is not None and expires <= now):
        return None, queue_len
    return _payload(ns, state, "manual", created, expires, True, owner, expires, queue_len), queue_len
