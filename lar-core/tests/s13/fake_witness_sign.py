#!/usr/bin/env python3
"""Fake lar-witness-sign for tests.

No witness private key. The real wrapper still enforces the 60/hour rate
limit, the hash-chain extension, and the anchor check. LAR_WITNESS_FAKE
selects an HMAC instead of a parked key.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

os.environ["LAR_WITNESS_FAKE"] = "1"
target = Path(__file__).resolve().parents[3] / "host" / "libexec" / "lar-witness-sign"
sys.argv[0] = str(target)
runpy.run_path(str(target), run_name="__main__")
