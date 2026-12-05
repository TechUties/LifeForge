#!/usr/bin/env python3
"""Append one floor alert record. Not a Lar bus event."""
import argparse
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
HOST_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
EXE_RE = re.compile(r"^/[A-Za-z0-9_./+-]{1,200}$")
CODE_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
DEST_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def ulid() -> str:
    ts = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ts << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def schema_path():
    env = os.environ.get("LAR_ALERT_SCHEMA", "")
    here = Path(__file__).resolve()
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.append(here.parents[3] / "personal-assistant/lar/schemas/alert_record.json")
    for path in candidates:
        if path.is_file():
            return path
    return None


def host_name(explicit: str) -> str:
    raw = explicit or socket.gethostname() or "lifeforge"
    cleaned = re.sub(r"[^A-Za-z0-9_.:/-]", "_", raw)[:128]
    if not cleaned or not HOST_RE.match(cleaned):
        return "lifeforge"
    return cleaned


def build(args: argparse.Namespace) -> dict:
    record = {
        "alert_id": ulid(),
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": args.source,
        "severity": args.severity,
        "action": args.action,
        "state_after": args.state_after,
        "host": host_name(args.host),
    }
    subject = {}
    if args.container:
        subject["container"] = args.container
    if args.pid is not None:
        subject["pid"] = args.pid
    if args.exe:
        subject["exe"] = args.exe
    if subject:
        record["subject"] = subject
    evidence = {}
    if args.rule_key:
        evidence["rule_key"] = args.rule_key
    if args.dest:
        evidence["dest"] = args.dest
    if args.dns_seen is not None:
        evidence["dns_seen"] = args.dns_seen == "true"
    if args.code:
        evidence["code"] = args.code
    if evidence:
        record["evidence"] = evidence
    return record


def validate(record: dict, schema_file: Path | None) -> None:
    if not ULID_RE.match(record["alert_id"]):
        raise ValueError("alert_id")
    if not TS_RE.match(record["ts"]):
        raise ValueError("ts")
    if record["source"] not in {"digest", "auditd", "canary", "dnswatch", "recovery"}:
        raise ValueError("source")
    if record["severity"] not in {"info", "alert", "freeze"}:
        raise ValueError("severity")
    if record["action"] not in {"none", "led_amber", "freeze"}:
        raise ValueError("action")
    if record["state_after"] not in {"NORMAL", "FROZEN"}:
        raise ValueError("state_after")
    if not HOST_RE.match(record["host"]):
        raise ValueError("host")
    subject = record.get("subject")
    if subject is not None:
        if "container" in subject and not NAME_RE.match(subject["container"]):
            raise ValueError("container")
        if "exe" in subject and not EXE_RE.match(subject["exe"]):
            raise ValueError("exe")
        if "pid" in subject and not isinstance(subject["pid"], int):
            raise ValueError("pid")
    evidence = record.get("evidence")
    if evidence is not None:
        for key in ("rule_key", "code"):
            if key in evidence and not CODE_RE.match(evidence[key]):
                raise ValueError(key)
        if "dest" in evidence and not DEST_RE.match(evidence["dest"]):
            raise ValueError("dest")
    if schema_file is None:
        return
    import jsonschema

    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    jsonschema.validate(record, schema)


def main() -> int:
    parser = argparse.ArgumentParser(description="append a floor alert record")
    parser.add_argument("--log", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--severity", required=True)
    parser.add_argument("--action", required=True)
    parser.add_argument("--state-after", required=True)
    parser.add_argument("--host", default="")
    parser.add_argument("--container", default="")
    parser.add_argument("--pid", type=int)
    parser.add_argument("--exe", default="")
    parser.add_argument("--code", default="")
    parser.add_argument("--rule-key", default="")
    parser.add_argument("--dest", default="")
    parser.add_argument("--dns-seen", choices=("true", "false"))
    args = parser.parse_args()
    record = build(args)
    try:
        validate(record, schema_path())
    except Exception as exc:  # noqa: BLE001 — refuse a record that would not match the frozen schema
        print(f"alert record rejected: {exc}", file=sys.stderr)
        return 1
    path = Path(args.log)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
