"""Secret envelope encryption and the verbatim lar_bus copies."""
from __future__ import annotations

import filecmp
from pathlib import Path

import psycopg

import secrets as lar_secrets

ROOT = Path(__file__).resolve().parents[2]


def test_put_get_rotate_shred(bus_pg: str, tmp_path: Path):
    kek = b"k" * 32
    kek_path = tmp_path / "kek"
    kek_path.write_bytes(kek)
    assert lar_secrets.load_kek(kek_path) == kek
    with psycopg.connect(bus_pg) as conn:
        secret_id = lar_secrets.put(conn, "secret-ns", "token", "bus", b"plaintext-value", kek)
        assert lar_secrets.get(conn, "secret-ns", secret_id, kek) == b"plaintext-value"
        lar_secrets.rotate(conn, "secret-ns", secret_id, kek)
        assert lar_secrets.get(conn, "secret-ns", secret_id, kek) == b"plaintext-value"
        with psycopg.connect(bus_pg) as other:
            try:
                lar_secrets.get(other, "other-ns", secret_id, kek)
            except lar_secrets.SecretError:
                pass
            else:
                raise AssertionError("other namespace must not read the secret")
        lar_secrets.put_shred_key(conn, "secret-ns", "shred-1", b"d" * 32, kek)
        lar_secrets.shred_key(conn, "secret-ns", "shred-1")
        lar_secrets.shred(conn, "secret-ns", secret_id)
        try:
            lar_secrets.get(conn, "secret-ns", secret_id, kek)
        except lar_secrets.SecretError as exc:
            assert "shred" in str(exc)
        else:
            raise AssertionError("shredded secret must not decrypt")
    text = (ROOT / "lar-core/secrets.py").read_text(encoding="utf-8")
    assert 'open(".env"' not in text
    assert "open('.env'" not in text


def test_lar_bus_copies_are_identical():
    source = ROOT / "lar-core/lar_bus.py"
    for rel in ("mcp-gateway/lar_bus.py", "langgraph-supervisor/lar_bus.py"):
        assert filecmp.cmp(source, ROOT / rel, shallow=False)
