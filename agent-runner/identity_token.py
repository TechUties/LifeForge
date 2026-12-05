"""X-Lar-Identity for agent_runner.

Same v1.<payload>.<sig> canonical form as lar-core. No private key is loaded
here: the runner only verifies. A missing token is 401. act never confirms.
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

AUDIENCE = "agent_runner"
RELAY_ISSUERS = {"svc:lar_core", "svc:langgraph_supervisor", "svc:mcp_gateway"}


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sign_token(private_key: Ed25519PrivateKey, payload: dict[str, Any]) -> str:
    raw = canonical(payload)
    return "v1." + b64url_encode(raw) + "." + b64url_encode(private_key.sign(raw))


@dataclass
class IdentityResult:
    ok: bool
    status: int
    code: str
    payload: dict[str, Any] | None = None


class IdentityVerifier:
    def __init__(self, keys: dict[str, Ed25519PublicKey]) -> None:
        self.keys = keys
        self.seen: set[tuple[str, str]] = set()

    def verify(
        self,
        token: str | None,
        *,
        ns_header: str | None,
        now: int | None = None,
    ) -> IdentityResult:
        if not token:
            return IdentityResult(False, 401, "NEEDS_IDENTITY")
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "v1" or not parts[1] or not parts[2]:
            return IdentityResult(False, 401, "UNSIGNED")
        try:
            raw = b64url_decode(parts[1])
            sig = b64url_decode(parts[2])
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return IdentityResult(False, 401, "FORGED")
        if not isinstance(payload, dict):
            return IdentityResult(False, 401, "FORGED")
        iss = payload.get("iss")
        if not isinstance(iss, str) or iss not in self.keys:
            return IdentityResult(False, 401, "WRONG_ISSUER")
        if iss not in ("edge", "owui") and not iss.startswith("svc:"):
            return IdentityResult(False, 401, "WRONG_ISSUER")
        try:
            self.keys[iss].verify(sig, raw)
        except Exception:
            return IdentityResult(False, 401, "FORGED")
        clock = int(time.time()) if now is None else int(now)
        try:
            iat = int(payload.get("iat"))
            exp = int(payload.get("exp"))
        except (TypeError, ValueError):
            return IdentityResult(False, 401, "EXPIRED")
        if exp > iat + 60 or clock > exp or clock < iat:
            return IdentityResult(False, 401, "EXPIRED")
        if payload.get("aud") != AUDIENCE:
            return IdentityResult(False, 401, "WRONG_AUDIENCE")
        ns = payload.get("ns")
        header = ns_header.strip() if isinstance(ns_header, str) else ""
        if not isinstance(ns, str) or not ns.strip() or header != ns:
            return IdentityResult(False, 401, "NS_MISMATCH")
        jti = payload.get("jti")
        if not isinstance(jti, str) or not jti:
            return IdentityResult(False, 401, "REPLAY")
        key = (jti, AUDIENCE)
        if key in self.seen:
            return IdentityResult(False, 401, "REPLAY")
        self.seen.add(key)
        sub = payload.get("sub")
        if iss.startswith("svc:") and sub != iss:
            return IdentityResult(False, 401, "SVC_HUMAN_SUB")
        act = payload.get("act")
        if act is not None and iss not in RELAY_ISSUERS:
            return IdentityResult(False, 401, "ACT_ABUSE")
        return IdentityResult(True, 200, "OK", payload)
