"""Cluster runtime failures. A case opens at three occurrences of one key."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from activity import FAILURE_CLASSES

THRESHOLD = 3
SOURCES = ("activity", "eval", "revert", "diagnosis")
_CLASS = frozenset(FAILURE_CLASSES)
_CODE = re.compile(r"^[a-z0-9_.:-]{1,64}$")


@dataclass(frozen=True)
class Occurrence:
    failure_class: str
    tool: str
    task_type: str
    source: str
    source_id: str
    sample: str = ""


@dataclass
class Cluster:
    failure_class: str
    tool: str
    task_type: str
    occurrences: list[Occurrence] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.occurrences)

    @property
    def cluster_hash(self) -> str:
        raw = f"{self.failure_class}|{self.tool}|{self.task_type}".encode()
        return "sha256:" + hashlib.sha256(raw).hexdigest()

    def source_counts(self) -> dict[str, int]:
        counts = {name: 0 for name in SOURCES}
        for item in self.occurrences:
            if item.source in counts:
                counts[item.source] += 1
        return counts


def occurrence(
    failure_class: object,
    tool: object,
    task_type: object,
    source: str,
    source_id: object,
    sample: str = "",
) -> Occurrence | None:
    """A missing or non-code field does not enter a cluster."""
    if failure_class not in _CLASS:
        return None
    if not isinstance(tool, str) or not _CODE.fullmatch(tool):
        return None
    if not isinstance(task_type, str) or not _CODE.fullmatch(task_type):
        return None
    if source not in SOURCES:
        return None
    if not isinstance(source_id, str) or not source_id or len(source_id) > 128:
        return None
    return Occurrence(
        failure_class=str(failure_class),
        tool=tool,
        task_type=task_type,
        source=source,
        source_id=source_id,
        sample=sample if isinstance(sample, str) else "",
    )


def cluster(rows: list[Occurrence]) -> list[Cluster]:
    """Group by (failure_class, tool, task_type). Open only at three or more."""
    grouped: dict[tuple[str, str, str], list[Occurrence]] = {}
    for row in rows:
        key = (row.failure_class, row.tool, row.task_type)
        grouped.setdefault(key, []).append(row)
    opened: list[Cluster] = []
    for (failure_class, tool, task_type), items in sorted(grouped.items()):
        if len(items) < THRESHOLD:
            continue
        opened.append(
            Cluster(
                failure_class=failure_class,
                tool=tool,
                task_type=task_type,
                occurrences=list(items),
            )
        )
    return opened
