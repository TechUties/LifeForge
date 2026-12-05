"""Default-deny policy. First match wins. No match means deny."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

# Rules that must sit above every other rule when they are present.
# Authorship, privacy and privilege land in later slices; none are inserted here.
HARD_RULE_IDS = ("authorship-boundary", "privacy-floor", "privilege-tier-3")


def repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/schemas/envelope.json").is_file():
            return parent
    return Path("/app")


def schema_path(name: str) -> Path:
    env = os.environ.get("LAR_SCHEMA_DIR")
    if env:
        return Path(env) / name
    mounted = Path("/app/lar/schemas") / name
    if mounted.is_file():
        return mounted
    return repo_root() / "personal-assistant/lar/schemas" / name


def policy_path() -> Path:
    env = os.environ.get("LAR_POLICY_PATH")
    if env:
        return Path(env)
    mounted = Path("/app/lar/policy.yaml")
    if mounted.is_file():
        return mounted
    return repo_root() / "personal-assistant/lar/policy.yaml"


def load_policy(path: Path | None = None) -> dict[str, Any]:
    file = path or policy_path()
    doc = yaml.safe_load(file.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("defaults", {}).get("decision") != "deny":
        raise ValueError("defaults.decision must be deny")
    return doc


def policy_version(path: Path | None = None) -> str:
    file = path or policy_path()
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    return "sha256:" + digest


def flatten(request: dict[str, Any]) -> dict[str, Any]:
    if "principal" not in request and "context" not in request:
        return request
    principal = request.get("principal") or {}
    actor = request.get("actor") or {}
    run = request.get("run") or {}
    context = request.get("context") or {}
    return {
        "side_effect": request.get("side_effect"),
        "external": request.get("external"),
        "reversible": request.get("reversible"),
        "tainted": run.get("tainted", request.get("tainted")),
        "is_ns_owner": principal.get("is_ns_owner", request.get("is_ns_owner")),
        "autonomy_level": context.get("autonomy_level", request.get("autonomy_level")),
        "actor_kind": actor.get("kind", request.get("actor_kind")),
        "provider": request.get("provider"),
        "speaks_as": request.get("speaks_as"),
        "audience": request.get("audience"),
        "lane": request.get("lane"),
        "delegation": request.get("delegation"),
        "delegation_reason": request.get("delegation_reason"),
        "urgency": request.get("urgency"),
    }


def evaluate(request: dict[str, Any], doc: dict[str, Any] | None = None) -> dict[str, Any]:
    doc = doc or load_policy()
    flat = flatten(request)
    matched: dict[str, Any] | None = None
    for rule in doc.get("rules") or []:
        rule_id_here = rule.get("id")
        if rule_id_here == "declared-lane" and flat.get("delegation") == "inside":
            continue
        if rule_id_here == "standing-delegation" and flat.get("delegation") != "inside":
            continue
        if rule_id_here == "delegation-outside" and flat.get("delegation") != "outside":
            continue
        if _match(rule.get("match") or {}, flat):
            matched = rule
            break
    if matched is None:
        decision = doc["defaults"]["decision"]
        rule_id = None
        obligations: list[str] = []
        reasons = ["no_match"]
        handoff = None
    else:
        decision = matched["decision"]
        rule_id = matched["id"]
        obligations = list(matched.get("obligations") or [])
        reasons = [f"rule.{rule_id}"]
        handoff = matched.get("handoff")
        if flat.get("delegation") == "outside" and rule_id in {"declared-lane", "delegation-outside"}:
            reason = str(flat.get("delegation_reason") or "outside_delegation:matcher")
            if reason not in reasons:
                reasons.append(reason)
        if rule_id == "standing-delegation" and flat.get("lane") == "active" and "require_attribution" not in obligations:
            obligations.append("require_attribution")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    failure = None
    if decision == "deny":
        failure = (matched or {}).get("failure_class") or "POLICY_DENIED"
    body: dict[str, Any] = {
        "decision": decision,
        "rule_id": rule_id,
        "reasons": reasons,
        "obligations": obligations,
        "failure_class": failure,
        "policy_version": policy_version(),
        "decided_at": now,
    }
    if handoff:
        body["handoff"] = handoff
    if decision in {"allow_as_proposal", "require_confirmation"}:
        body["proposal"] = {"ttl_s": 86400}
    return body


def _match(spec: dict[str, Any], request: dict[str, Any]) -> bool:
    if "any" in spec:
        return any(_match(item, request) for item in spec["any"])
    for key, expected in spec.items():
        if key == "any":
            continue
        actual = _get(request, key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif isinstance(expected, (bool, int, float, str)):
            if key == "autonomy_level_gte":
                if int(request.get("autonomy_level") or 0) < int(expected):
                    return False
            elif key == "tool.provider_in":
                if request.get("provider") not in expected:
                    return False
            elif actual != expected:
                return False
        else:
            return False
    return True


def _get(request: dict[str, Any], key: str) -> Any:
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
    if key in {"speaks_as", "communication.speaks_as"}:
        return request.get("speaks_as")
    if key == "audience":
        return request.get("audience")
    if key == "lane":
        return request.get("lane")
    if key == "delegation":
        return request.get("delegation")
    return request.get(key)


def hard_rule_problems(doc: dict[str, Any] | None = None) -> list[str]:
    """A rule must not sit above a hard rule. Missing later-slice rules are not errors."""
    doc = doc or load_policy()
    rules = list(doc.get("rules") or [])
    problems: list[str] = []
    seen_soft = False
    present_hard = [rule.get("id") for rule in rules if rule.get("id") in HARD_RULE_IDS or rule.get("hard") is True]
    for rule in rules:
        rule_id = rule.get("id")
        is_hard = rule_id in HARD_RULE_IDS or rule.get("hard") is True
        if is_hard and seen_soft:
            problems.append(f"rule {rule_id} sits below a non-hard rule")
        if not is_hard:
            seen_soft = True
    if present_hard:
        prefix = [rule.get("id") for rule in rules[: len(present_hard)]]
        if prefix != present_hard:
            problems.append("hard rules are not a prefix of policy.yaml")
    return problems


def commit_coverage_problems(manifests: dict[str, dict[str, Any]], doc: dict[str, Any] | None = None) -> list[str]:
    """Every commit-class tool needs a rule stricter than default deny, with a human path."""
    doc = doc or load_policy()
    problems: list[str] = []
    for name, manifest in sorted(manifests.items()):
        side = (manifest.get("side_effect") or {}).get("class")
        emits = manifest.get("emits") or []
        if not any(isinstance(item, str) and item.startswith("lar.agent.") for item in emits):
            problems.append(f"{name} has no activity projection")
        if side != "commit":
            continue
        confirmation = (manifest.get("confirmation") or {}).get("required")
        sample = {
            "side_effect": "commit",
            "external": bool((manifest.get("side_effect") or {}).get("external")),
            "reversible": bool((manifest.get("side_effect") or {}).get("reversible")),
            "tainted": False,
            "is_ns_owner": True,
            "autonomy_level": int((doc.get("autonomy_level") or 1)),
            "actor_kind": "lar",
            "provider": manifest.get("provider"),
        }
        decided = evaluate(sample, doc)
        specific = decided.get("rule_id") is not None
        human_path = (
            confirmation == "always"
            or decided["decision"] in {"allow_as_proposal", "require_confirmation"}
            or (
                decided["decision"] == "allow"
                and ("log_activity" in decided["obligations"] or "verify_after" in decided["obligations"])
            )
        )
        if not specific or not human_path:
            problems.append(f"{name} commit has no confirmation, delegation or proposal path")
    return problems
