"""S1.5 edge plan: DOCKER-USER LF-EDGE rules, dry-run only.

Published ports are DNAT'd into FORWARD, so UFW INPUT never sees them.
LF-EDGE matches that DNAT and returns LAN, loopback, and (by default)
tailscale0. Container egress is SNAT, not DNAT, so it never jumps.

This module prints iptables lines. It does not call iptables. Applying the
plan is an owner step (U-EDGE-1). The exit-node playbook keeps nginx published
on every interface, because DNS-free clients use the tailscale address.
"""
from __future__ import annotations

import ipaddress
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / "docs" / "playbooks" / "lifeforge-exit-node.md"
COMPOSE = ROOT / "docker-compose.yml"
GLUETUN = ROOT / "scripts" / "fix-gluetun-tailscale.sh"

PUBLISHED_PORTS = (80, 443, 8443)
TAILNET_POLICIES = {"RETURN", "DROP"}
LOOPBACK = "127.0.0.0/8"

# Gluetun host-mode inserts these on DOCKER-USER and deletes a blanket
# tailscale0 ACCEPT. LF-EDGE must not put that ACCEPT back or delete these.
GLUETUN_KEPT = (
    "-i tun0 -o tailscale0 -j ACCEPT",
    "-o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT",
)
GLUETUN_FORBIDDEN = (
    "-i tailscale0 -j ACCEPT",
    "-i tailscale0 -o tun0 -j ACCEPT",
)


