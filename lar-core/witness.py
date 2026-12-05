"""Accountable witness (item 66).

Why this exists: for a decision that matters, the owner should be able to
show later what was known, what Lar recommended, what they chose, and what
dissent was raised. That record is theirs.

The gate is opt-in per decision category, retrieval and export only by the
namespace owner, and a signature from a witness key lar_core cannot read.
A category stays off until an iss=edge token opts into that category.
Joint namespaces stay closed until every member has opted into the category.
Prose stays on the witness row. Events carry ids, hashes, and enums only.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from jsonschema import Draft202012Validator, ValidationError
from ulid import ULID

from lar_bus import new_envelope, publish
from namespaces import NamespaceError, validate_ns

SCHEMA_ID = "lar://schemas/witness/1"
CATEGORIES = ("financial>1000", "medical", "legal", "employment", "housing")
GENESIS = b"lar-witness-genesis\n"
EVENT_RECORDED = "lar.witness.recorded"
EVENT_EXPORTED = "lar.witness.exported"
_STATUS = {
    "RATE_LIMITED": 429,
    "CHAIN_REJECTED": 409,
    "ANCHOR_UNVERIFIED": 409,
    "NOT_A_RECORD": 400,
    "WITNESS_KEY_PARKED": 503,
    "WITNESS_UNAVAILABLE": 503,
    "HOST_PATH_REFUSED": 503,
}
_REAL_ROOTS = ("/var/lib/lar-witness", "/var/lib/lar-floor", "/etc/lar-floor", "/etc/lar")
_SCHEMA: dict[str, Any] | None = None


class WitnessError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def canonical_bytes(body: dict[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("utf-8")


def content_hash(record: dict[str, Any]) -> str:
    body = {key: value for key, value in record.items() if key != "hash"}
    return "sha256:" + hashlib.sha256(canonical_bytes(body)).hexdigest()


def genesis_hash(ns: str) -> str:
    return "sha256:" + hashlib.sha256(GENESIS + ns.encode("utf-8") + b"\n").hexdigest()


def _repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/schemas/witness.json").is_file():
            return parent
    raise WitnessError("schema_missing", 500)


def _schema() -> dict[str, Any]:
    global _SCHEMA
    if _SCHEMA is None:
        path = _repo_root() / "personal-assistant/lar/schemas/witness.json"
        _SCHEMA = json.loads(path.read_text(encoding="utf-8"))
        if _SCHEMA.get("$id") != SCHEMA_ID:
            raise WitnessError("schema_missing", 500)
    return _SCHEMA


def _stamp(moment: datetime | None = None) -> str:
    clock = moment or datetime.now(timezone.utc)
    return clock.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_text(path: Path) -> str:
    if not path.is_file():
        return ""
    resolved = str(path.resolve())
    if os.environ.get("LAR_WITNESS_ALLOW_HOST") != "1":
        for root in _REAL_ROOTS:
            if resolved == root or resolved.startswith(root + "/"):
                return ""
    return path.read_text(encoding="utf-8")


def _log_path() -> Path:
    return Path(os.environ.get("LAR_WITNESS_LOG", "/var/lib/lar-witness/log/signatures.jsonl"))


def _anchors_path() -> Path:
    return Path(os.environ.get("LAR_WITNESS_ANCHORS", "/var/lib/lar-floor/witness/anchors.jsonl"))


def _pub_path() -> Path:
    return Path(os.environ.get("LAR_WITNESS_ANCHOR_PUB", "/etc/lar-floor/anchor.pub"))


def last_signed(ns: str) -> tuple[str, int]:
    path = _log_path()
    if not path.is_file():
        return genesis_hash(ns), 0
    last: dict[str, Any] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if isinstance(row, dict) and row.get("ns") == ns:
            last = row
    if last is None:
        return genesis_hash(ns), 0
    return str(last["hash"]), int(last["seq"])


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _minisig(sig: str, key_id: str) -> str:
    return (
        "untrusted comment: signature from lar witness\n"
        f"{sig}\n"
        f"trusted comment: {key_id}\n"
        f"{sig}\n"
    )


class WitnessStore:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def opt_in(self, ns: str, category: str, *, iss: str, sub: str) -> dict[str, Any]:
        ns = self._ns(ns)
        if iss != "edge":
            raise WitnessError("CONFIRM_NEEDS_EDGE", 403)
        if category not in CATEGORIES:
            raise WitnessError("bad_category", 400)
        with self.conn.transaction():
            kind, principals = self._namespace(ns)
            if sub not in principals:
                raise WitnessError("NOT_OWNER", 403)
            self._use(ns)
            self.conn.execute(
                """
                INSERT INTO lar.witness_opt_ins (ns, category, principal, status)
                VALUES (%s, %s, %s, 'on')
                ON CONFLICT (ns, category, principal)
                DO UPDATE SET status = 'on', updated_at = now()
                """,
                (ns, category, sub),
            )
        return {"category": category, "on": self._open(ns, category, kind, principals)}

    def opt_state(self, ns: str, *, iss: str, sub: str) -> dict[str, Any]:
        ns = self._ns(ns)
        with self.conn.transaction():
            kind, principals = self._owner(ns, iss, sub)
            categories = [
                {"category": category, "on": self._open(ns, category, kind, principals)}
                for category in CATEGORIES
            ]
        return {"categories": categories}

    def record(self, ns: str, body: dict[str, Any], *, iss: str, sub: str) -> dict[str, Any]:
        del iss, sub
        ns = self._ns(ns)
        category = body.get("category")
        if category not in CATEGORIES:
            raise WitnessError("bad_category", 400)
        with self.conn.transaction():
            kind, principals = self._namespace(ns)
            if not self._open(ns, category, kind, principals):
                if kind == "joint":
                    raise WitnessError("JOINT_OPT_IN", 403)
                raise WitnessError("CATEGORY_OFF", 403)
        built, prose, secrets = self._build(ns, body)
        payload = canonical_bytes(built)
        signed = self._sign(ns, payload)
        if signed.get("head_hash") != built["hash"]:
            raise WitnessError("CHAIN_REJECTED", 409)
        activity_id = str(ULID())
        with self.conn.transaction():
            self._use(ns)
            self.conn.execute(
                """
                INSERT INTO lar.witness_records (
                  witness_id, ns, decision_id, category, seq, prev_hash, hash,
                  record, prose, sig, key_id, unanchored
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
                """,
                (
                    built["witness_id"],
                    ns,
                    built["decision_id"],
                    category,
                    int(signed["seq"]),
                    built["prev_hash"],
                    built["hash"],
                    json.dumps(built, separators=(",", ":"), sort_keys=True),
                    json.dumps(prose, separators=(",", ":"), sort_keys=True),
                    signed["sig"],
                    signed["key_id"],
                    bool(signed["unanchored"]),
                ),
            )
            self.conn.execute(
                """
                INSERT INTO lar.activity (
                  activity_id, ns, actor, action, target, side_effect_class, outcome, why
                ) VALUES (%s, %s, 'lar', 'witness.sign', %s, 'commit', 'succeeded', 'witness_sign')
                """,
                (activity_id, ns, built["witness_id"]),
            )
            event_id = self._emit(
                EVENT_RECORDED,
                ns,
                built["witness_id"],
                {
                    "witness_id": built["witness_id"],
                    "decision_id": built["decision_id"],
                    "category": category,
                    "hash": built["hash"],
                    "prev_hash": built["prev_hash"],
                    "seq": int(signed["seq"]),
                    "unanchored": bool(signed["unanchored"]),
                },
                secrets,
            )
            self.conn.execute("RESET ROLE")
            self.conn.execute(
                "UPDATE lar.activity SET event_id = %s WHERE activity_id = %s AND ns = %s",
                (event_id, activity_id, ns),
            )
        return {
            "schema": SCHEMA_ID,
            "witness_id": built["witness_id"],
            "decision_id": built["decision_id"],
            "category": category,
            "prev_hash": built["prev_hash"],
            "hash": built["hash"],
            "seq": int(signed["seq"]),
            "unanchored": bool(signed["unanchored"]),
            "record": built,
        }

    def get_record(self, ns: str, witness_id: str, *, iss: str, sub: str) -> dict[str, Any]:
        ns = self._ns(ns)
        with self.conn.transaction():
            kind, principals = self._owner(ns, iss, sub)
            row = self._fetch(ns, witness_id)
            if row is None:
                raise WitnessError("not_found", 404)
            if kind == "joint" and not self._open(ns, row["category"], kind, principals):
                raise WitnessError("JOINT_OPT_IN", 403)
        return row

    def export(
        self,
        ns: str,
        *,
        iss: str,
        sub: str,
        ids: list[str] | None,
        span: dict[str, int] | None,
    ) -> dict[str, Any]:
        ns = self._ns(ns)
        if iss != "edge":
            raise WitnessError("CONFIRM_NEEDS_EDGE", 403)
        if (ids is None) == (span is None):
            raise WitnessError("bad_export", 400)
        with self.conn.transaction():
            kind, principals = self._owner(ns, iss, sub)
            self._use(ns)
            if ids is not None:
                if not ids or len(ids) > 100:
                    raise WitnessError("bad_export", 400)
                rows = self.conn.execute(
                    """
                    SELECT witness_id, category, seq, record, prose, sig, key_id, unanchored
                    FROM lar.witness_records
                    WHERE ns = %s AND witness_id = ANY(%s)
                    ORDER BY seq
                    """,
                    (ns, ids),
                ).fetchall()
                if len(rows) != len(set(ids)):
                    raise WitnessError("not_found", 404)
            else:
                start = int(span["from_seq"])
                end = int(span["to_seq"])
                if start < 1 or end < start:
                    raise WitnessError("bad_export", 400)
                rows = self.conn.execute(
                    """
                    SELECT witness_id, category, seq, record, prose, sig, key_id, unanchored
                    FROM lar.witness_records
                    WHERE ns = %s AND seq >= %s AND seq <= %s
                    ORDER BY seq
                    """,
                    (ns, start, end),
                ).fetchall()
                if not rows:
                    raise WitnessError("not_found", 404)
            if kind == "joint":
                for category in {row[1] for row in rows}:
                    if not self._open(ns, category, kind, principals):
                        raise WitnessError("JOINT_OPT_IN", 403)
        records = []
        prose_map: dict[str, Any] = {}
        signatures = []
        files: dict[str, str] = {}
        secrets: list[str] = []
        for witness_id, category, seq, record, prose, sig, key_id, unanchored in rows:
            body = _json(record)
            prose_body = _json(prose) or {}
            records.append(body)
            prose_map[witness_id] = prose_body
            signatures.append(
                {
                    "witness_id": witness_id,
                    "sig": sig,
                    "key_id": key_id,
                    "seq": seq,
                    "unanchored": unanchored,
                }
            )
            files[f"{witness_id}.minisig"] = _minisig(sig, key_id)
            secrets.extend(_prose_strings(prose_body))
        anchor_text = _safe_text(_anchors_path())
        anchors = []
        for line in anchor_text.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("ns") == ns:
                anchors.append(row)
        pub = _safe_text(_pub_path())
        files["anchors.jsonl"] = "".join(
            json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n" for row in anchors
        )
        files["anchor.pub"] = pub
        bundle = {
            "schema": SCHEMA_ID,
            "records": records,
            "prose": prose_map,
            "signatures": signatures,
            "anchors": anchors,
            "anchor_pub": pub,
            "files": files,
        }
        digest = "sha256:" + hashlib.sha256(
            json.dumps([row["witness_id"] for row in signatures], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        with self.conn.transaction():
            self._use(ns)
            self._emit(
                EVENT_EXPORTED,
                ns,
                "ex" + str(ULID()),
                {"count": len(records), "bundle_sha256": digest},
                secrets,
            )
        return bundle

    def _build(self, ns: str, body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
        witness_id = "wr_" + str(ULID())
        prev, _seq = last_signed(ns)
        prose: dict[str, Any] = {}
        secrets: list[str] = []
        record: dict[str, Any] = {
            "witness_id": witness_id,
            "ns": ns,
            "decision_id": str(body.get("decision_id") or ""),
            "category": body["category"],
            "prev_hash": prev,
        }
        decided = body.get("decided_at") or _stamp()
        record["decided_at"] = decided
        info = []
        info_prose: dict[str, str] = {}
        for index, item in enumerate(body.get("information_available") or []):
            if not isinstance(item, dict):
                raise WitnessError("bad_record", 400)
            ref = str(item.get("ref") or "")
            summary = item.get("summary")
            digest = item.get("sha256")
            if isinstance(summary, str) and summary:
                computed = _sha(summary)
                if digest is not None and digest != computed:
                    raise WitnessError("bad_record", 400)
                digest = computed
                info_prose[ref] = summary
                secrets.append(summary)
            entry: dict[str, Any] = {"ref": ref, "sha256": digest}
            if item.get("class"):
                entry["class"] = item["class"]
            if ref in info_prose:
                entry["summary_ref"] = f"lar://witness/{witness_id}#info-{index}"
            info.append(entry)
        if info:
            record["information_available"] = info
        if info_prose:
            prose["information"] = info_prose
        recommendation = body.get("recommendation")
        if isinstance(recommendation, dict):
            text = recommendation.get("text")
            row: dict[str, Any] = {"by": recommendation.get("by") or "lar"}
            if isinstance(text, str) and text:
                prose["recommendation"] = text
                secrets.append(text)
                row["text_ref"] = f"lar://witness/{witness_id}#recommendation"
            if recommendation.get("confidence"):
                row["confidence"] = recommendation["confidence"]
            if recommendation.get("ref"):
                row["ref"] = recommendation["ref"]
            record["recommendation"] = row
        choice = body.get("choice")
        if isinstance(choice, dict):
            text = choice.get("text")
            row = {"by": choice.get("by") or "owner"}
            if isinstance(text, str) and text:
                prose["choice"] = text
                secrets.append(text)
                row["text_ref"] = f"lar://witness/{witness_id}#choice"
            if choice.get("ref"):
                row["ref"] = choice["ref"]
            record["choice"] = row
        dissent = body.get("dissent") or []
        if dissent:
            cleaned = []
            for item in dissent:
                if not isinstance(item, dict):
                    raise WitnessError("bad_record", 400)
                entry = {"dissent_id": item.get("dissent_id"), "raised": bool(item.get("raised"))}
                if item.get("owner_choice"):
                    entry["owner_choice"] = item["owner_choice"]
                cleaned.append(entry)
            record["dissent"] = cleaned
        if body.get("simulation_ref"):
            record["simulation_ref"] = body["simulation_ref"]
        roads = body.get("road_not_taken_refs") or []
        if roads:
            record["road_not_taken_refs"] = list(roads)
        record["hash"] = content_hash(record)
        try:
            Draft202012Validator(_schema()).validate(record)
        except ValidationError as exc:
            raise WitnessError("bad_record", 400) from exc
        return record, prose, secrets

    def _sign(self, ns: str, payload: bytes) -> dict[str, Any]:
        from stages import get
        from stages.placeholders import WitnessUnavailable

        try:
            signed = get("witness_sign")(ns, payload)
        except WitnessUnavailable as exc:
            code = str(exc).strip() or "WITNESS_UNAVAILABLE"
            raise WitnessError(code, _STATUS.get(code, 503)) from exc
        if not isinstance(signed, dict) or "sig" not in signed or "key_id" not in signed:
            raise WitnessError("WITNESS_UNAVAILABLE", 503)
        signed.setdefault("unanchored", True)
        signed.setdefault("seq", 0)
        signed.setdefault("head_hash", "")
        return signed

    def _fetch(self, ns: str, witness_id: str) -> dict[str, Any] | None:
        self._use(ns)
        found = self.conn.execute(
            """
            SELECT category, seq, record, prose, sig, key_id, unanchored, prev_hash, hash
            FROM lar.witness_records
            WHERE ns = %s AND witness_id = %s
            """,
            (ns, witness_id),
        ).fetchone()
        if found is None:
            return None
        return {
            "schema": SCHEMA_ID,
            "witness_id": witness_id,
            "category": found[0],
            "seq": found[1],
            "record": _json(found[2]),
            "prose": _json(found[3]) or {},
            "sig": found[4],
            "key_id": found[5],
            "unanchored": found[6],
            "prev_hash": found[7],
            "hash": found[8],
        }

    def _namespace(self, ns: str) -> tuple[str, list[str]]:
        row = self.conn.execute(
            "SELECT kind, principals FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
        if row is None:
            raise WitnessError("unknown_namespace", 404)
        return str(row[0]), list(row[1] or [])

    def _owner(self, ns: str, iss: str, sub: str) -> tuple[str, list[str]]:
        if iss != "edge":
            raise WitnessError("NOT_OWNER", 403)
        kind, principals = self._namespace(ns)
        if sub not in principals:
            raise WitnessError("NOT_OWNER", 403)
        return kind, principals

    def _opted(self, ns: str, category: str) -> set[str]:
        rows = self.conn.execute(
            """
            SELECT principal FROM lar.witness_opt_ins
            WHERE ns = %s AND category = %s AND status = 'on'
            """,
            (ns, category),
        ).fetchall()
        return {row[0] for row in rows}

    def _open(self, ns: str, category: str, kind: str, principals: list[str]) -> bool:
        opted = self._opted(ns, category)
        if kind == "joint":
            return bool(principals) and all(principal in opted for principal in principals)
        return any(principal in opted for principal in principals)

    def _use(self, ns: str) -> None:
        self.conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))

    def _ns(self, ns: str) -> str:
        try:
            return validate_ns(ns)
        except NamespaceError as exc:
            raise WitnessError(exc.code, exc.status) from exc

    def _emit(
        self,
        event_type: str,
        ns: str,
        subject: str,
        data: dict[str, Any],
        secrets: list[str],
    ) -> str:
        if event_type not in {EVENT_RECORDED, EVENT_EXPORTED}:
            raise WitnessError("bad_event", 500)
        for value in data.values():
            if isinstance(value, (dict, list)):
                raise WitnessError("event_has_content", 500)
            if isinstance(value, str) and (" " in value or "\n" in value or len(value) > 200):
                raise WitnessError("event_has_content", 500)
        blob = json.dumps(data, sort_keys=True)
        for secret in secrets:
            if secret and secret in blob:
                raise WitnessError("event_has_content", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/witness",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject,
            idempotency_key=subject if event_type == EVENT_RECORDED else subject[:128],
        )
        result = publish(envelope, conn=self.conn)
        return str(result["event_id"])


def _prose_strings(prose: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("recommendation", "choice"):
        value = prose.get(key)
        if isinstance(value, str) and value:
            found.append(value)
    info = prose.get("information")
    if isinstance(info, dict):
        found.extend(value for value in info.values() if isinstance(value, str) and value)
    return found
