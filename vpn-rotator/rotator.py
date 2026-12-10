#!/usr/bin/env python3
"""Provider VPN health monitor + WireGuard conf rotation for LifeForge.

Policy: failover_next_retry_previous_after_cooldown
- Probe Gluetun /v1/publicip/ip (or openvpn status)
- After N consecutive failures → rotate to next pool conf, rewrite gluetun.env, restart gluetun
- After cooldown, retry primary if still on a failover conf
- If the whole pool fails repeatedly → stop gluetun + reset iptables (anti-brick)

Never logs PrivateKey / PresharedKey.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Shared lib mounted at /app/vpn_conf_lib.py
sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import vpn_conf_lib as vlib  # noqa: E402

LOG_LEVEL = (os.environ.get("LOG_LEVEL") or "INFO").upper()
INTERVAL = int(os.environ.get("VPN_ROTATOR_INTERVAL") or "30")
FAIL_THRESHOLD = int(os.environ.get("VPN_ROTATOR_FAIL_THRESHOLD") or "3")
POOL_EXHAUST_ROUNDS = int(os.environ.get("VPN_ROTATOR_EXHAUST_ROUNDS") or "2")
# Gluetun firewall + WireGuard handshake often exceeds 3x30s. Counting those
# as failures SIGKILLs ip6tables cleanup and stacks duplicate DROP rules.
STARTUP_GRACE = int(os.environ.get("VPN_ROTATOR_STARTUP_GRACE") or "180")
# After the pool is exhausted, stay on ISP egress. Do not immediately rotate
# again — that was the restart loop that blackholed exit-node clients.
EXHAUST_COOLDOWN = int(os.environ.get("VPN_ROTATOR_EXHAUST_COOLDOWN") or "1800")
CONTROL_URL = (os.environ.get("VPN_CONTROL_URL") or "http://127.0.0.1:8000").rstrip("/")
NTFY_URL = (os.environ.get("NTFY_INTERNAL_URL") or "").rstrip("/")
NTFY_TOPIC = (os.environ.get("NTFY_DEFAULT_TOPIC") or "tu-personal").strip() or "tu-personal"
NTFY_TOKEN = (os.environ.get("NTFY_TOKEN") or "").strip()
DOCKER_SOCK = os.environ.get("DOCKER_SOCK") or "/var/run/docker.sock"
GLUETUN_IMAGE = os.environ.get("GLUETUN_IMAGE") or "qmcgaw/gluetun@sha256:2b42bfa046757145a5155acece417b65b4443c8033fb88661a8e9dcf7fda5a00"
ROOT = vlib.configs_root()


class _JsonFmt(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": record.levelname,
            "service": "vpn_rotator",
            "msg": vlib.redact_for_log(record.getMessage()),
        }
        for k in ("outcome", "active", "fail_count", "pool_size"):
            if hasattr(record, k):
                payload[k] = getattr(record, k)
        return json.dumps(payload, ensure_ascii=True)


_handler = logging.StreamHandler()
_handler.setFormatter(_JsonFmt())
logging.root.handlers.clear()
logging.root.addHandler(_handler)
logging.root.setLevel(LOG_LEVEL)
log = logging.getLogger("vpn_rotator")


def _parse_iso(ts: object) -> float:
    if not ts or not isinstance(ts, str):
        return 0.0
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _iso_from_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slog(level: str, msg: str, **fields):
    rec = logging.LogRecord("vpn_rotator", getattr(logging, level), __file__, 0, msg, (), None)
    for k, v in fields.items():
        setattr(rec, k, v)
    log.handle(rec)


def probe_healthy() -> bool:
    try:
        req = urllib.request.Request(f"{CONTROL_URL}/v1/publicip/ip", method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status != 200:
                return False
            body = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
            return bool(body.get("public_ip") or body.get("ip"))
    except Exception:
        pass
    try:
        req = urllib.request.Request(f"{CONTROL_URL}/v1/openvpn/status", method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
            st = (body.get("status") or "").lower()
            return st in ("running", "connected")
    except Exception:
        return False


def _docker_api(method: str, path: str, timeout: int = 30):
    import http.client
    import socket

    class UnixHTTPConnection(http.client.HTTPConnection):
        def __init__(self, sock_path):
            super().__init__("localhost")
            self.unix_path = sock_path

        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(self.unix_path)

    conn = UnixHTTPConnection(DOCKER_SOCK)
    conn.request(method, path)
    resp = conn.getresponse()
    body = resp.read()
    status = resp.status
    conn.close()
    return status, body


def fix_gluetun_tailscale() -> None:
    """Re-pin Tailscale CGNAT after Gluetun rewrites host iptables/ip rules."""
    import json

    try:
        # Prefer exec into running gluetun (host net + NET_ADMIN)
        # Keep in sync with scripts/fix-gluetun-tailscale.sh (critical subset).
        # Do NOT ACCEPT -i tailscale0 before ts-forward (skips MASQUERADE mark → blackhole).
        script = (
            "while ip rule del to 100.64.0.0/10 lookup 199 2>/dev/null; do :; done; "
            "ip route del 100.64.0.0/10 table 199 2>/dev/null || true; "
            "ip route replace 100.64.0.0/10 dev tailscale0 table 52 2>/dev/null || true; "
            "while ip rule del to 100.64.0.0/10 lookup 52 2>/dev/null; do :; done; "
            "ip rule add to 100.64.0.0/10 lookup 52 priority 90; "
            "iptables -C INPUT -i tailscale0 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i tailscale0 -j ACCEPT; "
            "iptables -C OUTPUT -o tailscale0 -j ACCEPT 2>/dev/null || iptables -I OUTPUT 1 -o tailscale0 -j ACCEPT; "
            "iptables -C OUTPUT -m mark --mark 0x80000/0xff0000 -j ACCEPT 2>/dev/null || "
            "iptables -I OUTPUT 1 -m mark --mark 0x80000/0xff0000 -j ACCEPT; "
            "LAN_IF=$(ip -4 route show default table 200 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i==\"dev\"){print $(i+1); exit}}'); "
            "LAN_IF=${LAN_IF:-$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i==\"dev\"){print $(i+1); exit}}')}; "
            "if [ -n \"$LAN_IF\" ]; then "
            "iptables -C OUTPUT -o \"$LAN_IF\" -p udp -j ACCEPT 2>/dev/null || iptables -I OUTPUT 1 -o \"$LAN_IF\" -p udp -j ACCEPT; "
            "iptables -C OUTPUT -o \"$LAN_IF\" -p tcp --dport 443 -j ACCEPT 2>/dev/null || iptables -I OUTPUT 1 -o \"$LAN_IF\" -p tcp --dport 443 -j ACCEPT; "
            "iptables -C OUTPUT -o \"$LAN_IF\" -p tcp --dport 80 -j ACCEPT 2>/dev/null || iptables -I OUTPUT 1 -o \"$LAN_IF\" -p tcp --dport 80 -j ACCEPT; "
            "iptables -C INPUT -i \"$LAN_IF\" -p udp -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i \"$LAN_IF\" -p udp -j ACCEPT; "
            "fi; "
            "if iptables -L ts-forward -n >/dev/null 2>&1; then "
            "while iptables -D FORWARD -j ts-forward 2>/dev/null; do :; done; "
            "iptables -I FORWARD 1 -j ts-forward; "
            "fi; "
            "iptables -C FORWARD -i tun0 -o tailscale0 -j ACCEPT 2>/dev/null || iptables -I FORWARD 2 -i tun0 -o tailscale0 -j ACCEPT; "
            "true"
        )
        payload = json.dumps(
            {
                "AttachStdout": True,
                "AttachStderr": True,
                "Cmd": ["sh", "-c", script],
            }
        ).encode()
        import http.client
        import socket

        class UnixHTTPConnection(http.client.HTTPConnection):
            def __init__(self, sock_path):
                super().__init__("localhost")
                self.unix_path = sock_path

            def connect(self):
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.connect(self.unix_path)

        conn = UnixHTTPConnection(DOCKER_SOCK)
        conn.putrequest("POST", "/containers/gluetun/exec")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(payload)))
        conn.endheaders()
        conn.send(payload)
        resp = conn.getresponse()
        body = resp.read()
        if resp.status not in (201, 200):
            conn.close()
            slog("WARN", "tailscale_fix_exec_create_failed", outcome="warn", status=resp.status)
            return
        exec_id = json.loads(body.decode()).get("Id")
        conn.close()
        start = json.dumps({"Detach": True, "Tty": False}).encode()
        conn = UnixHTTPConnection(DOCKER_SOCK)
        conn.putrequest("POST", f"/exec/{exec_id}/start")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(start)))
        conn.endheaders()
        conn.send(start)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        slog("INFO", "tailscale_cgnat_fix_applied", outcome="ok")
    except Exception as e:
        slog("WARN", "tailscale_cgnat_fix_failed", outcome="warn", error=type(e).__name__)


def docker_restart_gluetun() -> bool:
    """Restart gluetun via Docker Engine API over unix socket.

    t=30 lets Gluetun finish iptables/ip6tables cleanup. t=10 SIGKILLs that
    cleanup and leaves ip6tables policies DROP plus duplicate filter rules.
    Do not insert Tailscale rules here — Gluetun is still writing the
    kill-switch. Re-pin only after probe_healthy() (see main loop).
    """
    try:
        status, _ = _docker_api("POST", "/containers/gluetun/restart?t=30")
        return status in (204, 200, 304)
    except Exception as e:
        slog("ERROR", "gluetun_restart_failed", outcome="error", error=type(e).__name__)
        return False


def docker_stop_gluetun() -> None:
    import http.client
    import socket

    class UnixHTTPConnection(http.client.HTTPConnection):
        def __init__(self, path):
            super().__init__("localhost")
            self.unix_path = path

        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(self.unix_path)

    try:
        conn = UnixHTTPConnection(DOCKER_SOCK)
        conn.request("POST", "/containers/gluetun/stop?t=30")
        resp = conn.getresponse()
        resp.read()
        conn.close()
    except Exception:
        pass


def reset_iptables_recovery() -> None:
    """Anti-brick after pool exhaustion — align with lifeforge.sh stop-provider-vpn.

    Host-mode Gluetun can leave INPUT/OUTPUT policy DROP. Set policies to ACCEPT and
    re-hook Tailscale ts-* chains. Do NOT iptables -F INPUT/OUTPUT — that wipes
    ts-input hooks and drops the control-plane map (node shows offline).
    """
    import subprocess

    recover = (
        "iptables -P OUTPUT ACCEPT; "
        "iptables -P INPUT ACCEPT; "
        "iptables -P FORWARD ACCEPT; "
        "ip6tables -P OUTPUT ACCEPT 2>/dev/null || true; "
        "ip6tables -P INPUT ACCEPT 2>/dev/null || true; "
        "ip6tables -P FORWARD ACCEPT 2>/dev/null || true; "
        # Tunnel is down. Stacked Gluetun duplicates live in INPUT/OUTPUT only.
        # Never flush FORWARD, nat, or the ts-* chains themselves.
        "if ! ip link show tun0 >/dev/null 2>&1; then "
        "iptables -F INPUT; iptables -F OUTPUT; "
        "ip6tables -F INPUT 2>/dev/null || true; "
        "ip6tables -F OUTPUT 2>/dev/null || true; "
        "while ip rule show priority 101 2>/dev/null | grep -q 51820; do "
        "ip rule del priority 101 || break; "
        "done; "
        "while ip -6 rule show priority 101 2>/dev/null | grep -q 51820; do "
        "ip -6 rule del priority 101 || break; "
        "done; "
        "fi; "
        "if iptables -L ts-input -n >/dev/null 2>&1; then "
        "iptables -C INPUT -j ts-input 2>/dev/null || iptables -I INPUT 1 -j ts-input; "
        "fi; "
        "if iptables -L ts-forward -n >/dev/null 2>&1; then "
        "iptables -C FORWARD -j ts-forward 2>/dev/null || iptables -I FORWARD 1 -j ts-forward; "
        "fi; "
        "if iptables -t nat -L ts-postrouting -n >/dev/null 2>&1; then "
        "iptables -t nat -C POSTROUTING -j ts-postrouting 2>/dev/null || "
        "iptables -t nat -I POSTROUTING 1 -j ts-postrouting; "
        "fi; "
        "if ip6tables -L ts-input -n >/dev/null 2>&1; then "
        "ip6tables -C INPUT -j ts-input 2>/dev/null || ip6tables -I INPUT 1 -j ts-input; "
        "fi; "
        "if ip6tables -L ts-forward -n >/dev/null 2>&1; then "
        "while ip6tables -D FORWARD -j ts-forward 2>/dev/null; do :; done; "
        "ip6tables -I FORWARD 1 -j ts-forward; "
        "fi; "
        "if ip6tables -t nat -L ts-postrouting -n >/dev/null 2>&1; then "
        "ip6tables -t nat -C POSTROUTING -j ts-postrouting 2>/dev/null || "
        "ip6tables -t nat -I POSTROUTING 1 -j ts-postrouting; "
        "fi; "
        "true"
    )
    cmd = [
        "docker",
        "run",
        "--rm",
        "--privileged",
        "--network=host",
        "--entrypoint",
        "/bin/sh",
        GLUETUN_IMAGE,
        "-c",
        recover,
    ]
    try:
        subprocess.run(cmd, check=False, capture_output=True, timeout=60)
        slog("WARN", "iptables_recovery_ran", outcome="recovery")
        # CGNAT pin only helps while Gluetun (tun0) is still up.
        try:
            st, body = _docker_api("GET", "/containers/gluetun/json")
            if st == 200 and json.loads(body.decode()).get("State", {}).get("Running"):
                fix_gluetun_tailscale()
        except Exception:
            pass
    except Exception as e:
        slog("ERROR", "iptables_recovery_failed", outcome="error", error=type(e).__name__)


def ntfy(title: str, body: str, tags: str = "warning") -> None:
    if not NTFY_URL:
        return
    try:
        data = body.encode("utf-8")
        req = urllib.request.Request(
            f"{NTFY_URL}/{NTFY_TOPIC}",
            data=data,
            method="POST",
            headers={
                "Title": title,
                "Tags": tags,
                **({"Authorization": f"Bearer {NTFY_TOKEN}"} if NTFY_TOKEN else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read()
    except Exception:
        pass


def gluetun_within_startup_grace() -> bool:
    """True while Gluetun is running but still inside the boot window."""
    try:
        status, body = _docker_api("GET", "/containers/gluetun/json")
        if status != 200:
            return False
        state = json.loads(body.decode()).get("State") or {}
        if not state.get("Running"):
            return False
        started = _parse_iso(state.get("StartedAt"))
        if not started:
            return False
        return (time.time() - started) < STARTUP_GRACE
    except Exception:
        return False


def apply_exhaust_hold() -> float:
    """Stop counting failures and refuse restarts until EXHAUST_COOLDOWN."""
    reset_iptables_recovery()
    st = vlib.load_state(ROOT)
    until = time.time() + EXHAUST_COOLDOWN
    st["exhausted_recovery_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    st["exhaust_until"] = _iso_from_epoch(until)
    st["fail_count"] = 0
    vlib.save_state(st, ROOT)
    return until


def main():
    vlib.ensure_layout(ROOT)
    slog(
        "INFO",
        "vpn_rotator_start",
        outcome="start",
        interval=INTERVAL,
        fail_threshold=FAIL_THRESHOLD,
        pool_size=len(vlib.list_pool_names(ROOT)),
    )
    exhaust_streak = 0
    rotated_in_window = 0
    was_healthy = False
    exhaust_until = _parse_iso(vlib.load_state(ROOT).get("exhaust_until"))

    while True:
        try:
            names = vlib.list_pool_names(ROOT)
            if not names:
                time.sleep(INTERVAL)
                continue

            if time.time() < exhaust_until:
                slog("WARN", "vpn_exhaust_hold", outcome="hold", pool_size=len(names))
                time.sleep(INTERVAL)
                continue

            # After cooldown, prefer primary again
            retried = vlib.maybe_retry_previous(ROOT)
            if retried and retried.get("ok"):
                slog("INFO", "retry_primary", outcome="rotate", active=retried.get("to"))
                docker_restart_gluetun()
                was_healthy = False
                ntfy("VPN retry primary", f"Switched back to {retried.get('to')}", "arrows_counterclockwise")
                time.sleep(INTERVAL)
                continue

            if probe_healthy():
                if not was_healthy:
                    # Tunnel is up — safe to re-pin CGNAT / ts-forward.
                    fix_gluetun_tailscale()
                was_healthy = True
                vlib.mark_healthy(ROOT)
                st = vlib.load_state(ROOT)
                if st.get("exhaust_until"):
                    st["exhaust_until"] = None
                    vlib.save_state(st, ROOT)
                exhaust_until = 0
                exhaust_streak = 0
                rotated_in_window = 0
                time.sleep(INTERVAL)
                continue

            was_healthy = False
            if gluetun_within_startup_grace():
                slog("INFO", "vpn_startup_grace", outcome="wait", pool_size=len(names))
                time.sleep(INTERVAL)
                continue

            fails = vlib.mark_unhealthy(ROOT)
            st = vlib.load_state(ROOT)
            slog(
                "WARN",
                "vpn_unhealthy",
                outcome="fail",
                fail_count=fails,
                active=st.get("active"),
                pool_size=len(names),
            )

            if fails < FAIL_THRESHOLD:
                time.sleep(INTERVAL)
                continue

            if len(names) < 2:
                slog("WARN", "no_failover_target", outcome="stuck", pool_size=len(names))
                ntfy("VPN down", f"Tunnel unhealthy; only {len(names)} conf in pool", "warning")
                exhaust_streak += 1
                if exhaust_streak >= POOL_EXHAUST_ROUNDS:
                    docker_stop_gluetun()
                    exhaust_until = apply_exhaust_hold()
                    ntfy("VPN recovery", "Stopped Gluetun and reset iptables (anti-brick)", "sos")
                    exhaust_streak = 0
                    was_healthy = False
                time.sleep(INTERVAL)
                continue

            result = vlib.rotate_next(ROOT, reason="health_fail_threshold")
            if not result.get("ok"):
                slog("ERROR", "rotate_failed", outcome="error")
                time.sleep(INTERVAL)
                continue

            rotated_in_window += 1
            slog(
                "WARN",
                "vpn_failover",
                outcome="rotate",
                active=result.get("to"),
                from_conf=result.get("from"),
            )
            ntfy(
                "VPN failover",
                f"{result.get('from')} → {result.get('to')} (cooldown {result.get('cooldown_until')})",
                "arrows_counterclockwise",
            )
            if rotated_in_window >= len(names) * POOL_EXHAUST_ROUNDS:
                slog("ERROR", "pool_exhausted", outcome="recovery", pool_size=len(names))
                docker_stop_gluetun()
                exhaust_until = apply_exhaust_hold()
                ntfy("VPN pool exhausted", "Stopped Gluetun + iptables reset; fix configs", "sos")
                rotated_in_window = 0
                exhaust_streak = 0
                was_healthy = False
                time.sleep(INTERVAL)
                continue

            docker_restart_gluetun()
            was_healthy = False

        except Exception as e:
            slog("ERROR", "rotator_loop_error", outcome="error", error=type(e).__name__)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
