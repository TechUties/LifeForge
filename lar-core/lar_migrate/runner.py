from __future__ import annotations

import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import psycopg

from . import config
from .contract_tests import run_contract_tests
from .discovery import Migration, discover_migrations, resolve_order
from .manifest import MigrationManifest

ADVISORY_KEY = "lar_migrate"


@dataclass
class AppliedRow:
    id: str
    checksum: str
    status: str


class MigrationError(RuntimeError):
    pass


def connect() -> psycopg.Connection:
    return psycopg.connect(config.database_url(), autocommit=False)


@contextmanager
def advisory_lock(conn: psycopg.Connection) -> Iterator[None]:
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (ADVISORY_KEY,))
        row = cur.fetchone()
        if not row or not row[0]:
            raise MigrationError("could not acquire pg_advisory_lock(lar_migrate)")
    try:
        yield
    except Exception:
        conn.rollback()
        raise
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (ADVISORY_KEY,))


def ledger_exists(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
              SELECT 1
              FROM information_schema.tables
              WHERE table_schema = 'lar' AND table_name = 'schema_migrations'
            )
            """
        )
        row = cur.fetchone()
    return bool(row and row[0])


def fetch_applied(conn: psycopg.Connection) -> dict[str, AppliedRow]:
    if not ledger_exists(conn):
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (id) id, checksum, status
            FROM lar.schema_migrations
            ORDER BY id, applied_at DESC
            """
        )
        rows = cur.fetchall()
    out: dict[str, AppliedRow] = {}
    for mid, checksum, status in rows:
        if status == "applied":
            out[mid] = AppliedRow(id=mid, checksum=checksum, status=status)
    return out


def run_checks(conn: psycopg.Connection, queries: tuple[str, ...]) -> None:
    for query in queries:
        with conn.cursor() as cur:
            cur.execute(query)
            if cur.description is None:
                raise MigrationError(f"check must be a SELECT: {query!r}")
            rows = cur.fetchall()
        if rows:
            raise MigrationError(f"check failed ({len(rows)} rows): {query}")


def execute_sql(conn: psycopg.Connection, path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql)


def execute_python_up(conn: psycopg.Connection, path: Path) -> None:
    namespace: dict[str, Any] = {}
    code = path.read_text(encoding="utf-8")
    exec(compile(code, str(path), "exec"), namespace)  # noqa: S102
    up = namespace.get("up")
    if not callable(up):
        raise MigrationError(f"{path}: missing up()")
    up(conn)


def execute_python_down(conn: psycopg.Connection, path: Path) -> None:
    namespace: dict[str, Any] = {}
    code = path.read_text(encoding="utf-8")
    exec(compile(code, str(path), "exec"), namespace)  # noqa: S102
    down = namespace.get("down")
    if not callable(down):
        raise MigrationError(f"{path}: missing down()")
    down(conn)