def _network(cidr: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    return ipaddress.ip_network(cidr, strict=False)


def _in_net(src: str, cidr: str) -> bool:
    try:
        return ipaddress.ip_address(src) in _network(cidr)
    except ValueError:
        return False


def render_iptables(lan_cidr: str, tailnet_policy: str = "RETURN") -> list[str]:
    """Idempotent iptables lines from roadmap §3.2. Not executed here."""
    policy = (tailnet_policy or "RETURN").strip() or "RETURN"
    if policy not in TAILNET_POLICIES:
        raise ValueError("LF_TAILNET_POLICY must be RETURN or DROP")
    _network(lan_cidr)
    lines = [
        "iptables -N LF-EDGE 2>/dev/null || iptables -F LF-EDGE",
        f"iptables -A LF-EDGE -s {LOOPBACK} -j RETURN",
        f"iptables -A LF-EDGE -s {lan_cidr} -j RETURN",
        f"iptables -A LF-EDGE -i tailscale0 -j {policy}",
        "iptables -A LF-EDGE -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN",
        "iptables -A LF-EDGE -j DROP",
    ]
    for port in PUBLISHED_PORTS:
        lines.append(
            "iptables -C DOCKER-USER -p tcp -m conntrack --ctstate DNAT "
            f"--ctorigdstport {port} -j LF-EDGE 2>/dev/null "
            "|| iptables -I DOCKER-USER -p tcp -m conntrack --ctstate DNAT "
            f"--ctorigdstport {port} -j LF-EDGE"
        )
        lines.append(
            "iptables -D DOCKER-USER -p tcp -m conntrack "
            f"--ctorigdstport {port} -j LF-EDGE 2>/dev/null || true"
        )
    return lines


def gluetun_conflicts(lines: list[str]) -> list[str]:
    """Lines that would undo scripts/fix-gluetun-tailscale.sh."""
    problems = []
    for line in lines:
        if "DOCKER-USER" not in line:
            continue
        for forbidden in GLUETUN_FORBIDDEN:
            if forbidden in line:
                problems.append(line)
        if line.startswith("iptables -D") and "tun0" in line and "ACCEPT" in line:
            problems.append(line)
        if (
            line.startswith("iptables -D")
            and "RELATED,ESTABLISHED" in line
            and "tailscale0" in line
            and "DNAT" not in line
        ):
            problems.append(line)
    return problems


def jump_matches(packet: dict) -> bool:
    """True only for Docker published-port DNAT. SNAT egress does not match."""
    if str(packet.get("proto") or "tcp") != "tcp":
        return False
    ctstate = set(packet.get("ctstate") or ())
    if "DNAT" not in ctstate:
        return False
    try:
        port = int(packet.get("ctorigdstport"))
    except (TypeError, ValueError):
        return False
    return port in PUBLISHED_PORTS


def edge_verdict(packet: dict, lan_cidr: str, tailnet_policy: str = "RETURN") -> str:
    policy = (tailnet_policy or "RETURN").strip() or "RETURN"
    if policy not in TAILNET_POLICIES:
        raise ValueError("LF_TAILNET_POLICY must be RETURN or DROP")
    src = str(packet.get("src") or "")
    if _in_net(src, LOOPBACK) or _in_net(src, lan_cidr):
        return "RETURN"
    if packet.get("in_interface") == "tailscale0":
        return policy
    ctstate = set(packet.get("ctstate") or ())
    if ctstate & {"ESTABLISHED", "RELATED"}:
        return "RETURN"
    return "DROP"


def classify(packet: dict, lan_cidr: str, tailnet_policy: str = "RETURN") -> dict:
    if not jump_matches(packet):
        return {"jumped": False, "verdict": None}
    return {"jumped": True, "verdict": edge_verdict(packet, lan_cidr, tailnet_policy)}


def nginx_bind_decision(playbook_text: str) -> dict:
    """Bind nginx to HOST_IP and loopback only when the playbook allows it.

    The exit-node playbook's DNS-free fallback is https://<tailscale-ip>/ and
    :8443. Those listeners are the host's tailscale address, so publishing
    only on the LAN address would drop them. Leave 0.0.0.0 in that case.
    """
    needs_tailscale = "<tailscale-ip>" in playbook_text and ":8443" in playbook_text
    if needs_tailscale:
        return {
            "apply_ports": False,
            "bind": "0.0.0.0",
            "ports": list(PUBLISHED_PORTS),
            "reason": (
                "exit-node playbook keeps https://<tailscale-ip>/ and :8443; "
                "LF-EDGE is the gate while those listeners stay published"
            ),
        }
    return {
        "apply_ports": True,
        "bind": ["${HOST_IP}", "127.0.0.1"],
        "ports": list(PUBLISHED_PORTS),
        "reason": "playbook does not require the tailscale address on published nginx",
    }


def nginx_published_ports(compose_text: str) -> list[str]:
    lines = compose_text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith("  nginx:"):
            start = index + 1
            break
    if start is None:
        return []
    ports: list[str] = []
    in_ports = False
    for line in lines[start:]:
        if (
            line.startswith("  ")
            and not line.startswith("   ")
            and line.strip()
            and not line.strip().startswith("#")
        ):
            break
        stripped = line.strip()
        if stripped.startswith("ports:"):
            in_ports = True
            continue
        if not in_ports:
            continue
        if stripped.startswith("- "):
            ports.append(stripped[2:].strip().strip("\"'"))
            continue
        if stripped and not stripped.startswith("#"):
            in_ports = False
    return ports


def plan_text(lan_cidr: str, tailnet_policy: str = "RETURN", playbook_text: str = "") -> str:
    lines = render_iptables(lan_cidr, tailnet_policy)
    conflicts = gluetun_conflicts(lines)
    if conflicts:
        raise RuntimeError("plan conflicts with Gluetun DOCKER-USER rules")
    bind = nginx_bind_decision(playbook_text)
    samples = (
        (
            "container to internet",
            {
                "in_interface": "br-ai",
                "ctstate": ["NEW", "SNAT"],
                "ctorigdstport": 443,
                "src": "172.20.0.28",
            },
        ),
        (
            "LAN-foreign source to published 443",
            {
                "in_interface": "eth0",
                "ctstate": ["NEW", "DNAT"],
                "ctorigdstport": 443,
                "src": "203.0.113.8",
            },
        ),
    )
    out = [
        "firewall-docker: dry-run. This command does not call iptables.",
        "Human gate: the owner reviews these lines and applies them on the host (U-EDGE-1).",
        f"LAN_CIDR={lan_cidr}",
        f"LF_TAILNET_POLICY={tailnet_policy or 'RETURN'}",
        f"nginx bind: {bind['bind']} ({bind['reason']})",
        "",
        "rules:",
    ]
    out.extend(lines)
    out.append("")
    out.append("classification:")
    for label, packet in samples:
        result = classify(packet, lan_cidr, tailnet_policy)
        out.append(f"  {label}: jumped={result['jumped']} verdict={result['verdict']}")
    return "\n".join(out)


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv:
        index = argv.index(name)
        if index + 1 < len(argv):
            return argv[index + 1]
    return None


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--apply" in args or "apply" in args:
        print(
            "firewall-docker refuses to apply iptables. Review the dry-run, then apply on the host (U-EDGE-1).",
            file=sys.stderr,
        )
        return 2
    lan = _arg(args, "--lan-cidr") or os.environ.get("LAN_CIDR", "").strip()
    policy = _arg(args, "--tailnet-policy") or os.environ.get("LF_TAILNET_POLICY", "RETURN")
    if not lan:
        print("firewall-docker: set LAN_CIDR (for example 192.168.1.0/24)", file=sys.stderr)
        return 2
    playbook = PLAYBOOK.read_text(encoding="utf-8") if PLAYBOOK.is_file() else ""
    try:
        print(plan_text(lan, policy, playbook))
    except (ValueError, RuntimeError) as exc:
        print(f"firewall-docker: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
