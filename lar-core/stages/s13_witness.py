"""S13.3 witness_sign stage.

The callable is witness_sign(ns, payload_bytes) -> {sig, key_id}. It asks
the tier-1 wrapper host/libexec/lar-witness-sign to sign. lar_core never
reads the witness key. A payload that is not a witness record raises
WITNESS_UNAVAILABLE, which is how export stays unsigned until a record is
actually witnessed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from stages.placeholders import WitnessUnavailable


def _wrapper() -> str:
    configured = os.environ.get("LAR_WITNESS_WRAPPER", "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parents[2] / "host" / "libexec" / "lar-witness-sign")


def _record(payload: bytes) -> bool:
    if not payload or len(payload) > 262144 or not payload.startswith(b"{"):
        return False
    try:
        body = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(body, dict) and {"hash", "prev_hash", "witness_id", "ns"} <= set(body)


def witness_sign(ns: str, payload: bytes) -> dict[str, Any]:
    if not isinstance(ns, str) or not isinstance(payload, bytes) or not _record(payload):
        raise WitnessUnavailable("WITNESS_UNAVAILABLE")
    wrapper = _wrapper()
    if not Path(wrapper).is_file():
        raise WitnessUnavailable("WITNESS_UNAVAILABLE")
    proc = subprocess.run(
        [sys.executable, wrapper, "--ns", ns],
        input=payload,
        capture_output=True,
        check=False,
        timeout=20,
    )
    try:
        body = json.loads(proc.stdout.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise WitnessUnavailable("WITNESS_UNAVAILABLE") from exc
    if proc.returncode != 0 or not body.get("ok"):
        raise WitnessUnavailable(str(body.get("code") or "WITNESS_UNAVAILABLE"))
    sig = body.get("sig")
    key_id = body.get("key_id")
    if not isinstance(sig, str) or not isinstance(key_id, str) or not sig or not key_id:
        raise WitnessUnavailable("WITNESS_UNAVAILABLE")
    if "\n" in sig or "\n" in key_id:
        raise WitnessUnavailable("WITNESS_UNAVAILABLE")
    signed: dict[str, Any] = {"sig": sig, "key_id": key_id}
    if "unanchored" in body:
        signed["unanchored"] = bool(body["unanchored"])
    if "seq" in body:
        signed["seq"] = int(body["seq"])
    if isinstance(body.get("head_hash"), str):
        signed["head_hash"] = body["head_hash"]
    return signed


def witness_verify(ns: str, payload: bytes, sig: str, key_id: str) -> bool:
    """Fake HMAC only. A real witness public key is parked, so other key ids fail closed."""
    if key_id != "fake-witness" or not isinstance(payload, bytes) or not isinstance(sig, str):
        return False
    wrapper = _wrapper()
    if not Path(wrapper).is_file():
        return False
    proc = subprocess.run(
        [sys.executable, wrapper, "--verify", "--ns", ns, "--sig", sig, "--key-id", key_id],
        input=payload,
        capture_output=True,
        check=False,
        timeout=20,
    )
    return proc.returncode == 0


STAGE = {"slot": "witness_sign", "impl": witness_sign, "owner": "S13.3"}
