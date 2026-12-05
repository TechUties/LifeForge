from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg

from . import config
from .contract_tests import run_contract_tests
from .discovery import discover_migrations, resolve_order
from .runner import MigrationError, down, schema_fingerprint, table_row_counts, up, verify


class QdrantFake:
    """In-memory stand-in for per-namespace collection snapshots."""

    def __init__(self) -> None:
        self.snapshots: list[str] = []

    def snapshot_collections(self, namespaces: list[str]) -> None:
        for ns in namespaces:
            self.snapshots.append(f"lar_memory__{ns}:{uuid.uuid4()}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(directory: Path, names: dict[str, str]) -> None:
    payload = {"files": names, "created_at": datetime.now(timezone.utc).isoformat()}
    (directory / "MANIFEST.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def take_snapshot(qdrant: QdrantFake | None = None, namespaces: list[str] | None = None) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target = config.lar_snapshots_dir() / ts
    target.mkdir(parents=True, exist_ok=True)
    names: dict[str, str] = {}

    dump_path = target / "lar.dump"
    subprocess.run(
        ["pg_dump", "-Fc", config.database_url(), "-f", str(dump_path)],
        check=True,
        capture_output=True,
    )
    names["lar.dump"] = _sha256_file(dump_path)

    fake = qdrant or QdrantFake()
    fake.snapshot_collections(namespaces or [])
    snap_meta = target / "qdrant_snapshots.json"
    snap_meta.write_text(json.dumps(fake.snapshots, indent=2), encoding="utf-8")
    names["qdrant_snapshots.json"] = _sha256_file(snap_meta)

    registry = config.registry_dir()
    registry_tar = target / "registry.tar"
    if registry.is_dir():
        with tarfile.open(registry_tar, "w") as tar:
            tar.add(registry, arcname="registry")
        names["registry.tar"] = _sha256_file(registry_tar)

    write_manifest(target, names)

    recipient = os.environ.get("LAR_BACKUP_AGE_RECIPIENT")
    if recipient:
        age_bin = shutil.which("age")
        if age_bin:
            encrypted = target / "bundle.tar.gz.age"
            bundle = target / "bundle.tar.gz"
            with tarfile.open(bundle, "w:gz") as tar:
                for path in target.iterdir():
                    if path.name in {"bundle.tar.gz", "bundle.tar.gz.age"}:
                        continue
                    tar.add(path, arcname=path.name)
            subprocess.run([age_bin, "-r", recipient, "-o", str(encrypted), str(bundle)], check=True)

    _prune_snapshots(config.lar_snapshots_dir(), keep=3)
    return target


def _prune_snapshots(root: Path, keep: int) -> None:
    if not root.is_dir():
        return
    dirs = sorted([p for p in root.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)
    for old in dirs[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def start_ephemeral_postgres() -> tuple[str, str | None]:
    if os.environ.get("LAR_MIGRATE_TEST_URL"):
        return os.environ["LAR_MIGRATE_TEST_URL"], None
    if not shutil.which("docker"):
        raise MigrationError("snapshot-test needs docker or LAR_MIGRATE_TEST_URL")
    port = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55432")
    container = f"lar-migtest-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            container,
            "-e",
            "POSTGRES_PASSWORD=lar_mig_test",
            "-e",
            "POSTGRES_DB=lar",
            "-p",
            f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_mig_test@127.0.0.1:{port}/lar"
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return url, container
        except psycopg.Error:
            time.sleep(1)
    raise MigrationError("ephemeral Postgres did not become ready")


def snapshot_test(from_snapshot: Path | None = None) -> dict[str, Any]:
    migrations = discover_migrations(config.migrations_dir())
    ordered = resolve_order(migrations)
    checksums = [m.checksum for m in ordered]
    test_id = f"st_{uuid.uuid4().hex[:12]}"
    started = datetime.now(timezone.utc)

    prev_url = os.environ.get("LAR_DATABASE_URL")
    container: str | None = None
    try:
        url, container = start_ephemeral_postgres()
        os.environ["LAR_DATABASE_URL"] = url
        os.environ.pop("LAR_MIGRATE_ALLOW_LIVE", None)

        with psycopg.connect(url) as conn:
            before_fp = schema_fingerprint(conn)
            before_counts = table_row_counts(conn)

        up(ordered, None, None, test_mode=True)
        run_contract_tests()

        first = ordered[0].id if ordered else ""
        if first:
            down(migrations, first, None)

        with psycopg.connect(url) as conn:
            after_counts = table_row_counts(conn)
            after_fp = schema_fingerprint(conn)
        if after_counts != before_counts:
            raise MigrationError(f"counts after down differ: {before_counts} -> {after_counts}")
        if after_fp != before_fp:
            raise MigrationError("schema fingerprint differs after down")

        up(ordered, None, None, test_mode=True)
        verify(migrations)

        finished = datetime.now(timezone.utc)
        record = {
            "id": test_id,
            "ok": True,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "checksums": checksums,
            "from_snapshot": str(from_snapshot) if from_snapshot else None,
        }
        out_dir = config.lar_tests_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{test_id}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        return record
    finally:
        if prev_url is None:
            os.environ.pop("LAR_DATABASE_URL", None)
        else:
            os.environ["LAR_DATABASE_URL"] = prev_url
        if container:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)