"""Identity token cases from §2.3a. No key material is read from disk."""
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from fakes.identity import Verifier, sign_token

NOW = 1_700_000_000


def _keys():
    issued = {name: Ed25519PrivateKey.generate() for name in ("edge", "owui", "svc:lar_core", "svc:n8n", "other")}
    verifier = Verifier(
        {name: key.public_key() for name, key in issued.items() if name != "other"},
        bindings={},
    )
    return issued, verifier


def _payload(**overrides):
    base = {
        "sub": "tailnet:owner",
        "ns": "sebastian",
        "joint": [],
        "iss": "edge",
        "aud": "mcp_gateway",
        "iat": NOW,
        "exp": NOW + 30,
        "jti": "jti-1",
    }
    base.update(overrides)
    return base


def test_rejects_forged_unsigned_expired_replayed_and_wrong_issuer():
    keys, verifier = _keys()
    assert verifier.verify("v1.aaa", ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "UNSIGNED"
    forged = sign_token(keys["other"], _payload())
    assert verifier.verify(forged, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "FORGED"
    expired = sign_token(keys["edge"], _payload(jti="exp", exp=NOW - 1, iat=NOW - 30))
    assert verifier.verify(expired, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "EXPIRED"
    too_long = sign_token(keys["edge"], _payload(jti="long", exp=NOW + 120))
    assert verifier.verify(too_long, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "EXPIRED"
    token = sign_token(keys["edge"], _payload(jti="once"))
    assert verifier.verify(token, ns_header="sebastian", audience="mcp_gateway", now=NOW)["ok"]
    assert verifier.verify(token, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "REPLAY"
    wrong = sign_token(keys["edge"], _payload(jti="bad-iss", iss="mallory"))
    assert verifier.verify(wrong, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "WRONG_ISSUER"


def test_svc_human_sub_act_abuse_unbound_and_owui_confirm():
    keys, verifier = _keys()
    human = sign_token(keys["svc:lar_core"], _payload(iss="svc:lar_core", sub="tailnet:owner", jti="human"))
    assert verifier.verify(human, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "SVC_HUMAN_SUB"
    abused = sign_token(keys["edge"], _payload(jti="act", act={"sub": "tailnet:owner", "scope": "turn"}))
    assert verifier.verify(abused, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "ACT_ABUSE"
    unbound = sign_token(keys["svc:n8n"], _payload(iss="svc:n8n", sub="svc:n8n", jti="n8n"))
    assert verifier.verify(unbound, ns_header="sebastian", audience="mcp_gateway", now=NOW)["code"] == "UNBOUND_SERVICE"
    owui = sign_token(keys["owui"], _payload(iss="owui", jti="owui"))
    assert verifier.verify(owui, ns_header="sebastian", audience="mcp_gateway", now=NOW, confirm=True)["code"] == "CONFIRM_NEEDS_EDGE"


def test_legacy_read_has_no_namespace_and_ticketless_callback_is_denied():
    from fakes.relay import Relay

    _, verifier = _keys()
    legacy = verifier.verify(None, ns_header=None, audience="mcp_gateway", now=NOW)
    assert legacy["ns"] is None and legacy["legacy"] is True
    relay = Relay()
    denied = relay.callback(
        request_id="missing", tool="tasks_delete", arguments_hash="sha256:" + "ab" * 32,
        act=None, iss="svc:langgraph_supervisor", now=NOW, marker=True,
    )
    assert denied["status"] == 403
    assert relay.executions == []
    assert relay.proposals == [] and relay.legacy_rows == []
