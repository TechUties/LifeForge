"""Backup plan and the quarterly drill reminder.

The plan copies a pre-built bundle file. It does not build, decrypt, or open
key material. Off-box Qdrant snapshots are not part of the plan. The real
target and the human drill stay parked.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DRILL_ID = "L-DRILL-Q"
DRILL_SENTENCE = "quarterly offline restore drill due"
RETENTION = (7, 4, 12)
BUCKETS = ("lar-docs", "lar-capture", "lar-delivery")
PROXY = "http_proxy=http://lar_egress:3128 https_proxy=http://lar_egress:3128"


def plan_commands(*, staging: str, restic_target: str) -> dict[str, Any]:
    """Commands for a fixture inventory. Tombstones ride in the database dump."""
    stage = staging.rstrip("/")
    repo = restic_target
    commands = [
        f"pg_dump -Fc --username=lar_backup --dbname=lar --file={stage}/postgres/lar.dump",
        f"pg_dump -Fc --username=lar_backup --dbname=lar --table=lar.shred_keys --file={stage}/postgres/shred_keys.dump",
    ]
    for bucket in BUCKETS:
        commands.append(f"mc mirror --overwrite src/{bucket} {stage}/minio/{bucket}")
    commands.append(f"mc mirror --overwrite src/kb-private/lar {stage}/minio/kb-private/lar")
    commands.append(
        f"{PROXY} restic -r {repo} backup --tag data {stage}/postgres/lar.dump {stage}/minio"
    )
    commands.append(
        f"{PROXY} restic -r {repo} backup --tag shred_keys {stage}/postgres/shred_keys.dump"
    )
    daily, weekly, monthly = RETENTION
    for tag in ("data", "shred_keys"):
        commands.append(
            f"{PROXY} restic -r {repo} forget --tag {tag} "
            f"--keep-daily {daily} --keep-weekly {weekly} --keep-monthly {monthly} --prune"
        )
    return {
        "commands": commands,
        "includes_shred_tombstones": True,
        "shred_keys_tag": "shred_keys",
        "retention": {"daily": daily, "weekly": weekly, "monthly": monthly},
        "off_box_qdrant_snapshot": False,
        "egress": "lar_egress",
    }


def write_manifest(directory: Path, *, namespace: str = "shared", now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    files = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.name == "MANIFEST.json":
            continue
        rel = path.relative_to(directory).as_posix()
        if ".." in rel or rel.startswith("/"):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        files.append({"path": rel, "sha256": digest, "bytes": path.stat().st_size})
    payload = {
        "format": "lar-backup-manifest/1",
        "created_at": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ns": namespace or "shared",
        "files": files,
    }
    (directory / "MANIFEST.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def _bundle_date(path: Path) -> str:
    name = path.name
    if name.startswith("bundle-") and name.endswith(".age"):
        return name[len("bundle-") : -len(".age")]
    return ""


def stage_key_bundle(source: Path, dest: Path, rotation: str | None = None) -> dict[str, Any]:
    """Copy the newest bundle and its receipt unchanged. Raise a card when it is missing or older."""
    dest.mkdir(parents=True, exist_ok=True)
    bundles = sorted(path for path in source.glob("bundle-*.age") if path.is_file())
    if not bundles:
        card = _card("missing")
        return {"status": "missing", "card": card, "copied": None}
    newest = bundles[-1]
    date = _bundle_date(newest)
    receipt = newest.with_suffix(".json")
    target_age = dest / newest.name
    shutil.copyfile(newest, target_age)
    copied_json = None
    if receipt.is_file():
        copied_json = dest / receipt.name
        shutil.copyfile(receipt, copied_json)
    stale = bool(rotation and date < rotation)
    missing_receipt = copied_json is None
    if stale or missing_receipt:
        reason = "stale" if stale else "missing_receipt"
        return {
            "status": reason,
            "card": _card(reason),
            "copied": str(target_age),
            "date": date,
        }
    return {"status": "copied", "card": None, "copied": str(target_age), "date": date}


def _card(reason: str) -> dict[str, Any]:
    return {
        "state": "needs_you",
        "title_code": "backup.bundle_" + reason,
        "sentence": "key bundle missing or older than the newest rotation",
        "reason": reason,
    }


def register_offline_drill(
    scheduler: Any,
    *,
    namespace: str = "shared",
    last_recorded: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Needs-you card 90 days after the last offline drill, then weekly until recorded."""
    due = now if last_recorded is None else last_recorded + timedelta(days=90)
    trigger = {
        "id": DRILL_ID,
        "ns": namespace or "shared",
        "kind": "cron",
        "enabled": True,
        "confirmed_by": None,
        "spec": {
            "rrule": "FREQ=WEEKLY",
            "dtstart": due.isoformat(),
            "importance": 1,
            "urgency": 1,
            "actionability": 1,
            "confidence": 1,
            "interrupt_cost": 0,
            "cost_norm": 0,
            "task_kind": "reminder",
            "title_code": "backup.offline_drill_due",
        },
    }
    return scheduler.add_trigger(trigger)


def tick_drill(scheduler: Any, now: datetime) -> list[dict[str, Any]]:
    before = len(scheduler.cards)
    scheduler.tick(now)
    fresh = []
    for card in scheduler.cards[before:]:
        if card.get("state") == "needs_you":
            card["title_code"] = "backup.offline_drill_due"
            card["sentence"] = DRILL_SENTENCE
            fresh.append(card)
    return fresh


def record_drill(scheduler: Any) -> None:
    for trigger in scheduler.triggers:
        if trigger.get("id") == DRILL_ID:
            trigger["enabled"] = False
