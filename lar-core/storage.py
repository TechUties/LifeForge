"""Storage judgment. Purge and format stay proposals. Cold tier is not applied.

Docker volumes and Ollama models are read only when hostd answers volume_usage.
That action is not added to the hostd catalog here. MinIO is listed only with
the read-only service user. Events use ids on the subject: the frozen
lar.ops.storage.* schemas admit no data fields.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

SCAN_INTERVAL_S = 3600
COLD_AFTER_DAYS = 90
PARTITION_RETENTION_DAYS = 395
TARGET_USED_FRACTION = 0.78
DIGEST_USED_PCT = 85.0
URGENT_USED_PCT = 92.0
URGENT_DAYS = 3.0
HOT_KINDS = frozenset({"postgres", "qdrant", "lar_bus"})
COLD_KINDS = frozenset({"minio", "backup", "event_partition"})
_SUBJECT = re.compile(r"^[0-9A-Za-z_:./-]{1,128}$")


class ConfirmationRequired(PermissionError):
    """A delete was refused because its per-item confirmation is missing."""


@dataclass
class Dataset:
    dataset_id: str
    kind: str
    location: str
    volume: str
    bytes: int
    last_access: datetime | None = None
    last_modified: datetime | None = None
    active_refs: int = 0
    recoverability: float = 0.0
    recover_how: str = ""
    owner_pin: bool = False
    sole_copy: bool = False
    sensitivity: str = "personal"
    scanned_at: datetime | None = None
    open_file: bool = False
    family: str | None = None
    hot: bool = False

    def as_row(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "kind": self.kind,
            "location": self.location,
            "volume": self.volume,
            "bytes": int(self.bytes),
            "last_access": _iso(self.last_access),
            "last_modified": _iso(self.last_modified),
            "active_refs": int(self.active_refs),
            "recoverability": float(self.recoverability),
            "recover_how": self.recover_how,
            "owner_pin": bool(self.owner_pin),
            "sole_copy": bool(self.sole_copy),
            "sensitivity": self.sensitivity,
            "open_file": bool(self.open_file),
            "family": self.family,
            "hot": bool(self.hot or self.kind in HOT_KINDS),
        }


@dataclass
class ScanResult:
    datasets: list[Dataset] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    scanned_at: datetime | None = None


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date().isoformat()


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def days_since(dataset: Dataset, now: datetime) -> float:
    """Access time, else last_modified. Unknown time counts as just now."""
    stamp = dataset.last_access or dataset.last_modified
    if stamp is None:
        return 0.0
    delta = _aware(now) - _aware(stamp)
    return max(0.0, delta.total_seconds() / 86400.0)


def recency(days: float) -> float:
    return math.exp(-float(days) / 30.0)


def ref_score(active_refs: int) -> float:
    return min(1.0, max(0, int(active_refs)) / 3.0)


def retention_value(dataset: Dataset, now: datetime) -> float:
    """V = 0.35*recency + 0.30*refs + 0.35*(1-recoverability), plus 1 if pinned."""
    days = days_since(dataset, now)
    unrecover = 1.0 - float(dataset.recoverability)
    value = 0.35 * recency(days) + 0.30 * ref_score(dataset.active_refs) + 0.35 * unrecover
    if dataset.owner_pin:
        value += 1.0
    return value


def purge_priority(dataset: Dataset, bytes_needed: int, now: datetime) -> float:
    if bytes_needed <= 0 or dataset.bytes <= 0:
        return 0.0
    value = retention_value(dataset, now)
    return math.sqrt(dataset.bytes / float(bytes_needed)) * (1.0 - min(1.0, value))


def newest_backup_ids(datasets: list[Dataset]) -> set[str]:
    best: dict[str, tuple[datetime, str]] = {}
    for dataset in datasets:
        if dataset.kind != "backup":
            continue
        family = dataset.family or dataset.dataset_id
        stamp = dataset.last_modified or dataset.last_access or datetime.min.replace(tzinfo=timezone.utc)
        stamp = _aware(stamp)
        current = best.get(family)
        if current is None or stamp > current[0] or (stamp == current[0] and dataset.dataset_id > current[1]):
            best[family] = (stamp, dataset.dataset_id)
    return {item[1] for item in best.values()}


def exclusion_reason(dataset: Dataset, datasets: list[Dataset], now: datetime) -> str | None:
    if dataset.owner_pin or dataset.hot or dataset.kind in HOT_KINDS:
        return "pinned" if dataset.owner_pin else "hot"
    if dataset.sole_copy and dataset.active_refs > 0:
        return "sole_copy"
    if dataset.sensitivity == "secret":
        return "secret"
    if dataset.open_file:
        return "open_file"
    if dataset.dataset_id in newest_backup_ids(datasets):
        return "newest_backup"
    if dataset.kind == "event_partition" and days_since(dataset, now) < PARTITION_RETENTION_DAYS:
        return "young_partition"
    return None


def days_to_full(
    samples: list[tuple[datetime, float]],
    capacity: int,
    now: datetime,
) -> float | None:
    """Days until full from a 7-day linear slope. Flat or falling growth is unknown."""
    if capacity <= 0:
        return None
    end = _aware(now)
    start = end - timedelta(days=7)
    window = [( _aware(ts), float(used)) for ts, used in samples if start <= _aware(ts) <= end]
    window.sort(key=lambda item: item[0])
    if len(window) < 2:
        return None
    origin = window[0][0]
    xs = [(ts - origin).total_seconds() / 86400.0 for ts, _used in window]
    ys = [used for _ts, used in window]
    count = float(len(xs))
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / var_x
    if slope <= 0:
        return None
    free = float(capacity) - ys[-1]
    if free <= 0:
        return 0.0
    return free / slope


def pressure(
    *,
    used_bytes: int,
    capacity: int,
    samples: list[tuple[datetime, float]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    used_pct = 0.0 if capacity <= 0 else (100.0 * float(used_bytes) / float(capacity))
    horizon = days_to_full(list(samples or []), capacity, moment)
    level = None
    if used_pct >= URGENT_USED_PCT or (horizon is not None and horizon < URGENT_DAYS):
        level = "urgent"
    elif used_pct >= DIGEST_USED_PCT:
        level = "digest"
    target = max(0, int(used_bytes) - int(TARGET_USED_FRACTION * capacity))
    if level is None:
        target = 0
    return {
        "used_pct": used_pct,
        "days_to_full": horizon,
        "level": level,
        "target_free_bytes": target,
        "volume": "/",
    }


def _can_move_cold(dataset: Dataset, now: datetime) -> bool:
    return (
        dataset.kind in COLD_KINDS
        and dataset.active_refs == 0
        and days_since(dataset, now) >= COLD_AFTER_DAYS
        and dataset.bytes > 0
    )


def _can_compress(dataset: Dataset) -> bool:
    return dataset.kind not in {"ollama", "backup"} and dataset.bytes > 0


def _irreversible(dataset: Dataset, action: str) -> bool:
    return action == "delete" and float(dataset.recoverability) < 1.0


def build_purge_items(
    datasets: list[Dataset],
    *,
    target_free_bytes: int,
    now: datetime,
) -> list[dict[str, Any]]:
    """Prefer move_cold, then compress, then delete, and stop at the target."""
    eligible = [item for item in datasets if exclusion_reason(item, datasets, now) is None and item.bytes > 0]
    ranked = sorted(
        eligible,
        key=lambda item: (-purge_priority(item, target_free_bytes, now), item.dataset_id),
    )
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()
    remaining = int(target_free_bytes)
    steps = (
        ("move_cold", lambda item: _can_move_cold(item, now)),
        ("compress", _can_compress),
        ("delete", lambda item: item.bytes > 0),
    )
    for action, allowed in steps:
        if remaining <= 0:
            break
        for dataset in ranked:
            if remaining <= 0:
                break
            if dataset.dataset_id in seen or not allowed(dataset):
                continue
            irreversible = _irreversible(dataset, action)
            value = retention_value(dataset, now)
            chosen.append(
                {
                    "dataset_id": dataset.dataset_id,
                    "bytes": int(dataset.bytes),
                    "last_access": _date(dataset.last_access or dataset.last_modified),
                    "active_refs": int(dataset.active_refs),
                    "recoverability": float(dataset.recoverability),
                    "recover_how": dataset.recover_how,
                    "V": round(value, 4),
                    "action": action,
                    "irreversible": irreversible,
                }
            )
            seen.add(dataset.dataset_id)
            remaining -= int(dataset.bytes)
    return chosen


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _subject(value: str) -> str:
    if _SUBJECT.fullmatch(value or ""):
        return value
    return "id-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def _envelope(event_type: str, namespace: str, data: dict[str, Any], subject: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type=event_type,
        source="lar://core/storage",
        namespace=namespace or "shared",
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=data,
        subject=_subject(subject),
    )
    validate_envelope(event)
    return event


def _ops(event_type: str, namespace: str, subject: str) -> dict[str, Any]:
    return _envelope(event_type, namespace, {}, subject)


def _tool_events(namespace: str, tool: str, proposal_id: str) -> list[dict[str, Any]]:
    """Tier-2 and purge tools stay allow_as_proposal. They never emit allow."""
    call_id = _ulid()
    digest = hashlib.sha256(proposal_id.encode("utf-8")).hexdigest()
    requested = _envelope(
        "lar.agent.tool.call.requested",
        namespace,
        {
            "call_id": call_id,
            "tool": tool,
            "arguments_hash": "sha256:" + digest,
            "arguments_ref": f"lar://proposals/{proposal_id}",
            "side_effect": "commit",
        },
        call_id,
    )
    decided = _envelope(
        "lar.agent.tool.call.decided",
        namespace,
        {
            "call_id": call_id,
            "decision": "allow_as_proposal",
            "rule_id": "external-or-irreversible",
            "proposal_id": proposal_id,
        },
        call_id,
    )
    created = _envelope(
        "lar.agent.proposal.created",
        namespace,
        {"proposal_id": proposal_id, "status": "pending"},
        proposal_id,
    )
    return [requested, decided, created]


def audience_or_shared(value: str | None) -> str:
    """An empty or unknown audience stays the shared namespace."""
    if not value or value == "unknown":
        return "shared"
    return value


def make_proposal(
    *,
    volume: str,
    used_pct: float,
    used_bytes: int,
    days_to_full_value: float | None,
    target_free_bytes: int,
    capacity: int,
    items: list[dict[str, Any]],
    now: datetime,
    namespace: str = "shared",
    tool: str = "storage.purge",
) -> dict[str, Any]:
    proposal_id = _ulid()
    freed = sum(int(item["bytes"]) for item in items)
    used_after = max(0, int(used_bytes) - freed)
    expected = 0.0 if capacity <= 0 else (100.0 * used_after / float(capacity))
    irreversible = sum(int(item["bytes"]) for item in items if item.get("irreversible"))
    body = {
        "proposal_id": proposal_id,
        "ns": audience_or_shared(namespace),
        "volume": volume,
        "tool": tool,
        "decision": "allow_as_proposal",
        "trigger": {
            "used_pct": round(float(used_pct), 1),
            "days_to_full": None if days_to_full_value is None else round(float(days_to_full_value), 1),
        },
        "target_free_bytes": int(target_free_bytes),
        "expected_used_pct_after": round(expected, 1),
        "irreversible_bytes": int(irreversible),
        "items": items,
        "expires_at": _iso(now + timedelta(days=7)),
        "applied": False,
    }
    events = _tool_events(namespace, tool, proposal_id)
    events.append(_ops("lar.ops.storage.purge_proposed", namespace, proposal_id))
    body["events"] = events
    return body


def judge_inventory(
    datasets: list[Dataset],
    *,
    used_bytes: int,
    capacity: int,
    now: datetime | None = None,
    samples: list[tuple[datetime, float]] | None = None,
    namespace: str = "shared",
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    state = pressure(used_bytes=used_bytes, capacity=capacity, samples=samples, now=moment)
    events = [_ops("lar.ops.storage.scanned", namespace, _ulid())]
    digest: list[dict[str, Any]] = []
    proposal = None
    if state["level"] in {"digest", "urgent"}:
        digest.append(
            {
                "kind": "digest",
                "label_code": "storage.pressure",
                "used_pct": round(state["used_pct"], 1),
                "volume": state["volume"],
            }
        )
        events.append(_ops("lar.ops.storage.pressure", namespace, "digest"))
    if state["level"] == "urgent":
        items = build_purge_items(datasets, target_free_bytes=state["target_free_bytes"], now=moment)
        proposal = make_proposal(
            volume=state["volume"],
            used_pct=state["used_pct"],
            used_bytes=used_bytes,
            days_to_full_value=state["days_to_full"],
            target_free_bytes=state["target_free_bytes"],
            capacity=capacity,
            items=items,
            now=moment,
            namespace=namespace,
        )
        events.extend(proposal["events"])
        events.append(_ops("lar.ops.storage.pressure", namespace, "urgent"))
    return {
        "pressure": state,
        "digest": digest,
        "proposal": proposal,
        "events": events,
        "namespace": namespace or "shared",
    }


def dry_run(proposal: dict[str, Any], confirmed_ids: set[str] | None = None) -> dict[str, Any]:
    """Free reversible items. An irreversible delete waits for its own confirmation."""
    confirmed = set(confirmed_ids or ())
    freed = 0
    executed: list[str] = []
    held: list[str] = []
    events: list[dict[str, Any]] = []
    namespace = str(proposal.get("ns") or "shared")
    for item in proposal.get("items") or []:
        dataset_id = str(item["dataset_id"])
        if item.get("action") == "delete" and item.get("irreversible") and dataset_id not in confirmed:
            held.append(dataset_id)
            continue
        freed += int(item["bytes"])
        executed.append(dataset_id)
        events.append(_ops("lar.ops.storage.purged", namespace, dataset_id))
    return {"freed_bytes": freed, "executed": executed, "held": held, "events": events}


def execute_delete(item: dict[str, Any], *, confirmed: bool) -> None:
    if item.get("action") == "delete" and not confirmed:
        raise ConfirmationRequired(item.get("dataset_id") or "delete")
    if item.get("irreversible") and not confirmed:
        raise ConfirmationRequired(item.get("dataset_id") or "delete")


def cold_tier_proposal(*, volume_name: str = "cold", namespace: str = "shared", now: datetime | None = None) -> dict[str, Any]:
    """Describe minio_cold. Do not add the tier and do not start the profile."""
    moment = now or datetime.now(timezone.utc)
    proposal_id = _ulid()
    mount = f"/srv/lar/volumes/{volume_name}"
    body = {
        "proposal_id": proposal_id,
        "ns": audience_or_shared(namespace),
        "tool": "storage.cold_tier",
        "decision": "allow_as_proposal",
        "applied": False,
        "service": "minio_cold",
        "profile": "lar-cold",
        "data_dir": mount,
        "transition_days": 90,
        "command": "mc ilm tier add minio COLD --endpoint minio_cold",
        "rule": "transition objects older than 90 days with no refs",
        "expires_at": _iso(moment + timedelta(days=7)),
        "events": _tool_events(namespace, "storage.cold_tier", proposal_id),
    }
    return body


def ro_credentials(env: dict[str, str] | None = None) -> tuple[str, str] | None:
    source = env if env is not None else os.environ
    access = str(source.get("LAR_MINIO_RO_ACCESS_KEY") or "")
    secret = str(source.get("LAR_MINIO_RO_SECRET_KEY") or "")
    if not access or not secret:
        return None
    return access, secret


def read_spool(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            payload["_file"] = path.name
            found.append(payload)
    return found


def _blank(event: dict[str, Any]) -> bool:
    if event.get("kind") == "blank":
        return True
    label = str(event.get("label") or "")
    fs_type = event.get("fs_type")
    return not label and fs_type in (None, "")


def _labelled_name(event: dict[str, Any]) -> str | None:
    label = str(event.get("label") or "")
    name = str(event.get("name") or "")
    if label.startswith("LARDATA-"):
        name = name or label[len("LARDATA-") :]
    elif name and event.get("kind") == "labelled":
        pass
    else:
        return None
    if not name or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        return None
    return name


def discover(
    directory: Path,
    *,
    namespace: str = "shared",
    hostd: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Labelled volumes mount through tier-1. Blank disks only propose format."""
    moment = now or datetime.now(timezone.utc)
    events: list[dict[str, Any]] = []
    mounted: list[str] = []
    proposals: list[dict[str, Any]] = []
    calls: list[str] = []
    for raw in read_spool(directory):
        if _blank(raw):
            name = str(raw.get("dev") or raw.get("name") or "disk")
            proposal_id = _ulid()
            proposal = {
                "proposal_id": proposal_id,
                "ns": audience_or_shared(namespace),
                "tool": "storage.format",
                "decision": "allow_as_proposal",
                "tier": 2,
                "applied": False,
                "dev": name,
                "expires_at": _iso(moment + timedelta(days=7)),
            }
            tool_events = _tool_events(namespace, "storage.format", proposal_id)
            proposal["events"] = tool_events
            events.extend(tool_events)
            events.append(_ops("lar.ops.storage.discovered", namespace, _subject(name)))
            proposals.append(proposal)
            continue
        name = _labelled_name(raw)
        if name is None:
            continue
        mount = f"/srv/lar/volumes/{name}"
        events.append(_ops("lar.ops.storage.discovered", namespace, name))
        if hostd is not None:
            calls.append("mount_volume")
            reply = hostd("mount_volume", {"volume": name, "path": mount})
            if isinstance(reply, dict) and reply.get("ok"):
                mounted.append(mount)
                events.append(_ops("lar.ops.storage.mounted", namespace, name))
    return {"events": events, "mounted": mounted, "proposals": proposals, "hostd_actions": calls}


