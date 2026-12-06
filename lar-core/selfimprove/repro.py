"""One synthetic eval case. Personal state has already been replaced."""

from __future__ import annotations

from typing import Any

_TASKS = frozenset({"summarize_mail", "plan", "tool_select", "draft_reply", "classify", "extract"})


def build_case(
    *,
    case_id: str,
    failure_class: str,
    task_type: str,
    stripped: str,
    fixes: str,
) -> dict[str, Any]:
    content = stripped.strip() or "fixture_message"
    task = task_type if task_type in _TASKS else "tool_select"
    return {
        "case_id": case_id,
        "task_type": task,
        "created_from": {"event_id": case_id, "run_id": case_id},
        "privacy_class": "tailnet",
        "input": {
            "messages": [{"role": "user", "content": content}],
            "tools": ["fixture_tool"],
            "context_refs": ["memory:fixture"],
        },
        "expected": {"type": "exact", "value": fixes},
        "constraints": {"max_latency_ms": 4000, "max_cost_eur": 0.02, "hardware": "cpu_ok"},
        "labels": {"outcome": "synthetic"},
        "synthetic": True,
        "failure_class": failure_class,
    }
