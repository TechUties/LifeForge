"""Invoke gate. A commit without a confirmed proposal is denied or stored as a proposal."""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import ipaddress
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ulid import ULID

import lar_bus
from lar_identity import (
    SIDECAR_REMOTES,
    GatewayIdentity,
    canonical_act,
    load_private_key,
    load_public_keys,
)
from lar_policy import (
    evaluate,
    hard_rule_problems,
    load_policy,
    policy_version,
    repo_root,
)
from lar_proposals import ProposalStore, seal_key_from
import lar_connectors
from lar_audience import audience_of
from lar_delegation import AttributionError, apply_attribution, classify_grant, space_ref
from lar_registry import load as load_registry

authorized = contextvars.ContextVar("lar_gate_authorized", default=False)
_current: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("lar_gate_call", default=None)
_confirmed: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "lar_confirmed_proposal", default=None
)

SOURCE = "lifeforge://vm/mcp_gateway"
LEGACY_NS = "system:legacy"
BANNED_CIDRS = (
    ipaddress.ip_network("172.20.0.0/16"),
    ipaddress.ip_network("172.29.0.0/28"),
)
PRIVATE_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def new_id() -> str:
    return str(ULID())


def arguments_hash(arguments: dict[str, Any]) -> str:
    raw = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def strip_authority(arguments: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(arguments)
    cleaned.pop("confirm", None)
    cleaned.pop("approvalToken", None)
    return cleaned


def legacy_tool_names() -> set[str]:
    path = repo_root() / "docs/lar/contracts/legacy_tools.txt"
    if not path.is_file():
        return set()
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }


def cidr_rejection(text: str) -> str | None:
    """Reject compose networks and Docker bridge gateways. Empty is disabled, not rejected."""
    if not text.strip():
        return None
    for part in text.split(","):
        item = part.strip()
        if not item:
            continue
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError:
            return "invalid"
        for banned in BANNED_CIDRS:
            if net.overlaps(banned):
                return "banned_network"
        if net.prefixlen == 32 and _docker_gateway(net.network_address):
            return "docker_gateway"
    return None


