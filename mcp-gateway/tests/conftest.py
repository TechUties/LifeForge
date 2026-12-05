"""Gateway gate fixtures. No live stack and no real keys."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp-gateway"))

os.environ.setdefault("LANGGRAPH_SUPERVISOR_ENABLED", "false")
os.environ.setdefault("LAR_GATE_MODE", "enforce")
os.environ.setdefault("LAR_AUTONOMY_LEVEL", "1")
os.environ["LAR_CONFIRM_KEY_FILE"] = "/no/such/lar-confirm"
os.environ["LAR_SUPERVISOR_KEY_FILE"] = "/no/such/lar-supervisor"
os.environ["LAR_IDENTITY_EDGE_KEY_FILE"] = "/no/such/lar-edge"
os.environ["LAR_IDENTITY_OWUI_KEY_FILE"] = "/no/such/lar-owui"
os.environ["LAR_IDENTITY_MCP_GATEWAY_KEY_FILE"] = "/no/such/lar-gateway"
os.environ["LAR_IDENTITY_LANGGRAPH_KEY_FILE"] = "/no/such/lar-langgraph"
os.environ["LAR_IDENTITY_PUB_DIR"] = "/no/such/lar-pub"


@pytest.fixture
def gate():
    import lar_gate
    from lar_proposals import ProposalStore

    held = lar_gate.gate
    held.events.clear()
    held.tickets.clear()
    held.tainted.clear()
    held.rates.clear()
    held.publisher = lambda _envelope: None
    held.owner_lookup = lambda ns, sub: ns == "sebastian" and sub == "tailnet:owner"
    held.store = ProposalStore()
    os.environ["LAR_GATE_MODE"] = "enforce"
    os.environ["LAR_GATE_SHADOW_UNTIL"] = ""
    os.environ["LANGGRAPH_SUPERVISOR_ENABLED"] = "false"
    held.startup()
    held._values_ok = True
    edge = Ed25519PrivateKey.generate()
    gateway = Ed25519PrivateKey.generate()
    confirm = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    langgraph = Ed25519PrivateKey.generate()
    held.install_test_keys(
        edge=edge,
        gateway=gateway,
        confirm=confirm,
        supervisor=b"test-supervisor-key",
        owui=owui,
        langgraph=langgraph,
    )
    held.identity.seen.clear()
    held.events.clear()
    held.identity.conn_factory = None
    return held
