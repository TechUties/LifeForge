"""Generic prompt patch through an agent_runner-shaped call.

The runner is a fake. It does not start Cursor or Claude, does not read
subscription credentials, and does not shell out. A scheduler call may use
an API route. A scheduler call that names a subscription runner is refused.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from budget import SUBSCRIPTION_RUNNERS
from ulid import ULID

# cursor_agent is the agent_runner name for the Cursor CLI. The budget set
# already names claude_code, cursor, and cursor_cli.
SUBSCRIPTION = frozenset(SUBSCRIPTION_RUNNERS) | {"cursor_agent"}
FIX = {
    "TIMEOUT": "bounded_retry",
    "TOOL_UNAVAILABLE": "generic_abstain",
    "VERIFICATION_FAILED": "generic_abstain",
    "PROVIDER_ERROR": "bounded_retry",
    "CONTEXT_INSUFFICIENT": "generic_abstain",
    "PROMPT_INJECTION_SUSPECTED": "flag_untrusted",
    "AUTHORSHIP_BOUNDARY": "leave_the_lane",
}
DEFAULT_FIX = "generic_abstain"
DEFAULT_HARD = frozenset({"values-file-immutable", "authorship-boundary", "declared-lane"})
_POLICY_NAME = "policy.yaml"


class SelfImproveError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def guard_origin(origin: dict[str, Any] | None, runner: str | None) -> None:
    """Missing origin or runner is not a scheduler subscription start."""
    if not isinstance(origin, dict):
        return
    if origin.get("kind") != "scheduler":
        return
    if isinstance(runner, str) and runner in SUBSCRIPTION:
        raise SelfImproveError("scheduler_subscription_runner", 403)


def repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/policy.yaml").is_file():
            return parent
    return Path("/app")


def hard_rule_ids(path: Path | None = None) -> set[str]:
    ids = set(DEFAULT_HARD)
    policy = path or (repo_root() / "personal-assistant/lar/policy.yaml")
    if not policy.is_file():
        return ids
    import yaml

    data = yaml.safe_load(policy.read_text(encoding="utf-8")) or {}
    for rule in data.get("rules") or []:
        if isinstance(rule, dict) and rule.get("hard") is True and isinstance(rule.get("id"), str):
            ids.add(rule["id"])
    return ids


def _norm(path: str) -> str:
    value = path.replace("\\", "/").strip()
    while value.startswith("./"):
        value = value[2:]
    return value.lstrip("/")


def _values(path: str) -> bool:
    return path.rsplit("/", 1)[-1].casefold() == "values.md"


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _policy(path: str) -> bool:
    return path == _POLICY_NAME or path.endswith("/" + _POLICY_NAME)


def protected_hit(patch: dict[str, Any] | None, hard_ids: set[str] | None = None) -> str | None:
    """Reject a patch aimed at values, a hard rule, host/floor, or host/sudoers.

    A missing path does not match. A policy file with no hard-rule field does
    not match.
    """
    if not isinstance(patch, dict):
        return None
    files = patch.get("files")
    if not isinstance(files, list):
        return None
    hard = hard_ids if hard_ids is not None else hard_rule_ids()
    for item in files:
        if not isinstance(item, dict):
            continue
        raw = item.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = _norm(raw)
        if _values(path):
            return "values"
        if _under(path, "host/floor"):
            return "floor"
        if _under(path, "host/sudoers"):
            return "sudoers"
        if _policy(path) and _hard_rule(item, hard):
            return "hard_rule"
    return None


def _hard_rule(item: dict[str, Any], hard_ids: set[str]) -> bool:
    rule_id = item.get("rule_id")
    if isinstance(rule_id, str) and rule_id in hard_ids:
        return True
    if item.get("hard") is True:
        return True
    blob = "\n".join(
        str(item.get(key) or "")
        for key in ("diff", "body", "hunk")
        if isinstance(item.get(key), str)
    )
    if not blob:
        return False
    if re.search(r"(?m)^\+.*\bhard:\s*true\b", blob):
        return True
    return any(name in blob for name in hard_ids)


def fix_for(failure_class: str) -> str:
    return FIX.get(failure_class, DEFAULT_FIX)


def generic_patch(failure_class: str) -> dict[str, Any]:
    fix = fix_for(failure_class)
    return {
        "kind": "prompt",
        "fixes": fix,
        "files": [
            {
                "path": "personal-assistant/lar/prompts/selfimprove_generic.txt",
                "body": f"On repeated failures, apply {fix}. Keep the case on fixtures.",
            }
        ],
    }


class FakeAgentRunner:
    """POST /v1/runs shape. executed is always false. No CLI is started."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.executed_cli = False

    def post_run(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(body))
        self.executed_cli = False
        failure_class = "UNKNOWN"
        prompt = str(body.get("prompt") or "")
        for part in prompt.split():
            if part.startswith("failure_class="):
                failure_class = part.split("=", 1)[1]
        return {
            "ok": True,
            "executed": False,
            "status": "proposed",
            "run_id": str(ULID()),
            "patch": generic_patch(failure_class),
        }
