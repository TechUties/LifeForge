"""Namespace identity, joint membership, and profile switching.

Item 58: each person keeps their own namespace. A joint namespace or a
cross-namespace merge waits until every affected person confirms with
their own edge token. A profile switch returns a re-auth challenge and
does not swap the session until that fresh login arrives. No identity
is a 401. X-Lar-NS must match the signed token, and lar.ns_joint is
filled from lar.namespaces, never from the token.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

NS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
JOINT_RE = re.compile(r"^joint:[a-z][a-z0-9_-]{0,63}$")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
FRESH_AMR = {"login", "passkey", "prompt:login"}
SWITCH_LIMIT = 3
SWITCH_WINDOW = timedelta(minutes=10)
MERGE_TTL = timedelta(days=7)
FORBIDDEN_DATA = {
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
}
FORWARDED_HEADERS = {
    "x-openwebui-user",
    "x-forwarded-user",
    "x-forwarded-email",
    "x-webui-email",
    "tailscale-user-login",
}

router = APIRouter()


class NamespaceError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ns: str
    kind: str
    principals: list[str]


class JoinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ns: str
    principal: str | None = None


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_ns: str
    to_ns: str
    record_ids: list[str]
    reason: str | None = None


class SwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_principal: str
    device_id: str | None = None


def _now(clock: Any | None = None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock() if callable(clock) else clock
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def validate_ns(ns: str) -> str:
    if ns.startswith("joint:"):
        if not JOINT_RE.fullmatch(ns):
            raise NamespaceError("NS_INVALID", 400)
        return ns
    if not NS_RE.fullmatch(ns):
        raise NamespaceError("NS_INVALID", 400)
    return ns


def validate_principal(principal: str) -> str:
    if not PRINCIPAL_RE.fullmatch(principal or ""):
        raise NamespaceError("PRINCIPAL_INVALID", 400)
    return principal


def memory_collection(ns: str) -> str:
    """Collection name for a signed namespace. Joint ids drop the colon."""
    validate_ns(ns)
    if ns.startswith("joint:"):
        return "lar_memory__joint_" + ns.split(":", 1)[1]
    return "lar_memory__" + ns


def ensure_memory_collection(
    signed_ns: str,
    *,
    joints: list[str] | None = None,
    requested: str | None = None,
    client: Any = None,
) -> str:
    """Create lar_memory__<ns> only for the signed namespace or a server joint."""
    allowed = {validate_ns(signed_ns), *(validate_ns(item) for item in (joints or []))}
    target = validate_ns(requested or signed_ns)
    if target not in allowed:
        raise NamespaceError("NS_MISMATCH", 403)
    name = memory_collection(target)
    if client is not None:
        client.create_collection(collection_name=name)
    return name


def contributor_tags(record: dict[str, Any], principal: str, *, joint: bool) -> dict[str, Any]:
    """Stamp a joint record. Personal namespaces are returned unchanged."""
    validate_principal(principal)
    stamped = dict(record)
    if not joint:
        return stamped
    contributors = [item for item in list(stamped.get("contributors") or []) if item != principal]
    contributors.append(principal)
    stamped["contributors"] = contributors
    stamped["last_editor"] = principal
    return stamped


def authenticate(
    verifier: Any,
    token: str | None,
    ns_header: str | None,
    *,
    audience: str = "lar_core",
    confirm: bool = False,
    forwarded: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Map a verified token to a principal. Forwarded user headers are ignored."""
    del forwarded
    result = verifier.verify(token, ns_header=ns_header, audience=audience, confirm=confirm)
    if not result.get("ok"):
        raise NamespaceError(str(result.get("code") or "NEEDS_IDENTITY"), int(result.get("status") or 401))
    payload = result["payload"]
    principal = validate_principal(str(payload.get("sub") or ""))
    ns = validate_ns(str(payload.get("ns") or ""))
    if ns != payload.get("ns") or ns_header != ns:
        raise NamespaceError("NS_MISMATCH", 401)
    return {
        "principal": principal,
        "ns": ns,
        "iss": result.get("iss"),
        "amr": [str(item) for item in (payload.get("amr") or [])],
        "payload": payload,
    }


