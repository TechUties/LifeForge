"""Per-service egress policy. Deny and hold do not open a route."""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

CGNAT = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
PLACEHOLDER = "placeholder"


@dataclass(frozen=True)
class Decision:
    status: int
    decision: str
    rule_id: str
    caller: str | None
    host: str
    port: int
    egress_path: str
    open_route: bool
    pin_ip: str | None
    scheme: str = "https"
    protection: str = "unprotected"
    vendor_id: str | None = None
    jurisdiction: str | None = None


def classify_protection(scheme: str, egress_path: str) -> str:
    """protected, cleartext, or unprotected. TLS on the tunnel or tailnet is protected."""
    if scheme != "https":
        return "cleartext"
    if egress_path in {"vpn_tunnel", "tailscale_exit"}:
        return "protected"
    return "unprotected"


def blocked_address(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.version == 4 and addr in CGNAT:
        return True
    if addr.version == 6 and addr in TAILSCALE_V6:
        return True
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _hosts_from_env(names: list[str]) -> list[str]:
    found: list[str] = []
    for name in names:
        raw = os.environ.get(name, "")
        for item in raw.split(","):
            host = item.strip().lower().rstrip(".")
            if not host or any(ch in host for ch in "/* \t?#"):
                continue
            found.append(host)
    return found


def classify_path(public_ip: str | None, baseline: str) -> str:
    if not public_ip or not baseline:
        return "unavailable"
    if public_ip.strip() == baseline.strip():
        return "isp_direct"
    return "vpn_tunnel"


def probe_gluetun() -> str | None:
    url = os.environ.get("GLUETUN_CONTROL_URL", "").rstrip("/")
    if not url:
        return None
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(url + "/v1/publicip/ip", timeout=2) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
    except Exception:
        return None
    ip = body.get("public_ip") or body.get("ip")
    return str(ip) if ip else None


class Policy:
    def __init__(
        self,
        doc: dict,
        secret_dirs: list[Path],
        *,
        probe: Callable[[], str | None] | None = None,
        baseline: str | None = None,
        resolve: Callable[[str], list[str]] | None = None,
    ) -> None:
        self.doc = doc
        self.secret_dirs = secret_dirs
        self.probe = probe or probe_gluetun
        self.baseline = os.environ.get("LAR_ISP_BASELINE_IP", "") if baseline is None else baseline
        self.resolve = resolve or _resolve
        self.services = doc.get("services") or {}
        self.ip_map = {str(k): str(v) for k, v in (doc.get("ip_map") or {}).items()}
        self.providers = doc.get("providers") or {}
        self.default = doc.get("default") or {}
        self._path = "unavailable"
        self._path_at = 0.0

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        secret_dirs: list[Path] | None = None,
        extra_ip_map: dict[str, str] | None = None,
        probe: Callable[[], str | None] | None = None,
        baseline: str | None = None,
        resolve: Callable[[str], list[str]] | None = None,
    ) -> Policy:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if extra_ip_map:
            doc = dict(doc)
            merged = dict(doc.get("ip_map") or {})
            merged.update(extra_ip_map)
            doc["ip_map"] = merged
        if secret_dirs is None:
            raw = os.environ.get("LAR_EGRESS_SECRETS_DIR", "/run/secrets:/run/secrets/egress")
            secret_dirs = [Path(item) for item in raw.split(":") if item]
        return cls(doc, secret_dirs, probe=probe, baseline=baseline, resolve=resolve)

    def service_for_ip(self, peer_ip: str) -> str | None:
        return self.ip_map.get(peer_ip)

    def credential(self, service: str) -> str | None:
        norm = service.replace("-", "_")
        names = [f"egress_{norm}", norm, service, f"egress_{service}"]
        for base in self.secret_dirs:
            for name in names:
                path = base / name
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8").strip()
                if text and text != PLACEHOLDER:
                    return text
        return None

    def egress_path(self) -> str:
        import time

        now = time.monotonic()
        if now - self._path_at > 60:
            try:
                public_ip = self.probe()
            except Exception:
                public_ip = None
            self._path = classify_path(public_ip, self.baseline)
            self._path_at = now
        return self._path

    def decide(
        self,
        *,
        peer_ip: str,
        username: str | None,
        password: str | None,
        host: str,
        port: int,
        scheme: str,
        initiator: str | None = None,
    ) -> Decision:
        caller = self.service_for_ip(peer_ip)
        path = self.egress_path()
        if not self._auth_ok(caller, username, password):
            return self._closed(407, "deny", "auth", caller, host, port, path, scheme)
        assert caller is not None
        host_name = host.lower().rstrip(".")
        if scheme == "http" or port == 80:
            return self._closed(403, "deny", "no-cleartext", caller, host_name, port, path, scheme)
        try:
            addresses = self.resolve(host_name)
        except Exception:
            addresses = []
        if not addresses:
            return self._closed(403, "deny", "service-allowlist", caller, host_name, port, path, scheme)
        if any(blocked_address(item) for item in addresses):
            spec = self.services.get(caller) or {}
            if spec.get("deny_private") or not host_name.endswith(".ts.net"):
                return self._closed(403, "deny", "service-allowlist", caller, host_name, port, path, scheme)
        pin = next((item for item in addresses if not blocked_address(item)), addresses[0])
        if host_name.endswith(".ts.net"):
            return self._open(200, "allow", "tailnet-direct", caller, host_name, port, "tailscale_exit", pin, scheme)
        if not self._host_allowed(caller, host_name):
            return self._closed(403, "deny", "service-allowlist", caller, host_name, port, path, scheme)
        required = str(self.default.get("require_path") or "vpn_tunnel")
        if path != required:
            if initiator == "owner" and path == "unavailable":
                return self._open(200, "warn", "owner-turn-degrade", caller, host_name, port, path, pin, scheme)
            action = str(self.default.get("on_unavailable") or "hold")
            if action == "hold":
                return self._closed(403, "hold", "path", caller, host_name, port, path, scheme)
            if action == "warn_and_proceed":
                return self._open(200, "warn", "path", caller, host_name, port, path, pin, scheme)
            return self._closed(403, "deny", "path", caller, host_name, port, path, scheme)
        _vendor_id, vendor = self._vendor(host_name)
        allowed = [item.upper() for item in ("CH", "EU", "EEA")]
        if vendor and str(vendor.get("jurisdiction", "")).upper() not in allowed:
            return self._open(200, "warn", "non-eu-vendor", caller, host_name, port, path, pin, scheme)
        return self._open(200, "allow", "default", caller, host_name, port, path, pin, scheme)

    def _auth_ok(self, caller: str | None, username: str | None, password: str | None) -> bool:
        import hmac

        if not caller or not username or password is None:
            return False
        if password.strip() == PLACEHOLDER or password.strip() == "":
            return False
        if username.replace("-", "_") != caller.replace("-", "_"):
            return False
        expected = self.credential(caller)
        if not expected:
            return False
        return hmac.compare_digest(password.strip(), expected)

    def _host_allowed(self, caller: str, host: str) -> bool:
        spec = self.services.get(caller) or {}
        allowed = [item.lower().rstrip(".") for item in spec.get("allow_hosts") or []]
        allowed.extend(_hosts_from_env(list(spec.get("allow_hosts_from_env") or [])))
        if caller.replace("-", "_") == "lar_core":
            push = self.doc.get("push_service") or {}
            for item in push.get("hosts") or []:
                name = str(item).lower().rstrip(".")
                if name and name not in allowed:
                    allowed.append(name)
        if spec.get("single_host"):
            return len(allowed) == 1 and host == allowed[0]
        if host in allowed:
            return True
        return bool(spec.get("allow_any_public"))

    def _vendor(self, host: str) -> tuple[str | None, dict | None]:
        for vendor_id, provider in self.providers.items():
            hosts = [item.lower().rstrip(".") for item in provider.get("hosts") or []]
            if host in hosts:
                return str(vendor_id), provider
        return None, None

    def _finish(
        self,
        status: int,
        decision: str,
        rule_id: str,
        caller: str | None,
        host: str,
        port: int,
        path: str,
        open_route: bool,
        pin: str | None,
        scheme: str,
    ) -> Decision:
        vendor_id, vendor = self._vendor(host) if host else (None, None)
        jurisdiction = None if vendor is None else vendor.get("jurisdiction")
        return Decision(
            status,
            decision,
            rule_id,
            caller,
            host,
            port,
            path,
            open_route,
            pin,
            scheme=scheme,
            protection=classify_protection(scheme, path),
            vendor_id=vendor_id,
            jurisdiction=None if jurisdiction is None else str(jurisdiction),
        )

    def _open(
        self,
        status: int,
        decision: str,
        rule_id: str,
        caller: str | None,
        host: str,
        port: int,
        path: str,
        pin: str | None,
        scheme: str,
    ) -> Decision:
        return self._finish(status, decision, rule_id, caller, host, port, path, True, pin, scheme)

    def _closed(
        self,
        status: int,
        decision: str,
        rule_id: str,
        caller: str | None,
        host: str,
        port: int,
        path: str,
        scheme: str,
    ) -> Decision:
        return self._finish(status, decision, rule_id, caller, host, port, path, False, None, scheme)


def _resolve(host: str) -> list[str]:
    import socket

    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        return [str(addr)]
    found: list[str] = []
    for family, _, _, _, sockaddr in socket.getaddrinfo(host, None):
        if family in (socket.AF_INET, socket.AF_INET6):
            found.append(sockaddr[0])
    return found
