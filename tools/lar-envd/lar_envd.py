#!/usr/bin/env python3
"""Optional device helper for environment signals.

Installing this on a laptop is a human step. Do not install or run it on the
LifeForge host. The owner copies this file to the device, sets LAR_ENV_URL to
the tailnet HTTPS URL of /lar/v1/env/signal, and sets LAR_IDENTITY to an
X-Lar-Identity token for that namespace (LAR_NS).

The helper reads the DHCP lease file and the current SSID, then POSTs those
values to Lar over the tailnet. It does not browse, scan, or mount anything
on the local network.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def _tailnet_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host:
        raise SystemExit("LAR_ENV_URL must be an https tailnet name")
    if all(part.isdigit() for part in host.split(".")):
        raise SystemExit("LAR_ENV_URL must be an https tailnet name")
    return url


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_ssid() -> str:
    forced = os.environ.get("LAR_SSID", "").strip()
    if forced:
        return forced
    try:
        completed = subprocess.run(
            ["iwgetid", "-r"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (completed.stdout or "").strip()


def read_dhcp_domain() -> str:
    forced = os.environ.get("LAR_DHCP_DOMAIN", "").strip()
    if forced:
        return forced
    candidates = []
    configured = os.environ.get("LAR_DHCP_LEASE", "").strip()
    if configured:
        candidates.append(Path(configured))
    candidates.extend(
        [
            Path("/var/lib/dhcp/dhclient.leases"),
            Path("/var/lib/dhcp/dhclient6.leases"),
            Path("/run/systemd/netif/leases"),
        ]
    )
    for path in candidates:
        if path.is_dir():
            files = sorted(path.glob("*"))
        else:
            files = [path]
        for lease in files:
            text = _read_text(lease)
            for line in text.splitlines():
                lowered = line.strip().lower()
                if "domain-name" in lowered and "domain-name-servers" not in lowered:
                    parts = line.replace(";", " ").split()
                    if len(parts) >= 2:
                        return parts[-1].strip('"')
    return ""


def _post(url: str, payload: dict[str, str], token: str, namespace: str) -> None:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("X-Lar-Identity", token)
    request.add_header("X-Lar-NS", namespace)
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read()


def main() -> None:
    url = _tailnet_url(os.environ.get("LAR_ENV_URL", "").strip())
    token = os.environ.get("LAR_IDENTITY", "").strip()
    namespace = os.environ.get("LAR_NS", "").strip()
    device = os.environ.get("LAR_DEVICE_ID", "lar-envd").strip() or "lar-envd"
    if not token or not namespace:
        raise SystemExit("LAR_IDENTITY and LAR_NS are required")
    observed = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ssid = read_ssid()
    domain = read_dhcp_domain()
    if ssid:
        _post(url, {"device_id": device, "kind": "ssid", "value": ssid, "observed_at": observed}, token, namespace)
    if domain:
        _post(url, {"device_id": device, "kind": "dhcp", "value": domain, "observed_at": observed}, token, namespace)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.URLError as exc:
        raise SystemExit(f"tailnet post failed: {exc.reason}") from exc
