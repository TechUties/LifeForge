"""Draft PR payload. Git and GitHub are fakes. Nothing is pushed or merged."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class FakeVcs:
    """In-memory git and GitHub. push and merge always refuse."""

    def __init__(self) -> None:
        self.branches: list[str] = []
        self.prs: list[dict[str, Any]] = []
        self.pushed: list[str] = []
        self.merged: list[str] = []

    def create_branch(self, name: str) -> None:
        if name in {"main", "dev"} or name.startswith("main/") or name.startswith("dev/"):
            raise RuntimeError("refused_branch")
        self.branches.append(name)

    def open_draft(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.prs.append(payload)
        return payload

    def push(self, name: str) -> None:
        self.pushed.append(name)
        raise RuntimeError("selfimprove_does_not_push")

    def merge(self, name: str) -> None:
        self.merged.append(name)
        raise RuntimeError("selfimprove_does_not_merge")


def reasoning(failure_class: str, tool: str, task_type: str, count: int) -> str:
    return (
        f"cluster={failure_class} tool={tool} task_type={task_type} count={count} "
        "strip=pass regression=0 generic_prompt=1"
    )


def build_payload(
    *,
    case_id: str,
    failure_class: str,
    tool: str,
    task_type: str,
    count: int,
    case: dict[str, Any],
    patch: dict[str, Any],
    proof: dict[str, Any],
    replaced: int,
) -> dict[str, Any]:
    branch = f"lar/selfimprove-{case_id}"
    repro_line = json.dumps(case, sort_keys=True, separators=(",", ":"))
    files = list(patch.get("files") or [])
    files.append(
        {
            "path": "personal-assistant/lar/evals/selfimprove_repro.jsonl",
            "body": repro_line,
        }
    )
    delta = {
        "regression": bool(proof.get("regression")),
        "new_case_pass": bool(proof.get("new_case")),
        "failed": list(proof.get("failed") or []),
        "suites": {
            name: {
                "ok": bool(item.get("ok")),
                "present": bool(item.get("present")),
                "n": item.get("n", 0),
            }
            for name, item in (proof.get("suites") or {}).items()
        },
    }
    return {
        "draft": True,
        "branch": branch,
        "base": "dev",
        "pushed": False,
        "merged": False,
        "title": f"selfimprove {case_id}",
        "reasoning": reasoning(failure_class, tool, task_type, count),
        "eval_delta": delta,
        "strip_check": {"ok": True, "result": "pass", "replaced": replaced},
        "repro": case,
        "patch": {"kind": patch.get("kind"), "fixes": patch.get("fixes"), "files": list(patch.get("files") or [])},
        "files": files,
        "patch_hash": _hash(patch),
    }


def propose(vcs: FakeVcs, payload: dict[str, Any]) -> dict[str, Any]:
    """Record a draft on the fake. Do not push and do not merge."""
    vcs.create_branch(str(payload["branch"]))
    return vcs.open_draft(payload)
