"""LOCK hashes match the frozen files."""
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_lock_matches_files():
    lines = [
        line for line in (ROOT / "docs/lar/contracts/LOCK").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    assert lines
    for line in lines:
        digest, rel = line.split(None, 1)
        actual = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        assert actual == digest, rel
    completed = subprocess.run([sys.executable, str(ROOT / "scripts/lar-contract-check.py")], cwd=ROOT, check=False)
    assert completed.returncode == 0
