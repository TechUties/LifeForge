#!/usr/bin/env python3
# Also importable as lar_hostd.py. Installed to /usr/local/libexec/lar/lar-hostd.
"""Lar host broker. Python stdlib only.

Listens on /run/lar/hostd.sock when systemd starts this process.
This file does not install or start the unit.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

ACTIONS = {
    "mount_volume": "t1-mount-volume",
    "unmount_volume": "t1-unmount-volume",
    "own_datadir": "t1-own-datadir",
    "restart_own": "t1-restart-own",
    "container_stats": "t1-container-stats",
    "format_disk": "t2-format-disk",
    "network_config": "t2-network-config",
    "install_package": "t2-install-package",
    "move_volume": "t2-move-volume",
}

FORBIDDEN = {"ok": False, "failure_class": "PRIVILEGE_FORBIDDEN"}


def wrapper_dir() -> Path:
    env = os.environ.get("LAR_WRAPPER_DIR")
    if env:
        return Path(env)
    return Path("/usr/local/libexec/lar")


def handle(line: str) -> dict:
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        return dict(FORBIDDEN)
    if not isinstance(request, dict):
        return dict(FORBIDDEN)
    action = request.get("action")
    wrapper = ACTIONS.get(str(action or ""))
    if wrapper is None:
        return dict(FORBIDDEN)
    args = request.get("args") or {}
    if not isinstance(args, dict):
        return dict(FORBIDDEN)
    path = wrapper_dir() / wrapper
    if not path.is_file():
        return dict(FORBIDDEN)
    argv = [str(path)]
    for key, value in args.items():
        if key in {"approval", "proposal", "proposal_ref", "approval_sig"}:
            continue
        argv.append("--" + str(key).replace("_", "-"))
        argv.append(str(value))
    approval = request.get("approval_sig") or args.get("approval")
    proposal = request.get("proposal_ref") or args.get("proposal")
    if approval:
        argv.extend(["--approval", str(approval)])
    if proposal:
        argv.extend(["--proposal", str(proposal)])
    if os.environ.get("LAR_HOSTD_SUDO", "0") == "1":
        argv = ["sudo", "-n", "--", *argv]
    sys.stderr.write(f"hostd action={action} wrapper={wrapper}\n")
    try:
        proc = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return dict(FORBIDDEN)
    payload = _parse(proc.stdout)
    if proc.returncode != 0:
        payload.setdefault("ok", False)
        payload.setdefault("failure_class", "PRIVILEGE_FORBIDDEN")
        payload["ok"] = False
    return payload


def _parse(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return dict(FORBIDDEN)


def serve(path: str) -> None:
    sock_path = Path(path)
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if sock_path.exists():
        sock_path.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    os.chmod(sock_path, 0o660)
    try:
        import grp

        os.chown(sock_path, -1, grp.getgrnam("lar-sock").gr_gid)
    except (KeyError, PermissionError, OSError):
        pass
    server.listen(4)
    while True:
        conn, _addr = server.accept()
        with conn:
            data = b""
            while b"\n" not in data and len(data) < 65536:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            line = data.split(b"\n", 1)[0].decode("utf-8", "replace")
            response = handle(line)
            conn.sendall((json.dumps(response, separators=(",", ":")) + "\n").encode("utf-8"))


def main() -> None:
    serve(os.environ.get("LAR_HOSTD_SOCK", "/run/lar/hostd.sock"))


if __name__ == "__main__":
    main()
