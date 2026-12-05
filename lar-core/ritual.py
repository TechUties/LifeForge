"""Shutdown and handoff ritual (item 60).

SIGTERM and POST /lar/v1/ops/shutdown stop intake, finish or pause work,
flush the bus, checkpoint the scheduler, and write the handoff note.
Summary text stays in lar.handoff_notes and /data/lar/handoff. Events carry
ids and reason codes only. Commit-class work is not executed. On boot it
returns as a pending proposal.

Boot reads the newest note. A missing or unclean note is reason crash.
A floor freeze skips this ritual; the next boot reconstructs with reason
floor_freeze. The first card is "While I was down".

Pending canary tokens are echoed with canary.echo before the ritual returns.
This module does not install the floor canary daemon.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TITLE = "While I was down"
SCHEMA_ID = "lar://schemas/handoff/1"
SHUTDOWN_REASONS = frozenset({"SIGTERM", "host_shutdown", "update", "oom"})
BOOT_REASONS = frozenset({"floor_freeze", "crash"})
_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_HINT_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_THREAD_KINDS = frozenset({"deep_work", "conversation", "tool_call", "watch_check", "onboarding"})
_FINISH_UNDER_S = 20.0
REASON_LINES = {
    "still_valid": "Still valid.",
    "deadline_passed": "Past its deadline.",
    "stale": "Stale.",
    "superseded": "Superseded.",
    "inputs_changed": "Inputs changed.",
    "commit_class": "Commit-class work returns as a proposal.",
    "finished": "Finished before shutdown.",
    "cancelled": "Cancelled during shutdown.",
}

_EMPTY: dict[str, Any] = {
    "intake_closed": False,
    "leases_closed": False,
    "tracked": [],
    "queued": [],
    "result": None,
    "echoed": False,
    "trace": [],
    "boot": None,
}
_state: dict[str, Any] = dict(_EMPTY)
_state["tracked"] = []
_state["queued"] = []
_state["trace"] = []


def reset() -> None:
    """Open intake and leases and clear queued, tracked, and other ritual state.

    create_app calls this before the scheduler and before any boot so a new
    app does not inherit a closed intake. Tests call it between cases.
    """
    _state.clear()
    _state.update(
        {
            "intake_closed": False,
            "leases_closed": False,
            "tracked": [],
            "queued": [],
            "result": None,
            "echoed": False,
            "trace": [],
            "boot": None,
        }
    )


def leases_open() -> bool:
    return not _state["leases_closed"]


def intake_closed() -> bool:
    return bool(_state["intake_closed"])


def track(thread: dict[str, Any]) -> dict[str, Any]:
    """Register in-flight work the ritual must finish or pause."""
    row = dict(thread)
    if not row.get("thread_id") or not row.get("ns"):
        raise ValueError("thread")
    kind = str(row.get("kind") or "conversation")
    if kind not in _THREAD_KINDS:
        raise ValueError("kind")
    row["kind"] = kind
    row["commit_class"] = bool(row.get("commit_class"))
    _state["tracked"].append(row)
    return row


def hold_turn(ns: str, text: str) -> dict[str, Any] | None:
    """Queue a turn once intake is closed. The sentence is not an event."""
    if not _state["intake_closed"]:
        return None
    _state["queued"].append({"ns": ns, "text": text})
    return {
        "run_id": None,
        "refused": "shutting_down",
        "executed": False,
        "ack_ms": 0,
        "card": None,
        "effect": None,
        "queued": True,
        "message": "shutting down; your message is queued",
    }


def queued_turns() -> list[dict[str, Any]]:
    return list(_state["queued"])


def freeze_marked() -> bool:
    path = os.environ.get("LAR_FLOOR_STATE_FILE")
    if not path:
        directory = os.environ.get("LAR_FLOOR_STATE_DIR", "/var/lib/lar-floor")
        path = str(Path(directory) / "state")
    file = Path(path)
    if not file.is_file():
        return False
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("state="):
            return line.split("=", 1)[1].strip() in {"FROZEN", "FREEZING"}
    return False


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _now(clock: datetime | None = None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    if clock.tzinfo is None:
        return clock.replace(tzinfo=timezone.utc)
    return clock.astimezone(timezone.utc)


def _stamp(moment: datetime) -> str:
    return _now(moment).strftime("%Y-%m-%dT%H:%M:%SZ")


def _repo() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/schemas/handoff.json").is_file():
            return parent
    raise FileNotFoundError("handoff schema")


def _handoff_dir() -> Path:
    return Path(os.environ.get("LAR_HANDOFF_DIR", "/data/lar/handoff"))


def _connect(conn: Any) -> tuple[Any | None, Any | None]:
    if conn is not None:
        return conn, None
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return None, None
    import psycopg

    return psycopg.connect(url, autocommit=True), True


def _has_table(conn: Any, name: str) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'lar' AND table_name = %s
        """,
        (name,),
    ).fetchone()
    return row is not None


