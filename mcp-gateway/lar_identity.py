"""X-Lar-Identity for the gateway. act never satisfies confirmation."""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

RELAY_ISSUERS = {"svc:lar_core", "svc:langgraph_supervisor", "svc:mcp_gateway"}
SERVICE_KEYS = RELAY_ISSUERS | {"svc:litellm", "svc:n8n", "svc:lar_egress"}
BINDING_EXEMPT = RELAY_ISSUERS | {"svc:litellm"}
SIDECAR_REMOTES = {"172.29.0.3", "172.29.0.4"}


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


def load_private_key(path: Path) -> Ed25519PrivateKey | None:
    if not path.is_file():
        return None
    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except Exception:
        return None
    if isinstance(key, Ed25519PrivateKey):
        return key
    return None


def load_public_keys(directory: Path) -> dict[str, Ed25519PublicKey]:
    keys: dict[str, Ed25519PublicKey] = {}
    if not directory.is_dir():
        return keys
    for path in sorted(directory.glob("*.pub")):
        try:
            key = load_pem_public_key(path.read_bytes())
        except Exception:
            continue
        if not isinstance(key, Ed25519PublicKey):
            continue
        name = path.stem
        if name not in ("edge", "owui") and not name.startswith("svc:"):
            name = "svc:" + name
        keys[name] = key
    return keys


def _deny(status: int, code: str) -> dict[str, Any]:
    return {"ok": False, "status": status, "code": code}


