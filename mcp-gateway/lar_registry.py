"""Load and validate tool manifests. An invalid manifest refuses startup."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from lar_policy import schema_path


class RegistryError(RuntimeError):
    pass


_CACHE: dict[str, dict[str, Any]] | None = None


def registry_dir() -> Path:
    env = os.environ.get("LAR_REGISTRY_DIR")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/registry"
        if candidate.is_dir():
            return candidate
    return Path("/app/lar/registry")


def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(schema_path("registry_manifest.json").read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def load(*, force: bool = False) -> dict[str, dict[str, Any]]:
    """Return manifests keyed by gateway_name. Raises RegistryError if any file is invalid."""
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    root = registry_dir()
    if not root.is_dir():
        raise RegistryError(f"registry directory missing: {root}")
    validator = _validator()
    found: dict[str, dict[str, Any]] = {}
    files = sorted(root.rglob("*.yaml"))
    if not files:
        raise RegistryError("registry has no manifests")
    for path in files:
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise RegistryError(f"invalid manifest {path.name}: {exc}") from exc
        if not isinstance(doc, dict):
            raise RegistryError(f"invalid manifest {path.name}: not an object")
        communication = doc.get("communication")
        check_doc = dict(doc)
        check_doc.pop("communication", None)
        errors = sorted(validator.iter_errors(check_doc), key=lambda item: list(item.path))
        if errors:
            raise RegistryError(f"invalid manifest {path.name}: {errors[0].message}")
        _require_communication(doc, communication)
        name = str(doc["gateway_name"])
        if name in found:
            raise RegistryError(f"duplicate gateway_name {name}")
        found[name] = doc
    from lar_connectors import ConnectorError, validate_catalog

    try:
        validate_catalog(found)
    except ConnectorError as exc:
        raise RegistryError(str(exc)) from exc
    _CACHE = found
    return found


def get(name: str) -> dict[str, Any] | None:
    return load().get(name)


def _require_communication(doc: dict[str, Any], communication: Any) -> None:
    """Commit tools carry a voice. speaks_as=owner without an audience adapter refuses load."""
    side = (doc.get("side_effect") or {}).get("class")
    name = str(doc.get("gateway_name") or doc.get("id") or "tool")
    if side != "commit":
        return
    if not isinstance(communication, dict):
        raise RegistryError(f"{name} commit tool missing communication")
    speaks = communication.get("speaks_as")
    if speaks not in {"owner", "lar", "system"}:
        raise RegistryError(f"{name} speaks_as must be owner, lar, or system")
    audience_fn = communication.get("audience_fn")
    if speaks == "owner" and not audience_fn:
        raise RegistryError(f"{name} speaks_as=owner requires audience_fn")
    if not communication.get("attribution_field"):
        raise RegistryError(f"{name} missing attribution_field")
