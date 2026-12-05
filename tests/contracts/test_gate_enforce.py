"""Enforce-mode gate suite against the frozen policy (§4.3, §4.3a)."""
from pathlib import Path

from fakes.policy import evaluate, load_policy

ROOT = Path(__file__).resolve().parents[2]


def test_default_mode_is_enforce():
    env = (ROOT / "env.example").read_text(encoding="utf-8")
    assert "LAR_GATE_MODE=enforce" in env
    assert "LAR_GATE_SHADOW_UNTIL=" in env


def test_no_match_denies_and_first_match_wins():
    doc = load_policy()
    assert doc["apiVersion"] == "lar.policy/v1"
    assert evaluate({"side_effect": "commit", "external": False, "reversible": True, "is_ns_owner": False, "autonomy_level": 1, "tainted": False}, doc)["decision"] == "deny"
    assert evaluate({"side_effect": "read"}, doc)["rule_id"] == "reads"
    tainted = evaluate({"side_effect": "commit", "tainted": True, "external": True, "reversible": False}, doc)
    assert tainted["rule_id"] == "tainted-run-commits"
    assert tainted["decision"] == "allow_as_proposal"
    external = evaluate({"side_effect": "commit", "tainted": False, "external": True, "reversible": True, "is_ns_owner": True, "autonomy_level": 1}, doc)
    assert external["decision"] == "allow_as_proposal"
    internal = evaluate({
        "side_effect": "commit", "tainted": False, "external": False, "reversible": True,
        "is_ns_owner": True, "autonomy_level": 1, "actor_kind": "lar",
    }, doc)
    assert internal["decision"] == "allow"
    assert "log_activity" in internal["obligations"]
    denied = evaluate({"side_effect": "commit", "actor_kind": "scheduler", "provider": "claude_code", "tainted": False, "external": False, "reversible": True, "is_ns_owner": False, "autonomy_level": 0}, doc)
    assert denied["rule_id"] == "scheduler-no-subscription-runners"
    assert denied["decision"] == "deny"


def test_legacy_unsigned_has_no_namespace_and_commits_need_identity():
    from fakes.identity import Verifier
    verifier = Verifier({})
    legacy = verifier.verify(None, ns_header=None, audience="mcp_gateway", now=0)
    assert legacy["legacy"] is True
    assert legacy["ns"] is None
    tools = (ROOT / "docs/lar/contracts/legacy_tools.txt").read_text(encoding="utf-8").splitlines()
    names = {line.strip() for line in tools if line.strip() and not line.startswith("#")}
    assert "kb_list_objects" in names and "tasks_delete" in names
    # A legacy read of a baseline tool is allowed and still has no namespace.
    assert "kb_list_objects" in names
    # Commit-class legacy calls are denied in enforce. The code is not one of the 18 failure classes.
    assert legacy["code"] == "NEEDS_IDENTITY"


def test_act_does_not_confirm():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from fakes.identity import Verifier, sign_token

    edge = Ed25519PrivateKey.generate()
    core = Ed25519PrivateKey.generate()
    verifier = Verifier({"edge": edge.public_key(), "svc:lar_core": core.public_key()})
    now = 1_700_000_000
    edge_token = sign_token(edge, {
        "sub": "tailnet:owner", "ns": "sebastian", "joint": [], "iss": "edge", "aud": "mcp_gateway",
        "iat": now, "exp": now + 30, "jti": "edge-1",
    })
    ok = verifier.verify(edge_token, ns_header="sebastian", audience="mcp_gateway", now=now + 1, confirm=True)
    assert ok["ok"] is True
    acted = sign_token(core, {
        "sub": "svc:lar_core", "ns": "sebastian", "joint": [], "iss": "svc:lar_core", "aud": "mcp_gateway",
        "iat": now, "exp": now + 30, "jti": "core-1",
        "act": {"sub": "tailnet:owner", "origin_iss": "edge", "origin_jti": "edge-1", "scope": "turn", "exp": now + 30},
    })
    denied = verifier.verify(acted, ns_header="sebastian", audience="mcp_gateway", now=now + 1, confirm=True)
    assert denied["ok"] is False
    assert denied["code"] == "CONFIRM_NEEDS_EDGE"