def _as_app(conn: Any, ns: str) -> None:
    role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if role:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))


def _namespaces(conn: Any) -> list[str]:
    if conn is None or not _has_table(conn, "namespaces"):
        return []
    rows = conn.execute("SELECT ns FROM lar.namespaces ORDER BY ns").fetchall()
    return [str(row[0]) for row in rows]


def _hint(code: str) -> str:
    text = code if _HINT_RE.fullmatch(code or "") else "paused"
    return text


def _plan_step(thread: dict[str, Any]) -> int:
    if thread.get("plan_step") is not None:
        return int(thread["plan_step"])
    return int(thread.get("rounds") or 0)


def _collect(conn: Any) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for thread in _state["tracked"]:
        found[str(thread["thread_id"])] = dict(thread)
    try:
        import deepwork

        for job_id, job in list(deepwork.JOBS.items()):
            if job.get("status") not in {"drafting", "critiquing"}:
                continue
            current = found.get(str(job_id))
            if current is None:
                found[str(job_id)] = {
                    "thread_id": str(job_id),
                    "job_id": str(job_id),
                    "ns": job.get("ns"),
                    "kind": "deep_work",
                    "commit_class": bool(job.get("commit_class")),
                    "expected_s": float(job.get("expected_s") or 60),
                    "plan_step": job.get("plan_step", job.get("rounds") or 0),
                    "summary": str(job.get("summary") or ""),
                    "status": job.get("status"),
                }
            else:
                current.setdefault("job_id", str(job_id))
                current.setdefault("plan_step", job.get("plan_step", job.get("rounds") or 0))
                current.setdefault("kind", "deep_work")
    except Exception:
        pass
    if conn is not None and _has_table(conn, "deep_work_jobs"):
        for ns in _namespaces(conn):
            with conn.transaction():
                _as_app(conn, ns)
                rows = conn.execute(
                    """
                    SELECT job_id, rounds, status
                    FROM lar.deep_work_jobs
                    WHERE ns = %s AND status IN ('drafting', 'critiquing')
                    """,
                    (ns,),
                ).fetchall()
            for job_id, rounds, status in rows:
                current = found.get(str(job_id))
                if current is None:
                    found[str(job_id)] = {
                        "thread_id": str(job_id),
                        "job_id": str(job_id),
                        "ns": ns,
                        "kind": "deep_work",
                        "commit_class": False,
                        "expected_s": 60,
                        "plan_step": int(rounds or 0),
                        "summary": "",
                        "status": status,
                    }
                else:
                    current.setdefault("plan_step", int(rounds or 0))
                    current.setdefault("job_id", str(job_id))
    return [row for row in found.values() if row.get("ns")]


def _settle(thread: dict[str, Any]) -> dict[str, Any]:
    """Finish short work. Pause the rest. Deep work goes through deepwork.stop."""
    row = dict(thread)
    commit = bool(row.get("commit_class"))
    expected = float(row.get("expected_s") if row.get("expected_s") is not None else 60)
    kind = str(row.get("kind") or "conversation")
    if kind == "deep_work":
        job_id = str(row.get("job_id") or row["thread_id"])
        import deepwork

        try:
            stopped = deepwork.stop(job_id, "shutdown")
        except LookupError:
            stopped = {"state": "stopped", "checkpoint_id": None, "job_id": job_id}
        row["checkpoint_id"] = stopped.get("checkpoint_id")
        row["resume_hint_code"] = _hint(f"plan_step_{_plan_step(row)}")
        row["state"] = "paused" if commit or expected >= _FINISH_UNDER_S else "finished"
        row["executed"] = False
        return row
    if commit:
        row["state"] = "paused"
        row["resume_hint_code"] = "commit_class"
        row["executed"] = False
        return row
    if kind == "tool_call" and row.get("cancellable", True):
        row["state"] = "cancelled"
        row["resume_hint_code"] = "cancelled"
        row["executed"] = False
        return row
    if expected < _FINISH_UNDER_S:
        row["state"] = "finished"
        row["resume_hint_code"] = "finished"
    else:
        row["state"] = "paused"
        row["resume_hint_code"] = "paused"
    row["executed"] = False
    return row


