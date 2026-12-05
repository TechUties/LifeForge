"""Envelope encryption for lar.secrets. The KEK is never written to .env.

This file is named secrets.py, which is also a stdlib module. Re-export the
stdlib helpers so `from secrets import token_hex` keeps working when lar-core
is on PYTHONPATH.
"""
from __future__ import annotations

import importlib.util
import sysconfig
from pathlib import Path

_stdlib_secrets_path = Path(sysconfig.get_path("stdlib")) / "secrets.py"
_stdlib_spec = importlib.util.spec_from_file_location("_lar_stdlib_secrets", _stdlib_secrets_path)
if _stdlib_spec is None or _stdlib_spec.loader is None:
    raise ImportError("stdlib secrets.py is not available")
_stdlib_secrets = importlib.util.module_from_spec(_stdlib_spec)
_stdlib_spec.loader.exec_module(_stdlib_secrets)
token_bytes = _stdlib_secrets.token_bytes
token_hex = _stdlib_secrets.token_hex
token_urlsafe = _stdlib_secrets.token_urlsafe
choice = _stdlib_secrets.choice
randbelow = _stdlib_secrets.randbelow
randbits = _stdlib_secrets.randbits
SystemRandom = _stdlib_secrets.SystemRandom
compare_digest = _stdlib_secrets.compare_digest

import hashlib
import os
from typing import Any

import psycopg
from nacl.bindings import (
    crypto_aead_xchacha20poly1305_ietf_decrypt,
    crypto_aead_xchacha20poly1305_ietf_encrypt,
    crypto_aead_xchacha20poly1305_ietf_KEYBYTES,
    crypto_aead_xchacha20poly1305_ietf_NPUBBYTES,
)
from ulid import ULID


class SecretError(RuntimeError):
    pass


def load_kek(path: Path | None = None) -> bytes:
    file = path or Path(os.environ.get("LAR_SECRETS_KEK_FILE", "/run/secrets/lar_secrets_kek"))
    raw = file.read_bytes() if file.is_file() else b""
    if len(raw) != crypto_aead_xchacha20poly1305_ietf_KEYBYTES:
        raise SecretError("KEK must be 32 bytes from the compose secret")
    return raw


def kek_id(kek: bytes) -> str:
    return "sha256:" + hashlib.sha256(kek).hexdigest()[:16]