def record_migration(
    conn: psycopg.Connection,
    mig: Migration,
    direction: str,
    status: str,
    duration_ms: int,
    snapshot_test_id: str | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO lar.schema_migrations
              (id, version, domain, checksum, direction, status, snapshot_test_id, applied_by, duration_ms)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
              version = EXCLUDED.version,
              domain = EXCLUDED.domain,
              checksum = EXCLUDED.checksum,
              direction = EXCLUDED.direction,
              status = EXCLUDED.status,
              snapshot_test_id = EXCLUDED.snapshot_test_id,
              applied_at = now(),
              applied_by = EXCLUDED.applied_by,
              duration_ms = EXCLUDED.duration_ms
            """,
            (
                mig.id,
                mig.manifest.version,
                mig.manifest.domain,
                mig.checksum,
                direction,
                status,
                snapshot_test_id,
                config.applied_by(),
                duration_ms,
            ),
        )


def pending_migrations(migrations: list[Migration], applied: dict[str, AppliedRow]) -> list[Migration]:
    pending: list[Migration] = []
    for mig in migrations:
        row = applied.get(mig.id)
        if row is None:
            pending.append(mig)
        elif row.checksum != mig.checksum:
            raise MigrationError(f"{mig.id}: checksum mismatch (applied {row.checksum}, want {mig.checksum})")
    return pending


def latest_snapshot_tests() -> list[dict[str, Any]]:
    tests_dir = config.lar_tests_dir()
    if not tests_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(tests_dir.glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return out


def snapshot_test_covers(checksums: set[str], within_hours: int = 24) -> str | None:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=within_hours)
    for record in reversed(latest_snapshot_tests()):
        if not record.get("ok"):
            continue
        finished = record.get("finished_at")
        if not finished:
            continue
        try:
            when = datetime.fromisoformat(finished.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when < cutoff:
            continue
        tested = set(record.get("checksums") or [])
        if checksums.issubset(tested):
            return record.get("id")
    return None


def require_snapshot_test_for_live(pending: list[Migration]) -> str | None:
    if not pending:
        return None
    if not config.live_apply_enabled():
        return None
    needed = {m.checksum for m in pending}
    test_id = snapshot_test_covers(needed)
    if test_id is None:
        raise MigrationError(
            "live apply refused: no passing snapshot-test for pending migration checksums within 24h"
        )
    return test_id


def refuse_destructive(mig: Migration, approval: str | None) -> None:
    if not mig.manifest.destructive:
        return
    if not approval:
        raise MigrationError(f"{mig.id}: destructive migration refused without --approval proposal id")
    raise MigrationError(f"{mig.id}: destructive approval validation unavailable until S2.1 (got {approval!r})")


def apply_one(
    conn: psycopg.Connection,
    mig: Migration,
    direction: str,
    approval: str | None,
    snapshot_test_id: str | None,
) -> None:
    if direction == "up":
        refuse_destructive(mig, approval)
        if mig.manifest.lock != "advisory":
            raise MigrationError(f"{mig.id}: unsupported lock {mig.manifest.lock!r}")
        run_checks(conn, mig.manifest.checks_pre)
        started = time.perf_counter()
        if mig.manifest.kind == "sql":
            execute_sql(conn, mig.up_path)
        else:
            execute_python_up(conn, mig.up_path)
        duration = int((time.perf_counter() - started) * 1000)
        run_checks(conn, mig.manifest.checks_post)
        record_migration(conn, mig, "up", "applied", duration, snapshot_test_id)
        return

    if direction != "down":
        raise MigrationError(f"unsupported direction {direction}")
    if not mig.manifest.reversible:
        raise MigrationError(f"{mig.id}: not reversible")
    started = time.perf_counter()
    # Record while lar.schema_migrations still exists (000_ledger.down drops it).
    if mig.manifest.kind == "sql":
        if mig.down_path is None:
            raise MigrationError(f"{mig.id}: missing down file")
        duration = 0
        record_migration(conn, mig, "down", "rolled_back", duration, snapshot_test_id)
        execute_sql(conn, mig.down_path)
    else:
        duration = 0
        record_migration(conn, mig, "down", "rolled_back", duration, snapshot_test_id)
        execute_python_down(conn, mig.up_path)
    _ = time.perf_counter() - started


def status_report(migrations: list[Migration]) -> list[dict[str, str]]:
    with connect() as conn:
        applied = fetch_applied(conn)
    report: list[dict[str, str]] = []
    for mig in migrations:
        row = applied.get(mig.id)
        if row is None:
            state = "pending"
        elif row.checksum != mig.checksum:
            state = "checksum_mismatch"
        else:
            state = "applied"
        report.append({"id": mig.id, "checksum": mig.checksum, "status": state})
    return report


def plan_report(migrations: list[Migration]) -> list[Migration]:
    ordered = resolve_order(migrations)
    with connect() as conn:
        applied = fetch_applied(conn)
    return [m for m in ordered if m.id not in applied]


def verify(migrations: list[Migration]) -> None:
    ordered = resolve_order(migrations)
    with connect() as conn:
        applied = fetch_applied(conn)
    for mig in ordered:
        row = applied.get(mig.id)
        if row and row.checksum != mig.checksum:
            raise MigrationError(f"{mig.id}: checksum mismatch with applied ledger")
    pending = pending_migrations(ordered, applied)
    if pending and config.live_apply_enabled():
        needed = {m.checksum for m in pending}
        if snapshot_test_covers(needed) is None:
            raise MigrationError("pending migrations without passing snapshot-test")


def up(migrations: list[Migration], to_id: str | None, approval: str | None, *, test_mode: bool = False) -> None:
    ordered = resolve_order(migrations)
    ids = [m.id for m in ordered]
    if to_id and to_id not in ids:
        raise MigrationError(f"unknown migration {to_id}")
    with connect() as conn:
        applied = fetch_applied(conn)
        to_apply: list[Migration] = []
        for mig in ordered:
            row = applied.get(mig.id)
            if row:
                if row.checksum != mig.checksum:
                    raise MigrationError(f"{mig.id}: checksum mismatch (applied {row.checksum}, want {mig.checksum})")
                continue
            if to_id and ids.index(mig.id) > ids.index(to_id):
                break
            to_apply.append(mig)
        snapshot_id = None
        if not test_mode:
            snapshot_id = require_snapshot_test_for_live(to_apply)
        with advisory_lock(conn):
            for mig in to_apply:
                apply_one(conn, mig, "up", approval, snapshot_id)
                conn.commit()


def down(migrations: list[Migration], to_id: str, approval: str | None) -> None:
    ordered = resolve_order(migrations)
    ids = [m.id for m in ordered]
    if to_id not in ids:
        raise MigrationError(f"unknown migration {to_id}")
    to_index = ids.index(to_id)
    with connect() as conn:
        applied = fetch_applied(conn)
        targets = [
            mig
            for mig in reversed(ordered)
            if mig.id in applied and ids.index(mig.id) >= to_index
        ]
        if not targets:
            raise MigrationError(f"nothing to roll back at or after {to_id}")
        with advisory_lock(conn):
            for mig in targets:
                apply_one(conn, mig, "down", approval, None)
                conn.commit()


def schema_fingerprint(conn: psycopg.Connection) -> str:
    import hashlib
    import json

    parts: list[Any] = []
    with conn.cursor() as cur:
        cur.execute("SELECT EXISTS(SELECT 1 FROM information_schema.schemata WHERE schema_name = 'lar')")
        if not cur.fetchone()[0]:
            return hashlib.sha256(b"{}").hexdigest()
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'lar' AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """
        )
        for (table,) in cur.fetchall():
            cur.execute(
                """
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'lar' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (table,),
            )
            parts.append({"table": table, "columns": cur.fetchall()})
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def table_row_counts(conn: psycopg.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT EXISTS(SELECT 1 FROM information_schema.schemata WHERE schema_name = 'lar')")
        if not cur.fetchone()[0]:
            return counts
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'lar' AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """
        )
        tables = [r[0] for r in cur.fetchall()]
        for table in tables:
            cur.execute(f"SELECT count(*) FROM lar.{table}")  # noqa: S608 - table name from catalog
            counts[table] = int(cur.fetchone()[0])
    return counts