class GatewayIdentity:
    def __init__(
        self,
        keys: dict[str, Ed25519PublicKey] | None = None,
        *,
        bindings: dict[str, Any] | None = None,
        private: dict[str, Ed25519PrivateKey] | None = None,
        conn_factory: Any = None,
        scope_fn: Any = None,
    ) -> None:
        self.keys = dict(keys or {})
        self.bindings = bindings or {}
        self.private = dict(private or {})
        self.conn_factory = conn_factory
        self.scope_fn = scope_fn
        self.seen: set[tuple[str, str]] = set()

    def sign(self, iss: str, payload: dict[str, Any]) -> str:
        key = self.private.get(iss)
        if key is None:
            raise RuntimeError(f"signing key for {iss} is not loaded")
        return sign_token(key, payload)

    def sign_svc(self, aud: str, ns: str, act: dict[str, Any] | None = None, *, ttl: int = 30) -> str:
        if not ns:
            raise ValueError("namespace required")
        now = int(time.time())
        payload: dict[str, Any] = {
            "sub": "svc:mcp_gateway",
            "ns": ns,
            "joint": [],
            "iss": "svc:mcp_gateway",
            "aud": aud,
            "iat": now,
            "exp": now + min(int(ttl), 60),
            "jti": b64url_encode(__import__("os").urandom(16)),
        }
        if act is not None:
            payload["act"] = act
        return self.sign("svc:mcp_gateway", payload)

    def sign_edge(self, sub: str, ns: str, amr: str, *, aud: str = "mcp_gateway", ttl: int = 30) -> str:
        if not ns or not sub:
            raise ValueError("namespace required")
        now = int(time.time())
        payload = {
            "sub": sub,
            "ns": ns,
            "joint": [],
            "iss": "edge",
            "aud": aud,
            "iat": now,
            "exp": now + min(int(ttl), 60),
            "jti": b64url_encode(__import__("os").urandom(16)),
            "amr": amr,
        }
        return self.sign("edge", payload)

    def verify(
        self,
        token: str | None,
        *,
        ns_header: str | None,
        audience: str,
        now: int | None = None,
        confirm: bool = False,
        ticket_act: Any = None,
        skip_scope: bool = False,
    ) -> dict[str, Any]:
        if not token:
            return {"ok": False, "status": 401, "code": "NEEDS_IDENTITY", "legacy": True, "ns": None}
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "v1" or not parts[1] or not parts[2]:
            return _deny(401, "UNSIGNED")
        try:
            raw = b64url_decode(parts[1])
            sig = b64url_decode(parts[2])
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return _deny(401, "FORGED")
        iss = payload.get("iss")
        if not isinstance(iss, str) or iss not in self.keys:
            return _deny(401, "WRONG_ISSUER")
        if iss not in ("edge", "owui") and not iss.startswith("svc:"):
            return _deny(401, "WRONG_ISSUER")
        try:
            self.keys[iss].verify(sig, raw)
        except Exception:
            return _deny(401, "FORGED")
        clock = int(time.time()) if now is None else int(now)
        try:
            iat = int(payload.get("iat"))
            exp = int(payload.get("exp"))
        except (TypeError, ValueError):
            return _deny(401, "EXPIRED")
        if exp > iat + 60 or clock > exp or clock < iat:
            return _deny(401, "EXPIRED")
        if payload.get("aud") != audience:
            return _deny(401, "WRONG_AUDIENCE")
        if ns_header != payload.get("ns") or not payload.get("ns"):
            return _deny(401, "NS_MISMATCH")
        jti = payload.get("jti")
        if not jti:
            return _deny(401, "REPLAY")
        if not self._remember(str(jti), str(audience), payload):
            return _deny(401, "REPLAY")
        sub = payload.get("sub")
        if isinstance(iss, str) and iss.startswith("svc:"):
            if sub != iss or iss not in SERVICE_KEYS:
                return _deny(401, "SVC_HUMAN_SUB")
            if iss not in self.bindings and iss not in BINDING_EXEMPT:
                return _deny(403, "UNBOUND_SERVICE")
        act = payload.get("act", None)
        if act is not None and iss not in RELAY_ISSUERS:
            return _deny(401, "ACT_ABUSE")
        if skip_scope or ticket_act is not None:
            if canonical_act(act) != canonical_act(ticket_act):
                return _deny(403, "POLICY_DENIED")
        elif act is not None and not self._act_ok(payload):
            return _deny(403, "SCOPE_INVALID")
        if confirm and (iss != "edge" or act is not None):
            return _deny(403, "CONFIRM_NEEDS_EDGE")
        return {"ok": True, "status": 200, "payload": payload, "ns": payload.get("ns"), "iss": iss}

    def _remember(self, jti: str, audience: str, payload: dict[str, Any]) -> bool:
        key = (jti, audience)
        if key in self.seen:
            return False
        self.seen.add(key)
        if payload.get("iss") in ("edge", "owui") and self.conn_factory is not None:
            return self._insert_origin(payload)
        return True

    def _insert_origin(self, payload: dict[str, Any]) -> bool:
        conn = self.conn_factory()
        try:
            with conn.transaction():
                row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
                if row:
                    conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (payload["ns"],))
                inserted = conn.execute(
                    """
                    INSERT INTO lar.origin_jti (jti, aud, ns, sub, iss, exp)
                    VALUES (%s, %s, %s, %s, %s, to_timestamp(%s))
                    ON CONFLICT DO NOTHING
                    RETURNING jti
                    """,
                    (
                        payload["jti"],
                        payload["aud"],
                        payload["ns"],
                        payload["sub"],
                        payload["iss"],
                        int(payload["exp"]),
                    ),
                ).fetchone()
            return inserted is not None
        except Exception:
            return False
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()

    def _act_ok(self, payload: dict[str, Any]) -> bool:
        act = payload.get("act") or {}
        if not isinstance(act, dict):
            return False
        scope = str(act.get("scope") or "")
        if scope.startswith("delegation:") or scope.startswith("schedule:"):
            if self.scope_fn is None and self.conn_factory is None:
                return False
        if self.scope_fn is not None:
            return bool(self.scope_fn(act, payload))
        if self.conn_factory is None:
            return False
        conn = self.conn_factory()
        try:
            row = conn.execute(
                "SELECT lar.act_scope_valid(%s, %s, %s, %s, to_timestamp(%s))",
                (
                    act.get("scope"),
                    act.get("sub"),
                    payload.get("ns"),
                    act.get("origin_jti"),
                    int(act.get("exp") or 0),
                ),
            ).fetchone()
            rollback = getattr(conn, "rollback", None)
            if rollback:
                rollback()
            return bool(row and row[0])
        except Exception:
            return False
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()


def canonical_act(act: Any) -> str:
    if act is None:
        return ""
    if not isinstance(act, dict):
        return json.dumps(act, sort_keys=True, default=str)
    return canonical(act).decode("utf-8")
