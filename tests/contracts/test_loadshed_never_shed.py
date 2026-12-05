"""CI check: gates, the conversation loop, proposals, canary echo, and the attention queue cannot be shed."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "lar-core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from loadshed import REQUIRED_NEVER, load_policy, policy_problems  # noqa: E402


def test_never_shed_members_cannot_be_shed():
    policy = load_policy()
    assert policy_problems(policy) == []
    never = set(policy["never_shed"])
    shed = {
        str(name)
        for entry in policy["order"]
        for name in entry["shed"]
    }
    for name in REQUIRED_NEVER:
        assert name in never
        assert name not in shed
    assert never.isdisjoint(shed)
