#!/usr/bin/env python3
"""Fail when host privilege manifests and sudoers disagree.

Tier 3 is PRIVILEGE_FORBIDDEN. A tier-1 irreversible manifest fails.
A sudoers command with a wildcard argument fails. Comments are ignored.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

def _strip_comment(line: str) -> str:
    if line.lstrip().startswith("#"):
        return ""
    out = []
    for char in line:
        if char == "#":
            break
        out.append(char)
    return "".join(out)


def sudoers_tiers(text: str) -> tuple[dict[str, int], list[str]]:
    errors: list[str] = []
    joined: list[str] = []
    buf = ""
    for raw in text.splitlines():
        code = _strip_comment(raw).rstrip()
        if not code:
            continue
        if "*" in code:
            errors.append("wildcard sudoers argument")
        if code.rstrip().endswith("\\"):
            buf += code.rstrip()[:-1] + " "
            continue
        buf += code
        joined.append(buf.strip())
        buf = ""
    if buf:
        joined.append(buf.strip())
    tiers: dict[str, int] = {}
    for line in joined:
        if "LAR_T3" in line or line.startswith("Cmnd_Alias LAR_T3"):
            errors.append("PRIVILEGE_FORBIDDEN tier-3 sudoers entry")
        alias = None
        tier = 0
        if line.startswith("Cmnd_Alias LAR_T1"):
            alias, tier = "LAR_T1", 1
        elif line.startswith("Cmnd_Alias LAR_T2"):
            alias, tier = "LAR_T2", 2
        if alias is None:
            continue
        _name, _, rest = line.partition("=")
        for part in rest.split(","):
            command = part.strip()
            if not command:
                continue
            name = Path(command).name
            if not name.startswith("t1-") and not name.startswith("t2-"):
                errors.append(f"sudoers command is not a wrapper: {command}")
                continue
            expected = 1 if name.startswith("t1-") else 2
            if expected != tier:
                errors.append(f"tier mismatch {name} listed in {alias}")
            tiers[name] = tier
    if not any(item == 1 for item in tiers.values()):
        errors.append("LAR_T1 is empty")
    if not any(item == 2 for item in tiers.values()):
        errors.append("LAR_T2 is empty")
    return tiers, errors


def manifest_errors(manifests: Path, tiers: dict[str, int]) -> list[str]:
    errors: list[str] = []
    files = sorted(manifests.glob("*.yaml")) if manifests.is_dir() else []
    if not files:
        errors.append(f"no host manifests in {manifests}")
        return errors
    for path in files:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            errors.append(f"{path.name} is not an object")
            continue
        privilege = doc.get("privilege") or {}
        tier = privilege.get("tier")
        wrapper = str(privilege.get("wrapper") or "")
        name = Path(wrapper).name
        side = doc.get("side_effect") or {}
        if tier == 3 or tier not in (1, 2):
            errors.append(f"PRIVILEGE_FORBIDDEN {path.name} tier {tier}")
            continue
        if name not in tiers:
            errors.append(f"tier mismatch {path.name} wrapper {name} is not in sudoers")
            continue
        if tiers[name] != tier:
            errors.append(f"tier mismatch {path.name} manifest {tier} sudoers {tiers[name]}")
        if tier == 1 and side.get("reversible") is not True:
            errors.append(f"tier-1 irreversible {path.name}")
        if tier == 1 and side.get("class") != "commit":
            errors.append(f"tier mismatch {path.name} is not an internal commit")
        if tier == 2 and side.get("reversible") is not False:
            errors.append(f"tier mismatch {path.name} tier-2 must be irreversible")
    return errors


def lint(sudoers: Path, manifests: Path) -> list[str]:
    tiers, errors = sudoers_tiers(sudoers.read_text(encoding="utf-8"))
    errors.extend(manifest_errors(manifests, tiers))
    return errors


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--sudoers", type=Path, default=root / "host/sudoers/50-lar")
    parser.add_argument("--manifests", type=Path, default=root / "personal-assistant/lar/registry/tools/host")
    args = parser.parse_args(argv)
    errors = lint(args.sudoers, args.manifests)
    if errors:
        print("\n".join(errors))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
