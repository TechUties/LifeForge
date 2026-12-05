#!/usr/bin/env python3
"""Verify docs/lar/contracts/LOCK against the files it names."""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
lock = (ROOT / "docs/lar/contracts/LOCK").read_text(encoding="utf-8").splitlines()
bad = []
seen = 0
for line in lock:
    if not line or line.startswith("#"):
        continue
    digest, rel = line.split(None, 1)
    path = ROOT / rel
    if not path.is_file():
        bad.append(f"missing {rel}")
        continue
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    seen += 1
    if got != digest:
        bad.append(f"mismatch {rel}")
if bad or seen == 0:
    print("\n".join(bad) or "empty lock")
    sys.exit(1)
print(f"LOCK ok ({seen} files)")
