"""S1.5 dry-run: DNAT published ports enter LF-EDGE; container egress does not."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "edge_firewall", ROOT / "tailscale" / "edge_firewall.py"
)
edge = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(edge)

GLUETUN = edge.GLUETUN
classify = edge.classify
gluetun_conflicts = edge.gluetun_conflicts
nginx_bind_decision = edge.nginx_bind_decision
nginx_published_ports = edge.nginx_published_ports
render_iptables = edge.render_iptables

LAN = "192.168.1.0/24"
FOREIGN = {
    "in_interface": "eth0",
    "proto": "tcp",
    "ctstate": ["NEW", "DNAT"],
    "ctorigdstport": 443,
    "src": "203.0.113.8",
}
CONTAINER_EGRESS = {
    "in_interface": "br-ai",
    "proto": "tcp",
    "ctstate": ["NEW", "SNAT"],
    "ctorigdstport": 443,
    "src": "172.20.0.28",
}


def test_container_egress_does_not_jump_and_foreign_443_is_dropped():
    egress = classify(CONTAINER_EGRESS, LAN)
    assert egress == {"jumped": False, "verdict": None}
    foreign = classify(FOREIGN, LAN)
    assert foreign == {"jumped": True, "verdict": "DROP"}


def test_lan_loopback_and_tailnet_return_and_drop_policy():
    lan = dict(FOREIGN, src="192.168.1.20")
    assert classify(lan, LAN)["verdict"] == "RETURN"
    loopback = dict(FOREIGN, src="127.0.0.1")
    assert classify(loopback, LAN)["verdict"] == "RETURN"
    tailnet = dict(FOREIGN, in_interface="tailscale0", src="100.64.0.8")
    assert classify(tailnet, LAN)["verdict"] == "RETURN"
    assert classify(tailnet, LAN, "DROP")["verdict"] == "DROP"
    established = dict(FOREIGN, ctstate=["DNAT", "ESTABLISHED"])
    assert classify(established, LAN)["verdict"] == "RETURN"


def test_snat_to_443_is_not_a_published_port_jump():
    packet = dict(CONTAINER_EGRESS, ctorigdstport=443, ctstate=["NEW", "SNAT"])
    assert classify(packet, LAN)["jumped"] is False
    dnat_80 = dict(FOREIGN, ctorigdstport=80)
    assert classify(dnat_80, LAN)["jumped"] is True
    dnat_other = dict(FOREIGN, ctorigdstport=22)
    assert classify(dnat_other, LAN)["jumped"] is False


def test_rendered_rules_are_idempotent_and_leave_gluetun_alone():
    first = render_iptables(LAN)
    assert first == render_iptables(LAN)
    script = GLUETUN.read_text(encoding="utf-8")
    assert "DOCKER-USER -i tailscale0 -j ACCEPT" in script
    assert "DOCKER-USER -i tun0 -o tailscale0 -j ACCEPT" in script
    assert gluetun_conflicts(first) == []
    joined = "\n".join(first)
    assert "--ctstate DNAT --ctorigdstport 443 -j LF-EDGE" in joined
    assert "--ctorigdstport 443 -j LF-EDGE 2>/dev/null || true" in joined
    assert "-i tailscale0 -j ACCEPT" not in joined
    assert "-i tun0 -o tailscale0 -j ACCEPT" not in joined
    tun = {
        "in_interface": "tun0",
        "out_interface": "tailscale0",
        "ctstate": ["NEW"],
        "ctorigdstport": 443,
        "src": "100.64.0.1",
    }
    assert classify(tun, LAN)["jumped"] is False


def test_exit_node_playbook_keeps_nginx_on_all_interfaces():
    playbook = (ROOT / "docs" / "playbooks" / "lifeforge-exit-node.md").read_text(encoding="utf-8")
    decision = nginx_bind_decision(playbook)
    assert decision["apply_ports"] is False
    assert decision["bind"] == "0.0.0.0"
    ports = nginx_published_ports((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert ports == ["80:80", "443:443", "8443:8443"]
    narrowed = nginx_bind_decision("nginx may bind the LAN address only\n")
    assert narrowed["apply_ports"] is True
    assert narrowed["bind"] == ["${HOST_IP}", "127.0.0.1"]


def test_cli_dry_run_refuses_to_apply():
    script = ROOT / "tailscale" / "edge_firewall.py"
    dry = subprocess.run(
        [sys.executable, str(script), "--lan-cidr", LAN],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "does not call iptables" in dry.stdout
    assert "jumped=False" in dry.stdout
    assert "verdict=DROP" in dry.stdout
    applied = subprocess.run(
        [sys.executable, str(script), "--apply", "--lan-cidr", LAN],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert applied.returncode == 2
    assert "refuses to apply" in applied.stderr
    assert "iptables -I" not in applied.stdout