class Scanner:
    def __init__(self) -> None:
        self.last: datetime | None = None
        self.warnings: list[str] = []

    def due(self, now: datetime) -> bool:
        if self.last is None:
            return True
        return (_aware(now) - _aware(self.last)).total_seconds() >= SCAN_INTERVAL_S

    def scan(
        self,
        now: datetime | None = None,
        *,
        force: bool = False,
        env: dict[str, str] | None = None,
        minio_lister: Callable[[str, str], list[Dataset]] | None = None,
        hostd: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        backups: Path | None = None,
        extra: list[Dataset] | None = None,
    ) -> ScanResult | None:
        moment = now or datetime.now(timezone.utc)
        if not force and not self.due(moment):
            return None
        self.last = moment
        result = ScanResult(scanned_at=moment)
        creds = ro_credentials(env)
        if creds is None:
            result.warnings.append("minio read-only credentials absent; scan skipped")
            result.skipped.append("minio")
        elif minio_lister is not None:
            access, secret = creds
            result.datasets.extend(minio_lister(access, secret))
        if hostd is None:
            result.warnings.append("hostd volume_usage unavailable; docker volumes and ollama models skipped")
            result.skipped.append("volume_usage")
        else:
            reply = hostd("volume_usage", {})
            if not isinstance(reply, dict) or not reply.get("ok"):
                result.warnings.append("hostd volume_usage unavailable; docker volumes and ollama models skipped")
                result.skipped.append("volume_usage")
            else:
                for raw in reply.get("datasets") or []:
                    if isinstance(raw, dict) and raw.get("dataset_id"):
                        result.datasets.append(_dataset_from(raw))
        if backups is not None and backups.is_dir():
            result.datasets.extend(_backups_from(backups, moment))
        if extra:
            result.datasets.extend(extra)
        self.warnings = list(result.warnings)
        return result


