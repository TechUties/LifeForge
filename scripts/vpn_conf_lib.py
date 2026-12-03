#!/usr/bin/env python3
"""WireGuard .conf parse / storage helpers for LifeForge provider VPN.

Never log or return PrivateKey / PresharedKey values.
Gluetun consumes derived env via vpn/configs/gluetun.env (gitignored).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.conf$")
SENSITIVE_KEYS = frozenset({"privatekey", "presharedkey"})
STATE_FILE = "state.json"
GLUETUN_ENV_FILE = "gluetun.env"
POOL_DIR = "pool"
ACTIVE_DIR = "active"
PRIMARY_MARKER = "primary"

DEFAULT_STATE = {
    "primary": None,
    "active": None,
    "last_failover_at": None,
    "last_healthy_at": None,
    "fail_count": 0,
    "cooldown_until": None,
    "cooldown_seconds": 600,
    "rotation_policy": "failover_next_retry_previous_after_cooldown",
    "pool_order": [],
    "exhausted_recovery_at": None,
    # ISO UTC. While in the future, rotator must not restart Gluetun.
    "exhaust_until": None,
}


def configs_root(explicit: Optional[str] = None) -> Path:
    if explicit:
        return Path(explicit)
    env = (os.environ.get("VPN_CONFIGS_DIR") or "").strip()
    if env:
        return Path(env)
    # scripts/ → repo root / vpn/configs
    here = Path(__file__).resolve().parent
    return here.parent / "vpn" / "configs"


def ensure_layout(root: Optional[Path] = None) -> Path:
    root = Path(root) if root else configs_root()
    (root / POOL_DIR).mkdir(parents=True, exist_ok=True)
    (root / ACTIVE_DIR).mkdir(parents=True, exist_ok=True)
    state_path = root / STATE_FILE
    if not state_path.is_file():
        _write_state_file(state_path, DEFAULT_STATE.copy())
    return root


def _write_state_file(path: Path, state: Dict[str, Any]) -> None:
    payload = {**DEFAULT_STATE, **state}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sanitize_filename(name: str) -> str:
    base = Path(name or "").name.strip()
    if not SAFE_NAME_RE.match(base):
        raise ValueError("invalid filename: use alphanumeric .conf (e.g. proton-ch.conf)")
    return base


def parse_wireguard_conf(text: str) -> Dict[str, Any]:
    """Parse a standard WireGuard / Proton .conf into interface + peer fields."""
    if not text or not text.strip():
        raise ValueError("empty config")
    section = None
    interface: Dict[str, str] = {}
    peer: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key_l = key.strip().lower()
        val = val.strip()
        if section == "interface":
            interface[key_l] = val
        elif section == "peer":
            peer[key_l] = val
    if not interface.get("privatekey"):
        raise ValueError("missing Interface PrivateKey")
    if not peer.get("publickey"):
        raise ValueError("missing Peer PublicKey")
    address = interface.get("address") or ""
    endpoint = peer.get("endpoint") or ""
    endpoint_ip, endpoint_port = _split_endpoint(endpoint)
    return {
        "interface": interface,
        "peer": peer,
        "address": address,
        "dns": interface.get("dns") or "",
        "public_key": peer.get("publickey") or "",
        "endpoint": endpoint,
        "endpoint_ip": endpoint_ip,
        "endpoint_port": endpoint_port,
        "allowed_ips": peer.get("allowedips") or "",
    }


def _split_endpoint(endpoint: str) -> Tuple[str, str]:
    endpoint = (endpoint or "").strip()
    if not endpoint:
        return "", ""
    # [ipv6]:port
    if endpoint.startswith("["):
        m = re.match(r"^\[([^\]]+)\]:(\d+)$", endpoint)
        if m:
            return m.group(1), m.group(2)
        return endpoint, ""
    if endpoint.count(":") == 1:
        host, port = endpoint.rsplit(":", 1)
        if port.isdigit():
            return host, port
    return endpoint, ""


def conf_to_gluetun_env(parsed: Dict[str, Any]) -> Dict[str, str]:
    iface = parsed.get("interface") or {}
    env = {
        "WIREGUARD_PRIVATE_KEY": iface.get("privatekey") or "",
        "WIREGUARD_ADDRESSES": (parsed.get("address") or "").split(",")[0].strip(),
        "WIREGUARD_PUBLIC_KEY": parsed.get("public_key") or "",
    }
    if parsed.get("endpoint_ip"):
        env["WIREGUARD_ENDPOINT_IP"] = parsed["endpoint_ip"]
    if parsed.get("endpoint_port"):
        env["WIREGUARD_ENDPOINT_PORT"] = str(parsed["endpoint_port"])
    return env


def public_summary(name: str, parsed: Optional[Dict[str, Any]] = None, *, active: bool = False, primary: bool = False) -> Dict[str, Any]:
    """Safe metadata for APIs/UI — never includes private keys."""
    out: Dict[str, Any] = {
        "name": name,
        "active": active,
        "primary": primary,
        "valid": parsed is not None,
    }
    if not parsed:
        out["error"] = "unreadable or invalid"
        return out
    pk = parsed.get("public_key") or ""
    out.update(
        {
            "address": parsed.get("address") or None,
            "endpoint": parsed.get("endpoint") or None,
            "dns": parsed.get("dns") or None,
            "public_key_hint": (pk[:6] + "…" + pk[-4:]) if len(pk) > 12 else ("set" if pk else None),
            "has_private_key": bool((parsed.get("interface") or {}).get("privatekey")),
        }
    )
    return out


def load_state(root: Optional[Path] = None) -> Dict[str, Any]:
    root = ensure_layout(root)
    path = root / STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad state")
    except Exception:
        data = DEFAULT_STATE.copy()
    merged = DEFAULT_STATE.copy()
    merged.update({k: v for k, v in data.items() if k in DEFAULT_STATE or k in data})
    for k, v in DEFAULT_STATE.items():
        if k not in merged:
            merged[k] = v
    return merged


def save_state(state: Dict[str, Any], root: Optional[Path] = None) -> None:
    root = Path(root) if root else configs_root()
    (root / POOL_DIR).mkdir(parents=True, exist_ok=True)
    (root / ACTIVE_DIR).mkdir(parents=True, exist_ok=True)
    _write_state_file(root / STATE_FILE, state)


def list_pool_names(root: Optional[Path] = None) -> List[str]:
    root = ensure_layout(root)
    names = sorted(p.name for p in (root / POOL_DIR).glob("*.conf") if p.is_file())
    state = load_state(root)
    order = [n for n in (state.get("pool_order") or []) if n in names]
    rest = [n for n in names if n not in order]
    return order + rest


def read_conf_file(root: Path, name: str) -> Dict[str, Any]:
    name = sanitize_filename(name)
    path = root / POOL_DIR / name
    if not path.is_file():
        raise FileNotFoundError(name)
    return parse_wireguard_conf(path.read_text(encoding="utf-8", errors="replace"))


def store_conf(text: str, filename: str, root: Optional[Path] = None, *, make_primary: bool = False) -> Dict[str, Any]:
    root = ensure_layout(root)
    name = sanitize_filename(filename)
    parsed = parse_wireguard_conf(text)
    dest = root / POOL_DIR / name
    dest.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    os.chmod(dest, 0o600)
    state = load_state(root)
    order = list(state.get("pool_order") or [])
    if name not in order:
        order.append(name)
    state["pool_order"] = order
    if make_primary or not state.get("primary") or not state.get("active"):
        state["primary"] = name
        _activate_locked(root, state, name, restart_hint=False)
    else:
        save_state(state, root)
    return public_summary(name, parsed, active=state.get("active") == name, primary=state.get("primary") == name)


def delete_conf(name: str, root: Optional[Path] = None) -> Dict[str, Any]:
    root = ensure_layout(root)
    name = sanitize_filename(name)
    path = root / POOL_DIR / name
    if not path.is_file():
        raise FileNotFoundError(name)
    path.unlink()
    state = load_state(root)
    order = [n for n in (state.get("pool_order") or []) if n != name]
    state["pool_order"] = order
    remaining = list_pool_names(root)
    if state.get("active") == name:
        state["active"] = None
        _clear_active_dir(root)
        if remaining:
            _activate_locked(root, state, remaining[0], restart_hint=False)
            state = load_state(root)
        else:
            _write_gluetun_env_file(root, {})
            save_state(state, root)
    elif state.get("primary") == name:
        state["primary"] = remaining[0] if remaining else None
        save_state(state, root)
    else:
        save_state(state, root)
    return {"ok": True, "deleted": name, "active": state.get("active"), "primary": state.get("primary")}


def _clear_active_dir(root: Path) -> None:
    active = root / ACTIVE_DIR
    for p in active.glob("*"):
        if p.is_file() or p.is_symlink():
            p.unlink(missing_ok=True)


def _activate_locked(root: Path, state: Dict[str, Any], name: str, *, restart_hint: bool) -> None:
    name = sanitize_filename(name)
    parsed = read_conf_file(root, name)
    env = conf_to_gluetun_env(parsed)
    _write_gluetun_env_file(root, env)
    _clear_active_dir(root)
    src = root / POOL_DIR / name
    dest = root / ACTIVE_DIR / name
    try:
        dest.symlink_to(Path("..") / POOL_DIR / name)
    except OSError:
        shutil.copy2(src, dest)
        os.chmod(dest, 0o600)
    state["active"] = name
    if not state.get("primary"):
        state["primary"] = name
    state["fail_count"] = 0
    save_state(state, root)
    # marker for humans
    (root / ACTIVE_DIR / PRIMARY_MARKER).write_text(
        f"active={name}\nprimary={state.get('primary')}\nupdated={_utc_now()}\n",
        encoding="utf-8",
    )


def activate_conf(name: str, root: Optional[Path] = None, *, as_primary: bool = True) -> Dict[str, Any]:
    root = ensure_layout(root)
    name = sanitize_filename(name)
    if not (root / POOL_DIR / name).is_file():
        raise FileNotFoundError(name)
    state = load_state(root)
    if as_primary:
        state["primary"] = name
    _activate_locked(root, state, name, restart_hint=True)
    state = load_state(root)
    parsed = read_conf_file(root, name)
    return public_summary(name, parsed, active=True, primary=state.get("primary") == name)


def _write_gluetun_env_file(root: Path, env: Dict[str, str]) -> None:
    path = root / GLUETUN_ENV_FILE
    lines = [
        "# Generated by LifeForge — do not commit. Contains WireGuard secrets.",
        f"# updated={_utc_now()}",
    ]
    for k in (
        "WIREGUARD_PRIVATE_KEY",
        "WIREGUARD_ADDRESSES",
        "WIREGUARD_PUBLIC_KEY",
        "WIREGUARD_ENDPOINT_IP",
        "WIREGUARD_ENDPOINT_PORT",
    ):
        v = (env.get(k) or "").strip()
        if v:
            # Values must not contain newlines; keys are fixed.
            if "\n" in v or "\r" in v:
                raise ValueError(f"invalid value for {k}")
            lines.append(f"{k}={v}")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_gluetun_env_from_dotenv(dotenv_path: Path, root: Optional[Path] = None) -> bool:
    """Fallback: copy WIREGUARD_* from project .env into gluetun.env when no conf active."""
    root = ensure_layout(root)
    if not dotenv_path.is_file():
        return False
    vals: Dict[str, str] = {}
    for line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k.startswith("WIREGUARD_"):
            vals[k] = v.strip().strip('"').strip("'")
    if not vals.get("WIREGUARD_PRIVATE_KEY"):
        return False
    _write_gluetun_env_file(root, vals)
    return True


def sync_gluetun_env(root: Optional[Path] = None, dotenv_path: Optional[Path] = None) -> Dict[str, Any]:
    """Ensure gluetun.env matches active uploaded conf, else .env fallback."""
    root = ensure_layout(root)
    state = load_state(root)
    active = state.get("active")
    if active and (root / POOL_DIR / active).is_file():
        parsed = read_conf_file(root, active)
        _write_gluetun_env_file(root, conf_to_gluetun_env(parsed))
        return {"source": "uploaded_conf", "active": active}
    # Prefer any pool file if active missing
    names = list_pool_names(root)
    if names:
        activate_conf(names[0], root, as_primary=not state.get("primary"))
        return {"source": "uploaded_conf", "active": names[0]}
    if dotenv_path and write_gluetun_env_from_dotenv(dotenv_path, root):
        return {"source": "dotenv", "active": None}
    return {"source": None, "active": None}


def has_wireguard_credentials(root: Optional[Path] = None, dotenv_path: Optional[Path] = None) -> bool:
    root = ensure_layout(root)
    if list_pool_names(root):
        return True
    env_path = root / GLUETUN_ENV_FILE
    if env_path.is_file():
        text = env_path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^WIREGUARD_PRIVATE_KEY=\S+", text, re.M):
            return True
    if dotenv_path and dotenv_path.is_file():
        text = dotenv_path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^WIREGUARD_PRIVATE_KEY=\S+", text, re.M):
            return True
    return False


def rotate_next(root: Optional[Path] = None, *, reason: str = "health_fail") -> Dict[str, Any]:
    """Failover to next conf in pool; mark cooldown on previous. Returns public summary."""
    root = ensure_layout(root)
    state = load_state(root)
    names = list_pool_names(root)
    if len(names) < 2:
        return {"ok": False, "error": "need at least 2 configs in pool", "pool_size": len(names)}
    current = state.get("active") or names[0]
    try:
        idx = names.index(current)
    except ValueError:
        idx = 0
    nxt = names[(idx + 1) % len(names)]
    cooldown = int(state.get("cooldown_seconds") or 600)
    until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=cooldown)
    state["last_failover_at"] = _utc_now()
    state["cooldown_until"] = until.isoformat()
    state["fail_count"] = 0
    state["last_rotate_reason"] = reason
    state["previous"] = current
    save_state(state, root)
    summary = activate_conf(nxt, root, as_primary=False)
    return {
        "ok": True,
        "from": current,
        "to": nxt,
        "cooldown_until": until.isoformat(),
        "reason": reason,
        "active": summary,
    }


def maybe_retry_previous(root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """If cooldown elapsed and active != primary, switch back to primary (or previous)."""
    root = ensure_layout(root)
    state = load_state(root)
    primary = state.get("primary")
    active = state.get("active")
    cooldown_until = state.get("cooldown_until")
    if not primary or not active or primary == active:
        return None
    if not (root / POOL_DIR / primary).is_file():
        return None
    if cooldown_until:
        try:
            until = datetime.datetime.fromisoformat(cooldown_until.replace("Z", "+00:00"))
            if datetime.datetime.now(datetime.timezone.utc) < until:
                return None
        except ValueError:
            pass
    summary = activate_conf(primary, root, as_primary=True)
    state = load_state(root)
    state["cooldown_until"] = None
    state["last_rotate_reason"] = "retry_primary_after_cooldown"
    save_state(state, root)
    return {"ok": True, "to": primary, "reason": "retry_primary_after_cooldown", "active": summary}


def status_public(root: Optional[Path] = None) -> Dict[str, Any]:
    root = ensure_layout(root)
    state = load_state(root)
    names = list_pool_names(root)
    configs = []
    for n in names:
        try:
            parsed = read_conf_file(root, n)
        except Exception:
            parsed = None
        configs.append(
            public_summary(
                n,
                parsed,
                active=state.get("active") == n,
                primary=state.get("primary") == n,
            )
        )
    return {
        "active": state.get("active"),
        "primary": state.get("primary"),
        "pool_size": len(names),
        "configs": configs,
        "last_failover_at": state.get("last_failover_at"),
        "last_healthy_at": state.get("last_healthy_at"),
        "fail_count": state.get("fail_count") or 0,
        "cooldown_until": state.get("cooldown_until"),
        "rotation_policy": state.get("rotation_policy") or DEFAULT_STATE["rotation_policy"],
        "gluetun_env_present": (root / GLUETUN_ENV_FILE).is_file(),
        "credentials_from_files": bool(names),
    }


def mark_healthy(root: Optional[Path] = None) -> None:
    root = ensure_layout(root)
    state = load_state(root)
    state["fail_count"] = 0
    state["last_healthy_at"] = _utc_now()
    save_state(state, root)


def mark_unhealthy(root: Optional[Path] = None) -> int:
    root = ensure_layout(root)
    state = load_state(root)
    state["fail_count"] = int(state.get("fail_count") or 0) + 1
    save_state(state, root)
    return int(state["fail_count"])


def redact_for_log(msg: str) -> str:
    """Strip likely key material from log strings."""
    msg = re.sub(r"(PrivateKey\s*=\s*)\S+", r"\1[REDACTED]", msg, flags=re.I)
    msg = re.sub(r"(PresharedKey\s*=\s*)\S+", r"\1[REDACTED]", msg, flags=re.I)
    msg = re.sub(r"(WIREGUARD_PRIVATE_KEY=)\S+", r"\1[REDACTED]", msg, flags=re.I)
    return msg


if __name__ == "__main__":
    import argparse
    import sys

    p = argparse.ArgumentParser(description="LifeForge VPN conf helpers")
    p.add_argument("--root", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sync_p = sub.add_parser("sync-env")
    sync_p.add_argument("--dotenv", default=None)
    act = sub.add_parser("activate")
    act.add_argument("name")
    rot = sub.add_parser("rotate")
    args = p.parse_args()
    root = configs_root(args.root)
    ensure_layout(root)
    if args.cmd == "status":
        print(json.dumps(status_public(root), indent=2))
    elif args.cmd == "sync-env":
        dotenv = Path(args.dotenv) if args.dotenv else root.parent.parent / ".env"
        print(json.dumps(sync_gluetun_env(root, dotenv)))
    elif args.cmd == "activate":
        print(json.dumps(activate_conf(args.name, root)))
    elif args.cmd == "rotate":
        print(json.dumps(rotate_next(root)))
    else:
        sys.exit(2)