def _seal(plaintext: bytes, key: bytes, aad: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(crypto_aead_xchacha20poly1305_ietf_NPUBBYTES)
    ciphertext = crypto_aead_xchacha20poly1305_ietf_encrypt(plaintext, aad, nonce, key)
    return nonce, ciphertext


def _open(ciphertext: bytes, nonce: bytes, key: bytes, aad: bytes) -> bytes:
    return crypto_aead_xchacha20poly1305_ietf_decrypt(ciphertext, aad, nonce, key)


def _wrap_dek(dek: bytes, kek: bytes) -> bytes:
    nonce, ciphertext = _seal(dek, kek, b"lar.dek")
    return nonce + ciphertext


def _unwrap_dek(wrapped: bytes, kek: bytes) -> bytes:
    nonce_len = crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
    return _open(wrapped[nonce_len:], wrapped[:nonce_len], kek, b"lar.dek")


def _assume(conn: psycopg.Connection, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def _audit_get(conn: psycopg.Connection, namespace: str, secret_id: str) -> None:
    """Activity rows land when S6 has created lar.activity. Metadata only."""
    exists = conn.execute("SELECT to_regclass('lar.activity')").fetchone()
    if not exists or exists[0] is None:
        return
    conn.execute(
        """
        INSERT INTO lar.activity (ns, secret_id, kind)
        VALUES (%s, %s, 'secret.get')
        """,
        (namespace, secret_id),
    )


def put(conn: psycopg.Connection, ns: str, name: str, purpose: str, plaintext: bytes, kek: bytes) -> str:
    if not ns:
        raise SecretError("namespace required")
    dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
    aad = ns.encode("utf-8")
    nonce, ciphertext = _seal(plaintext, dek, aad)
    secret_id = str(ULID())
    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.secrets (id, ns, name, purpose, ciphertext, nonce, dek_wrapped, kek_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (secret_id, ns, name, purpose, ciphertext, nonce, _wrap_dek(dek, kek), kek_id(kek)),
        )
    return secret_id


def get(conn: psycopg.Connection, ns: str, secret_id: str, kek: bytes) -> bytes:
    with conn.transaction():
        _assume(conn, ns)
        row = conn.execute(
            """
            SELECT ciphertext, nonce, dek_wrapped, revoked_at
            FROM lar.secrets
            WHERE id = %s AND ns = %s
            """,
            (secret_id, ns),
        ).fetchone()
        _audit_get(conn, ns, secret_id)
    if row is None:
        raise SecretError("secret not found")
    ciphertext, nonce, wrapped, revoked = row
    if revoked is not None or not wrapped:
        raise SecretError("secret shredded")
    dek = _unwrap_dek(bytes(wrapped), kek)
    return _open(bytes(ciphertext), bytes(nonce), dek, ns.encode("utf-8"))


def rotate(conn: psycopg.Connection, ns: str, secret_id: str, kek: bytes) -> None:
    plaintext = get(conn, ns, secret_id, kek)
    dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
    nonce, ciphertext = _seal(plaintext, dek, ns.encode("utf-8"))
    with conn.transaction():
        _assume(conn, ns)
        updated = conn.execute(
            """
            UPDATE lar.secrets
            SET ciphertext = %s, nonce = %s, dek_wrapped = %s, kek_id = %s, rotated_at = now()
            WHERE id = %s AND ns = %s AND revoked_at IS NULL
            """,
            (ciphertext, nonce, _wrap_dek(dek, kek), kek_id(kek), secret_id, ns),
        )
        if updated.rowcount != 1:
            raise SecretError("secret not rotated")


def shred(conn: psycopg.Connection, ns: str, secret_id: str) -> None:
    with conn.transaction():
        _assume(conn, ns)
        updated = conn.execute(
            """
            UPDATE lar.secrets
            SET ciphertext = %s, nonce = %s, dek_wrapped = %s, revoked_at = now()
            WHERE id = %s AND ns = %s AND revoked_at IS NULL
            """,
            (b"", b"", b"", secret_id, ns),
        )
        if updated.rowcount != 1:
            raise SecretError("secret not shredded")


def put_shred_key(conn: psycopg.Connection, ns: str, key_id: str, dek: bytes, kek: bytes) -> None:
    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.shred_keys (id, ns, wrapped)
            VALUES (%s, %s, %s)
            """,
            (key_id, ns, _wrap_dek(dek, kek)),
        )


def shred_key(conn: psycopg.Connection, ns: str, key_id: str) -> None:
    with conn.transaction():
        _assume(conn, ns)
        updated = conn.execute(
            """
            UPDATE lar.shred_keys
            SET wrapped = %s, shredded_at = now()
            WHERE id = %s AND ns = %s AND shredded_at IS NULL
            """,
            (b"", key_id, ns),
        )
        if updated.rowcount != 1:
            raise SecretError("shred key not found")


def load_shred_key(conn: psycopg.Connection, ns: str, key_id: str, kek: bytes) -> bytes:
    """Unwrap a per-record key. A shredded key cannot decrypt its ciphertext."""
    with conn.transaction():
        _assume(conn, ns)
        row = conn.execute(
            """
            SELECT wrapped, shredded_at
            FROM lar.shred_keys
            WHERE id = %s AND ns = %s
            """,
            (key_id, ns),
        ).fetchone()
    if row is None or row[1] is not None or not row[0]:
        raise SecretError("shred key shredded")
    return _unwrap_dek(bytes(row[0]), kek)


def seal_with_key(plaintext: bytes, key: bytes, aad: bytes) -> tuple[bytes, bytes]:
    return _seal(plaintext, key, aad)


def open_with_key(ciphertext: bytes, nonce: bytes, key: bytes, aad: bytes) -> bytes:
    return _open(ciphertext, nonce, key, aad)
