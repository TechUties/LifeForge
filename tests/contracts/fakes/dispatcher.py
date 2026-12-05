"""Frozen start_run fake. S3.1 implements lar-core/dispatcher.py with this signature."""
from __future__ import annotations

import secrets
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_FORBIDDEN = ("scope", "origin_iss", "origin_jti")


def new_ulid() -> str:
    value = ((int(time.time() * 1000) & ((1 << 48) - 1)) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def start_run(ns, act, origin, *, scope_valid=None, run_deadline=None):
    """start_run(ns, act, origin) -> run_id | {refused: scope_invalid}.

    Scheduler origins with an unconfirmed or not-yet-hooked trigger start
    without act. Turn and delegation origins are refused when scope fails.
    """
    if not isinstance(ns, str) or not ns:
        raise ValueError("namespace required")
    if not isinstance(origin, dict) or origin.get("kind") not in ("turn", "scheduler", "delegation"):
        raise ValueError("origin.kind")
    if act is None:
        act = {}
    if not isinstance(act, dict):
        raise ValueError("act")
    if any(key in act for key in _FORBIDDEN):
        raise ValueError("caller-supplied scope fields rejected")

    exp = act.get("exp")
    if run_deadline is not None and exp is not None and exp > run_deadline:
        exp = run_deadline
    sub = act.get("sub")
    if sub == "":
        sub = None
    kind = origin["kind"]

    if kind == "turn":
        token = origin.get("token") or {}
        derived = {
            "sub": sub if sub is not None else token.get("sub"),
            "scope": "turn",
            "origin_iss": token.get("iss"),
            "origin_jti": token.get("jti"),
            "exp": exp,
        }
        ok = bool(derived["origin_jti"])
        if scope_valid is not None:
            ok = bool(scope_valid("turn", derived["sub"], ns, derived["origin_jti"], exp))
        if not ok:
            return {"refused": "scope_invalid"}
        return _run(ns, kind, derived["origin_jti"], derived)

    if kind == "scheduler":
        trigger_id = origin.get("trigger_id")
        if not trigger_id:
            raise ValueError("trigger_id")
        event_id = origin.get("event_id")
        confirmed = sub is not None
        hooked = confirmed
        if scope_valid is not None:
            hooked = bool(confirmed and scope_valid(f"schedule:{trigger_id}", sub, ns, event_id, exp))
        if not hooked:
            return _run(ns, kind, trigger_id, None)
        derived = {
            "sub": sub,
            "scope": f"schedule:{trigger_id}",
            "origin_iss": "schedule",
            "origin_jti": event_id,
            "exp": exp,
        }
        return _run(ns, kind, trigger_id, derived)

    grant_id = origin.get("grant_id")
    if not grant_id:
        raise ValueError("grant_id")
    event_id = origin.get("event_id")
    derived = {
        "sub": sub,
        "scope": f"delegation:{grant_id}",
        "origin_iss": "delegation",
        "origin_jti": event_id,
        "exp": exp,
    }
    ok = sub is not None
    if scope_valid is not None:
        ok = bool(scope_valid(derived["scope"], sub, ns, event_id, exp))
    if not ok:
        return {"refused": "scope_invalid"}
    return _run(ns, kind, grant_id, derived)


def call_decision(run, side_effect):
    """Commit-class calls without act become proposals. Reads stay allowed."""
    if run.get("act") is None:
        if side_effect == "commit":
            return {"signer": "svc:lar_core", "act": None, "decision": "allow_as_proposal"}
        if side_effect in ("read", "draft", "propose"):
            return {"signer": "svc:lar_core", "act": None, "decision": "allow"}
        return {"signer": "svc:lar_core", "act": None, "decision": "deny"}
    return {"signer": "svc:lar_core", "act": run["act"], "decision": "allow"}


def _run(ns, kind, origin_ref, act):
    return {
        "run_id": new_ulid(),
        "ns": ns,
        "origin_kind": kind,
        "origin_ref": origin_ref,
        "origin_jti": None if act is None else act.get("origin_jti"),
        "act": act,
        "signer": "svc:lar_core",
    }
