#!/usr/bin/env python3
"""Reject per-namespace overlays that loosen a global Lar rule.

Overlays live in personal-assistant/lar/ns/<ns>/*.overlay.yaml.
They may add a deny or narrow an existing rule. They may not raise a
decision, drop a constraint, or add a destination the global file does not have.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

DECISIONS = {"deny": 0, "allow_as_proposal": 1, "allow": 2}
CLASSES = {"public": 0, "personal": 1, "sensitive": 2, "secret": 3}
EXCEED = {"block": 0, "redact": 1}
GLOBALS = {
    "policy": "policy.yaml",
    "clearance": "clearance.yaml",
    "environments": "environments.yaml",
    "shedding": "shedding.yaml",
}


def repo_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / "personal-assistant/lar/policy.yaml").is_file():
            return candidate
    raise SystemExit("personal-assistant/lar/policy.yaml not found")


def _load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: overlay must be a mapping")
    return data


def _rank(table: dict[str, int], value: object, label: str) -> int:
    if not isinstance(value, str) or value not in table:
        raise ValueError(f"unknown {label} {value!r}")
    return table[value]


def _tight_value(new: object, old: object) -> bool:
    if new == old:
        return True
    if isinstance(old, bool):
        return new is True or new == old
    if isinstance(old, list) and isinstance(new, list):
        return set(map(str, new)) <= set(map(str, old))
    if isinstance(old, dict) and isinstance(new, dict):
        return _tight_match(new, old)
    if isinstance(old, int) and isinstance(new, int) and not isinstance(new, bool):
        return new <= old
    return False


def _tight_match(new: dict, old: dict) -> bool:
    for key, old_value in old.items():
        if key not in new:
            return False
        if not _tight_value(new[key], old_value):
            return False
    return True


def _check_rules(overlay: dict, base: dict, errors: list[str]) -> None:
    if overlay.get("drop") or overlay.get("remove"):
        errors.append("dropping rules loosens the global policy")
    base_default = (base.get("defaults") or {}).get("decision", "deny")
    overlay_defaults = overlay.get("defaults") or {}
    if "decision" in overlay_defaults:
        if _rank(DECISIONS, overlay_defaults["decision"], "decision") > _rank(DECISIONS, base_default, "decision"):
            errors.append("defaults.decision loosens the global policy")
    if "autonomy_level" in overlay and int(overlay["autonomy_level"]) > int(base.get("autonomy_level", 1)):
        errors.append("autonomy_level loosens the global policy")
    base_rules = {rule.get("id"): rule for rule in base.get("rules") or [] if isinstance(rule, dict)}
    for rule in overlay.get("rules") or []:
        if not isinstance(rule, dict) or not rule.get("id"):
            errors.append("overlay rule needs an id")
            continue
        decision = rule.get("decision", "deny")
        rank = _rank(DECISIONS, decision, "decision")
        current = base_rules.get(rule["id"])
        if current is None:
            if rank > 0:
                errors.append(f"{rule['id']}: a new rule must be deny")
            continue
        base_rank = _rank(DECISIONS, current.get("decision", "deny"), "decision")
        if rank > base_rank:
            errors.append(f"{rule['id']}: decision loosens the global rule")
        if not _tight_match(rule.get("match") or {}, current.get("match") or {}):
            errors.append(f"{rule['id']}: match drops or widens a global constraint")


def _check_clearance(overlay: dict, base: dict, errors: list[str]) -> None:
    base_dest = base.get("destinations") or {}
    for name, dest in (overlay.get("destinations") or {}).items():
        if not isinstance(dest, dict):
            errors.append(f"{name}: destination must be a mapping")
            continue
        if name not in base_dest:
            errors.append(f"{name}: new destination loosens clearance")
            continue
        current = base_dest[name] or {}
        new_class = dest.get("max_class", current.get("max_class", "public"))
        old_class = current.get("max_class", "public")
        if _rank(CLASSES, new_class, "max_class") > _rank(CLASSES, old_class, "max_class"):
            errors.append(f"{name}: max_class loosens clearance")
        new_tags = dest.get("tags_allowed", current.get("tags_allowed") or [])
        old_tags = current.get("tags_allowed") or []
        if "*" in new_tags and "*" not in old_tags:
            errors.append(f"{name}: tags_allowed loosens clearance")
        elif isinstance(new_tags, list) and isinstance(old_tags, list) and set(map(str, new_tags)) - set(map(str, old_tags)):
            errors.append(f"{name}: tags_allowed loosens clearance")
    base_rules = base.get("rules") or {}
    overlay_rules = overlay.get("rules") or {}
    if isinstance(overlay_rules, dict) and overlay_rules.get("secret_never_leaves_box") is False:
        if base_rules.get("secret_never_leaves_box", True) is not False:
            errors.append("secret_never_leaves_box cannot be turned off")
    if isinstance(overlay_rules, dict) and "on_exceed" in overlay_rules:
        new_exceed = overlay_rules["on_exceed"]
        old_exceed = base_rules.get("on_exceed", "block") if isinstance(base_rules, dict) else "block"
        if _rank(EXCEED, new_exceed, "on_exceed") > _rank(EXCEED, old_exceed, "on_exceed"):
            errors.append("on_exceed loosens clearance")


def check_overlay(path: Path, root: Path) -> list[str]:
    name = path.name
    if not name.endswith(".overlay.yaml"):
        return [f"{path}: not an overlay"]
    kind = name[: -len(".overlay.yaml")]
    global_name = GLOBALS.get(kind)
    if global_name is None:
        return [f"{path}: unknown overlay kind {kind}"]
    try:
        overlay = _load(path)
    except ValueError as exc:
        return [str(exc)]
    global_path = root / "personal-assistant/lar" / global_name
    base = _load(global_path) if global_path.is_file() else {}
    errors: list[str] = []
    if kind == "clearance" or "destinations" in overlay:
        if not base and "destinations" in overlay:
            errors.append(f"{path}: clearance overlay needs a global file")
        _check_clearance(overlay, base, errors)
    if kind == "policy" or "rules" in overlay and isinstance(overlay.get("rules"), list):
        if not base and any((rule or {}).get("decision", "deny") != "deny" for rule in overlay.get("rules") or []):
            errors.append(f"{path}: policy overlay needs a global file")
        try:
            _check_rules(overlay, base, errors)
        except ValueError as exc:
            errors.append(f"{path}: {exc}")
    return errors


def check_tree(root: Path) -> list[str]:
    ns_root = root / "personal-assistant/lar/ns"
    if not ns_root.is_dir():
        return []
    errors: list[str] = []
    for path in sorted(ns_root.glob("*/*.overlay.yaml")):
        errors.extend(check_overlay(path, root))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reject overlays that loosen a global Lar rule")
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--file", type=Path, default=None)
    args = parser.parse_args(argv)
    root = repo_root(args.root)
    if args.file:
        errors = check_overlay(args.file, root)
    else:
        errors = check_tree(root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("overlay check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
