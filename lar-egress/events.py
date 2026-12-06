"""Content-free egress audit. The connection log is the floor tap; the bus gets an empty data object."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

from policy import Decision

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LOG_KEYS = ("host", "port", "caller", "decision", "egress_path")
RECORD_KEYS = (
    "caller",
    "dest_host",
    "dest_port",
    "scheme",
    "tls",
    "egress_path",
    "protection",
    "vendor_id",
    "jurisdiction",
    "bytes_out",
    "bytes_in",
    "decision",
    "rule_id",
)
FORBIDDEN_RECORD_KEYS = {"body", "path", "url", "uri", "payload", "query", "content", "text", "message"}


def new_ulid() -> str:
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def classification_record(decision: Decision) -> dict[str, Any]:
    """Host, port, and enums only. No body, path, or payload."""
    scheme = getattr(decision, "scheme", "https") or "https"
    record = {
        "caller": decision.caller or "",
        "dest_host": decision.host,
        "dest_port": decision.port,
        "scheme": scheme,
        "tls": scheme == "https",
        "egress_path": decision.egress_path,
        "protection": getattr(decision, "protection", None) or "unprotected",
        "vendor_id": getattr(decision, "vendor_id", None),
        "jurisdiction": getattr(decision, "jurisdiction", None),
        "bytes_out": 0,
        "bytes_in": 0,
        "decision": decision.decision,
        "rule_id": decision.rule_id,
    }
    if set(record) & FORBIDDEN_RECORD_KEYS or set(record) != set(RECORD_KEYS):
        raise ValueError("classification record")
    return record


def log_row(decision: Decision) -> dict[str, Any]:
    return {
        "host": decision.host,
        "port": decision.port,
        "caller": decision.caller or "",
        "decision": decision.decision,
        "egress_path": decision.egress_path,
    }


def build_event(decision: Decision, namespace: str) -> dict[str, Any] | None:
    ns = namespace.strip()
    if not ns or ns != namespace or any(ch.isspace() for ch in ns):
        return None
    minute = int(time.time() // 60)
    caller = decision.caller or "unknown"
    key = f"{caller}.{decision.host}.{decision.port}.{minute}"
    if len(key) > 128:
        key = key[:128]
    return {
        "specversion": "lar.1",
        "id": new_ulid(),
        "type": "lar.net.request.classified",
        "source": "lar://egress/lar_egress",
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "namespace": ns,
        "actor": {"kind": "system", "principal": "svc:lar_egress"},
        "privacy": {"class": "local_only", "sensitivity": "public", "content_trust": "untrusted"},
        "idempotency_key": key,
        "data": {},
    }


def build_typed_event(event_type: str, namespace: str, idempotency_key: str) -> dict[str, Any] | None:
    """Content-free lar.net signal. data stays empty; the key carries no host."""
    ns = namespace.strip()
    if not ns or ns != namespace or any(ch.isspace() for ch in ns):
        return None
    if not idempotency_key or len(idempotency_key) > 128:
        return None
    return {
        "specversion": "lar.1",
        "id": new_ulid(),
        "type": event_type,
        "source": "lar://egress/lar_egress",
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "namespace": ns,
        "actor": {"kind": "system", "principal": "svc:lar_egress"},
        "privacy": {"class": "local_only", "sensitivity": "public", "content_trust": "untrusted"},
        "idempotency_key": idempotency_key,
        "failure": {"class": "NETWORK_UNPROTECTED", "retryable": True, "detail": "vpn_path"},
        "data": {},
    }


class Audit:
    def __init__(self, log_path: Path, namespace: str, poster=None) -> None:
        self.log_path = log_path
        self.namespace = namespace
        self.poster = poster
        self.events: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []
        self._seen: set[tuple] = set()

    def record(self, decision: Decision) -> None:
        row = log_row(decision)
        self._append(row)
        self.records.append(classification_record(decision))
        bucket = int(time.time() // 60)
        sample = (row["caller"], row["host"], row["port"], bucket)
        if sample in self._seen:
            return
        self._seen.add(sample)
        event = build_event(decision, self.namespace)
        if event is None:
            return
        self.events.append(event)
        if self.poster is None:
            return
        try:
            self.poster(event)
        except Exception:
            return

    def _append(self, row: dict[str, Any]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({key: row[key] for key in LOG_KEYS}, separators=(",", ":"))
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        os.chmod(self.log_path, 0o644)


def post_event(event: dict[str, Any]) -> None:
    url = os.environ.get("LAR_BUS_EVENTS_URL", "http://lar_core:8000/bus/v1/events")
    data = json.dumps(event).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    token_path = os.environ.get("LAR_EGRESS_IDENTITY_FILE", "/run/secrets/lar_identity_lar_egress")
    if token_path and Path(token_path).is_file():
        token = Path(token_path).read_text(encoding="utf-8").strip()
        if token:
            req.add_header("X-Lar-Identity", token)
            req.add_header("X-Lar-NS", event["namespace"])
    with urllib.request.urlopen(req, timeout=2) as resp:
        resp.read()