def _queue(conn: Any, namespaces: list[str]) -> dict[str, list[dict[str, Any]]]:
    pending: list[dict[str, Any]] = []
    leased: list[dict[str, Any]] = []
    retry: list[dict[str, Any]] = []
    if conn is None or not _has_table(conn, "tasks"):
        return {"pending": pending, "leased": leased, "retry": retry}
    for ns in namespaces:
        with conn.transaction():
            _as_app(conn, ns)
            rows = conn.execute(
                """
                SELECT task_id, status, attempts, max_attempts, not_before, created_at
                FROM lar.tasks
                WHERE ns = %s AND status IN ('queued', 'running', 'failed')
                """,
                (ns,),
            ).fetchall()
        for task_id, status, attempts, max_attempts, not_before, created_at in rows:
            due = not_before or created_at
            item = {
                "task_id": str(task_id),
                "ns": ns,
                "next_due": due.strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(due, "strftime") else str(due),
            }
            if status == "queued":
                pending.append(item)
            elif status == "running":
                leased.append(item)
            elif status == "failed" and int(attempts or 0) < int(max_attempts or 0):
                retry.append(item)
    return {"pending": pending, "leased": leased, "retry": retry}


def _checkpoint(conn: Any, namespaces: list[str]) -> str | None:
    if conn is None or not namespaces or not _has_table(conn, "scheduler_checkpoints"):
        return None
    checkpoint_id = "sc_" + _ulid()
    queue = _queue(conn, namespaces)
    for ns in namespaces:
        scoped = {
            "pending": [item for item in queue["pending"] if item["ns"] == ns],
            "leased": [item for item in queue["leased"] if item["ns"] == ns],
            "retry": [item for item in queue["retry"] if item["ns"] == ns],
        }
        with conn.transaction():
            _as_app(conn, ns)
            conn.execute(
                """
                INSERT INTO lar.scheduler_checkpoints (id, ns, pending, leased, retry)
                VALUES (%s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
                """,
                (
                    checkpoint_id,
                    ns,
                    json.dumps(scoped["pending"]),
                    json.dumps(scoped["leased"]),
                    json.dumps(scoped["retry"]),
                ),
            )
    return checkpoint_id


def _flush(conn: Any, redis_client: Any) -> dict[str, Any]:
    if conn is not None and redis_client is not None and _has_table(conn, "events"):
        from lar_bus import relay_once

        try:
            relay_once(conn, redis_client)
        except Exception:
            conn.rollback()
    remaining: list[str] = []
    last_id = None
    if conn is not None and _has_table(conn, "events"):
        try:
            with conn.transaction():
                role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_relay'").fetchone()
                if role:
                    conn.execute("SET LOCAL ROLE lar_relay")
                rows = conn.execute(
                    "SELECT id FROM lar.events WHERE published_at IS NULL ORDER BY time"
                ).fetchall()
                remaining = [str(row[0]) for row in rows]
                last = conn.execute("SELECT id FROM lar.events ORDER BY time DESC LIMIT 1").fetchone()
                if last:
                    last_id = str(last[0])
        except Exception:
            conn.rollback()
    return {"outbox_pending": len(remaining), "last_event_id": last_id, "remaining_ids": remaining}


def _bus_public(bus: dict[str, Any]) -> dict[str, Any]:
    public: dict[str, Any] = {"outbox_pending": int(bus.get("outbox_pending") or 0)}
    last = bus.get("last_event_id")
    if isinstance(last, str) and _ULID_RE.fullmatch(last):
        public["last_event_id"] = last
    return public


