"""One local slot. Classification, then owner chat, then background.

OLLAMA_NUM_PARALLEL stays 1 in compose. A background job still waiting after
24 hours raises a needs_you card instead of waiting forever.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from ulid import ULID

RANK = {"classification": 0, "owner_chat": 1, "chat": 1, "background": 2}
STALE_AFTER = timedelta(hours=24)


class LocalQueue:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._holder: dict[str, Any] | None = None
        self._wait: list[dict[str, Any]] = []
        self.cards: list[dict[str, Any]] = []
        self._seq = 0

    def lease(self, ns: str, ttl_s: int = 30, priority: str = "owner_chat", job_id: str | None = None) -> str | None:
        """Immediate lease. A held slot returns None so route/check can answer 429."""
        now = time.time()
        kind = priority if priority in RANK else "owner_chat"
        with self._lock:
            self._expire(now)
            if self._holder is not None:
                return None
            if any(job["lease_id"] is None and RANK[job["kind"]] < RANK[kind] for job in self._wait):
                return None
            lease_id = str(ULID())
            self._holder = {
                "lease_id": lease_id,
                "ns": ns,
                "expiry": now + ttl_s,
                "kind": kind,
                "job_id": job_id,
            }
            return lease_id

    def __call__(self, ns: str, ttl_s: int = 30) -> str | None:
        return self.lease(ns, ttl_s=ttl_s)

    def enqueue(
        self,
        ns: str,
        kind: str,
        job_id: str,
        *,
        enqueued_at: datetime | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if kind not in RANK:
            raise ValueError("kind")
        moment = now or datetime.now(timezone.utc)
        started = enqueued_at or moment
        with self._lock:
            self._seq += 1
            job = {
                "ns": ns,
                "kind": kind,
                "job_id": job_id,
                "enqueued_at": started,
                "seq": self._seq,
                "lease_id": None,
                "card_raised": False,
            }
            self._wait.append(job)
            self._raise_stale(moment)
            self._pump(time.time())
            return dict(job)

    def release(self, lease_id: str) -> str | None:
        with self._lock:
            if self._holder is not None and self._holder["lease_id"] == lease_id:
                self._holder = None
            self._pump(time.time())
            if self._holder is None:
                return None
            return str(self._holder["kind"])

    def ordered(self) -> list[str]:
        with self._lock:
            waiting = [job for job in self._wait if job["lease_id"] is None]
            waiting.sort(key=lambda job: (RANK[job["kind"]], job["enqueued_at"], job["seq"]))
            return [str(job["kind"]) for job in waiting]

    def holder_kind(self) -> str | None:
        with self._lock:
            if self._holder is None:
                return None
            return str(self._holder["kind"])

    def _expire(self, now: float) -> None:
        if self._holder is not None and self._holder["expiry"] <= now:
            self._holder = None

    def _pump(self, now: float) -> None:
        self._expire(now)
        if self._holder is not None:
            return
        waiting = [job for job in self._wait if job["lease_id"] is None]
        if not waiting:
            return
        waiting.sort(key=lambda job: (RANK[job["kind"]], job["enqueued_at"], job["seq"]))
        job = waiting[0]
        lease_id = str(ULID())
        job["lease_id"] = lease_id
        self._holder = {
            "lease_id": lease_id,
            "ns": job["ns"],
            "expiry": now + 30,
            "kind": job["kind"],
            "job_id": job["job_id"],
        }

    def _raise_stale(self, now: datetime) -> None:
        from budget import notice_card

        for job in self._wait:
            if job["card_raised"] or job["lease_id"] is not None:
                continue
            if job["kind"] != "background":
                continue
            if now - job["enqueued_at"] < STALE_AFTER:
                continue
            raised = notice_card(job["ns"], title_code="local_queue.stale")
            job["card_raised"] = True
            self.cards.append(raised)


QUEUE = LocalQueue()
STAGE = {"slot": "local_queue", "impl": QUEUE, "owner": "S5.4"}
