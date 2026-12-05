"""Versioned memory records (item 11).

Person and standing-decision records stay proposed until the owner confirms.
An inferred record never becomes active on its own and never supersedes a
higher authority. Rows are not rewritten in place: a change inserts version
n+1. Statement text stays in the encrypted record and out of the event bus.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_KEYBYTES, crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
from ulid import ULID

import secrets as lar_secrets
from lar_bus import new_envelope, publish
from namespaces import ensure_memory_collection, memory_collection

KINDS = (
    "routine",
    "person",
    "standing_decision",
    "preference",
    "fact",
    "project",
    "commitment",
    "voice",
    "bootstrap",
)
AUTHORITIES = ("owner_stated", "owner_confirmed", "inferred")
PRIVACY = ("local_only", "tailnet", "cloud_ok")
SENSITIVITY = ("public", "personal", "sensitive", "secret")
REASONS = ("corrected", "changed_in_world", "merged", "expired", "refuted")
GATED_KINDS = frozenset({"person", "standing_decision"})
AUTHORITY_RANK = {"inferred": 0, "owner_confirmed": 1, "owner_stated": 2}
AUTHORITY_WEIGHT = {"owner_stated": 1.0, "owner_confirmed": 0.75, "inferred": 0.4}
PRIVACY_RANK = {"cloud_ok": 0, "tailnet": 1, "local_only": 2}
TOMBSTONE = "[retracted]"
CONTRADICTION_COSINE = 0.9
EVENT_DATA_KEYS = ("record_id", "lineage_id", "version", "kind", "authority", "status")
_COLUMNS = (
    "id",
    "ns",
    "lineage_id",
    "version",
    "kind",
    "subject_refs",
    "statement",
    "structured",
    "scope",
    "privacy_class",
    "sensitivity",
    "source",
    "authority",
    "confidence",
    "evidence_count",
    "status",
    "valid_from",
    "valid_to",
    "supersedes",
    "superseded_by",
    "supersession_reason",
    "decay_half_life_days",
    "last_used_at",
    "embedding_id",
    "key_id",
    "created_at",
)


class MemoryStoreError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class MemoryIndex:
    """In-memory Qdrant stand-in. Payloads carry record ids only."""

    def __init__(self) -> None:
        self.points: dict[str, dict[str, dict[str, Any]]] = {}

    def create_collection(self, collection_name: str) -> None:
        if collection_name == "lar_memory":
            raise MemoryStoreError("shared_collection_forbidden", 400)
        self.points.setdefault(collection_name, {})

    def upsert(self, collection: str, point_id: str, vector: list[float], payload: dict[str, Any]) -> None:
        allowed = {"record_id", "lineage_id", "ns"}
        if set(payload) - allowed:
            raise MemoryStoreError("qdrant_payload_has_text", 400)
        self.create_collection(collection)
        self.points[collection][point_id] = {"vector": list(vector), "payload": dict(payload)}

    def delete(self, collection: str, point_id: str) -> None:
        self.points.get(collection, {}).pop(point_id, None)

    def query(self, collection: str, vector: list[float], limit: int) -> list[tuple[float, str, dict[str, Any]]]:
        found = []
        for point_id, item in self.points.get(collection, {}).items():
            found.append((cosine(vector, item["vector"]), point_id, item["payload"]))
        found.sort(key=lambda item: item[0], reverse=True)
        return found[:limit]


def hash_embed(text: str, dims: int = 384) -> list[float]:
    """Deterministic stand-in used when the baked model is not loaded."""
    raw = text.encode("utf-8")
    blocks = bytearray()
    counter = 0
    while len(blocks) < dims * 4:
        blocks.extend(hashlib.blake2s(raw + counter.to_bytes(4, "big")).digest())
        counter += 1
    values = []
    for index in range(dims):
        chunk = bytes(blocks[index * 4:(index + 1) * 4])
        values.append(int.from_bytes(chunk, "big") / 2**32 * 2 - 1)
    return _unit(values)


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _unit(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


def retrieval_score(similarity: float, authority: str, evidence_count: int, valid_from: datetime, now: datetime, half_life_days: int | None) -> float:
    return (
        0.55 * similarity
        + 0.2 * AUTHORITY_WEIGHT[authority]
        + 0.15 * recency_decay(valid_from, now, half_life_days)
        + 0.1 * use_freq(evidence_count)
    )


def recency_decay(valid_from: datetime, now: datetime, half_life_days: int | None) -> float:
    if not half_life_days:
        return 1.0
    age_days = max(0.0, (now - valid_from).total_seconds() / 86400)
    return math.exp(-math.log(2) * age_days / half_life_days)


def use_freq(evidence_count: int) -> float:
    return min(1.0, max(0, evidence_count) / 10)


def privacy_allows(record_class: str, route_privacy: str) -> bool:
    return PRIVACY_RANK[record_class] <= PRIVACY_RANK[route_privacy]


def activation_status(kind: str, authority: str, content_trust: str) -> str:
    """Active only for an owner-stated record that is not a gated kind.

    Inferred memory, untrusted content, person records and standing decisions
    stay proposed. The owner confirms those through the gate.
    """
    if content_trust == "untrusted" or authority == "inferred" or kind in GATED_KINDS:
        return "proposed"
    if authority in {"owner_stated", "owner_confirmed"}:
        return "active"
    return "proposed"


def _pack(nonce: bytes, ciphertext: bytes) -> str:
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def _unpack(packed: str) -> tuple[bytes, bytes]:
    raw = base64.b64decode(packed.encode("ascii"))
    size = crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
    return raw[:size], raw[size:]


def _aad(ns: str, record_id: str) -> bytes:
    return f"{ns}:{record_id}".encode("utf-8")


def _now_default() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise MemoryStoreError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _check_choice(value: str, choices: tuple[str, ...], code: str) -> str:
    if value not in choices:
        raise MemoryStoreError(code, 400)
    return value


def _public_source(source: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(source or {})
    kind = str(raw.get("type") or "owner")
    if kind not in {"chat", "edit", "sent_mail", "tool", "import", "owner"}:
        raise MemoryStoreError("bad_source", 400)
    public: dict[str, Any] = {"type": kind}
    event_id = raw.get("event_id")
    if event_id:
        public["event_id"] = str(event_id)
    return public


class Store:
    def __init__(
        self,
        conn: psycopg.Connection,
        index: MemoryIndex,
        kek: bytes,
        *,
        clock: Callable[[], datetime] | None = None,
        embed_fn: Callable[[str], list[float]] | None = None,
    ) -> None:
        self.conn = conn
        self.index = index
        self.kek = kek
        self.clock = clock or _now_default
        self.embed_fn = embed_fn or hash_embed

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def propose(self, ns: str, fields: dict[str, Any]) -> dict[str, Any]:
        return self._write(ns, fields, forced_status="proposed")

    def commit(self, ns: str, fields: dict[str, Any]) -> dict[str, Any]:
        return self._write(ns, fields, forced_status=None)

    def supersede(
        self,
        ns: str,
        lineage_id: str,
        statement: str,
        reason: str,
        authority: str,
        *,
        kind: str | None = None,
        content_trust: str = "trusted",
        fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = dict(fields or {})
        body.update(
            {
                "lineage_id": lineage_id,
                "statement": statement,
                "authority": authority,
                "supersession_reason": reason,
                "content_trust": content_trust,
            }
        )
        if kind:
            body["kind"] = kind
        return self.commit(ns, body)

    def retract(self, ns: str, lineage_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            self._refuse_tombstone(lineage_id)
            rows = self._lock(ns, lineage_id)
            if not rows:
                raise MemoryStoreError("not_found", 404)
            moment = self.now()
            latest = rows[-1]
            collection = memory_collection(ns)
            for row in rows:
                if row["status"] == "retracted":
                    continue
                statement_ct, structured_ct = self._seal_existing(
                    ns, row["id"], row["key_id"], TOMBSTONE, {}
                )
                self.conn.execute(
                    """
                    UPDATE lar.memory_records
                    SET statement = %s,
                        structured = %s::jsonb,
                        status = 'retracted',
                        valid_to = COALESCE(valid_to, %s),
                        embedding_id = NULL
                    WHERE id = %s AND lineage_id = %s
                    """,
                    (statement_ct, json.dumps(structured_ct), moment, row["id"], lineage_id),
                )
                if row["embedding_id"]:
                    self.index.delete(collection, row["embedding_id"])
            latest["status"] = "retracted"
            self._emit("lar.memory.record.retracted", latest, "trusted")
        view = self._load_public(ns, latest["id"])
        view["proposal"] = False
        view["gate"] = "confirm"
        return view

    def erase(self, ns: str, lineage_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self._lock(ns, lineage_id)
            if not rows and not self._tombstoned(lineage_id):
                raise MemoryStoreError("not_found", 404)
            captured = [
                {"key_id": row["key_id"], "statement": row["statement"], "record_id": row["id"]}
                for row in rows
            ]
            collection = memory_collection(ns)
            for row in rows:
                self.conn.execute(
                    """
                    INSERT INTO lar.shred_tombstones (key_id, record_ref)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (row["key_id"], lineage_id),
                )
                lar_secrets.shred_key(self.conn, ns, row["key_id"])
                if row["embedding_id"]:
                    self.index.delete(collection, row["embedding_id"])
            if rows:
                self.conn.execute(
                    "DELETE FROM lar.memory_records WHERE lineage_id = %s",
                    (lineage_id,),
                )
        return {"erased": True, "lineage_id": lineage_id, "ciphertext": captured}

    def restore_embedding(self, ns: str, lineage_id: str, statement: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            if self._tombstoned(lineage_id):
                return {"reembedded": False, "reason": "tombstone", "lineage_id": lineage_id}
        raise MemoryStoreError("restore_without_tombstone", 409)

    def as_of(self, ns: str, moment: datetime) -> list[dict[str, Any]]:
        moment = _as_utc(moment)
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self.conn.execute(
                f"""
                SELECT {", ".join(_COLUMNS)}
                FROM lar.memory_records
                WHERE valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)
                ORDER BY lineage_id, version
                """,
                (moment, moment),
            ).fetchall()
            return [self._public_row(self._mapping(row)) for row in rows]

    def list_records(
        self,
        ns: str,
        *,
        kind: str | None = None,
        status: str | None = None,
        subject_ref: str | None = None,
    ) -> list[dict[str, Any]]:
        """Namespace-scoped read. Callers must not copy statement text onto the bus."""
        clauses = ["ns = %s"]
        params: list[Any] = [ns]
        if kind is not None:
            _check_choice(kind, KINDS, "bad_kind")
            clauses.append("kind = %s")
            params.append(kind)
        if status is not None:
            if status not in {"proposed", "active", "superseded", "retracted", "expired"}:
                raise MemoryStoreError("bad_status", 400)
            clauses.append("status = %s")
            params.append(status)
        if subject_ref is not None:
            clauses.append("%s = ANY(subject_refs)")
            params.append(subject_ref)
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self.conn.execute(
                f"""
                SELECT {", ".join(_COLUMNS)}
                FROM lar.memory_records
                WHERE {" AND ".join(clauses)}
                ORDER BY created_at, version
                """,
                params,
            ).fetchall()
            return [self._public_row(self._mapping(row)) for row in rows]

    def history(self, ns: str, lineage_id: str) -> list[dict[str, Any]]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self.conn.execute(
                f"""
                SELECT {", ".join(_COLUMNS)}
                FROM lar.memory_records
                WHERE lineage_id = %s AND ns = %s
                ORDER BY version
                """,
                (lineage_id, ns),
            ).fetchall()
            if not rows:
                raise MemoryStoreError("not_found", 404)
            return [self._public_row(self._mapping(row)) for row in rows]

    def search(self, ns: str, query: str, route_privacy: str, k: int = 5) -> list[dict[str, Any]]:
        _check_choice(route_privacy, PRIVACY, "bad_privacy")
        if k < 1:
            raise MemoryStoreError("bad_k", 400)
        vector = self.embed_fn(query)
        collection = memory_collection(ns)
        ensure_memory_collection(ns, client=self.index)
        hits = self.index.query(collection, vector, max(k * 5, 20))
        found: list[dict[str, Any]] = []
        moment = self.now()
        with self.conn.transaction():
            _assume(self.conn, ns)
            for similarity, _point_id, payload in hits:
                if payload.get("ns") != ns:
                    continue
                row = self._by_id(ns, str(payload.get("record_id") or ""))
                if row is None or row["status"] != "active":
                    continue
                if not privacy_allows(row["privacy_class"], route_privacy):
                    continue
                view = self._public_row(row)
                view["score"] = retrieval_score(
                    similarity,
                    row["authority"],
                    int(row["evidence_count"]),
                    _as_utc(row["valid_from"]),
                    moment,
                    row["decay_half_life_days"],
                )
                view["similarity"] = similarity
                found.append(view)
        found.sort(key=lambda item: item["score"], reverse=True)
        return found[:k]

    def _write(self, ns: str, fields: dict[str, Any], *, forced_status: str | None) -> dict[str, Any]:
        statement = str(fields.get("statement") or "").strip()
        if not statement:
            raise MemoryStoreError("statement_required", 400)
        kind = _check_choice(str(fields.get("kind") or ""), KINDS, "bad_kind")
        authority = _check_choice(str(fields.get("authority") or "owner_stated"), AUTHORITIES, "bad_authority")
        privacy = _check_choice(str(fields.get("privacy_class") or "local_only"), PRIVACY, "bad_privacy")
        sensitivity = _check_choice(str(fields.get("sensitivity") or "personal"), SENSITIVITY, "bad_sensitivity")
        content_trust = str(fields.get("content_trust") or "trusted")
        if content_trust not in {"trusted", "untrusted"}:
            raise MemoryStoreError("bad_content_trust", 400)
        reason = fields.get("supersession_reason") or fields.get("reason") or "corrected"
        _check_choice(str(reason), REASONS, "bad_reason")
        confidence = float(fields.get("confidence") if fields.get("confidence") is not None else 0.8)
        if not 0 <= confidence <= 1:
            raise MemoryStoreError("bad_confidence", 400)
        structured = fields.get("structured") or {}
        if not isinstance(structured, dict):
            raise MemoryStoreError("bad_structured", 400)
        subject_refs = [str(item) for item in (fields.get("subject_refs") or [])]
        scope = str(fields.get("scope") or "owner")
        source = _public_source(fields.get("source") if isinstance(fields.get("source"), dict) else None)
        quote = None
        if isinstance(fields.get("source"), dict):
            quote = fields["source"].get("quote")
        half_life = fields.get("decay_half_life_days")
        requested = fields.get("lineage_id") or fields.get("id")

        with self.conn.transaction():
            _assume(self.conn, ns)
            lineage_id = str(requested) if requested else None
            current_rows: list[dict[str, Any]] = []
            if lineage_id:
                self._refuse_tombstone(lineage_id)
                current_rows = self._lock(ns, lineage_id)
                if not current_rows:
                    found = self._by_id(ns, lineage_id)
                    if found is None:
                        raise MemoryStoreError("not_found", 404)
                    lineage_id = str(found["lineage_id"])
                    self._refuse_tombstone(lineage_id)
                    current_rows = self._lock(ns, lineage_id)
            current = _active(current_rows) or (current_rows[-1] if current_rows else None)
            status = forced_status or activation_status(kind, authority, content_trust)
            blocked = current is not None and AUTHORITY_RANK[authority] < AUTHORITY_RANK[current["authority"]]
            if blocked:
                status = "proposed"
            retiring = (
                current is not None
                and str(reason) in {"refuted", "expired"}
                and not blocked
            )
            if retiring:
                status = "expired" if str(reason) == "expired" else "superseded"
            vector = self.embed_fn(statement)
            conflict = None
            if status == "active":
                conflict = self._conflict(ns, statement, vector, current["lineage_id"] if current else None)
                if conflict:
                    status = "proposed"
            version = 1 if current is None else int(current_rows[-1]["version"]) + 1
            lineage = str(lineage_id or ULID())
            evidence = 1
            if status == "active" and current is not None:
                evidence = int(current["evidence_count"]) + 1
                confidence = min(1.0, max(confidence, float(current["confidence"])))
            record_id = str(ULID())
            key_id = str(ULID())
            moment = self.now()
            close_previous = current is not None and current["status"] in {"active", "proposed"} and (
                status == "active" or retiring
            )
            if close_previous:
                previous_status = "expired" if retiring and str(reason) == "expired" else "superseded"
                self.conn.execute(
                    """
                    UPDATE lar.memory_records
                    SET status = %s,
                        valid_to = %s,
                        superseded_by = %s,
                        supersession_reason = %s
                    WHERE id = %s
                    """,
                    (previous_status, moment, record_id, str(reason), current["id"]),
                )
                if current["embedding_id"]:
                    self.index.delete(memory_collection(ns), current["embedding_id"])
                current["status"] = previous_status
                self._emit("lar.memory.record.superseded", current, content_trust)
            embedding_id = record_id if status == "active" else None
            statement_ct, structured_ct, dek = self._seal_new(
                ns, record_id, statement, structured, quote
            )
            lar_secrets.put_shred_key(self.conn, ns, key_id, dek, self.kek)
            self.conn.execute(
                """
                INSERT INTO lar.memory_records (
                  id, ns, lineage_id, version, kind, subject_refs, statement, structured,
                  scope, privacy_class, sensitivity, source, authority, confidence,
                  evidence_count, status, valid_from, supersedes, supersession_reason,
                  decay_half_life_days, embedding_id, key_id
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s::jsonb,
                  %s, %s, %s, %s::jsonb, %s, %s,
                  %s, %s, %s, %s, %s,
                  %s, %s, %s
                )
                """,
                (
                    record_id,
                    ns,
                    lineage,
                    version,
                    kind,
                    subject_refs,
                    statement_ct,
                    json.dumps(structured_ct),
                    scope,
                    privacy,
                    sensitivity,
                    json.dumps(source),
                    authority,
                    confidence,
                    evidence,
                    status,
                    moment,
                    current["id"] if current else None,
                    str(reason) if current else None,
                    half_life,
                    embedding_id,
                    key_id,
                ),
            )
            if status == "active" and embedding_id:
                ensure_memory_collection(ns, client=self.index)
                self.index.upsert(
                    memory_collection(ns),
                    embedding_id,
                    vector,
                    {"record_id": record_id, "lineage_id": lineage, "ns": ns},
                )
            stored = {
                "id": record_id,
                "ns": ns,
                "lineage_id": lineage,
                "version": version,
                "kind": kind,
                "authority": authority,
                "status": status,
                "privacy_class": privacy,
                "sensitivity": sensitivity,
            }
            event = "lar.memory.record.proposed" if status == "proposed" else "lar.memory.record.committed"
            self._emit(event, stored, content_trust)
        view = self._load_public(ns, record_id)
        view["proposal"] = status == "proposed"
        view["gate"] = "confirm" if status == "proposed" else None
        if conflict:
            view["conflict_lineage_id"] = conflict
        if blocked:
            view["blocked_authority"] = current["authority"] if current else None
        return view

    def _seal_new(
        self,
        ns: str,
        record_id: str,
        statement: str,
        structured: dict[str, Any],
        quote: Any,
    ) -> tuple[str, dict[str, str], bytes]:
        dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
        statement_ct, structured_ct = self._seal_with_dek(ns, record_id, dek, statement, structured, quote)
        return statement_ct, structured_ct, dek

    def _seal_existing(
        self,
        ns: str,
        record_id: str,
        key_id: str,
        statement: str,
        structured: dict[str, Any],
    ) -> tuple[str, dict[str, str]]:
        dek = lar_secrets.load_shred_key(self.conn, ns, key_id, self.kek)
        return self._seal_with_dek(ns, record_id, dek, statement, structured, None)

    def _seal_with_dek(
        self,
        ns: str,
        record_id: str,
        dek: bytes,
        statement: str,
        structured: dict[str, Any],
        quote: Any,
    ) -> tuple[str, dict[str, str]]:
        aad = _aad(ns, record_id)
        statement_nonce, statement_ct = lar_secrets.seal_with_key(
            json.dumps({"s": statement, "q": quote}, separators=(",", ":")).encode("utf-8"),
            dek,
            aad,
        )
        structured_nonce, structured_ct = lar_secrets.seal_with_key(
            json.dumps(structured, separators=(",", ":"), sort_keys=True).encode("utf-8"),
            dek,
            aad + b":structured",
        )
        return _pack(statement_nonce, statement_ct), {"ct": _pack(structured_nonce, structured_ct)}

    def _open_row(self, row: dict[str, Any]) -> dict[str, Any]:
        dek = lar_secrets.load_shred_key(self.conn, row["ns"], row["key_id"], self.kek)
        aad = _aad(row["ns"], row["id"])
        nonce, ciphertext = _unpack(row["statement"])
        opened = json.loads(lar_secrets.open_with_key(ciphertext, nonce, dek, aad))
        structured_raw = row["structured"]
        if isinstance(structured_raw, str):
            structured_raw = json.loads(structured_raw)
        packed = (structured_raw or {}).get("ct")
        if not packed:
            structured: dict[str, Any] = {}
        else:
            snonce, sct = _unpack(packed)
            structured = json.loads(lar_secrets.open_with_key(sct, snonce, dek, aad + b":structured"))
        source = dict(row["source"] or {})
        if opened.get("q"):
            source["quote"] = opened["q"]
        view = dict(row)
        view["statement"] = opened["s"]
        view["structured"] = structured
        view["source"] = source
        return view

    def _public_row(self, row: dict[str, Any]) -> dict[str, Any]:
        opened = self._open_row(row)
        return {
            "id": opened["id"],
            "ns": opened["ns"],
            "lineage_id": opened["lineage_id"],
            "version": int(opened["version"]),
            "kind": opened["kind"],
            "authority": opened["authority"],
            "status": opened["status"],
            "statement": opened["statement"],
            "structured": opened["structured"],
            "source": opened["source"],
            "scope": opened["scope"],
            "privacy_class": opened["privacy_class"],
            "sensitivity": opened["sensitivity"],
            "confidence": float(opened["confidence"]),
            "evidence_count": int(opened["evidence_count"]),
            "subject_refs": list(opened["subject_refs"] or []),
            "supersedes": opened["supersedes"],
            "superseded_by": opened["superseded_by"],
            "supersession_reason": opened["supersession_reason"],
            "embedding_id": opened["embedding_id"],
            "valid_from": _as_utc(opened["valid_from"]).isoformat(),
            "valid_to": _as_utc(opened["valid_to"]).isoformat() if opened["valid_to"] else None,
            "qdrant_collection": memory_collection(opened["ns"]),
        }

    def _load_public(self, ns: str, record_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._by_id(ns, record_id)
            if row is None:
                raise MemoryStoreError("not_found", 404)
            return self._public_row(row)

    def _conflict(self, ns: str, statement: str, vector: list[float], lineage_id: str | None) -> str | None:
        collection = memory_collection(ns)
        ensure_memory_collection(ns, client=self.index)
        for similarity, _point_id, payload in self.index.query(collection, vector, 8):
            if similarity < CONTRADICTION_COSINE:
                continue
            if lineage_id and payload.get("lineage_id") == lineage_id:
                continue
            other = self._by_id(ns, str(payload.get("record_id") or ""))
            if other is None or other["status"] != "active":
                continue
            other_statement = self._open_row(other)["statement"]
            if other_statement != statement:
                return str(other["lineage_id"])
        return None

    def _emit(self, event_type: str, record: dict[str, Any], content_trust: str) -> None:
        data = {
            "record_id": record["id"],
            "lineage_id": record["lineage_id"],
            "version": int(record["version"]),
            "kind": record["kind"],
            "authority": record["authority"],
            "status": (
                record["status"]
                if event_type.endswith(".superseded") and record.get("status") in {"superseded", "expired"}
                else "superseded"
                if event_type.endswith(".superseded")
                else record["status"]
            ),
        }
        if set(data) != set(EVENT_DATA_KEYS):
            raise MemoryStoreError("event_data_not_content_free", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/memory",
            namespace=record["ns"],
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={
                "class": record["privacy_class"],
                "sensitivity": record["sensitivity"],
                "content_trust": content_trust,
            },
            data=data,
            subject=record["id"],
            idempotency_key=f"{record['id']}.{event_type.rsplit('.', 1)[-1]}",
        )
        publish(envelope, conn=self.conn)

    def _refuse_tombstone(self, lineage_id: str) -> None:
        if self._tombstoned(lineage_id):
            raise MemoryStoreError("tombstoned", 409)

    def _tombstoned(self, lineage_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM lar.shred_tombstones WHERE record_ref = %s",
            (lineage_id,),
        ).fetchone()
        return row is not None

    def _lock(self, ns: str, lineage_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.memory_records
            WHERE lineage_id = %s AND ns = %s
            ORDER BY version
            FOR UPDATE
            """,
            (lineage_id, ns),
        ).fetchall()
        return [self._mapping(row) for row in rows]

    def _by_id(self, ns: str, record_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.memory_records WHERE id = %s AND ns = %s",
            (record_id, ns),
        ).fetchone()
        if row is None:
            return None
        return self._mapping(row)

    def _mapping(self, row: tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(_COLUMNS, row, strict=True))


def _active(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in rows:
        if row["status"] == "active":
            return row
    return None
