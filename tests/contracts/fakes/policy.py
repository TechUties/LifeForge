"""First-match policy evaluator for the frozen policy.yaml. No match means deny."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
POLICY = ROOT / "personal-assistant/lar/policy.yaml"


def load_policy(path: Path = POLICY) -> dict:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if doc.get("defaults", {}).get("decision") != "deny":
        raise ValueError("defaults.decision must be deny")
    return doc


def evaluate(request: dict, doc: dict | None = None) -> dict:
    doc = doc or load_policy()
    for rule in doc.get("rules") or []:
        if _match(rule.get("match") or {}, request):
            return {
                "decision": rule["decision"],
                "rule_id": rule["id"],
                "obligations": list(rule.get("obligations") or []),
            }
    return {"decision": doc["defaults"]["decision"], "rule_id": None, "obligations": []}


def _match(spec: dict, request: dict) -> bool:
    if "any" in spec:
        return any(_match(item, request) for item in spec["any"])
    for key, expected in spec.items():
        if key == "any":
            continue
        actual = _get(request, key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif isinstance(expected, bool) or isinstance(expected, (int, float, str)):
            if key == "autonomy_level_gte":
                if request.get("autonomy_level", 0) < expected:
                    return False
            elif key == "tool.provider_in":
                if request.get("provider") not in expected:
                    return False
            elif actual != expected:
                return False
        else:
            return False
    return True


def _get(request: dict, key: str):
    if key == "side_effect":
        return request.get("side_effect")
    if key == "run.tainted":
        return bool(request.get("tainted"))
    if key == "external":
        return bool(request.get("external"))
    if key == "reversible":
        return bool(request.get("reversible"))
    if key == "principal.is_ns_owner":
        return bool(request.get("is_ns_owner"))
    if key == "actor.kind":
        return request.get("actor_kind")
    if key == "autonomy_level_gte":
        return request.get("autonomy_level")
    if key == "tool.provider_in":
        return request.get("provider")
    return request.get(key)