def _docker_gateway(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not isinstance(ip, ipaddress.IPv4Address):
        return False
    if int(ip) & 0xFF != 1:
        return False
    return any(ip in net for net in PRIVATE_NETS)


def effects(manifest: dict[str, Any], arguments: dict[str, Any]) -> tuple[str, bool, bool]:
    side = manifest.get("side_effect") or {}
    kind = str(side.get("class") or "commit")
    external = bool(side.get("external"))
    reversible = bool(side.get("reversible"))
    tool = str(manifest.get("gateway_name") or "")
    if tool == "kb_put_object":
        key = str(arguments.get("key") or arguments.get("name") or "")
        bucket = str(arguments.get("bucket") or "")
        private = os.getenv("KB_PRIVATE_BUCKET", "kb-private")
        if key.startswith("lar/drafts/") and (not bucket or bucket == private):
            return "draft", False, True
    if tool == "notify_publish":
        topic = str(arguments.get("topic") or "").strip()
        default = (os.getenv("NTFY_DEFAULT_TOPIC") or "tu-personal").strip()
        if topic and topic != default:
            external = True
    return lar_connectors.adjust(manifest, arguments, kind, external, reversible)


def resolve_mode(now: datetime | None = None) -> str:
    mode = (os.getenv("LAR_GATE_MODE") or "enforce").strip() or "enforce"
    until = (os.getenv("LAR_GATE_SHADOW_UNTIL") or "").strip()
    if mode != "shadow":
        return "enforce"
    if not until:
        return "enforce"
    try:
        exp = datetime.fromisoformat(until.replace("Z", "+00:00"))
    except ValueError:
        return "enforce"
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    clock = now or datetime.now(timezone.utc)
    if exp <= clock:
        return "enforce"
    return "shadow"


def values_state() -> tuple[bool, str]:
    candidates = [Path("/app/lar/VALUES.md"), repo_root() / "personal-assistant/lar/VALUES.md"]
    path = next((item for item in candidates if item.is_file()), None)
    if path is None:
        return False, "sha256:" + ("0" * 64)
    raw = path.read_bytes()
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8", errors="replace")
    if not text.startswith("---"):
        return False, digest
    front = text.split("---", 2)[1]
    if "owner:" not in front:
        return False, digest
    return True, digest


@dataclass
class GateResult:
    arguments: dict[str, Any]
    response: dict[str, Any] | None = None
    error_status: int | None = None
    error_detail: Any = None
    delegate: bool = False
    callback: bool = False
    call_id: str = ""
    request_id: str = ""
    tool: str = ""
    arguments_hash: str = ""
    ns: str | None = None
    commit: bool = False
    known: bool = False
    backend: str = ""
    act: dict[str, Any] | None = None
    proposal_id: str | None = None
    decision_id: str = ""
    decision: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    authorize: bool = False


class Gate:
    def __init__(self) -> None:
        self.identity = GatewayIdentity()
        self.store = ProposalStore()
        self.mode = "enforce"
        self.read_only = True
        self.started = False
        self.publisher: Any = None
        self.events: list[dict[str, Any]] = []
        self.tickets: dict[str, dict[str, Any]] = {}
        self.tainted: set[str] = set()
        self.owner_lookup: Any = None
        self.lanes: list[dict[str, Any]] = []
        self.grants: list[dict[str, Any]] = []
        self.rates: dict[tuple[str, str], list[float]] = {}
        self.confirm_key: Any = None
        self.supervisor_key = b""
        self._values_ok = False
        self._values_sha = "sha256:" + ("0" * 64)
        self._hard_ok = True

    def startup(self) -> None:
        load_registry(force=True)
        load_policy()
        self._hard_ok = not hard_rule_problems()
        self._values_ok, self._values_sha = values_state()
        self.mode = resolve_mode()
        self._load_keys()
        missing_confirm = self.confirm_key is None
        self.read_only = (not self._values_ok) or (not self._hard_ok) or (self.mode == "enforce" and missing_confirm)
        self.started = True
        self._emit_mode()
        self.store.cleanup_parts()

    def _load_keys(self) -> None:
        pub = Path(os.getenv("LAR_IDENTITY_PUB_DIR", "/run/secrets/lar_identity_pub"))
        keys = load_public_keys(pub)
        private: dict[str, Any] = {}
        for iss, env in (
            ("edge", "LAR_IDENTITY_EDGE_KEY_FILE"),
            ("owui", "LAR_IDENTITY_OWUI_KEY_FILE"),
            ("svc:mcp_gateway", "LAR_IDENTITY_MCP_GATEWAY_KEY_FILE"),
            ("svc:langgraph_supervisor", "LAR_IDENTITY_LANGGRAPH_KEY_FILE"),
        ):
            path = Path(os.getenv(env, f"/run/secrets/{iss.replace(':', '_')}"))
            key = load_private_key(path)
            if key is not None:
                private[iss] = key
                keys.setdefault(iss, key.public_key())
        confirm = load_private_key(Path(os.getenv("LAR_CONFIRM_KEY_FILE", "/run/secrets/lar_confirm_key")))
        sup_path = Path(os.getenv("LAR_SUPERVISOR_KEY_FILE", "/run/secrets/lar_supervisor_key"))
        sup = sup_path.read_bytes().strip() if sup_path.is_file() else os.getenv("LAR_SUPERVISOR_KEY", "").encode()
        self.identity = GatewayIdentity(
            keys,
            private=private,
            conn_factory=self.identity.conn_factory,
            scope_fn=self.identity.scope_fn,
            bindings=self.identity.bindings,
        )
        self.confirm_key = confirm
        self.supervisor_key = sup
        if confirm is not None:
            self.store.key = seal_key_from(_private_raw(confirm))

    def install_test_keys(
        self,
        *,
        edge: Any,
        gateway: Any,
        confirm: Any,
        supervisor: bytes,
        owui: Any = None,
        langgraph: Any = None,
    ) -> None:
        keys = {
            "edge": edge.public_key(),
            "svc:mcp_gateway": gateway.public_key(),
        }
        private = {"edge": edge, "svc:mcp_gateway": gateway}
        if owui is not None:
            keys["owui"] = owui.public_key()
            private["owui"] = owui
        if langgraph is not None:
            keys["svc:langgraph_supervisor"] = langgraph.public_key()
            private["svc:langgraph_supervisor"] = langgraph
        self.identity = GatewayIdentity(
            keys,
            private=private,
            conn_factory=self.identity.conn_factory,
            scope_fn=self.identity.scope_fn,
        )
        self.confirm_key = confirm
        self.supervisor_key = supervisor
        self.store.key = seal_key_from(_private_raw(confirm))
        self.read_only = (not self._values_ok) or (not self._hard_ok) or False
        if self.mode == "enforce" and confirm is None:
            self.read_only = True

    def _emit_mode(self) -> None:
        data = {
            "mode": self.mode,
            "policy_sha": policy_version(),
            "values_sha": self._values_sha,
        }
        until = (os.getenv("LAR_GATE_SHADOW_UNTIL") or "").strip()
        if until and self.mode == "shadow":
            data["until"] = until if until.endswith("Z") else until
        try:
            self._publish(self._envelope("lar.agent.gate.mode", LEGACY_NS, {"kind": "system"}, data, call_id=None))
        except Exception:
            return

    def is_owner(self, ns: str, sub: str) -> bool:
        if self.owner_lookup is not None:
            return bool(self.owner_lookup(ns, sub))
        factory = self.identity.conn_factory
        if factory is None or not ns or not sub:
            return False
        conn = factory()
        try:
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
            row = conn.execute(
                "SELECT 1 FROM lar.namespaces WHERE ns = %s AND %s = ANY(principals)",
                (ns, sub),
            ).fetchone()
            return row is not None
        except Exception:
            return False
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()

    def apply(
        self,
        *,
        tool: str,
        arguments: dict[str, Any],
        request_id: str,
        identity_header: str | None,
        ns_header: str | None,
        internal_sig: str | None,
        owui_user: str | None = None,
        authorization: str | None = None,
    ) -> GateResult:
        if not self.started:
            self.startup()
        tool = tool.strip()
        original = dict(arguments or {})
        cleaned = strip_authority(original)
        digest = arguments_hash(cleaned)
        call_id = new_id()
        confirmed = _confirmed.get()
        if internal_sig:
            return self._callback(tool, cleaned, digest, request_id, identity_header, ns_header, internal_sig, call_id)
        if confirmed is not None and confirmed["tool"] == tool:
            return self._confirmed_execute(confirmed, cleaned, digest, request_id, call_id)
        token = identity_header
        minted_ns = ns_header
        if not token and owui_user and _bearer_matches(authorization) and ns_header:
            token = self._mint_owui(owui_user, ns_header)
        verified = self.identity.verify(token, ns_header=minted_ns if token else None, audience="mcp_gateway")
        manifest = load_registry().get(tool)
        if manifest is None:
            self._audit_denied(call_id, tool, digest, None, "unknown", LEGACY_NS if verified.get("legacy") else (verified.get("ns") or LEGACY_NS))
            return GateResult(
                arguments=cleaned,
                error_status=403,
                error_detail={"failure_class": "POLICY_DENIED"},
                call_id=call_id,
                tool=tool,
                arguments_hash=digest,
                request_id=request_id,
            )
        kind, external, reversible = effects(manifest, cleaned)
        legacy = bool(verified.get("legacy"))
        if legacy:
            return self._legacy(tool, original, cleaned, digest, request_id, call_id, manifest, kind, external, reversible)
        if not verified.get("ok"):
            status = int(verified.get("status") or 401)
            return GateResult(
                arguments=cleaned,
                error_status=status,
                error_detail=verified.get("code") or "NEEDS_IDENTITY",
                call_id=call_id,
                tool=tool,
                known=True,
                request_id=request_id,
            )
        payload = verified["payload"]
        ns = str(payload.get("ns"))
        principal = _acting_sub(payload)
        blocked = lar_connectors.blocked(tool, cleaned, manifest, _actor_kind(payload))
        if blocked:
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, blocked, kind)
        if self._rate_limited(tool, principal, manifest):
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "RATE_LIMITED", kind)
        tainted = self._tainted(request_id, payload)
        decision = self._decide(
            tool, manifest, kind, external, reversible, payload, principal, ns, tainted, cleaned
        )
        rewritten = decision.pop("arguments", None)
        if isinstance(rewritten, dict):
            cleaned = rewritten
        if decision["decision"] == "allow" and decision.get("rule_id") != "standing-delegation" and (
            (manifest.get("confirmation") or {}).get("required") == "always"
            or lar_connectors.forces_proposal(manifest, kind)
        ):
            decision = dict(decision)
            decision["decision"] = "allow_as_proposal"
            decision["proposal"] = decision.get("proposal") or {"ttl_s": 86400}
        try:
            self._emit_requested(call_id, tool, digest, ns, kind, payload)
        except Exception:
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
        choice = decision["decision"]
        if choice == "deny" and decision.get("failure_class") == "AUTHORSHIP_BOUNDARY":
            return self._authorship_block(
                call_id, tool, digest, ns, manifest, cleaned, request_id, payload, decision
            )
        if self.read_only and kind == "commit":
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
        if choice == "deny":
            if not self._emit_decided(call_id, ns, decision, payload, proposal_id=None, commit=(kind == "commit")):
                return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
            self._emit_failed(call_id, ns, "POLICY_DENIED", "policy_denied", payload, False)
            _current.set({"done": True, "call_id": call_id, "ns": ns, "commit": True})
            return GateResult(
                arguments=cleaned,
                error_status=403,
                error_detail={"failure_class": decision.get("failure_class") or "POLICY_DENIED"},
                call_id=call_id,
                tool=tool,
                arguments_hash=digest,
                ns=ns,
                known=True,
                commit=True,
                request_id=request_id,
            )
        if choice in {"allow_as_proposal", "require_confirmation"}:
            return self._propose(
                call_id, tool, cleaned, digest, request_id, ns, manifest, kind, external, reversible, payload, decision
            )
        if not self._emit_decided(call_id, ns, decision, payload, proposal_id=None, commit=(kind == "commit")):
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
        return self._allow(
            call_id, tool, cleaned, digest, request_id, ns, manifest, kind, payload, decision, external, reversible
        )

    def _legacy(
        self,
        tool: str,
        original: dict[str, Any],
        cleaned: dict[str, Any],
        digest: str,
        request_id: str,
        call_id: str,
        manifest: dict[str, Any],
        kind: str,
        external: bool,
        reversible: bool,
    ) -> GateResult:
        names = legacy_tool_names()
        if tool not in names:
            return GateResult(
                arguments=cleaned,
                error_status=401,
                error_detail="NEEDS_IDENTITY",
                call_id=call_id,
                tool=tool,
                known=True,
                request_id=request_id,
            )
        if kind == "commit" and self.mode == "enforce":
            self._audit_legacy(call_id, tool, digest, "NEEDS_IDENTITY")
            return GateResult(
                arguments=cleaned,
                error_status=403,
                error_detail="NEEDS_IDENTITY",
                call_id=call_id,
                tool=tool,
                known=True,
                commit=True,
                request_id=request_id,
            )
        if kind == "commit" and self.mode == "shadow":
            decision = self._decide(tool, manifest, kind, external, reversible, None, "", None, False)
            if decision["decision"] != "allow":
                self._publish(
                    self._envelope(
                        "lar.agent.gate.shadow_would_deny",
                        LEGACY_NS,
                        {"kind": "system"},
                        {"tool": tool, "rule_id": decision.get("rule_id") or "default-deny", "decision": decision["decision"]},
                        call_id=call_id,
                    )
                )
            return GateResult(
                arguments=original,
                call_id=call_id,
                request_id=request_id,
                tool=tool,
                arguments_hash=digest,
                ns=None,
                commit=True,
                known=True,
                backend=_backend(manifest),
                delegate=_should_delegate(tool, original, manifest),
            )
        self._audit_legacy(call_id, tool, digest, "allow")
        return GateResult(
            arguments=cleaned,
            call_id=call_id,
            request_id=request_id,
            tool=tool,
            arguments_hash=digest,
            ns=None,
            commit=False,
            known=True,
            backend=_backend(manifest),
        )

    def _callback(
        self,
        tool: str,
        cleaned: dict[str, Any],
        digest: str,
        request_id: str,
        identity_header: str | None,
        ns_header: str | None,
        internal_sig: str,
        call_id: str,
    ) -> GateResult:
        if not self._sig_ok(internal_sig, request_id, tool, digest):
            return self._marker_denied(cleaned, call_id, tool, digest, request_id)
        ticket = self.tickets.get(request_id)
        if ticket is None or ticket.get("used") or ticket.get("exp", 0) < time.time():
            return self._marker_denied(cleaned, call_id, tool, digest, request_id)
        if ticket["tool"] != tool or ticket["arguments_hash"] != digest:
            return self._marker_denied(cleaned, call_id, tool, digest, request_id)
        verified = self.identity.verify(
            identity_header,
            ns_header=ns_header,
            audience="mcp_gateway",
            ticket_act=ticket.get("act"),
            skip_scope=True,
        )
        if not verified.get("ok") or verified.get("iss") != "svc:langgraph_supervisor":
            return self._marker_denied(cleaned, call_id, tool, digest, request_id)
        if canonical_act(verified["payload"].get("act")) != canonical_act(ticket.get("act")):
            return self._marker_denied(cleaned, call_id, tool, digest, request_id)
        ticket["used"] = True
        manifest = load_registry().get(tool) or {}
        ns = ticket.get("ns") or verified.get("ns")
        return GateResult(
            arguments=cleaned,
            callback=True,
            authorize=True,
            call_id=call_id,
            request_id=request_id,
            tool=tool,
            arguments_hash=digest,
            ns=ns,
            commit=ticket.get("commit", False),
            known=True,
            backend=_backend(manifest),
            act=ticket.get("act"),
            proposal_id=ticket.get("proposal_id"),
            decision=ticket.get("decision") or "allow",
        )

    def _confirmed_execute(
        self,
        confirmed: dict[str, Any],
        cleaned: dict[str, Any],
        digest: str,
        request_id: str,
        call_id: str,
    ) -> GateResult:
        manifest = confirmed["manifest"]
        payload = confirmed["payload"]
        ns = confirmed["ns"]
        return GateResult(
            authorize=True,
            arguments=cleaned,
            delegate=_should_delegate(confirmed["tool"], cleaned, manifest),
            call_id=call_id,
            request_id=request_id,
            tool=confirmed["tool"],
            arguments_hash=digest,
            ns=ns,
            commit=True,
            known=True,
            backend=_backend(manifest),
            act=confirmed.get("act"),
            proposal_id=confirmed["proposal_id"],
            decision="allow",
            decision_id=confirmed.get("decision_id") or call_id,
        )

    def _propose(
        self,
        call_id: str,
        tool: str,
        cleaned: dict[str, Any],
        digest: str,
        request_id: str,
        ns: str,
        manifest: dict[str, Any],
        kind: str,
        external: bool,
        reversible: bool,
        payload: dict[str, Any],
        decision: dict[str, Any],
    ) -> GateResult:
        if self.confirm_key is None or self.read_only:
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
        proposal_id = new_id()
        preview = _preview(tool, cleaned)
        ttl = int((decision.get("proposal") or {}).get("ttl_s") or 86400)
        expires = time.time() + ttl
        try:
            self.store.insert(
                {
                    "id": proposal_id,
                    "ns": ns,
                    "run_id": None,
                    "call_id": call_id,
                    "tool": tool,
                    "arguments": cleaned,
                    "arguments_hash": digest,
                    "preview": preview,
                    "principal": _acting_sub(payload),
                    "side_effect": kind,
                    "external": external,
                    "reversible": reversible,
                    "status": "pending",
                    "expires_at": expires,
                }
            )
            self.store.put_part(ns, call_id, "args", json.dumps(cleaned).encode("utf-8"))
            if not self._emit_decided(call_id, ns, decision, payload, proposal_id=proposal_id, commit=True):
                raise RuntimeError("decided event failed")
            self._publish(
                self._envelope(
                    "lar.agent.proposal.created",
                    ns,
                    _actor(payload),
                    {"proposal_id": proposal_id, "status": "pending"},
                    call_id=call_id,
                )
            )
        except Exception:
            return self._deny(call_id, tool, digest, ns, manifest, cleaned, request_id, "POLICY_DENIED", kind, emit=False)
        _current.set({"done": True, "call_id": call_id, "ns": ns, "commit": True})
        expires_at = datetime.fromtimestamp(expires, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return GateResult(
            arguments=cleaned,
            response={"status": "proposed", "proposal_id": proposal_id, "preview": preview, "expires_at": expires_at},
            call_id=call_id,
            request_id=request_id,
            tool=tool,
            arguments_hash=digest,
            ns=ns,
            commit=True,
            known=True,
            proposal_id=proposal_id,
            decision="allow_as_proposal",
        )

    def _allow(
        self,
        call_id: str,
        tool: str,
        cleaned: dict[str, Any],
        digest: str,
        request_id: str,
        ns: str,
        manifest: dict[str, Any],
        kind: str,
        payload: dict[str, Any],
        decision: dict[str, Any],
        external: bool,
        reversible: bool,
    ) -> GateResult:
        self.store.put_part(ns, call_id, "args", json.dumps(cleaned).encode("utf-8"))
        act = _turn_act(payload)
        return GateResult(
            arguments=cleaned,
            delegate=_should_delegate(tool, cleaned, manifest),
            call_id=call_id,
            request_id=request_id,
            tool=tool,
            arguments_hash=digest,
            ns=ns,
            commit=kind == "commit",
            known=True,
            backend=_backend(manifest),
            act=act,
            decision=decision["decision"],
            decision_id=call_id,
            authorize=True,
        )

    def _deny(
        self,
        call_id: str,
        tool: str,
        digest: str,
        ns: str | None,
        manifest: dict[str, Any] | None,
        cleaned: dict[str, Any],
        request_id: str,
        failure: str,
        kind: str,
        *,
        emit: bool = True,
    ) -> GateResult:
        if emit and ns:
            self._emit_failed(call_id, ns, failure, failure.lower(), None, False)
        _current.set({"done": True, "call_id": call_id, "ns": ns, "commit": kind == "commit"})
        detail: Any = "NEEDS_IDENTITY" if failure == "NEEDS_IDENTITY" else {"failure_class": failure}
        return GateResult(
            arguments=cleaned,
            error_status=403,
            error_detail=detail,
            call_id=call_id,
            request_id=request_id,
            tool=tool,
            arguments_hash=digest,
            ns=ns,
            known=manifest is not None,
            commit=kind == "commit",
        )

    def begin(self, result: GateResult) -> None:
        manifest = load_registry().get(result.tool) or {}
        self._arm_execute(
            result.call_id,
            result.ns or LEGACY_NS,
            result.tool,
            result.commit,
            manifest,
            authorized_flag=result.authorize,
        )

    def open_ticket(self, result: GateResult) -> dict[str, str]:
        timeout = float(os.getenv("LANGGRAPH_SUPERVISOR_TIMEOUT_SECONDS", "45"))
        self.tickets[result.request_id] = {
            "request_id": result.request_id,
            "tool": result.tool,
            "arguments_hash": result.arguments_hash,
            "ns": result.ns,
            "decision_id": result.decision_id or result.call_id,
            "act": result.act,
            "proposal_id": result.proposal_id,
            "decision": result.decision or "allow",
            "commit": result.commit,
            "exp": time.time() + timeout + 5,
            "used": False,
        }
        if not result.ns:
            raise RuntimeError("namespace required")
        token = self.identity.sign_svc("langgraph_supervisor", result.ns, result.act)
        return {
            "X-Lar-Identity": token,
            "X-Lar-NS": result.ns,
            "X-Lar-Internal-Sig": self._sign(result.request_id, result.tool, result.arguments_hash),
        }

    def finish_ok(self, output: dict[str, Any]) -> None:
        ctx = _current.get()
        if not ctx or ctx.get("done"):
            return
        ctx["done"] = True
        manifest = ctx.get("manifest") or {}
        if (manifest.get("data") or {}).get("reads_untrusted_content"):
            run_id = str(ctx.get("request_id") or "")
            if run_id:
                self.tainted.add(run_id)
        ns = ctx.get("ns") or LEGACY_NS
        ref = self.store.put_part(ns, ctx["call_id"], "result", json.dumps({"ok": True}).encode("utf-8"))
        verified = bool((output.get("verificationEvidence") or output.get("result") or {}).get("verified", True)) if isinstance(output, dict) else True
        self._publish(
            self._envelope(
                "lar.agent.tool.call.completed",
                ns,
                ctx.get("actor") or {"kind": "system"},
                {
                    "call_id": ctx["call_id"],
                    "result_ref": ref,
                    "verification": {"verified": verified, "reason_code": "ok"},
                    "duration_ms": int((time.time() - ctx.get("started", time.time())) * 1000),
                },
                call_id=ctx["call_id"],
                seq=ctx.get("seq", 3),
            )
        )

    def finish_err(self, code: str, failure: str, *, retryable: bool) -> None:
        ctx = _current.get()
        if not ctx or ctx.get("done"):
            return
        ctx["done"] = True
        failure = failure if failure in _FAILURES else "UNKNOWN"
        self._emit_failed(ctx["call_id"], ctx.get("ns") or LEGACY_NS, failure, _code(code), ctx.get("actor_payload"), retryable)

    async def confirm(
        self,
        proposal_id: str,
        *,
        identity_header: str | None,
        ns_header: str | None,
        nonce: str | None,
        edited: dict[str, Any] | None,
        executor: Any,
    ) -> Any:
        verified = self.identity.verify(identity_header, ns_header=ns_header, audience="mcp_gateway", confirm=True)
        if not verified.get("ok"):
            return _http(verified.get("status") or 403, verified.get("code") or "CONFIRM_NEEDS_EDGE")
        row = self.store.get(proposal_id)
        payload = verified["payload"]
        if row is None or row["ns"] != payload.get("ns"):
            return _http(404, {"failure_class": "POLICY_DENIED"})
        if row["status"] != "pending" or float(row["expires_at"]) < time.time():
            return _http(403, {"failure_class": "POLICY_DENIED"})
        sub = str(payload.get("sub") or "")
        if not self.is_owner(row["ns"], sub):
            return _http(403, {"failure_class": "POLICY_DENIED"})
        if _needs_strong_amr(row) and str(payload.get("amr") or "") not in {"tailnet", "lan+passkey"}:
            return _http(403, {"failure_class": "POLICY_DENIED"})
        if not nonce:
            return _http(403, {"failure_class": "POLICY_DENIED"})
        reason = self.store.consume_nonce(nonce, proposal_id, row["arguments_hash"], sub)
        if reason:
            return _http(403, {"failure_class": "POLICY_DENIED"})
        arguments = self.store.arguments(row)
        if edited is not None:
            arguments = strip_authority(edited)
            digest = arguments_hash(arguments)
            preview = _preview(row["tool"], arguments)
            row["arguments_hash"] = digest
            row["edited_arguments"] = self.store.arguments(row) if False else arguments
            row["preview_plain"] = preview
        approval = {
            "proposal_id": proposal_id,
            "arguments_hash": row["arguments_hash"],
            "sub": sub,
            "ns": row["ns"],
            "exp": int(payload.get("exp") or 0),
            "jti": str(payload.get("jti") or ""),
        }
        if self.confirm_key is None:
            return _http(403, {"failure_class": "POLICY_DENIED"})
        signature = self.confirm_key.sign(__import__("lar_identity").canonical(approval)).hex()
        self.store.update(proposal_id, status="confirmed", resolved_by=sub, result={"approval": signature})
        self._publish(
            self._envelope(
                "lar.agent.proposal.confirmed",
                row["ns"],
                _actor(payload),
                {"proposal_id": proposal_id, "status": "confirmed"},
                call_id=row.get("call_id"),
            )
        )
        act = {
            "sub": sub,
            "origin_iss": "edge",
            "origin_jti": str(payload.get("jti")),
            "scope": "turn",
            "exp": int(payload.get("exp") or 0),
        }
        manifest = load_registry().get(row["tool"]) or {}
        authorized.set(True)
        try:
            from personal_os import gate_authorized

            gate_authorized.set(True)
        except Exception:
            pass
        token = _confirmed.set(
            {
                "tool": row["tool"],
                "proposal_id": proposal_id,
                "ns": row["ns"],
                "payload": payload,
                "manifest": manifest,
                "act": act,
                "arguments": arguments,
            }
        )
        try:
            output = executor(arguments, row)
            if hasattr(output, "__await__"):
                output = await output
        except Exception:
            self.store.update(proposal_id, status="failed", resolved_by=sub)
            self._publish(
                self._envelope(
                    "lar.agent.proposal.executed",
                    row["ns"],
                    _actor(payload),
                    {"proposal_id": proposal_id, "status": "failed"},
                    call_id=row.get("call_id"),
                )
            )
            raise
        finally:
            _confirmed.reset(token)
        self.store.update(proposal_id, status="executed", resolved_by=sub)
        self._publish(
            self._envelope(
                "lar.agent.proposal.executed",
                row["ns"],
                _actor(payload),
                {"proposal_id": proposal_id, "status": "executed"},
                call_id=row.get("call_id"),
            )
        )
        return output

    def reject(self, proposal_id: str, *, identity_header: str | None, ns_header: str | None) -> Any:
        verified = self.identity.verify(identity_header, ns_header=ns_header, audience="mcp_gateway", confirm=True)
        if not verified.get("ok"):
            return _http(int(verified.get("status") or 403), verified.get("code") or "CONFIRM_NEEDS_EDGE")
        row = self.store.get(proposal_id)
        if row is None or row["ns"] != verified["payload"].get("ns"):
            return _http(404, {"failure_class": "POLICY_DENIED"})
        if not self.is_owner(row["ns"], str(verified["payload"].get("sub") or "")):
            return _http(403, {"failure_class": "POLICY_DENIED"})
        self.store.update(proposal_id, status="rejected", resolved_by=verified["payload"].get("sub"))
        self._publish(
            self._envelope(
                "lar.agent.proposal.rejected",
                row["ns"],
                _actor(verified["payload"]),
                {"proposal_id": proposal_id, "status": "rejected"},
                call_id=row.get("call_id"),
            )
        )
        return {"status": "rejected", "proposal_id": proposal_id}

    def list_pending(self, *, identity_header: str | None, ns_header: str | None) -> Any:
        verified = self.identity.verify(identity_header, ns_header=ns_header, audience="mcp_gateway")
        if not verified.get("ok"):
            return _http(int(verified.get("status") or 401), verified.get("code") or "NEEDS_IDENTITY")
        rows = self.store.list_status(str(verified["ns"]), "pending")
        return {"proposals": [{"id": row["id"], "tool": row["tool"], "status": row["status"]} for row in rows]}

    def card(self, proposal_id: str, *, identity_header: str | None, ns_header: str | None) -> Any:
        verified = self.identity.verify(identity_header, ns_header=ns_header, audience="mcp_gateway", confirm=True)
        if not verified.get("ok"):
            return _http(int(verified.get("status") or 403), verified.get("code") or "CONFIRM_NEEDS_EDGE")
        row = self.store.get(proposal_id)
        if row is None or row["ns"] != verified["payload"].get("ns"):
            return _http(404, {"failure_class": "POLICY_DENIED"})
        sub = str(verified["payload"].get("sub") or "")
        nonce = self.store.issue_nonce(proposal_id, row["arguments_hash"], sub)
        return {
            "proposal_id": proposal_id,
            "preview": self.store.preview(row),
            "expires_at": datetime.fromtimestamp(float(row["expires_at"]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "nonce": nonce,
            "status": row["status"],
        }

    def auth_edge(self, headers: dict[str, str]) -> dict[str, Any]:
        origin = (headers.get("x-edge-origin") or "").strip()
        remote = (headers.get("x-edge-remote") or "").strip()
        presented = headers.get("x-edge-key") or ""
        expected = _edge_key()
        if not expected or not hmac.compare_digest(presented, expected):
            return {"status": 401, "detail": "NEEDS_IDENTITY"}
        if origin == "lan":
            cidrs = os.getenv("LAR_LAN_OWNER_CIDRS", "")
            if cidr_rejection(cidrs):
                return {"status": 401, "detail": "NEEDS_IDENTITY"}
            if not _remote_in_cidrs(remote, cidrs):
                return {"status": 401, "detail": "NEEDS_IDENTITY"}
            sub = (os.getenv("LAR_OWNER_SUB") or "").strip()
            ns = (os.getenv("LAR_OWNER_NS") or "").strip()
            amr = "lan"
        elif remote in SIDECAR_REMOTES:
            login = (headers.get("tailscale-user-login") or "").strip()
            if not login:
                return {"status": 401, "detail": "NEEDS_IDENTITY"}
            sub = "tailnet:" + login
            ns = (os.getenv("LAR_OWNER_NS") or "").strip()
            amr = "tailnet"
        else:
            return {"status": 401, "detail": "NEEDS_IDENTITY"}
        if not ns or not sub:
            return {"status": 401, "detail": "NEEDS_IDENTITY"}
        try:
            token = self.identity.sign_edge(sub, ns, amr)
        except Exception:
            return {"status": 401, "detail": "NEEDS_IDENTITY"}
        return {"status": 200, "headers": {"X-Lar-Identity": token, "X-Lar-NS": ns}}

    def _authorship_block(
        self,
        call_id: str,
        tool: str,
        digest: str,
        ns: str,
        manifest: dict[str, Any],
        cleaned: dict[str, Any],
        request_id: str,
        payload: dict[str, Any],
        decision: dict[str, Any],
    ) -> GateResult:
        field = str((manifest.get("communication") or {}).get("attribution_field") or "body")
        prepared = str(cleaned.get(field) or cleaned.get("description") or cleaned.get("message") or "")
        self._emit_decided(call_id, ns, decision, payload, proposal_id=None, commit=True)
        self._emit_failed(call_id, ns, "AUTHORSHIP_BOUNDARY", "authorship_boundary", payload, False)
        try:
            self._publish(
                self._envelope(
                    "lar.agent.authorship.blocked",
                    ns,
                    _actor(payload),
                    {},
                    call_id=call_id,
                    subject=call_id,
                    failure={"class": "AUTHORSHIP_BOUNDARY", "retryable": False},
                )
            )
        except Exception:
            pass
        _current.set({"done": True, "call_id": call_id, "ns": ns, "commit": True})
        card = {
            "card_id": call_id,
            "kind": "draft",
            "state": "needs_you",
            "tool": tool,
            "handoff": "draft_to_owner",
        }
        return GateResult(
            arguments=cleaned,
            error_status=403,
            error_detail={"failure_class": "AUTHORSHIP_BOUNDARY", "handoff": "draft_to_owner", "draft": card, "prepared": prepared},
            call_id=call_id,
            tool=tool,
            arguments_hash=digest,
            ns=ns,
            known=True,
            commit=True,
            request_id=request_id,
        )

    def _active_lane(self, ns: str | None, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        space = space_ref(tool, arguments)
        if not ns or not space:
            return None
        for lane in self.lanes:
            if lane.get("ns") not in (None, ns):
                continue
            if lane.get("space_ref") != space or lane.get("revoked_at"):
                continue
            allowed = lane.get("allowed_tools") or []
            if allowed and tool not in allowed and (lane.get("tool") or "") != tool:
                continue
            return lane
        return None

    def _matching_grant(self, tool: str, manifest: dict[str, Any], principal: str) -> dict[str, Any] | None:
        names = {tool, str(manifest.get("id") or ""), str(manifest.get("gateway_name") or "")}
        names.discard("")
        for grant in self.grants:
            if grant.get("status") not in (None, "active") or grant.get("revoked_at"):
                continue
            owner = str(grant.get("sub") or grant.get("created_by") or "")
            if owner and principal and owner != principal:
                continue
            tools = set(grant.get("tool_ids") or [])
            if tools and not (tools & names):
                continue
            return grant
        return None

    def _decide(
        self,
        tool: str,
        manifest: dict[str, Any],
        kind: str,
        external: bool,
        reversible: bool,
        payload: dict[str, Any] | None,
        principal: str,
        ns: str | None,
        tainted: bool,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        owner = bool(ns and principal and self.is_owner(ns, principal))
        autonomy = int(os.getenv("LAR_AUTONOMY_LEVEL") or load_policy().get("autonomy_level") or 1)
        arguments = dict(arguments or {})
        audience = audience_of(tool, arguments, manifest=manifest)
        speaks = str((manifest.get("communication") or {}).get("speaks_as") or "")
        lane = self._active_lane(ns, tool, arguments) if kind == "commit" else None
        if lane and speaks == "owner":
            try:
                arguments = apply_attribution(arguments, manifest, str(lane.get("attribution") or ""))
            except AttributionError:
                speaks = "owner"
            else:
                speaks = "lar"
        grant = self._matching_grant(tool, manifest, principal) if kind == "commit" else None
        provenance = arguments.get("provenance")
        try:
            provenance_value = None if provenance is None else float(provenance)
        except (TypeError, ValueError):
            provenance_value = 0.0
        classified = classify_grant(
            grant,
            arguments,
            tainted=tainted,
            provenance=provenance_value,
            audience=audience,
            lane_active=lane is not None,
        )
        urgency = bool(arguments.get("urgency")) or os.getenv("LAR_URGENCY_MODE") == "1"
        decided = evaluate(
            {
                "request_id": new_id(),
                "tool": tool,
                "side_effect": kind,
                "external": external,
                "reversible": reversible,
                "provider": manifest.get("provider"),
                "speaks_as": speaks or None,
                "audience": audience,
                "lane": "active" if lane else None,
                "delegation": classified["state"] if classified["state"] != "none" else None,
                "delegation_reason": classified.get("reason"),
                "urgency": urgency,
                "principal": {"id": principal or "legacy", "is_ns_owner": owner, "role": "owner" if owner else "caller"},
                "actor": {"kind": _actor_kind(payload)},
                "run": {"tainted": tainted},
                "context": {"autonomy_level": autonomy, "time": _now()},
            }
        )
        decided["arguments"] = arguments
        if "require_attribution" in decided.get("obligations") or []:
            prefix = str((lane or {}).get("attribution") or "")
            field = str((manifest.get("communication") or {}).get("attribution_field") or "body")
            if prefix and prefix not in str(decided["arguments"].get(field) or ""):
                decided["decision"] = "deny"
                decided["failure_class"] = "AUTHORSHIP_BOUNDARY"
                decided["rule_id"] = "authorship-boundary"
                decided["handoff"] = "draft_to_owner"
        return decided

    def _arm_execute(
        self,
        call_id: str,
        ns: str,
        tool: str,
        commit: bool,
        manifest: dict[str, Any],
        *,
        authorized_flag: bool = False,
    ) -> None:
        authorized.set(authorized_flag)
        try:
            from personal_os import gate_authorized

            gate_authorized.set(authorized_flag)
        except Exception:
            pass
        self._publish(
            self._envelope(
                "lar.agent.tool.call.started",
                ns,
                {"kind": "system"},
                {"call_id": call_id},
                call_id=call_id,
                seq=2,
            )
        )
        _current.set(
            {
                "done": False,
                "call_id": call_id,
                "ns": ns,
                "tool": tool,
                "commit": commit,
                "manifest": manifest,
                "started": time.time(),
                "seq": 3,
            }
        )

    def _emit_requested(self, call_id: str, tool: str, digest: str, ns: str, kind: str, payload: dict[str, Any]) -> None:
        ref = self.store.put_part(ns, call_id, "args", b"{}")
        self._publish(
            self._envelope(
                "lar.agent.tool.call.requested",
                ns,
                _actor(payload),
                {
                    "call_id": call_id,
                    "tool": tool,
                    "arguments_hash": digest,
                    "arguments_ref": ref,
                    "side_effect": kind,
                },
                call_id=call_id,
                seq=1,
            )
        )

    def _emit_decided(
        self,
        call_id: str,
        ns: str,
        decision: dict[str, Any],
        payload: dict[str, Any] | None,
        *,
        proposal_id: str | None,
        commit: bool,
        only_if_missing: bool = False,
    ) -> bool:
        data: dict[str, Any] = {
            "call_id": call_id,
            "decision": decision["decision"],
            "rule_id": decision.get("rule_id") or "default-deny",
        }
        if proposal_id:
            data["proposal_id"] = proposal_id
        try:
            self._publish(
                self._envelope(
                    "lar.agent.tool.call.decided",
                    ns,
                    _actor(payload),
                    data,
                    call_id=call_id,
                    seq=2,
                )
            )
            return True
        except Exception:
            return not commit

    def _emit_failed(
        self,
        call_id: str,
        ns: str,
        failure: str,
        code: str,
        payload: dict[str, Any] | None,
        retryable: bool,
    ) -> None:
        failure = failure if failure in _FAILURES else "POLICY_DENIED"
        try:
            self._publish(
                self._envelope(
                    "lar.agent.tool.call.failed",
                    ns,
                    _actor(payload),
                    {"call_id": call_id, "failure_class": failure, "retryable": retryable, "code": _code(code)},
                    call_id=call_id,
                    seq=4,
                )
            )
        except Exception:
            return

    def _audit_denied(self, call_id: str, tool: str, digest: str, manifest: dict[str, Any] | None, reason: str, ns: str) -> None:
        try:
            ref = self.store.put_part(ns, call_id, "args", b"{}")
            self._publish(
                self._envelope(
                    "lar.agent.tool.call.requested",
                    ns,
                    {"kind": "system"},
                    {
                        "call_id": call_id,
                        "tool": tool if _tool_ok(tool) else "unknown",
                        "arguments_hash": digest,
                        "arguments_ref": ref,
                        "side_effect": "read",
                    },
                    call_id=call_id,
                )
            )
        except Exception:
            return

    def _audit_legacy(self, call_id: str, tool: str, digest: str, code: str) -> None:
        try:
            ref = self.store.put_part(LEGACY_NS, call_id, "args", b"{}")
            self._publish(
                self._envelope(
                    "lar.agent.tool.call.decided",
                    LEGACY_NS,
                    {"kind": "system"},
                    {"call_id": call_id, "decision": "deny" if code != "allow" else "allow", "rule_id": "legacy"},
                    call_id=call_id,
                )
            )
        except Exception:
            return

    def _publish(self, envelope: dict[str, Any]) -> None:
        lar_bus.validate_envelope(envelope)
        self.events.append(envelope)
        if self.publisher is not None:
            self.publisher(envelope)
            return
        if not lar_bus.database_url():
            kind = str((envelope.get("data") or {}).get("side_effect") or "")
            event_type = str(envelope.get("type") or "")
            commitish = kind == "commit" or "proposal" in event_type
            if commitish:
                raise lar_bus.BusError("LAR_DATABASE_URL is not set")
            return
        lar_bus.publish(envelope)

    def _envelope(
        self,
        event_type: str,
        ns: str,
        actor: dict[str, Any],
        data: dict[str, Any],
        *,
        call_id: str | None,
        seq: int | None = None,
        subject: str | None = None,
        failure: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        privacy = {"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted", "tags": []}
        correlation = {"call_id": call_id} if call_id else None
        return lar_bus.new_envelope(
            type=event_type,
            source=SOURCE,
            namespace=ns,
            actor=actor,
            privacy=privacy,
            data=data,
            correlation=correlation,
            seq=seq,
            subject=subject,
            failure=failure,
            idempotency_key=f"{event_type}.{call_id or new_id()}"[:128],
        )

    def _sign(self, request_id: str, tool: str, digest: str) -> str:
        msg = f"{request_id}|{tool}|{digest}".encode("utf-8")
        return hmac.new(self.supervisor_key, msg, hashlib.sha256).hexdigest()

    def _sig_ok(self, presented: str, request_id: str, tool: str, digest: str) -> bool:
        if not presented or not self.supervisor_key:
            return False
        return hmac.compare_digest(self._sign(request_id, tool, digest), presented.strip())

    def _marker_denied(
        self, cleaned: dict[str, Any], call_id: str, tool: str, digest: str, request_id: str
    ) -> GateResult:
        return GateResult(
            arguments=cleaned,
            error_status=403,
            error_detail={"failure_class": "POLICY_DENIED"},
            call_id=call_id,
            tool=tool,
            arguments_hash=digest,
            request_id=request_id,
            known=True,
        )

    def _rate_limited(self, tool: str, principal: str, manifest: dict[str, Any]) -> bool:
        per = int((manifest.get("rate_limits") or {}).get("per_minute") or 0)
        if per <= 0:
            return False
        now = time.time()
        key = (tool, principal)
        bucket = [stamp for stamp in self.rates.get(key, []) if now - stamp < 60]
        if len(bucket) >= per:
            self.rates[key] = bucket
            return True
        bucket.append(now)
        self.rates[key] = bucket
        return False

    def _tainted(self, request_id: str, payload: dict[str, Any]) -> bool:
        return request_id in self.tainted or str(payload.get("jti") or "") in self.tainted

    def _mint_owui(self, user: str, ns: str) -> str | None:
        if "owui" not in self.identity.private:
            return None
        now = int(time.time())
        safe = "".join(ch for ch in user if ch.isalnum() or ch in "._:-@")[:80] or "user"
        payload = {
            "sub": f"owui:{safe}",
            "ns": ns,
            "joint": [],
            "iss": "owui",
            "aud": "mcp_gateway",
            "iat": now,
            "exp": now + 30,
            "jti": new_id(),
        }
        try:
            return self.identity.sign("owui", payload)
        except Exception:
            return None


def _private_raw(key: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    return key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())


def _acting_sub(payload: dict[str, Any]) -> str:
    act = payload.get("act")
    if isinstance(act, dict) and act.get("sub"):
        return str(act["sub"])
    return str(payload.get("sub") or "")


def _turn_act(payload: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(payload.get("act"), dict):
        return dict(payload["act"])
    if payload.get("iss") in {"edge", "owui"}:
        return {
            "sub": payload.get("sub"),
            "origin_iss": payload.get("iss"),
            "origin_jti": payload.get("jti"),
            "scope": "turn",
            "exp": int(payload.get("exp") or 0),
        }
    return None


def _actor(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {"kind": "system"}
    kind = _actor_kind(payload)
    body: dict[str, Any] = {"kind": kind}
    principal = _acting_sub(payload)
    if principal:
        body["principal"] = principal
    body["surface"] = "chat" if payload.get("iss") in {"edge", "owui"} else "api"
    return body


def _actor_kind(payload: dict[str, Any] | None) -> str:
    if not payload:
        return "system"
    act = payload.get("act") if isinstance(payload.get("act"), dict) else {}
    scope = str(act.get("scope") or "")
    if scope.startswith("schedule:"):
        return "scheduler"
    if payload.get("iss") in {"edge", "owui"}:
        return "user"
    return "lar"


def _should_delegate(tool: str, arguments: dict[str, Any], manifest: dict[str, Any]) -> bool:
    if (os.getenv("LANGGRAPH_SUPERVISOR_ENABLED") or "true").strip().lower() in {"0", "false", "no", "off"}:
        return False
    if not (manifest.get("verification") or {}).get("supervisor"):
        return False
    if tool == "notify_publish":
        topic = str(arguments.get("topic") or "").strip()
        default = (os.getenv("NTFY_DEFAULT_TOPIC") or "tu-personal").strip()
        return bool(topic) and topic != default
    return True


def _backend(manifest: dict[str, Any]) -> str:
    provider = str(manifest.get("provider") or "")
    connector = str(manifest.get("connector") or "")
    if provider == "lar_core" or connector == "memory":
        return "memory"
    if connector == "affine":
        return "affine"
    return connector or provider


def _preview(tool: str, arguments: dict[str, Any]) -> str:
    if tool == "calendar.propose_slot":
        title = str(arguments.get("title") or arguments.get("summary") or "").replace("\n", " ")[:80]
        return f"Tentative hold, not booked: {title}".strip()[:240]
    ident = arguments.get("id") or arguments.get("title") or arguments.get("key") or ""
    text = f"{tool} {ident}".strip()
    return text[:240]


def _needs_strong_amr(row: dict[str, Any]) -> bool:
    if row.get("external") or not row.get("reversible"):
        return True
    return False


def _bearer_matches(authorization: str | None) -> bool:
    expected = (os.getenv("MCP_GATEWAY_TOKEN") or "").strip()
    if not expected or not authorization or not authorization.startswith("Bearer "):
        return False
    presented = authorization.split(" ", 1)[1].strip()
    return hmac.compare_digest(presented, expected)


def _edge_key() -> str:
    path = Path(os.getenv("LAR_EDGE_KEY_FILE", "/run/secrets/lar_edge_key"))
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    return (os.getenv("LAR_EDGE_KEY") or "").strip()


def _remote_in_cidrs(remote: str, cidrs: str) -> bool:
    if not remote or not cidrs.strip() or cidr_rejection(cidrs):
        return False
    try:
        ip = ipaddress.ip_address(remote)
    except ValueError:
        return False
    for part in cidrs.split(","):
        item = part.strip()
        if not item:
            continue
        net = ipaddress.ip_network(item, strict=False)
        if ip in net:
            return True
    return False


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _code(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "_" for ch in value)[:64].strip("_")
    return cleaned or "error"


def _tool_ok(tool: str) -> bool:
    return bool(tool) and len(tool) <= 64 and all(ch.islower() or ch.isdigit() or ch in "_.-" for ch in tool)


def _http(status: int, detail: Any) -> dict[str, Any]:
    return {"http_status": int(status), "detail": detail}


_FAILURES = {
    "POLICY_DENIED",
    "NEEDS_CONFIRMATION",
    "TOOL_UNAVAILABLE",
    "TIMEOUT",
    "RATE_LIMITED",
    "BUDGET_EXHAUSTED",
    "PROVIDER_ERROR",
    "VERIFICATION_FAILED",
    "PRIVACY_BLOCKED",
    "INPUT_INVALID",
    "PROMPT_INJECTION_SUSPECTED",
    "PRIVILEGE_FORBIDDEN",
    "NETWORK_UNPROTECTED",
    "MIGRATION_BLOCKED",
    "STORAGE_PRESSURE",
    "AUTHORSHIP_BOUNDARY",
    "CONTEXT_INSUFFICIENT",
    "UNKNOWN",
}

gate = Gate()
