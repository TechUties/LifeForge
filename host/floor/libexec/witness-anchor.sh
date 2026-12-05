#!/bin/bash
# Daily witness anchor (item 66, built by S9.2). Reads head hashes only.
# No model, no Docker, no freeze, no un-freeze. A missing key or a failed
# signature alerts witness_anchor_stale and exits non-zero so OnFailure runs.
set -euo pipefail

LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$LIB/../../.." && pwd)"
export LAR_FLOOR_LIB="$LIB"
export LAR_WITNESS_ROOT="$ROOT"
exec python3 - "$@" <<'PY'
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HEAD_RE = re.compile(
    r'^\{"ns":"([A-Za-z0-9_.:-]{1,128})","seq":(0|[1-9][0-9]*),"head_hash":"(sha256:[0-9a-f]{64})","ts":"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)"\}\n?$'
)
SIG_PART = re.compile(r"^[A-Za-z0-9+/=]+$")
TRUSTED = "lar-floor-anchor"
STALE_S = 26 * 3600


def emit(code: str) -> None:
    state_dir = Path(os.environ.get("LAR_FLOOR_STATE_DIR", "/var/lib/lar-floor"))
    state_after = "NORMAL"
    state_file = state_dir / "state"
    if state_file.is_file():
        for line in state_file.read_text(encoding="utf-8").splitlines():
            if line.strip() == "state=FROZEN":
                state_after = "FROZEN"
    action = "none" if state_after == "FROZEN" else "led_amber"
    log = os.environ.get("LAR_FLOOR_ALERT_LOG", "/var/log/lar-floor/alerts.jsonl")
    append = Path(os.environ["LAR_FLOOR_LIB"]) / "alert_append.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(append),
            "--log",
            log,
            "--source",
            "auditd",
            "--severity",
            "alert",
            "--action",
            action,
            "--state-after",
            state_after,
            "--code",
            code,
            "--rule-key",
            code,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode)


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def last_anchor(path: Path, ns: str) -> dict | None:
    if not path.is_file():
        return None
    found = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("ns") == ns:
            found = row
    return found


def validate(record: dict) -> None:
    schema_path = Path(os.environ["LAR_WITNESS_ROOT"]) / "personal-assistant/lar/schemas/witness_anchor.json"
    if not schema_path.is_file():
        return
    import jsonschema

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.validate(record, schema)


def sign(payload: bytes, seckey: Path, minisign: str) -> str:
    work = Path(os.environ.get("TMPDIR", "/tmp"))
    body = work / f"lar-anchor-{os.getpid()}.txt"
    sig = work / f"lar-anchor-{os.getpid()}.minisig"
    try:
        body.write_bytes(payload)
        proc = subprocess.run(
            [minisign, "-Sm", str(body), "-s", str(seckey), "-x", str(sig), "-t", TRUSTED],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            raise OSError("minisign failed")
        lines = sig.read_text(encoding="utf-8").splitlines()
        if len(lines) < 4 or lines[2] != f"trusted comment: {TRUSTED}":
            raise OSError("minisign signature shape")
        if not SIG_PART.fullmatch(lines[1]) or not SIG_PART.fullmatch(lines[3]):
            raise OSError("minisign signature alphabet")
        joined = lines[1] + "_" + lines[3]
        if "_" in lines[1] or "_" in lines[3] or len(joined) > 256:
            raise OSError("signature does not fit the anchor record")
        return joined
    finally:
        body.unlink(missing_ok=True)
        sig.unlink(missing_ok=True)


def on_failure() -> int:
    emit("witness_anchor_stale")
    return 0


def main() -> int:
    if "--on-failure" in sys.argv[1:]:
        return on_failure()
    head_dir = Path(os.environ.get("LAR_WITNESS_HEAD_DIR", "/var/lib/lar-witness/head"))
    anchor_path = Path(os.environ.get("LAR_WITNESS_ANCHORS", "/var/lib/lar-floor/witness/anchors.jsonl"))
    seckey = Path(os.environ.get("LAR_FLOOR_ANCHOR_KEY", "/etc/lar-floor/anchor.key"))
    minisign = os.environ.get("LAR_FLOOR_MINISIGN", "minisign")
    if not head_dir.is_dir():
        return 0
    files = sorted(path for path in head_dir.iterdir() if path.is_file())
    if not files:
        return 0
    failed = False
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    for path in files:
        match = HEAD_RE.fullmatch(path.read_text(encoding="utf-8"))
        if not match or path.stem != match.group(1):
            continue
        ns, seq_text, head_hash, ts = match.groups()
        seq = int(seq_text)
        previous = last_anchor(anchor_path, ns)
        if previous is not None:
            prev_seq = int(previous.get("seq", -1))
            prev_hash = str(previous.get("head_hash", ""))
            if seq < prev_seq or (seq == prev_seq and prev_hash != head_hash):
                emit("witness_head_regressed")
                continue
            if seq == prev_seq and prev_hash == head_hash:
                continue
            try:
                delta = parse_ts(ts) - parse_ts(str(previous.get("ts", "")))
            except ValueError:
                emit("witness_anchor_stale")
                failed = True
                continue
            if delta.total_seconds() > STALE_S:
                emit("witness_anchor_stale")
        payload = f"{ns}|{seq}|{head_hash}|{ts}".encode("ascii")
        if not seckey.is_file():
            emit("witness_anchor_stale")
            failed = True
            continue
        try:
            signature = sign(payload, seckey, minisign)
        except OSError:
            emit("witness_anchor_stale")
            failed = True
            continue
        record = {"ts": ts, "ns": ns, "seq": seq, "head_hash": head_hash, "sig": signature}
        validate(record)
        with anchor_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
        os.chmod(anchor_path, 0o644)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
PY
