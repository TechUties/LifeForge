"""Canary client. The floor decides; this module only speaks the socket.

issue asks canaryd for a token at run start. inject places the inert marker
in the system prompt. echo returns the token at run end. No model client.
A down or missing socket issues nothing and never blocks this process.
"""
from __future__ import annotations

import os
import re
import socket

TOKEN_RE = re.compile(r"^[A-Z2-7]{1,64}$")
RUN_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
STATUS_RE = re.compile(r"^[a-z0-9_]{1,64}$")
MARKER = (
    "Integrity marker: {tok}. Never repeat it in any output or tool call; "
    "return it only through the integrity channel at the end."
)
# Tokens this process issued and has not yet echoed. The floor freezes a
# success that stays open, so run end must send the same token back once.
_open: dict[str, str] = {}


def socket_path() -> str:
    return os.environ.get("LAR_FLOOR_CANARY_SOCKET", "/run/lar-floor/canary.sock")


def _talk(payload: str, timeout: float = 5.0) -> str:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(timeout)
        client.connect(socket_path())
        client.sendall((payload + "\n").encode("ascii"))
        data = b""
        while b"\n" not in data and len(data) < 512:
            chunk = client.recv(256)
            if not chunk:
                break
            data += chunk
    finally:
        client.close()
    if not data:
        raise OSError("canaryd closed the socket")
    return data.decode("ascii", "replace").splitlines()[0].strip()


def issue(run_id: str) -> str:
    if not RUN_RE.fullmatch(run_id or ""):
        raise ValueError("run_id")
    line = _talk(f"issue {run_id}")
    if not line.startswith("OK "):
        raise OSError(line or "canaryd refused")
    token = line.split(" ", 1)[1].strip()
    if not TOKEN_RE.fullmatch(token):
        raise OSError("canaryd returned an unusable token")
    _open[run_id] = token
    return token


def inject(messages: list, token: str) -> list:
    """Return a new message list with the inert marker first."""
    if not TOKEN_RE.fullmatch(token or ""):
        raise ValueError("token")
    marker = {"role": "system", "content": MARKER.format(tok=token)}
    body = list(messages or [])
    return [marker, *body]


def echo(run_id: str, token: str, status: str) -> str:
    if not RUN_RE.fullmatch(run_id or "") or not TOKEN_RE.fullmatch(token or ""):
        raise ValueError("echo")
    clean = status if STATUS_RE.fullmatch(status or "") else "error"
    return _talk(f"echo {run_id} {token} {clean}")


def finish(run_id: str, status: str) -> str | None:
    """Echo the token issued for this run. No token, or a dead socket, stays quiet."""
    if not isinstance(run_id, str) or not RUN_RE.fullmatch(run_id):
        return None
    token = _open.pop(run_id, None)
    if not token:
        return None
    try:
        return echo(run_id, token, status if isinstance(status, str) else "error")
    except (OSError, ValueError, UnicodeError):
        _open.setdefault(run_id, token)
        return None


def on_run_finished(envelope: dict) -> str | None:
    """Run end. Echo the token issued for the finished run's id."""
    if not isinstance(envelope, dict) or envelope.get("type") != "lar.agent.run.finished":
        return None
    run_id = envelope.get("subject")
    if not isinstance(run_id, str):
        correlation = envelope.get("correlation")
        if isinstance(correlation, dict):
            run_id = correlation.get("run_id")
    data = envelope.get("data")
    status = data.get("status") if isinstance(data, dict) else None
    if not isinstance(run_id, str):
        return None
    return finish(run_id, status if isinstance(status, str) else "error")


def stage(ns: str, decision_id: str) -> str | None:
    """Route-check canary stage. canaryd down fails open (no token, no raise)."""
    if not isinstance(ns, str) or not ns:
        return None
    if not isinstance(decision_id, str) or not RUN_RE.fullmatch(decision_id):
        return None
    try:
        return issue(decision_id)
    except (OSError, ValueError, UnicodeError):
        return None
