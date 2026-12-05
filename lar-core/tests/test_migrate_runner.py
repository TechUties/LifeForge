from __future__ import annotations

import os
import shutil
import textwrap
from pathlib import Path

import psycopg
import pytest

from lar_migrate.discovery import discover_migrations, manifest_integrity, resolve_order
from lar_migrate.manifest import migration_checksum
from lar_migrate.runner import MigrationError, advisory_lock, down, up, verify
from lar_migrate.snapshot import QdrantFake, write_manifest


@pytest.fixture()
def migrations_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "migrations"
    root.mkdir()
    monkeypatch.setenv("LAR_MIGRATIONS_DIR", str(root))
    return root


@pytest.fixture()
def pg_url():
    url = os.environ.get("LAR_MIGRATE_TEST_URL")
    if url:
        yield url
        return
    if not shutil.which("docker"):
        pytest.skip("docker CLI not available")
    from lar_migrate.snapshot import start_ephemeral_postgres

    url, container = start_ephemeral_postgres()
    try:
        yield url
    finally:
        if container:
            import subprocess

            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture()
def pg_env(pg_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("LAR_DATABASE_URL", pg_url)
    monkeypatch.delenv("LAR_MIGRATE_ALLOW_LIVE", raising=False)
    return pg_url


def _write_ledger_bundle(root: Path) -> None:
    (root / "000_ledger.manifest.yaml").write_text(
        textwrap.dedent(
            """
            id: "000_ledger"
            version: 0
            domain: ops
            kind: sql
            depends_on: []
            reversible: true
            destructive: false
            pattern: expand
            lock: advisory
            timeout_s: 120
            emits: true
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    (root / "000_ledger.sql").write_text(
        (Path(__file__).resolve().parents[2] / "personal-assistant/lar/migrations/000_ledger.sql").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    (root / "000_ledger.down.sql").write_text(
        (Path(__file__).resolve().parents[2] / "personal-assistant/lar/migrations/000_ledger.down.sql").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )


def test_manifest_integrity_and_order(migrations_tmp: Path):
    _write_ledger_bundle(migrations_tmp)
    assert manifest_integrity(migrations_tmp) == []
    migrations = discover_migrations(migrations_tmp)
    assert [m.id for m in resolve_order(migrations)] == ["000_ledger"]


def test_checksum_refusal(pg_env: str, migrations_tmp: Path):
    _write_ledger_bundle(migrations_tmp)
    migrations = discover_migrations(migrations_tmp)
    up(migrations, None, None, test_mode=True)
    sql_path = migrations_tmp / "000_ledger.sql"
    sql_path.write_text(sql_path.read_text(encoding="utf-8") + "\n-- touched\n", encoding="utf-8")
    migrations = discover_migrations(migrations_tmp)
    with pytest.raises(MigrationError, match="checksum mismatch"):
        up(migrations, None, None, test_mode=True)


def test_advisory_lock(pg_env: str):
    with psycopg.connect(pg_env, autocommit=True) as conn1, psycopg.connect(pg_env, autocommit=True) as conn2:
        with advisory_lock(conn1):
            with conn2.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(hashtext('lar_migrate'))")
                assert cur.fetchone()[0] is False


def test_up_down_up(pg_env: str, migrations_tmp: Path):
    _write_ledger_bundle(migrations_tmp)
    migrations = discover_migrations(migrations_tmp)
    up(migrations, None, None, test_mode=True)
    verify(migrations)
    down(migrations, "000_ledger", None)
    up(migrations, None, None, test_mode=True)


def test_destructive_refusal(pg_env: str, migrations_tmp: Path):
    _write_ledger_bundle(migrations_tmp)
    (migrations_tmp / "001_demo.manifest.yaml").write_text(
        textwrap.dedent(
            """
            id: "001_demo"
            version: 1
            domain: ops
            kind: sql
            depends_on: ["000_ledger"]
            reversible: true
            destructive: true
            pattern: migrate
            lock: advisory
            timeout_s: 30
            emits: false
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    (migrations_tmp / "001_demo.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (migrations_tmp / "001_demo.down.sql").write_text("SELECT 1;\n", encoding="utf-8")
    migrations = discover_migrations(migrations_tmp)
    up(migrations[:1], None, None, test_mode=True)
    with pytest.raises(MigrationError, match="destructive migration refused"):
        up(migrations, None, None, test_mode=True)


def test_manifest_checksum_stable(migrations_tmp: Path):
    _write_ledger_bundle(migrations_tmp)
    up_path = migrations_tmp / "000_ledger.sql"
    down_path = migrations_tmp / "000_ledger.down.sql"
    first = migration_checksum(up_path, down_path)
    second = migration_checksum(up_path, down_path)
    assert first == second


def test_snapshot_manifest_integrity(tmp_path: Path):
    names = {"lar.dump": "abc"}
    write_manifest(tmp_path, names)
    data = (tmp_path / "MANIFEST.json").read_text(encoding="utf-8")
    assert "lar.dump" in data


def test_qdrant_fake_snapshots():
    fake = QdrantFake()
    fake.snapshot_collections(["home"])
    assert fake.snapshots[0].startswith("lar_memory__home:")