def _validate_note(note: dict[str, Any]) -> None:
    import jsonschema

    schema = json.loads((_repo() / "personal-assistant/lar/schemas/handoff.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(note)


def _build_note(
    reason: str,
    threads: list[dict[str, Any]],
    bus: dict[str, Any],
    checkpoint_id: str | None,
    started: datetime,
    completed: datetime,
    *,
    clean: bool,
) -> dict[str, Any]:
    note_id = "ho_" + _ulid()
    scope: list[str] = []
    for thread in threads:
        ns = str(thread.get("ns") or "")
        if ns and ns not in scope:
            scope.append(ns)
    public_threads = []
    texts: dict[str, Any] = {}
    summaries: list[str] = []
    for index, thread in enumerate(threads):
        thread_id = str(thread["thread_id"])
        summary = str(thread.get("summary") or "")
        if summary:
            summaries.append(summary)
        public = {
            "thread_id": thread_id,
            "ns": str(thread["ns"]),
            "kind": thread["kind"] if thread.get("kind") in _THREAD_KINDS else "conversation",
            "state": thread.get("state") if thread.get("state") in {"paused", "finished", "cancelled"} else "paused",
            "commit_class": bool(thread.get("commit_class")),
            "resume_hint_code": _hint(str(thread.get("resume_hint_code") or "paused")),
            "summary_ref": f"lar://handoff/{note_id}#t{index}",
        }
        public_threads.append(public)
        texts[thread_id] = {
            "summary": summary,
            "stale": bool(thread.get("stale")),
            "superseded": bool(thread.get("superseded")),
            "inputs_changed": bool(thread.get("inputs_changed")),
            "deadline": thread.get("deadline"),
            "plan_step": _plan_step(thread) if thread.get("kind") == "deep_work" or thread.get("plan_step") is not None else None,
            "resume_hint_code": public["resume_hint_code"],
            "commit_class": public["commit_class"],
            "state": public["state"],
            "kind": public["kind"],
            "ns": public["ns"],
        }
    mid = str(threads[0].get("mid_thought") or "") if threads else ""
    if not mid and summaries:
        mid = summaries[0]
    note: dict[str, Any] = {
        "id": note_id,
        "ns_scope": scope,
        "started_at": _stamp(started),
        "completed_at": _stamp(completed),
        "reason": reason,
        "clean": bool(clean),
        "bus": _bus_public(bus),
        "threads": public_threads,
    }
    if checkpoint_id:
        note["scheduler_checkpoint_id"] = checkpoint_id
    if mid:
        note["mid_thought_ref"] = f"lar://handoff/{note_id}#mid_thought"
    return {
        "schema_id": SCHEMA_ID,
        "note": note,
        "texts": {
            "mid_thought": mid,
            "card_title": TITLE,
            "threads": texts,
            "outbox_ids": list(bus.get("remaining_ids") or []),
            "scheduler": bus.get("queue") or {},
        },
    }


def _write_file(packed: dict[str, Any]) -> Path | None:
    directory = _handoff_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    stamp = str(packed["note"].get("completed_at") or "handoff").replace(":", "")
    path = directory / f"{stamp}-{packed['note']['id']}.json"
    body = {
        "schema_id": SCHEMA_ID,
        "note": packed["note"],
        "texts": packed["texts"],
    }
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(body, sort_keys=True), encoding="utf-8")
    temporary.replace(path)
    return path


def _persist_note(conn: Any, packed: dict[str, Any]) -> None:
    note = packed["note"]
    texts = packed["texts"]
    if not note["ns_scope"] or not _has_table(conn, "handoff_notes"):
        return
    for ns in note["ns_scope"]:
        with conn.transaction():
            _as_app(conn, ns)
            conn.execute(
                """
                INSERT INTO lar.handoff_notes (
                  id, ns, reason, clean, note, mid_thought, thread_text, card_title,
                  outbox_ids, started_at, completed_at
                ) VALUES (
                  %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s,
                  %s, %s, %s
                )
                ON CONFLICT (id, ns) DO UPDATE SET
                  reason = EXCLUDED.reason,
                  clean = EXCLUDED.clean,
                  note = EXCLUDED.note,
                  mid_thought = EXCLUDED.mid_thought,
                  thread_text = EXCLUDED.thread_text,
                  card_title = EXCLUDED.card_title,
                  outbox_ids = EXCLUDED.outbox_ids,
                  completed_at = EXCLUDED.completed_at
                """,
                (
                    note["id"],
                    ns,
                    note["reason"],
                    bool(note["clean"]),
                    json.dumps(note),
                    texts.get("mid_thought") or None,
                    json.dumps(texts.get("threads") or {}),
                    TITLE,
                    list(texts.get("outbox_ids") or []),
                    note.get("started_at"),
                    note.get("completed_at"),
                ),
            )


def _activity(conn: Any, ns: str, *, kind: str, action: str, target: str | None, outcome: str) -> None:
    if not _has_table(conn, "activity"):
        return
    with conn.transaction():
        _as_app(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.activity (
              activity_id, ns, time, actor, action, target, side_effect_class,
              outcome, why, kind
            ) VALUES (
              %s, %s, now(), 'lar', %s, %s, 'read',
              %s, %s, %s
            )
            """,
            (_ulid(), ns, action, target, outcome, action, kind),
        )


def _publish(ns: str, event_type: str, data: dict[str, Any], subject: str, key: str) -> None:
    from lar_bus import new_envelope, publish

    envelope = new_envelope(
        type=event_type,
        source="lar://core/ritual",
        namespace=ns,
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted", "tags": []},
        data=data,
        subject=subject,
        idempotency_key=key[:128],
    )
    publish(envelope)


def _emit_shutdown(packed: dict[str, Any]) -> None:
    note = packed["note"]
    for ns in note["ns_scope"]:
        _publish(ns, "lar.ops.shutdown.completed", {}, note["id"], f"shutdown.completed.{note['id']}.{ns}")


def _echo_pending() -> list[dict[str, str]]:
    import canary

    echoed: list[dict[str, str]] = []
    pending = list(canary._open.items())
    for run_id, token in pending:
        try:
            canary.echo(run_id, token, "shutdown")
        except (OSError, ValueError, UnicodeError):
            continue
        canary._open.pop(run_id, None)
        echoed.append({"run_id": run_id})
    return echoed


def shutdown(
    *,
    reason: str = "SIGTERM",
    conn: Any = None,
    redis_client: Any = None,
    now: datetime | None = None,
    scheduler: Any = None,
    ns: str | None = None,
) -> dict[str, Any]:
    """Run the ritual. A second call returns the same note and does not echo again."""
    if reason not in SHUTDOWN_REASONS:
        raise ValueError("reason")
    if _state["result"] is not None:
        return _state["result"]
    _state["intake_closed"] = True
    _state["leases_closed"] = True
    if scheduler is not None:
        scheduler.stop()
    started = _now(now)
    connection, owned = _connect(conn)
    packed = None
    try:
        threads = [_settle(item) for item in _collect(connection)]
        scope_seed = [str(item["ns"]) for item in threads if item.get("ns")]
        if ns and ns not in scope_seed:
            scope_seed.append(ns)
        if not scope_seed and connection is not None:
            scope_seed = _namespaces(connection)
        checkpoint_id = _checkpoint(connection, list(dict.fromkeys(scope_seed)))
        draft = _build_note(reason, threads, {"outbox_pending": 0, "remaining_ids": []}, checkpoint_id, started, _now(now), clean=True)
        if scope_seed:
            draft["note"]["ns_scope"] = list(dict.fromkeys([*scope_seed, *draft["note"]["ns_scope"]]))
        if connection is not None:
            for item_ns in draft["note"]["ns_scope"]:
                _activity(
                    connection,
                    item_ns,
                    kind="shutdown",
                    action="shutdown",
                    target=draft["note"]["id"],
                    outcome="succeeded",
                )
        try:
            _emit_shutdown(draft)
        except Exception:
            if connection is not None:
                connection.rollback()
        bus = _flush(connection, redis_client)
        draft["note"]["bus"] = _bus_public(bus)
        draft["texts"]["outbox_ids"] = list(bus.get("remaining_ids") or [])
        draft["note"]["completed_at"] = _stamp(_now(now))
        _validate_note(draft["note"])
        _write_file(draft)
        _state["trace"].append("handoff")
        if connection is not None:
            _persist_note(connection, draft)
        packed = draft
        _state["result"] = packed
    finally:
        try:
            if not _state["echoed"]:
                echoed = _echo_pending()
                _state["trace"].append("canary")
                _state["echoed"] = True
                if _state.get("result") is not None:
                    _state["result"]["canary_echoed"] = echoed
                    _state["result"]["trace"] = list(_state["trace"])
        finally:
            if owned and connection is not None:
                connection.close()
    if _state["result"] is None:
        raise RuntimeError("shutdown ritual did not finish")
    return _state["result"]


def _row_packed(row: tuple[Any, ...]) -> dict[str, Any]:
    note = row[4]
    if isinstance(note, str):
        note = json.loads(note)
    thread_text = row[6] or {}
    if isinstance(thread_text, str):
        thread_text = json.loads(thread_text)
    review = row[9]
    if isinstance(review, str):
        review = json.loads(review)
    return {
        "schema_id": SCHEMA_ID,
        "note": note,
        "texts": {
            "mid_thought": row[5] or "",
            "card_title": row[7] or TITLE,
            "threads": thread_text,
            "outbox_ids": list(row[8] or []),
            "review": review,
        },
    }


def _newest_file() -> dict[str, Any] | None:
    directory = _handoff_dir()
    if not directory.is_dir():
        return None
    files = sorted(directory.glob("*.json"))
    if not files:
        return None
    try:
        body = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(body, dict) or not isinstance(body.get("note"), dict):
        return None
    texts = body.get("texts") if isinstance(body.get("texts"), dict) else {}
    return {"schema_id": SCHEMA_ID, "note": body["note"], "texts": texts}


def _load_newest(conn: Any) -> dict[str, Any] | None:
    if conn is None or not _has_table(conn, "handoff_notes"):
        return _newest_file()
    try:
        row = conn.execute(
            """
            SELECT id, ns, reason, clean, note, mid_thought, thread_text, card_title,
                   outbox_ids, review
            FROM lar.handoff_notes
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()
    except Exception:
        conn.rollback()
        return _newest_file()
    if row is None:
        return _newest_file()
    return _row_packed(row)


def _parse_deadline(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _decide(thread: dict[str, Any], now: datetime) -> tuple[str, str]:
    """Return decision, reason_code. Commit-class never resumes past the gate."""
    if thread.get("commit_class"):
        return "proposal", "commit_class"
    if thread.get("superseded"):
        return "abandon", "superseded"
    if thread.get("stale"):
        return "abandon", "stale"
    deadline = _parse_deadline(thread.get("deadline"))
    if deadline is not None and deadline < now:
        return "abandon", "deadline_passed"
    if thread.get("inputs_changed"):
        return "abandon", "inputs_changed"
    if thread.get("state") == "finished":
        return "abandon", "finished"
    if thread.get("state") == "cancelled":
        return "abandon", "cancelled"
    return "resume", "still_valid"


def _merge_threads(packed: dict[str, Any]) -> list[dict[str, Any]]:
    texts = (packed.get("texts") or {}).get("threads") or {}
    merged = []
    for item in (packed.get("note") or {}).get("threads") or []:
        extra = texts.get(item.get("thread_id")) or {}
        row = dict(extra)
        row.update(item)
        merged.append(row)
    return merged


def _reconstruct(conn: Any) -> list[dict[str, Any]]:
    """Threads from the scheduler checkpoint, in-flight jobs, and tracked work."""
    threads = _collect(conn)
    for thread in threads:
        thread.setdefault("state", "paused")
        if thread.get("kind") == "deep_work":
            thread["resume_hint_code"] = _hint(f"plan_step_{_plan_step(thread)}")
        thread["executed"] = False
    return threads


def _insert_proposal(conn: Any, ns: str, thread_id: str, reason_line: str) -> str | None:
    if conn is None or not _has_table(conn, "proposals"):
        return None
    proposal_id = _ulid()
    arguments = {"thread_id": thread_id, "reason_code": "commit_class"}
    digest = __import__("hashlib").sha256(
        json.dumps(arguments, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with conn.transaction():
        _as_app(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, 'handoff.resume', %s::jsonb, %s, %s, 'owner',
              'commit', false, true, 'pending', %s
            )
            """,
            (
                proposal_id,
                ns,
                json.dumps(arguments),
                "sha256:" + digest,
                reason_line,
                _now() + timedelta(days=7),
            ),
        )
    return proposal_id


def _insert_card(conn: Any, ns: str, note_id: str, card_id: str, moment: datetime) -> None:
    if conn is None or not _has_table(conn, "cards"):
        return
    card = {
        "card_id": card_id,
        "kind": "notice",
        "state": "needs_you",
        "motion": "attention_once",
        "updated_seq": 1,
        "updated_at": _stamp(moment),
        "title_ref": f"lar://handoff/{note_id}#title",
        "body_ref": f"lar://handoff/{note_id}#body",
    }
    with conn.transaction():
        _as_app(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.cards (card_id, ns, run_id, state, card, updated_seq, updated_at)
            VALUES (%s, %s, NULL, 'needs_you', %s::jsonb, 1, %s)
            """,
            (card_id, ns, json.dumps(card), _stamp(moment)),
        )


def _save_review(conn: Any, packed: dict[str, Any], review: dict[str, Any]) -> None:
    packed["texts"]["review"] = review
    packed["texts"]["card_title"] = TITLE
    _write_file(packed)
    if conn is None or not _has_table(conn, "handoff_notes"):
        return
    for ns in packed["note"].get("ns_scope") or []:
        with conn.transaction():
            _as_app(conn, ns)
            conn.execute(
                """
                UPDATE lar.handoff_notes
                   SET review = %s::jsonb, card_title = %s, clean = %s, reason = %s, note = %s::jsonb
                 WHERE id = %s AND ns = %s
                """,
                (
                    json.dumps(review),
                    TITLE,
                    bool(packed["note"]["clean"]),
                    packed["note"]["reason"],
                    json.dumps(packed["note"]),
                    packed["note"]["id"],
                    ns,
                ),
            )


def _review_of(packed: dict[str, Any], *, reason: str, moment: datetime, conn: Any, previous: datetime | None) -> dict[str, Any]:
    stored = (packed.get("texts") or {}).get("review")
    if isinstance(stored, dict) and stored.get("card_id") and stored.get("reason") == reason:
        stored["executed"] = False
        stored["title"] = TITLE
        return stored
    decisions = []
    for thread in _merge_threads(packed):
        decision, code = _decide(thread, moment)
        proposal_id = None
        if decision == "proposal":
            proposal_id = _insert_proposal(conn, str(thread["ns"]), str(thread["thread_id"]), REASON_LINES[code])
            _publish(
                str(thread["ns"]),
                "lar.ops.boot.abandoned",
                {"thread_id": str(thread["thread_id"]), "reason_code": code},
                str(thread["thread_id"]),
                f"boot.abandoned.{packed['note']['id']}.{thread['thread_id']}",
            )
        elif decision == "resume":
            _publish(
                str(thread["ns"]),
                "lar.ops.boot.resumed",
                {"thread_id": str(thread["thread_id"]), "reason_code": code},
                str(thread["thread_id"]),
                f"boot.resumed.{packed['note']['id']}.{thread['thread_id']}",
            )
        else:
            _publish(
                str(thread["ns"]),
                "lar.ops.boot.abandoned",
                {"thread_id": str(thread["thread_id"]), "reason_code": code},
                str(thread["thread_id"]),
                f"boot.abandoned.{packed['note']['id']}.{thread['thread_id']}",
            )
        decisions.append(
            {
                "thread_id": str(thread["thread_id"]),
                "ns": str(thread["ns"]),
                "decision": decision,
                "reason_code": code,
                "reason_line": REASON_LINES[code],
                "resume_hint_code": thread.get("resume_hint_code"),
                "commit_class": bool(thread.get("commit_class")),
                "proposal_id": proposal_id,
                "executed": False,
                "summary": (packed.get("texts") or {}).get("threads", {}).get(str(thread["thread_id"]), {}).get("summary", ""),
            }
        )
    card_id = _ulid()
    scope = list(packed["note"].get("ns_scope") or [])
    if scope:
        _insert_card(conn, scope[0], packed["note"]["id"], card_id, moment)
        try:
            _publish(
                scope[0],
                "lar.ui.card.needs_you",
                {"card_id": card_id, "kind": "notice", "state": "needs_you"},
                card_id,
                f"boot.card.{packed['note']['id']}",
            )
        except Exception:
            if conn is not None:
                conn.rollback()
        _activity(conn, scope[0], kind="boot", action="boot", target=packed["note"]["id"], outcome="succeeded")
    gap = None
    if previous is not None:
        gap = max(0, int((moment - previous).total_seconds()))
    review = {
        "booted": True,
        "title": TITLE,
        "reason": reason,
        "card": {"card_id": card_id, "title": TITLE, "kind": "notice", "state": "needs_you"},
        "decisions": decisions,
        "gap_s": gap,
        "note_id": packed["note"]["id"],
        "executed": False,
    }
    _save_review(conn, packed, review)
    return review


def _completed_at(packed: dict[str, Any] | None) -> datetime | None:
    if not packed:
        return None
    return _parse_deadline((packed.get("note") or {}).get("completed_at"))


def boot(*, conn: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """Decide resume or abandon before turns are accepted. One review card."""
    moment = _now(now)
    connection, owned = _connect(conn)
    try:
        newest = _load_newest(connection)
        freeze = freeze_marked()
        if freeze and not (
            newest
            and newest["note"].get("reason") == "floor_freeze"
            and newest["note"].get("clean") is True
            and isinstance((newest.get("texts") or {}).get("review"), dict)
        ):
            threads = _reconstruct(connection)
            packed = _build_note(
                "floor_freeze",
                threads,
                {"outbox_pending": 0, "remaining_ids": []},
                None,
                moment,
                moment,
                clean=True,
            )
            packed["note"]["clean"] = True
            _validate_note(packed["note"])
            if connection is not None:
                checkpoint_id = _checkpoint(connection, list(packed["note"]["ns_scope"]))
                if checkpoint_id:
                    packed["note"]["scheduler_checkpoint_id"] = checkpoint_id
                    _validate_note(packed["note"])
            _write_file(packed)
            if connection is not None:
                _persist_note(connection, packed)
            review = _review_of(packed, reason="floor_freeze", moment=moment, conn=connection, previous=_completed_at(newest))
        elif newest is None or newest["note"].get("clean") is False:
            threads = _reconstruct(connection)
            if newest is None and not threads:
                review = {"booted": False, "title": None, "reason": None, "card": None, "decisions": [], "executed": False}
            else:
                base = threads or _merge_threads(newest or {"note": {}, "texts": {}})
                packed = _build_note(
                    "crash",
                    base,
                    {"outbox_pending": 0, "remaining_ids": []},
                    None,
                    moment,
                    moment,
                    clean=True,
                )
                _validate_note(packed["note"])
                _write_file(packed)
                if connection is not None:
                    _persist_note(connection, packed)
                review = _review_of(packed, reason="crash", moment=moment, conn=connection, previous=_completed_at(newest))
        else:
            review = _review_of(
                newest,
                reason=str(newest["note"].get("reason") or "SIGTERM"),
                moment=moment,
                conn=connection,
                previous=_completed_at(newest),
            )
        _state["boot"] = review
        return review
    finally:
        _state["intake_closed"] = False
        _state["leases_closed"] = False
        if owned and connection is not None:
            connection.close()


def flip(ns: str, thread_id: str, decision: str, *, conn: Any = None) -> dict[str, Any]:
    """Owner override. Commit-class still returns as a proposal and is not executed."""
    if decision not in {"resume", "abandon"}:
        raise ValueError("decision")
    review = _state.get("boot")
    if not isinstance(review, dict):
        review = boot(conn=conn)
    found = None
    for item in review.get("decisions") or []:
        if item.get("thread_id") == thread_id and item.get("ns") == ns:
            found = item
            break
    if found is None:
        raise LookupError(thread_id)
    if found.get("commit_class"):
        found["decision"] = "proposal"
        found["reason_code"] = "commit_class"
        found["reason_line"] = REASON_LINES["commit_class"]
        found["executed"] = False
        return dict(found)
    found["decision"] = decision
    found["reason_code"] = "still_valid" if decision == "resume" else "stale"
    found["reason_line"] = REASON_LINES[found["reason_code"]]
    found["executed"] = False
    return dict(found)
