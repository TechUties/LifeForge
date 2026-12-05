"""Stage registry. One file per slot; a missing file keeps the BUS.1 placeholder."""
from __future__ import annotations

import hashlib
import importlib.util
import re
from pathlib import Path
from typing import Any

from stages.placeholders import PLACEHOLDERS

SLOTS = ("clearance", "routing", "local_queue", "canary", "witness_sign")
_FILE = re.compile(r"s\d+_.+\.py")
_CURRENT: "Registry | None" = None


class StageConflict(RuntimeError):
    """Two stage files claimed one slot. Startup refuses."""


class Registry:
    def __init__(self) -> None:
        self.impl: dict[str, Any] = {}
        self.meta: dict[str, dict[str, Any]] = {}

    def get(self, slot: str) -> Any:
        if slot not in self.impl:
            raise KeyError(slot)
        return self.impl[slot]

    def is_placeholder(self, slot: str) -> bool:
        return bool(self.meta[slot]["placeholder"])


def _sha_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _load_module(path: Path) -> Any:
    name = "stages." + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise StageConflict(f"cannot load {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_stages(directory: Path | None = None) -> Registry:
    directory = directory or Path(__file__).resolve().parent
    found: dict[str, tuple[Any, Any, Path]] = {}
    for path in sorted(directory.glob("s*_*.py")):
        if not _FILE.fullmatch(path.name):
            continue
        module = _load_module(path)
        stage = getattr(module, "STAGE", None)
        if not isinstance(stage, dict) or "slot" not in stage or "impl" not in stage:
            raise StageConflict(f"{path.name} missing STAGE")
        slot = stage["slot"]
        if slot not in SLOTS:
            raise StageConflict(f"unknown slot {slot}")
        if slot in found:
            raise StageConflict(f"two files for slot {slot}")
        found[slot] = (stage, module, path)
    registry = Registry()
    placeholder_sha = _sha_file(directory / "placeholders.py") if (directory / "placeholders.py").is_file() else _sha_file(Path(__file__).resolve().parent / "placeholders.py")
    for slot in SLOTS:
        if slot in found:
            stage, module, path = found[slot]
            registry.impl[slot] = stage["impl"]
            registry.meta[slot] = {
                "placeholder": False,
                "impl_module": module.__name__,
                "sha256": _sha_file(path),
                "owner": stage.get("owner"),
            }
        else:
            impl = PLACEHOLDERS[slot]
            if slot == "local_queue":
                impl = type(impl)()
            registry.impl[slot] = impl
            registry.meta[slot] = {
                "placeholder": True,
                "impl_module": "stages.placeholders",
                "sha256": placeholder_sha,
                "owner": "BUS.1",
            }
    return registry


def install(registry: Registry) -> Registry:
    global _CURRENT
    _CURRENT = registry
    return registry


def current() -> Registry:
    global _CURRENT
    if _CURRENT is None:
        _CURRENT = load_stages()
    return _CURRENT


def get(slot: str) -> Any:
    return current().get(slot)


def stage_loaded_envelopes(registry: Registry) -> list[dict[str, Any]]:
    from lar_bus import new_envelope

    events = []
    for slot in SLOTS:
        meta = registry.meta[slot]
        events.append(
            new_envelope(
                type="lar.ops.stage.loaded",
                source="lar://core/stages",
                namespace="system:ops",
                actor={"kind": "system", "principal": "svc:lar_core"},
                privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
                data={
                    "slot": slot,
                    "impl_module": meta["impl_module"],
                    "sha256": meta["sha256"],
                },
            )
        )
    return events