def _dataset_from(raw: dict[str, Any]) -> Dataset:
    def _time(value: Any) -> datetime | None:
        if not value or not isinstance(value, str):
            return None
        text = value.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None

    return Dataset(
        dataset_id=str(raw["dataset_id"]),
        kind=str(raw.get("kind") or "docker_volume"),
        location=str(raw.get("location") or ""),
        volume=str(raw.get("volume") or "/"),
        bytes=int(raw.get("bytes") or 0),
        last_access=_time(raw.get("last_access")),
        last_modified=_time(raw.get("last_modified")),
        active_refs=int(raw.get("active_refs") or 0),
        recoverability=float(raw.get("recoverability") or 0),
        recover_how=str(raw.get("recover_how") or ""),
        owner_pin=bool(raw.get("owner_pin")),
        sole_copy=bool(raw.get("sole_copy")),
        sensitivity=str(raw.get("sensitivity") or "personal"),
        open_file=bool(raw.get("open_file")),
        family=raw.get("family"),
        hot=bool(raw.get("hot")),
    )


def _backups_from(root: Path, now: datetime) -> list[Dataset]:
    found: list[Dataset] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        family = path.parent.name or "backup"
        stat = path.stat()
        modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        found.append(
            Dataset(
                dataset_id=f"backup:{family}/{path.name}",
                kind="backup",
                location=str(path),
                volume="/",
                bytes=stat.st_size,
                last_modified=modified,
                recoverability=0.5,
                recover_how="restore from a newer backup of the same family",
                sensitivity="personal",
                scanned_at=now,
                family=family,
            )
        )
    return found
