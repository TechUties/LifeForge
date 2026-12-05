"""BUS.1 placeholders. Owner stage files replace a slot without editing callers."""
from __future__ import annotations

import threading
import time
from typing import Any

from ulid import ULID

_VENUE = {"local_only": 2, "tailnet": 1, "cloud_ok": 0}
_ALIAS_PRIVACY = {
    "lar-local": "local_only",
    "lar-default": "cloud_ok",
    "lar-fast": "cloud_ok",
    "lar-deep": "cloud_ok",
    "lar-batch": "cloud_ok",
}


class WitnessUnavailable(RuntimeError):
    code = "WITNESS_UNAVAILABLE"


def clearance(spans: list[dict[str, Any]] | None, destination: str | None = None) -> str:
    """Fail closed. CL.1's stage file replaces this."""
    _ = spans, destination
    return "local_only"


def _span_requirement(spans: list[dict[str, Any]] | None) -> str:
    if not spans:
        return "local_only"
    requirement = "cloud_ok"
    for span in spans:
        kind = span.get("class")
        if kind == "public":
            needed = "cloud_ok"
        elif kind == "personal":
            needed = "tailnet"
        else:
            needed = "local_only"
        if _VENUE[needed] > _VENUE[requirement]:
            requirement = needed
    return requirement


def routing(
    ns: str,
    purpose: str,
    spans: list[dict[str, Any]] | None,
    hint: str | None,
    cleared: str | None = None,
) -> dict[str, Any]:
    """Requested alias when its lar_privacy allows the span class, else lar-local.

    A non-placeholder clearance result can only tighten this.
    """
    _ = ns, purpose
    required = _span_requirement(spans)
    if cleared in _VENUE and _VENUE[cleared] > _VENUE[required]:
        required = cleared
    alias = hint or "lar-local"
    privacy = _ALIAS_PRIVACY.get(alias, "cloud_ok")
    if _VENUE[privacy] < _VENUE[required]:
        alias = "lar-local"
    return {"alias": alias, "defer": False, "decision_id": str(ULID())}


class LocalQueue:
    """One local slot. A second lease while the first is held returns None."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._holder: tuple[str, str, float] | None = None

    def __call__(self, ns: str, ttl_s: int = 30) -> str | None:
        return self.lease(ns, ttl_s=ttl_s)

    def lease(self, ns: str, ttl_s: int = 30) -> str | None:
        now = time.time()
        with self._lock:
            if self._holder is not None and self._holder[2] > now:
                return None
            lease_id = str(ULID())
            self._holder = (lease_id, ns, now + ttl_s)
            return lease_id

    def release(self, lease_id: str) -> None:
        with self._lock:
            if self._holder is not None and self._holder[0] == lease_id:
                self._holder = None


def canary(ns: str, decision_id: str) -> None:
    _ = ns, decision_id
    return None


def witness_sign(ns: str, payload: bytes) -> dict[str, Any]:
    _ = ns, payload
    raise WitnessUnavailable("WITNESS_UNAVAILABLE")


PLACEHOLDERS = {
    "clearance": clearance,
    "routing": routing,
    "local_queue": LocalQueue(),
    "canary": canary,
    "witness_sign": witness_sign,
}
