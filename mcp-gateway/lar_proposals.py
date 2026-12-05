"""Proposal and call-part store. Arguments and previews stay off the bus."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class ProposalError(RuntimeError):
    pass


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def seal_key_from(secret: bytes) -> bytes:
    return hashlib.sha256(b"lar.proposal.v1|" + secret).digest()


def seal(ns: str, plaintext: bytes, key: bytes) -> dict[str, str]:
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, ns.encode("utf-8"))
    return {"v": "1", "nonce": _b64(nonce), "ct": _b64(ciphertext)}


def open_seal(ns: str, blob: dict[str, str], key: bytes) -> bytes:
    return AESGCM(key).decrypt(_b64d(blob["nonce"]), _b64d(blob["ct"]), ns.encode("utf-8"))


class ProposalStore:
    """In-memory store for tests. Postgres is used when a connection factory is set."""

    def __init__(self, conn_factory: Any = None, *, key: bytes | None = None) -> None:
        self.conn_factory = conn_factory
        self.key = key or hashlib.sha256(b"lar.proposal.unset").digest()
        self.rows: dict[str, dict[str, Any]] = {}
        self.parts: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.nonces: dict[str, dict[str, Any]] = {}

    def insert(self, row: dict[str, Any]) -> None:
        stored = dict(row)
        ns = stored["ns"]
        stored["arguments"] = seal(ns, json.dumps(stored["arguments"]).encode("utf-8"), self.key)
        stored["preview_plain"] = stored["preview"]
        stored["preview"] = _b64(
            json.dumps(seal(ns, stored["preview"].encode("utf-8"), self.key)).encode("utf-8")
        )
        if self.conn_factory is not None:
            self._insert_pg(stored)
        self.rows[stored["id"]] = stored

    def _insert_pg(self, stored: dict[str, Any]) -> None:
        conn = self.conn_factory()
        try:
            with conn.transaction():
                self._assume(conn, stored["ns"])
                conn.execute(
                    """
                    INSERT INTO lar.proposals (
                      id, ns, run_id, call_id, tool, arguments, arguments_hash, preview,
                      principal, side_effect, external, reversible, status, expires_at
                    ) VALUES (
                      %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, to_timestamp(%s)
                    )
                    """,
                    (
                        stored["id"],
                        stored["ns"],
                        stored.get("run_id"),
                        stored.get("call_id"),
                        stored["tool"],
                        json.dumps(stored["arguments"]),
                        stored["arguments_hash"],
                        stored["preview"],
                        stored["principal"],
                        stored["side_effect"],
                        bool(stored["external"]),
                        bool(stored["reversible"]),
                        stored["status"],
                        int(stored["expires_at"]),
                    ),
                )
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()

    def get(self, proposal_id: str) -> dict[str, Any] | None:
        row = self.rows.get(proposal_id)
        if row is None:
            return None
        return row

    def preview(self, row: dict[str, Any]) -> str:
        plain = row.get("preview_plain")
        if isinstance(plain, str):
            return plain
        blob = json.loads(base64.urlsafe_b64decode(row["preview"] + "=" * (-len(row["preview"]) % 4)))
        return open_seal(row["ns"], blob, self.key).decode("utf-8")

    def arguments(self, row: dict[str, Any]) -> dict[str, Any]:
        blob = row["arguments"]
        if isinstance(blob, dict) and "ct" in blob:
            return json.loads(open_seal(row["ns"], blob, self.key))
        return blob

    def update(self, proposal_id: str, **fields: Any) -> dict[str, Any]:
        row = self.rows[proposal_id]
        row.update(fields)
        if self.conn_factory is not None and "status" in fields:
            conn = self.conn_factory()
            try:
                with conn.transaction():
                    self._assume(conn, row["ns"])
                    conn.execute(
                        """
                        UPDATE lar.proposals
                        SET status = %s, resolved_at = now(), resolved_by = %s, result = %s::jsonb,
                            edited_arguments = %s::jsonb
                        WHERE id = %s
                        """,
                        (
                            row["status"],
                            row.get("resolved_by"),
                            json.dumps(row.get("result")) if row.get("result") is not None else None,
                            json.dumps(row["edited_arguments"]) if row.get("edited_arguments") is not None else None,
                            proposal_id,
                        ),
                    )
            finally:
                close = getattr(conn, "close", None)
                if close:
                    close()
        return row

    def list_status(self, ns: str, status: str) -> list[dict[str, Any]]:
        return [row for row in self.rows.values() if row["ns"] == ns and row["status"] == status]

    def put_part(self, ns: str, call_id: str, part: str, payload: bytes, *, mime: str = "application/json") -> str:
        sealed = seal(ns, payload, self.key)
        self.parts[(ns, call_id, part)] = {"mime": mime, "sealed": sealed, "created": time.time()}
        if self.conn_factory is not None:
            self._insert_part(ns, call_id, part, mime, sealed)
        return f"lar://call_parts/{call_id}#{part}"

    def _insert_part(self, ns: str, call_id: str, part: str, mime: str, sealed: dict[str, str]) -> None:
        conn = self.conn_factory()
        try:
            with conn.transaction():
                self._assume(conn, ns)
                conn.execute(
                    """
                    INSERT INTO lar.call_parts (id, ns, call_id, part, seq, mime, ciphertext, nonce, key_wrapped, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now() + interval '14 days')
                    """,
                    (
                        f"{call_id}:{part}",
                        ns,
                        call_id,
                        part,
                        0,
                        mime,
                        _b64d(sealed["ct"]),
                        _b64d(sealed["nonce"]),
                        self.key,
                    ),
                )
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()

    def issue_nonce(self, proposal_id: str, arguments_hash: str, sub: str, *, ttl: int = 900) -> str:
        nonce = _b64(os.urandom(24))
        self.nonces[nonce] = {
            "proposal_id": proposal_id,
            "arguments_hash": arguments_hash,
            "sub": sub,
            "exp": time.time() + ttl,
            "used": False,
        }
        return nonce

    def consume_nonce(self, nonce: str, proposal_id: str, arguments_hash: str, sub: str) -> str | None:
        row = self.nonces.get(nonce)
        if row is None:
            return "missing"
        if row["used"]:
            return "reused"
        if row["exp"] < time.time():
            return "expired"
        if row["proposal_id"] != proposal_id or row["arguments_hash"] != arguments_hash or row["sub"] != sub:
            return "mismatch"
        row["used"] = True
        return None

    def cleanup_parts(self, *, older_than_s: int = 14 * 24 * 3600) -> int:
        cutoff = time.time() - older_than_s
        stale = [key for key, value in self.parts.items() if value["created"] < cutoff]
        for key in stale:
            del self.parts[key]
        if self.conn_factory is not None:
            conn = self.conn_factory()
            try:
                conn.execute("DELETE FROM lar.call_parts WHERE created_at < now() - interval '14 days'")
                commit = getattr(conn, "commit", None)
                if commit:
                    commit()
            finally:
                close = getattr(conn, "close", None)
                if close:
                    close()
        return len(stale)

    @staticmethod
    def _assume(conn: Any, ns: str) -> None:
        row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if row:
            conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