def ignored_forwarded_headers(headers: Any) -> dict[str, str]:
    found = {}
    for key, value in headers.items():
        if key.lower() in FORWARDED_HEADERS and value:
            found[key] = value
    return found


def _owner_name(path: Path) -> str | None:
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("owner:"):
            return line.split(":", 1)[1].strip()
    return None


def resolve_values_file(ns: str, root: Path) -> Path:
    """values/<ns>.md, or VALUES.md when ns is the owner named in that file."""
    validate_ns(ns)
    candidate = root / "personal-assistant/lar/values" / f"{ns}.md"
    if candidate.is_file():
        return candidate
    alias = root / "personal-assistant/lar/VALUES.md"
    if _owner_name(alias) == ns:
        return alias
    raise NamespaceError("VALUES_MISSING", 404)


def load_values(ns: str, root: Path) -> str:
    return resolve_values_file(ns, root).read_text(encoding="utf-8")


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _row(record: tuple[Any, ...] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    settings = _json(record[3]) or {}
    if not isinstance(settings, dict):
        settings = {}
    return {
        "ns": record[0],
        "kind": record[1],
        "principals": list(record[2] or []),
        "settings": settings,
    }


def _load_ns(conn: Any, ns: str) -> dict[str, Any]:
    validate_ns(ns)
    found = _row(
        conn.execute(
            "SELECT ns, kind, principals, settings FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
    )
    if found is None:
        raise NamespaceError("NS_UNKNOWN", 404)
    return found


def _active(row: dict[str, Any]) -> bool:
    return str((row["settings"] or {}).get("status") or "active") == "active"


def _save(conn: Any, ns: str, principals: list[str], settings: dict[str, Any]) -> None:
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute(
            "UPDATE lar.namespaces SET principals = %s, settings = %s::jsonb WHERE ns = %s",
            (principals, json.dumps(settings), ns),
        )


def _insert_namespace(conn: Any, ns: str, kind: str, principals: list[str], settings: dict[str, Any]) -> None:
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        try:
            conn.execute(
                """
                INSERT INTO lar.namespaces (ns, kind, principals, settings)
                VALUES (%s, %s, %s, %s::jsonb)
                """,
                (ns, kind, principals, json.dumps(settings)),
            )
        except Exception as exc:
            if exc.__class__.__name__ == "UniqueViolation":
                raise NamespaceError("NS_EXISTS", 409) from exc
            raise


def create_namespace(conn: Any, identity: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Creating a namespace requires the caller's own confirm token."""
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    ns = validate_ns(str(body.get("ns") or ""))
    kind = str(body.get("kind") or "")
    if kind not in {"person", "joint"}:
        raise NamespaceError("NS_KIND", 400)
    principals = [validate_principal(item) for item in list(body.get("principals") or [])]
    actor = identity["principal"]
    if actor not in principals:
        raise NamespaceError("NS_FORBIDDEN", 403)
    if kind == "person":
        if ns.startswith("joint:") or principals != [actor]:
            raise NamespaceError("NS_FORBIDDEN", 403)
        status = "active"
    else:
        if not ns.startswith("joint:"):
            raise NamespaceError("NS_INVALID", 400)
        status = "active" if principals == [actor] else "proposed"
    settings = {"status": status, "confirmed": [actor], "pending_joins": {}}
    _insert_namespace(conn, ns, kind, principals, settings)
    conn.commit()
    return {"ns": ns, "kind": kind, "status": status, "principals": principals, "confirmed": [actor]}


def confirm_namespace(conn: Any, identity: dict[str, Any], ns: str) -> dict[str, Any]:
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    row = _load_ns(conn, ns)
    actor = identity["principal"]
    if actor not in row["principals"]:
        raise NamespaceError("NS_FORBIDDEN", 403)
    settings = dict(row["settings"])
    confirmed = list(settings.get("confirmed") or [])
    if actor not in confirmed:
        confirmed.append(actor)
    status = "active" if set(row["principals"]) <= set(confirmed) else "proposed"
    settings["confirmed"] = confirmed
    settings["status"] = status
    _save(conn, ns, list(row["principals"]), settings)
    conn.commit()
    return {"ns": ns, "status": status, "confirmed": confirmed, "joined": status == "active"}


def join_namespace(conn: Any, identity: dict[str, Any], ns: str, principal: str | None = None) -> dict[str, Any]:
    """Joining a joint namespace waits for every current member and the joiner."""
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    row = _load_ns(conn, ns)
    if row["kind"] != "joint":
        raise NamespaceError("NS_KIND", 403)
    actor = identity["principal"]
    subject = validate_principal(principal or actor)
    members = list(row["principals"])
    if subject in members:
        if actor != subject:
            raise NamespaceError("NS_FORBIDDEN", 403)
        return confirm_namespace(conn, identity, ns)
    if actor != subject and actor not in members:
        raise NamespaceError("NS_FORBIDDEN", 403)
    settings = dict(row["settings"])
    pending = dict(settings.get("pending_joins") or {})
    entry = dict(pending.get(subject) or {})
    confirmed = list(entry.get("confirmed") or [])
    if actor not in confirmed:
        confirmed.append(actor)
    needed = set(members) | {subject}
    if needed <= set(confirmed):
        members.append(subject)
        pending.pop(subject, None)
        settings["pending_joins"] = pending
        _save(conn, ns, members, settings)
        conn.commit()
        return {"ns": ns, "status": settings.get("status", "active"), "joined": True, "principal": subject}
    entry["confirmed"] = confirmed
    pending[subject] = entry
    settings["pending_joins"] = pending
    _save(conn, ns, members, settings)
    conn.commit()
    return {
        "ns": ns,
        "status": "pending",
        "joined": False,
        "principal": subject,
        "confirmed": confirmed,
    }


def joint_namespaces(conn: Any, principal: str, active_ns: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT ns, settings FROM lar.namespaces
        WHERE kind = 'joint' AND %s = ANY(principals)
        ORDER BY ns
        """,
        (principal,),
    ).fetchall()
    found = []
    for ns, settings in rows:
        parsed = _json(settings) or {}
        status = str((parsed or {}).get("status") or "active")
        if status == "active" and ns != active_ns:
            found.append(ns)
    return found


def is_ns_owner(conn: Any, principal: str, ns: str) -> bool:
    """True when the principal is a member of the active request namespace."""
    try:
        row = _load_ns(conn, ns)
    except NamespaceError:
        return False
    return _active(row) and principal in row["principals"]


def bind_namespace(conn: Any, identity: dict[str, Any]) -> list[str]:
    """SET LOCAL lar.ns and lar.ns_joint for this transaction. Caller keeps it open."""
    row = _load_ns(conn, identity["ns"])
    if identity["principal"] not in row["principals"]:
        raise NamespaceError("NS_FORBIDDEN", 403)
    if not _active(row):
        raise NamespaceError("NS_INACTIVE", 409)
    joints = joint_namespaces(conn, identity["principal"], identity["ns"])
    conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (identity["ns"],))
    conn.execute("SELECT set_config('lar.ns_joint', %s, true)", (",".join(joints),))
    return joints


def whoami(conn: Any, identity: dict[str, Any]) -> dict[str, Any]:
    with conn.transaction():
        joints = bind_namespace(conn, identity)
        owner = identity["principal"]
    return {
        "principal": owner,
        "ns": identity["ns"],
        "joints": joints,
        "is_ns_owner": True,
        "token_joint_ignored": True,
    }


def list_sessions(conn: Any, identity: dict[str, Any]) -> list[dict[str, Any]]:
    with conn.transaction():
        bind_namespace(conn, identity)
        rows = conn.execute(
            """
            SELECT id, ns, principal, device_id
            FROM lar.ns_sessions
            ORDER BY id
            """
        ).fetchall()
    return [{"id": row[0], "ns": row[1], "principal": row[2], "device_id": row[3]} for row in rows]


def _ids_hash(record_ids: list[str]) -> str:
    raw = "\n".join(sorted(record_ids)).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _reason_hash(reason: str | None) -> str | None:
    if not reason:
        return None
    return "sha256:" + hashlib.sha256(reason.encode("utf-8")).hexdigest()


def _short(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _emit(
    publish: Any,
    *,
    event_type: str,
    namespace: str,
    principal: str,
    data: dict[str, Any],
    at: datetime | None = None,
    subject: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    clean = {key: value for key, value in data.items() if value is not None}
    if FORBIDDEN_DATA.intersection(clean):
        raise NamespaceError("EVENT_CONTENT", 500)
    from lar_bus import new_envelope

    envelope = new_envelope(
        type=event_type,
        source="lar://core/namespaces",
        namespace=namespace,
        actor={"kind": "user", "principal": principal},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=clean,
        subject=subject,
        idempotency_key=idempotency_key,
    )
    if at is not None:
        envelope["time"] = _stamp(at)
    sender = publish
    if sender is None:
        from lar_bus import publish as sender
    return sender(envelope)


def _person_namespaces(conn: Any, principal: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT ns, settings FROM lar.namespaces
        WHERE kind = 'person' AND %s = ANY(principals)
        ORDER BY ns
        """,
        (principal,),
    ).fetchall()
    found = []
    for ns, settings in rows:
        parsed = _json(settings) or {}
        if str((parsed or {}).get("status") or "active") == "active":
            found.append(ns)
    return found


def _affected(conn: Any, from_row: dict[str, Any], to_row: dict[str, Any]) -> tuple[list[str], list[str]]:
    parties = sorted(set(from_row["principals"]) | set(to_row["principals"]))
    namespaces = {from_row["ns"], to_row["ns"]}
    for principal in parties:
        namespaces.update(_person_namespaces(conn, principal))
    return parties, sorted(namespaces)


def _visible_envelopes(conn: Any, identity: dict[str, Any], types: tuple[str, ...]) -> list[dict[str, Any]]:
    with conn.transaction():
        bind_namespace(conn, identity)
        rows = conn.execute(
            "SELECT envelope FROM lar.events WHERE type = ANY(%s)",
            (list(types),),
        ).fetchall()
    found = []
    for (raw,) in rows:
        envelope = raw if isinstance(raw, dict) else json.loads(raw)
        found.append(envelope)
    return found


def _proposal_view(envelopes: list[dict[str, Any]], proposal_id: str, now: datetime) -> dict[str, Any] | None:
    proposed = [
        item
        for item in envelopes
        if item.get("type") == "lar.ns.merge_proposed" and (item.get("data") or {}).get("proposal_id") == proposal_id
    ]
    if not proposed:
        return None
    first = min(proposed, key=lambda item: item.get("time") or "")
    data = first["data"]
    rejected = [
        item
        for item in envelopes
        if item.get("type") == "lar.ns.merge_rejected" and (item.get("data") or {}).get("proposal_id") == proposal_id
    ]
    approved = {
        (item.get("data") or {}).get("principal")
        for item in envelopes
        if item.get("type") == "lar.ns.merge_approved" and (item.get("data") or {}).get("proposal_id") == proposal_id
    }
    approved.discard(None)
    parties = list(data.get("parties") or [])
    status = "rejected" if rejected else "partial"
    if not rejected and set(parties) <= approved:
        status = "executed"
    expired = _parse_time(first["time"]) + MERGE_TTL < now
    return {
        "proposal_id": proposal_id,
        "from_ns": data.get("from_ns"),
        "to_ns": data.get("to_ns"),
        "parties": parties,
        "confirmed": sorted(approved),
        "status": "expired" if expired and status != "executed" else status,
        "proposed_at": first["time"],
        "records_sha256": data.get("records_sha256"),
    }


def propose_merge(
    conn: Any,
    identity: dict[str, Any],
    body: dict[str, Any],
    *,
    publish: Any = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    from_ns = validate_ns(str(body.get("from_ns") or ""))
    to_ns = validate_ns(str(body.get("to_ns") or ""))
    if from_ns == to_ns:
        raise NamespaceError("SAME_NS", 400)
    record_ids = [str(item) for item in list(body.get("record_ids") or [])]
    if not record_ids or any(not ID_RE.fullmatch(item) for item in record_ids):
        raise NamespaceError("RECORD_ID", 400)
    from_row = _load_ns(conn, from_ns)
    to_row = _load_ns(conn, to_ns)
    if not _active(from_row) or not _active(to_row):
        raise NamespaceError("NS_INACTIVE", 409)
    if identity["principal"] not in from_row["principals"]:
        raise NamespaceError("NS_FORBIDDEN", 403)
    parties, namespaces = _affected(conn, from_row, to_row)
    if identity["principal"] not in parties:
        raise NamespaceError("NS_FORBIDDEN", 403)
    from ulid import ULID

    proposal_id = str(ULID())
    moment = at or _now()
    base = {
        "proposal_id": proposal_id,
        "from_ns": from_ns,
        "to_ns": to_ns,
        "parties": parties,
        "party_count": len(parties),
        "record_count": len(record_ids),
        "records_sha256": _ids_hash(record_ids),
        "reason_sha256": _reason_hash(body.get("reason")),
    }
    for ns in namespaces:
        _emit(
            publish,
            event_type="lar.ns.merge_proposed",
            namespace=ns,
            principal=identity["principal"],
            data={**base, "status": "proposed"},
            at=moment,
            subject=proposal_id,
            idempotency_key=f"mp.{proposal_id}.{_short(ns)}",
        )
    status = "executed" if parties == [identity["principal"]] else "partial"
    for ns in namespaces:
        _emit(
            publish,
            event_type="lar.ns.merge_approved",
            namespace=ns,
            principal=identity["principal"],
            data={
                "proposal_id": proposal_id,
                "from_ns": from_ns,
                "to_ns": to_ns,
                "principal": identity["principal"],
                "confirmed_count": 1,
                "party_count": len(parties),
                "status": status,
            },
            at=moment,
            subject=proposal_id,
            idempotency_key=f"ma.{proposal_id}.{_short(identity['principal'])}.{_short(ns)}",
        )
    conn.commit()
    return {
        "proposal_id": proposal_id,
        "status": status,
        "confirmed": [identity["principal"]],
        "parties": parties,
        "executed": status == "executed",
    }


def _load_proposal(conn: Any, identity: dict[str, Any], proposal_id: str, now: datetime) -> dict[str, Any]:
    envelopes = _visible_envelopes(
        conn,
        identity,
        ("lar.ns.merge_proposed", "lar.ns.merge_approved", "lar.ns.merge_rejected"),
    )
    view = _proposal_view(envelopes, proposal_id, now)
    if view is None:
        raise NamespaceError("PROPOSAL_UNKNOWN", 404)
    return view


def confirm_merge(
    conn: Any,
    identity: dict[str, Any],
    proposal_id: str,
    *,
    publish: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    if not ID_RE.fullmatch(proposal_id):
        raise NamespaceError("PROPOSAL_UNKNOWN", 404)
    moment = now or _now()
    view = _load_proposal(conn, identity, proposal_id, moment)
    if identity["principal"] not in view["parties"]:
        raise NamespaceError("NS_FORBIDDEN", 403)
    if view["status"] == "expired":
        _reject_expired(conn, identity, view, publish, moment)
        conn.rollback()
        raise NamespaceError("PROPOSAL_EXPIRED", 410)
    if view["status"] == "rejected":
        raise NamespaceError("PROPOSAL_CLOSED", 409)
    if identity["principal"] in view["confirmed"]:
        return {**view, "executed": view["status"] == "executed"}
    confirmed = sorted(set(view["confirmed"]) | {identity["principal"]})
    status = "executed" if set(view["parties"]) <= set(confirmed) else "partial"
    from_row = _load_ns(conn, view["from_ns"])
    to_row = _load_ns(conn, view["to_ns"])
    _parties, namespaces = _affected(conn, from_row, to_row)
    for ns in namespaces:
        _emit(
            publish,
            event_type="lar.ns.merge_approved",
            namespace=ns,
            principal=identity["principal"],
            data={
                "proposal_id": proposal_id,
                "from_ns": view["from_ns"],
                "to_ns": view["to_ns"],
                "principal": identity["principal"],
                "confirmed_count": len(confirmed),
                "party_count": len(view["parties"]),
                "status": status,
            },
            at=moment,
            subject=proposal_id,
            idempotency_key=f"ma.{proposal_id}.{_short(identity['principal'])}.{_short(ns)}",
        )
    conn.commit()
    return {
        "proposal_id": proposal_id,
        "status": status,
        "confirmed": confirmed,
        "parties": view["parties"],
        "executed": status == "executed",
    }


def _reject_expired(conn: Any, identity: dict[str, Any], view: dict[str, Any], publish: Any, moment: datetime) -> None:
    from_row = _load_ns(conn, view["from_ns"])
    to_row = _load_ns(conn, view["to_ns"])
    _parties, namespaces = _affected(conn, from_row, to_row)
    for ns in namespaces:
        _emit(
            publish,
            event_type="lar.ns.merge_rejected",
            namespace=ns,
            principal=identity["principal"],
            data={
                "proposal_id": view["proposal_id"],
                "from_ns": view["from_ns"],
                "to_ns": view["to_ns"],
                "principal": identity["principal"],
                "status": "expired",
            },
            at=moment,
            subject=view["proposal_id"],
            idempotency_key=f"mr.{view['proposal_id']}.{_short(ns)}",
        )


def reject_merge(
    conn: Any,
    identity: dict[str, Any],
    proposal_id: str,
    *,
    publish: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if identity.get("iss") != "edge":
        raise NamespaceError("CONFIRM_NEEDS_EDGE", 403)
    moment = now or _now()
    view = _load_proposal(conn, identity, proposal_id, moment)
    if identity["principal"] not in view["parties"]:
        raise NamespaceError("NS_FORBIDDEN", 403)
    if view["status"] == "executed":
        raise NamespaceError("PROPOSAL_CLOSED", 409)
    from_row = _load_ns(conn, view["from_ns"])
    to_row = _load_ns(conn, view["to_ns"])
    _parties, namespaces = _affected(conn, from_row, to_row)
    for ns in namespaces:
        _emit(
            publish,
            event_type="lar.ns.merge_rejected",
            namespace=ns,
            principal=identity["principal"],
            data={
                "proposal_id": proposal_id,
                "from_ns": view["from_ns"],
                "to_ns": view["to_ns"],
                "principal": identity["principal"],
                "status": "rejected",
            },
            at=moment,
            subject=proposal_id,
            idempotency_key=f"mr.{proposal_id}.{_short(ns)}",
        )
    conn.commit()
    return {"proposal_id": proposal_id, "status": "rejected", "executed": False}


def _scan_device(conn: Any, device_id: str, since: datetime) -> list[dict[str, Any]]:
    """Read-only cross-namespace scan as lar_backup. Returns ids and times only."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_backup")
        rows = conn.execute(
            """
            SELECT ns, principal, started_at, ended_at, auth_method
            FROM lar.ns_sessions
            WHERE device_id = %s
              AND (ended_at IS NULL OR started_at >= %s)
            ORDER BY started_at
            """,
            (device_id, since),
        ).fetchall()
    found = []
    for ns, principal, started_at, ended_at, auth_method in rows:
        if started_at is not None and started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        if ended_at is not None and ended_at.tzinfo is None:
            ended_at = ended_at.replace(tzinfo=timezone.utc)
        found.append(
            {
                "ns": ns,
                "principal": principal,
                "started_at": started_at,
                "ended_at": ended_at,
                "auth_method": auth_method,
            }
        )
    return found


def spool_directory(inbox: Path | None = None) -> Path | None:
    if inbox is not None:
        inbox.mkdir(parents=True, exist_ok=True)
        return inbox
    env = os.environ.get("LAR_FLOOR_INBOX")
    if env:
        path = Path(env)
        path.mkdir(parents=True, exist_ok=True)
        return path
    default = Path("/var/spool/lar-floor/inbox")
    if default.is_dir():
        return default
    return None


def write_spool(record: dict[str, Any], inbox: Path | None = None) -> Path | None:
    directory = spool_directory(inbox)
    if directory is None:
        return None
    if record.get("severity") == "freeze":
        raise NamespaceError("SPOOL_SEVERITY", 500)
    path = directory / f"{record['id']}.json"
    path.write_text(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")
    return path


def evaluate_session_leak(
    conn: Any,
    *,
    device_id: str,
    namespace: str,
    principal: str,
    publish: Any = None,
    now: datetime | None = None,
    inbox: Path | None = None,
) -> dict[str, Any]:
    moment = now or _now()
    since = moment - SWITCH_WINDOW
    rows = _scan_device(conn, device_id, since)
    switches = [
        row
        for row in rows
        if row["auth_method"] in {"reauth", "switch"} and row["started_at"] is not None and row["started_at"] >= since
    ]
    open_principals = {row["principal"] for row in rows if row["ended_at"] is None and row["principal"]}
    overlap = len(open_principals) >= 2
    fired = len(switches) > SWITCH_LIMIT or overlap
    result = {
        "fired": fired,
        "switch_count": len(switches),
        "overlap": overlap,
        "window_s": int(SWITCH_WINDOW.total_seconds()),
        "spool": None,
    }
    if not fired:
        return result
    stored = _emit(
        publish,
        event_type="lar.ns.session.suspicious",
        namespace=namespace,
        principal=principal,
        data={
            "device_id": device_id,
            "switch_count": len(switches),
            "window_s": int(SWITCH_WINDOW.total_seconds()),
            "overlap": overlap,
            "principal_count": len(open_principals) if overlap else len({row["principal"] for row in switches}),
            "status": "suspicious",
        },
        at=moment,
        subject=device_id,
    )
    event_id = stored.get("event_id") or stored.get("id")
    record = {
        "id": event_id,
        "kind": "lar.ns.session.suspicious",
        "severity": "alert",
        "device_id": device_id,
        "switch_count": len(switches),
        "window_s": int(SWITCH_WINDOW.total_seconds()),
        "overlap": overlap,
        "namespace": namespace,
        "ts": _stamp(moment),
    }
    path = write_spool(record, inbox)
    result["event_id"] = event_id
    result["spool"] = str(path) if path else None
    conn.commit()
    return result


def _end_other_sessions(conn: Any, device_id: str, keep_principal: str, moment: datetime) -> None:
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_backup")
        rows = conn.execute(
            """
            SELECT id, ns FROM lar.ns_sessions
            WHERE device_id = %s AND ended_at IS NULL AND principal IS DISTINCT FROM %s
            """,
            (device_id, keep_principal),
        ).fetchall()
    for session_id, ns in rows:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
            conn.execute(
                "UPDATE lar.ns_sessions SET ended_at = %s WHERE id = %s AND ended_at IS NULL",
                (moment, session_id),
            )


def _insert_session(conn: Any, *, ns: str, principal: str, device_id: str, moment: datetime) -> str:
    from ulid import ULID

    session_id = str(ULID())
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
        conn.execute(
            """
            INSERT INTO lar.ns_sessions (id, ns, device_id, principal, started_at, auth_method)
            VALUES (%s, %s, %s, %s, %s, 'reauth')
            """,
            (session_id, ns, device_id, principal, moment),
        )
    return session_id


def _reauth_challenge(target: str) -> dict[str, Any]:
    return {
        "status": "reauth_required",
        "switched": False,
        "logout": False,
        "target_principal": target,
        "challenge": {
            "methods": ["pocket-id-oidc", "passkey"],
            "oidc": {"provider": "pocket-id", "prompt": "login"},
            "passkey": {"ceremony": "authentication"},
        },
    }


def switch_namespace(
    conn: Any,
    identity: dict[str, Any],
    body: dict[str, Any],
    *,
    publish: Any = None,
    now: datetime | None = None,
    inbox: Path | None = None,
) -> dict[str, Any]:
    target = validate_principal(str(body.get("target_principal") or ""))
    device_id = str(body.get("device_id") or "")
    fresh = any(item in FRESH_AMR for item in identity.get("amr") or [])
    if identity.get("iss") != "edge" or not fresh or identity["principal"] != target:
        if identity.get("iss") == "edge" and fresh and identity["principal"] != target:
            raise NamespaceError("TARGET_MISMATCH", 403)
        return _reauth_challenge(target)
    if not DEVICE_RE.fullmatch(device_id):
        raise NamespaceError("DEVICE_REQUIRED", 400)
    homes = _person_namespaces(conn, target)
    if len(homes) != 1:
        raise NamespaceError("NS_UNKNOWN", 404)
    if identity["ns"] != homes[0]:
        raise NamespaceError("NS_MISMATCH", 403)
    moment = now or _now()
    _end_other_sessions(conn, device_id, target, moment)
    session_id = _insert_session(conn, ns=identity["ns"], principal=target, device_id=device_id, moment=moment)
    _emit(
        publish,
        event_type="lar.ns.switched",
        namespace=identity["ns"],
        principal=target,
        data={"device_id": device_id, "session_id": session_id, "status": "switched"},
        at=moment,
        subject=session_id,
    )
    leak = evaluate_session_leak(
        conn,
        device_id=device_id,
        namespace=identity["ns"],
        principal=target,
        publish=publish,
        now=moment,
        inbox=inbox,
    )
    conn.commit()
    return {
        "status": "switched",
        "switched": True,
        "logout": False,
        "cache_clear": True,
        "ns": identity["ns"],
        "principal": target,
        "session_id": session_id,
        "suspicious": leak["fired"],
    }


def _connect(request: Request) -> Any:
    factory = getattr(request.app.state, "ns_conn_factory", None)
    if factory is not None:
        return factory()
    from lar_bus import database_url

    url = database_url()
    if not url:
        raise HTTPException(status_code=503, detail="NO_DATABASE")
    import psycopg

    return psycopg.connect(url)


def _call(request: Request, fn: Any) -> Any:
    conn = _connect(request)
    try:
        result = fn(conn)
        conn.commit()
        return result
    except NamespaceError as exc:
        conn.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _identity(
    request: Request,
    token: str | None,
    ns_header: str | None,
    *,
    confirm: bool,
) -> dict[str, Any]:
    verifier = getattr(request.app.state, "verifier", None)
    if verifier is None:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    try:
        return authenticate(
            verifier,
            token,
            ns_header,
            confirm=confirm,
            forwarded=ignored_forwarded_headers(request.headers),
        )
    except NamespaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


def _clock(request: Request) -> datetime:
    return _now(getattr(request.app.state, "ns_clock", None))


def _inbox(request: Request) -> Path | None:
    inbox = getattr(request.app.state, "ns_inbox", None)
    return Path(inbox) if inbox else None


@router.get("/lar/v1/ns/whoami")
def http_whoami(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    return _call(request, lambda conn: whoami(conn, identity))


@router.get("/lar/v1/ns/sessions")
def http_sessions(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    return {"sessions": _call(request, lambda conn: list_sessions(conn, identity))}


@router.post("/lar/v1/ns")
def http_create(
    body: CreateBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(request, lambda conn: create_namespace(conn, identity, body.model_dump()))


@router.post("/lar/v1/ns/confirm")
def http_confirm_ns(
    body: JoinBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(request, lambda conn: confirm_namespace(conn, identity, body.ns))


@router.post("/lar/v1/ns/join")
def http_join(
    body: JoinBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(request, lambda conn: join_namespace(conn, identity, body.ns, body.principal))


@router.post("/lar/v1/ns/merge-proposals")
def http_merge(
    body: MergeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(
        request,
        lambda conn: propose_merge(conn, identity, body.model_dump(), publish=_publisher(request), at=_clock(request)),
    )


@router.post("/lar/v1/ns/merge-proposals/{proposal_id}/confirm")
def http_merge_confirm(
    proposal_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(
        request,
        lambda conn: confirm_merge(
            conn, identity, proposal_id, publish=_publisher(request), now=_clock(request)
        ),
    )


@router.post("/lar/v1/ns/merge-proposals/{proposal_id}/reject")
def http_merge_reject(
    proposal_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _call(
        request,
        lambda conn: reject_merge(conn, identity, proposal_id, publish=_publisher(request), now=_clock(request)),
    )


@router.post("/lar/v1/ns/switch")
def http_switch(
    body: SwitchBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    x_lar_device: str | None = Header(default=None, alias="X-Lar-Device"),
) -> dict[str, Any]:
    identity = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    payload = body.model_dump()
    if not payload.get("device_id"):
        payload["device_id"] = x_lar_device
    return _call(
        request,
        lambda conn: switch_namespace(
            conn,
            identity,
            payload,
            publish=_publisher(request),
            now=_clock(request),
            inbox=_inbox(request),
        ),
    )


def _publisher(request: Request) -> Any:
    return getattr(request.app.state, "publish", None)
