"""Case rows for the self-improvement loop.

The case is not an activity outcome and not an eval suite row: it has its own
lifecycle (opened, proposed, rejected, merged_by_owner) and holds the stripped
draft. Mining still reads lar.activity, lar.diagnoses, memory, identities, and
intake. Every query sets lar.ns.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg
from psycopg.types.json import Json

from selfimprove.mine import Occurrence, occurrence
from selfimprove.patch import SelfImproveError
from selfimprove.strip import tokens_from_rows

_CASE = (
    "case_id",
    "ns",
    "failure_class",
    "tool",
    "task_type",
    "occurrence_count",
    "status",
    "cluster_hash",
    "strip_status",
    "suite_status",
    "reject_reason",
    "patch_hash",
    "eval_delta",
    "replaced",
    "branch",
    "n_activity",
    "n_eval",
    "n_revert",
    "n_diagnosis",
    "draft",
)


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise SelfImproveError("namespace_required", 401)
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")


def _map(row: tuple[Any, ...] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(zip(_CASE, row))
    draft = item.get("draft")
    if isinstance(draft, str):
        item["draft"] = json.loads(draft)
    return item


class Store:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def occurrences(self, ns: str) -> list[Occurrence]:
        with self.conn.transaction():
            has_diagnoses = _exists(self.conn, "diagnoses")
            _assume(self.conn, ns)
            found: list[Occurrence] = []
            activity = self.conn.execute(
                """
                SELECT activity_id, failure_class, action, route, outcome, actor
                FROM lar.activity
                WHERE ns = %s
                """,
                (ns,),
            ).fetchall()
            for activity_id, failure_class, action, route, outcome, actor in activity:
                if outcome == "failed" and actor != "owner":
                    item = occurrence(failure_class, action, route, "activity", str(activity_id))
                elif actor == "owner" and outcome == "rejected":
                    item = occurrence(failure_class, action, route, "revert", str(activity_id))
                else:
                    item = None
                if item is not None:
                    found.append(item)
            if has_diagnoses:
                diagnoses = self.conn.execute(
                    "SELECT diagnosis_id, record FROM lar.diagnoses"
                ).fetchall()
                for diagnosis_id, record in diagnoses:
                    item = _diagnosis(ns, str(diagnosis_id), record)
                    if item is not None:
                        found.append(item)
            return found

    def tokens(self, ns: str) -> set[str]:
        with self.conn.transaction():
            has_claims = _exists(self.conn, "claims")
            _assume(self.conn, ns)
            memory = self.conn.execute(
                """
                SELECT statement, structured
                FROM lar.memory_records
                WHERE ns = %s AND status = 'active'
                """,
                (ns,),
            ).fetchall()
            identity = self.conn.execute(
                """
                SELECT principal_id, tailnet_login, pocket_id_sub, owui_user_id,
                       ntfy_topic, emails, phones, devices
                FROM lar.identities
                WHERE ns = %s
                """,
                (ns,),
            ).fetchall()
            intake = self.conn.execute(
                "SELECT record, sender_domain FROM lar.intake WHERE ns = %s",
                (ns,),
            ).fetchall()
            claims = []
            if has_claims:
                claims = self.conn.execute(
                    "SELECT text FROM lar.claims WHERE ns = %s",
                    (ns,),
                ).fetchall()
        memory_rows = [{"statement": row[0], "structured": _json(row[1])} for row in memory]
        identity_rows = [
            {
                "principal_id": row[0],
                "tailnet_login": row[1],
                "pocket_id_sub": row[2],
                "owui_user_id": row[3],
                "ntfy_topic": row[4],
                "emails": list(row[5] or []),
                "phones": list(row[6] or []),
                "devices": _json(row[7]),
            }
            for row in identity
        ]
        intake_rows = [{"record": _json(row[0]), "sender_domain": row[1]} for row in intake]
        claim_rows = [{"text": row[0]} for row in claims]
        return tokens_from_rows(memory_rows, identity_rows, intake_rows, claim_rows)

    def get_by_hash(self, ns: str, cluster_hash: str) -> dict[str, Any] | None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self.conn.execute(
                f"SELECT {', '.join(_CASE)} FROM lar.selfimprove_cases WHERE ns = %s AND cluster_hash = %s",
                (ns, cluster_hash),
            ).fetchone()
        return _map(row)

    def get(self, ns: str, case_id: str) -> dict[str, Any] | None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self.conn.execute(
                f"SELECT {', '.join(_CASE)} FROM lar.selfimprove_cases WHERE ns = %s AND case_id = %s",
                (ns, case_id),
            ).fetchone()
        return _map(row)

    def insert_opened(
        self,
        ns: str,
        *,
        case_id: str,
        failure_class: str,
        tool: str,
        task_type: str,
        count: int,
        cluster_hash: str,
        sources: dict[str, int],
    ) -> None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                INSERT INTO lar.selfimprove_cases (
                  case_id, ns, failure_class, tool, task_type, occurrence_count, status,
                  cluster_hash, n_activity, n_eval, n_revert, n_diagnosis
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, 'opened',
                  %s, %s, %s, %s, %s
                )
                """,
                (
                    case_id,
                    ns,
                    failure_class,
                    tool,
                    task_type,
                    count,
                    cluster_hash,
                    int(sources.get("activity") or 0),
                    int(sources.get("eval") or 0),
                    int(sources.get("revert") or 0),
                    int(sources.get("diagnosis") or 0),
                ),
            )

    def mark_rejected(self, ns: str, case_id: str, reason: str, *, strip_status: str | None) -> None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                UPDATE lar.selfimprove_cases
                SET status = 'rejected',
                    reject_reason = %s,
                    strip_status = %s,
                    updated_at = now()
                WHERE ns = %s AND case_id = %s AND status <> 'merged_by_owner'
                """,
                (reason, strip_status, ns, case_id),
            )

    def mark_proposed(
        self,
        ns: str,
        case_id: str,
        *,
        patch_hash: str,
        replaced: int,
        branch: str,
        draft: dict[str, Any],
    ) -> None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                UPDATE lar.selfimprove_cases
                SET status = 'proposed',
                    strip_status = 'pass',
                    suite_status = 'pass',
                    reject_reason = NULL,
                    patch_hash = %s,
                    eval_delta = 0,
                    replaced = %s,
                    branch = %s,
                    draft = %s,
                    updated_at = now()
                WHERE ns = %s AND case_id = %s AND status = 'opened'
                """,
                (patch_hash, replaced, branch, Json(draft), ns, case_id),
            )

    def mark_merged(self, ns: str, case_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            current = _map(
                self.conn.execute(
                    f"SELECT {', '.join(_CASE)} FROM lar.selfimprove_cases WHERE ns = %s AND case_id = %s",
                    (ns, case_id),
                ).fetchone()
            )
            if current is None:
                raise SelfImproveError("not_found", 404)
            if current["status"] != "proposed":
                raise SelfImproveError("not_proposed", 409)
            self.conn.execute(
                """
                UPDATE lar.selfimprove_cases
                SET status = 'merged_by_owner', updated_at = now()
                WHERE ns = %s AND case_id = %s AND status = 'proposed'
                """,
                (ns, case_id),
            )
        current["status"] = "merged_by_owner"
        return current


def _exists(conn: psycopg.Connection, name: str) -> bool:
    row = conn.execute("SELECT to_regclass(%s)", (f"lar.{name}",)).fetchone()
    return bool(row and row[0])


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _diagnosis(ns: str, diagnosis_id: str, record: Any) -> Occurrence | None:
    payload = _json(record)
    if not isinstance(payload, dict) or payload.get("verdict") != "self_regression":
        return None
    record_ns = payload.get("ns")
    if isinstance(record_ns, str) and record_ns != ns:
        return None
    if not diagnosis_id:
        return None
    return occurrence(
        payload.get("failure_class"),
        payload.get("tool"),
        payload.get("task_type"),
        "diagnosis",
        diagnosis_id,
    )
