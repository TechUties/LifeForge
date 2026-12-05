"""Ephemeral Postgres for BUS.1. Never the live stack database."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import psycopg
import pytest

# The live 30s loop stays off unless a test clears this. Unset means on.
os.environ.setdefault("LAR_SCHEDULER_DISABLE", "1")

ROOT = Path(__file__).resolve().parents[2]
PORT = "55442"


@pytest.fixture(scope="session")
def bus_pg() -> str:
    if not shutil.which("docker"):
        pytest.fail("BUS.1 tests need ephemeral Postgres; docker is not available")
    container = f"lar-bus1-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(["docker", "rm", "-f", "lar-bus1-probe"], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_bus_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_bus_test@127.0.0.1:{PORT}/lar"
    conn = None
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            conn = psycopg.connect(url, connect_timeout=2)
            break
        except psycopg.Error:
            time.sleep(0.5)
    if conn is None:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        pytest.fail("ephemeral Postgres did not become ready")
    try:
        mig = ROOT / "personal-assistant/lar/migrations"
        for name in ("000_ledger.sql", "001_bus.sql", "001a_secrets.sql"):
            conn.execute((mig / name).read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
