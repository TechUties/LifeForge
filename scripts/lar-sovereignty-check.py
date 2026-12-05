#!/usr/bin/env python3
"""Fail when a commit tool has no human path or a hard rule is out of order."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp-gateway"))

from lar_policy import commit_coverage_problems, hard_rule_problems, load_policy  # noqa: E402
from lar_registry import load as load_registry  # noqa: E402


def main() -> int:
    policy = load_policy()
    problems = hard_rule_problems(policy) + commit_coverage_problems(load_registry(force=True), policy)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
