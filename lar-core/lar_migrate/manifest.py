from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from .config import manifest_schema_path


@dataclass(frozen=True)
class MigrationManifest:
    id: str
    version: int
    domain: str
    kind: str
    depends_on: tuple[str, ...]
    reversible: bool
    destructive: bool
    pattern: str
    lock: str
    timeout_s: int
    checks_pre: tuple[str, ...]
    checks_post: tuple[str, ...]
    invariants: tuple[str, ...]
    emits: bool
    path: Path

    @property
    def numeric_prefix(self) -> int:
        return int(self.id[:3])


def load_manifest(path: Path) -> MigrationManifest:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: manifest must be a mapping")
    schema = json.loads(manifest_schema_path().read_text(encoding="utf-8"))
    jsonschema.validate(raw, schema)
    checks = raw.get("checks") or {}
    return MigrationManifest(
        id=raw["id"],
        version=int(raw["version"]),
        domain=raw["domain"],
        kind=raw["kind"],
        depends_on=tuple(raw.get("depends_on") or []),
        reversible=bool(raw["reversible"]),
        destructive=bool(raw["destructive"]),
        pattern=raw["pattern"],
        lock=raw["lock"],
        timeout_s=int(raw["timeout_s"]),
        checks_pre=tuple(checks.get("pre") or []),
        checks_post=tuple(checks.get("post") or []),
        invariants=tuple(raw.get("invariants") or []),
        emits=bool(raw["emits"]),
        path=path,
    )


def file_checksum(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def migration_checksum(up_path: Path, down_path: Path | None) -> str:
    digest = hashlib.sha256()
    digest.update(up_path.read_bytes())
    if down_path is not None:
        digest.update(down_path.read_bytes())
    return digest.hexdigest()