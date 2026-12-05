"""Lar event bus publish path.

Floor alerts stay off this bus. id and time are chosen by the caller
(new_envelope) and publish never regenerates them. The human gate for the
bus is the activity log (item 23): events are the audit record, and act
never confirms a proposal.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema
import psycopg
from jsonschema import Draft202012Validator
from jsonschema.validators import RefResolver
from ulid import ULID

STREAM = "lar:events:v1"
GROUPS = ("ui", "activity", "trust", "proactive", "memory")
RETENTION_MS = 7 * 24 * 60 * 60 * 1000
_SCHEMA_CACHE: dict[str, Any] | None = None


class BusError(ValueError):
    pass


def new_envelope(
    *,
    type: str,
    source: str,
    namespace: str,
    actor: dict[str, Any],
    privacy: dict[str, Any],
    data: dict[str, Any],
    **optional: Any,
) -> dict[str, Any]:
    if not namespace:
        raise BusError("namespace required")
    envelope: dict[str, Any] = {
        "specversion": "lar.1",
        "id": str(ULID()),
        "type": type,
        "source": source,
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "namespace": namespace,
        "actor": actor,
        "privacy": privacy,
        "data": data,
    }
    for key, value in optional.items():
        if value is not None:
            envelope[key] = value
    return envelope


def _repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/schemas/envelope.json").is_file():
            return parent
    raise BusError("envelope schema not found")


def schema_dir() -> Path:
    env = os.environ.get("LAR_SCHEMA_DIR")
    if env:
        return Path(env)
    return _repo_root() / "personal-assistant/lar/schemas"


def _store() -> dict[str, Any]:
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is not None:
        return _SCHEMA_CACHE
    store: dict[str, Any] = {}
    root = schema_dir()
    for path in root.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "$id" in data:
            store[data["$id"]] = data
    _SCHEMA_CACHE = store
    return store


def _validator(schema: dict[str, Any]) -> Draft202012Validator:
    store = _store()
    resolver = RefResolver.from_schema(schema, store=store)
    return Draft202012Validator(schema, resolver=resolver)


def validate_envelope(envelope: dict[str, Any]) -> None:
    if not isinstance(envelope, dict):
        raise BusError("envelope must be an object")
    if not envelope.get("namespace"):
        raise BusError("namespace required")
    event_type = str(envelope.get("type") or "")
    source = str(envelope.get("source") or "")
    if event_type.startswith("lar.floor.") or source.startswith("floor:"):
        raise BusError("floor alerts stay off the bus")
    store = _store()
    envelope_schema = store.get("lar://schemas/envelope/1")
    if envelope_schema is None:
        raise BusError("envelope schema missing")
    try:
        _validator(envelope_schema).validate(envelope)
    except jsonschema.ValidationError as exc:
        raise BusError(f"envelope rejected: {exc.message}") from exc
    data_schema = store.get(f"lar://schemas/events/{event_type}/1")
    if data_schema is not None:
        try:
            _validator(data_schema).validate(envelope.get("data"))
        except jsonschema.ValidationError as exc:
            raise BusError(f"event data rejected: {exc.message}") from exc


def database_url() -> str:
    return os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""


def _connect() -> psycopg.Connection:
    url = database_url()
    if not url:
        raise BusError("LAR_DATABASE_URL is not set")
    return psycopg.connect(url)


def _json_obj(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _assume(conn: psycopg.Connection, role: str, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    if row:
        conn.execute(f"SET LOCAL ROLE {role}")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def publish(envelope: dict[str, Any], *, conn: psycopg.Connection | None = None) -> dict[str, Any]:
    """Insert once. A retry with the same idempotency key returns the stored id."""
    validate_envelope(envelope)
    own = conn is None
    connection = conn or _connect()
    namespace = envelope["namespace"]
    dedupe_key = envelope.get("idempotency_key") or envelope["id"]
    try:
        with connection.transaction():
            _assume(connection, "lar_app", namespace)
            inserted = connection.execute(
                """
                INSERT INTO lar.event_dedupe (ns, source, dedupe_key, event_id, event_time)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (ns, source, dedupe_key) DO NOTHING
                RETURNING event_id
                """,
                (namespace, envelope["source"], dedupe_key, envelope["id"], envelope["time"]),
            ).fetchone()
            if inserted is None:
                existing = connection.execute(
                    """
                    SELECT event_id FROM lar.event_dedupe
                    WHERE ns = %s AND source = %s AND dedupe_key = %s
                    """,
                    (namespace, envelope["source"], dedupe_key),
                ).fetchone()
                stored_id = existing[0]
                stored = connection.execute(
                    "SELECT envelope FROM lar.events WHERE id = %s",
                    (stored_id,),
                ).fetchone()
                return {
                    "event_id": stored_id,
                    "inserted": False,
                    "envelope": _json_obj(stored[0]) if stored else None,
                }
            correlation = envelope.get("correlation") or {}
            privacy = envelope["privacy"]
            connection.execute(
                """
                INSERT INTO lar.events (
                  id, type, source, subject, time, ns, run_id, seq, idempotency_key,
                  privacy_class, sensitivity, envelope
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb
                )
                """,
                (
                    envelope["id"],
                    envelope["type"],
                    envelope["source"],
                    envelope.get("subject"),
                    envelope["time"],
                    namespace,
                    correlation.get("run_id"),
                    envelope.get("seq"),
                    envelope.get("idempotency_key"),
                    privacy["class"],
                    privacy.get("sensitivity", "personal"),
                    json.dumps(envelope, separators=(",", ":"), sort_keys=True),
                ),
            )
            connection.execute("NOTIFY lar_events")
        return {"event_id": envelope["id"], "inserted": True, "envelope": envelope}
    finally:
        if own:
            connection.close()


def ensure_groups(client: Any) -> None:
    from redis.exceptions import ResponseError

    for group in GROUPS:
        try:
            client.xgroup_create(STREAM, group, id="0", mkstream=True)
        except ResponseError as exc:
            text = str(exc)
            if "BUSYGROUP" not in text and "exists" not in text.lower():
                raise


def _minid() -> str:
    return f"{int(time.time() * 1000) - RETENTION_MS}-0"


def relay_once(conn: psycopg.Connection, client: Any) -> int:
    """Move unpublished outbox rows onto the stream exactly once."""
    published = 0
    with conn.transaction():
        _assume(conn, "lar_relay", "")
        rows = conn.execute(
            """
            SELECT id, time, envelope
            FROM lar.events
            WHERE published_at IS NULL
            ORDER BY time
            LIMIT 500
            FOR UPDATE SKIP LOCKED
            """
        ).fetchall()
        for event_id, event_time, envelope in rows:
            envelope = _json_obj(envelope)
            payload = json.dumps(envelope, separators=(",", ":"), sort_keys=True)
            client.xadd(
                STREAM,
                {"id": event_id, "env": payload},
                minid=_minid(),
                approximate=True,
            )
            conn.execute(
                "UPDATE lar.events SET published_at = now() WHERE id = %s AND time = %s",
                (event_id, event_time),
            )
            published += 1
    return published


def default_partition_rows(conn: psycopg.Connection) -> int:
    with conn.transaction():
        _assume(conn, "lar_relay", "")
        row = conn.execute("SELECT lar.ensure_partitions()").fetchone()
        _ = row
        count = conn.execute(
            """
            SELECT count(*)
            FROM lar.events
            WHERE tableoid = 'lar.events_default'::regclass
            """
        ).fetchone()
    return int(count[0]) if count else 0


def partition_alert_envelope(rows: int) -> dict[str, Any]:
    return new_envelope(
        type="lar.ops.partition.default_rows",
        source="lar://core/relay",
        namespace="system:ops",
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"table": "lar.events", "rows": int(rows)},
    )


def relay_loop(stop: Any | None = None, poll_s: float = 1.0) -> None:
    """LISTEN plus a one-second poll. stop is an optional threading.Event."""
    import redis

    client = redis.Redis.from_url(os.environ.get("LAR_BUS_URL", "redis://lar_bus:6379/0"))
    ensure_groups(client)
    next_partition = 0.0
    conn = _connect()
    try:
        conn.execute("LISTEN lar_events")
        conn.commit()
        while stop is None or not stop.is_set():
            now = time.monotonic()
            if now >= next_partition:
                count = default_partition_rows(conn)
                if count:
                    publish(partition_alert_envelope(count))
                next_partition = now + 6 * 60 * 60
            relay_once(conn, client)
            try:
                for _note in conn.notifies(timeout=poll_s, stop_after=1):
                    break
            except TypeError:
                time.sleep(poll_s)
    finally:
        conn.close()
