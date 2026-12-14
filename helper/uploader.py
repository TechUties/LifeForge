from flask import Flask, g, has_request_context, request, jsonify
import logging
import os
import json
import datetime
import re
import socket
import subprocess
import ipaddress
import hashlib
import hmac
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
import requests_unixsocket

app = Flask(__name__)
DOCKER_SOCK = '/var/run/docker.sock'
CONTROL_TOKEN = os.environ.get('CONTROL_TOKEN', '')
ALLOWLIST_FILE = os.environ.get("ALLOWLIST_FILE", "/nginx-dynamic/control_allowlist.conf")
PUBLISHED_APPS_CONF = os.environ.get("PUBLISHED_APPS_CONF", "/nginx-dynamic/published-apps.conf")
PUBLISHED_APPS_STATE = os.environ.get("PUBLISHED_APPS_STATE", "/nginx-dynamic/published-apps.json")
PUBLISH_MAX_APPS = 32
DOCKER_SUBNET = os.environ.get("DOCKER_SUBNET", "172.20.0.0/16")
# Optional: host-level checks (ufw/auth.log/cert parsing). Off by default because this
# service typically runs in a container without host access.
ENABLE_HOST_CHECKS = os.environ.get("ENABLE_HOST_CHECKS", "") == "1"

VIKUNJA_INTERNAL_URL = (os.environ.get("VIKUNJA_INTERNAL_URL") or "http://vikunja:3456").rstrip("/")
VIKUNJA_USERNAME = (os.environ.get("VIKUNJA_USERNAME") or "").strip()
VIKUNJA_PASSWORD = (os.environ.get("VIKUNJA_PASSWORD") or "").strip()
VIKUNJA_TOKEN = (os.environ.get("VIKUNJA_TOKEN") or "").strip()
NTFY_INTERNAL_URL = (os.environ.get("NTFY_INTERNAL_URL") or "http://ntfy:80").rstrip("/")
NTFY_DEFAULT_TOPIC = (os.environ.get("NTFY_DEFAULT_TOPIC") or "tu-personal").strip() or "tu-personal"
PERSONAL_INBOX_FILE = (os.environ.get("PERSONAL_INBOX_FILE") or "/tmp/lifeforge-personal-inbox.json").strip()
NTFY_TOKEN = (os.environ.get("NTFY_TOKEN") or "").strip()
NTFY_USER = (os.environ.get("NTFY_USER") or "tu").strip()
NTFY_PASSWORD = (os.environ.get("NTFY_PASSWORD") or "").strip()
LITELLM_BASE_URL = (os.environ.get("LITELLM_BASE_URL") or "http://litellm:4000").rstrip("/")
LITELLM_API_KEY = (os.environ.get("LITELLM_API_KEY") or os.environ.get("LITELLM_MASTER_KEY") or "").strip()
LIFEFORGE_CHAT_MODEL = (os.environ.get("LIFEFORGE_CHAT_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"
# Transcription uses the same LiteLLM gateway and key as Ask. Chat replies stay on LIFEFORGE_CHAT_MODEL.
VOICE_TRANSCRIBE_MODEL = (os.environ.get("VOICE_TRANSCRIBE_MODEL") or "whisper-1").strip() or "whisper-1"
VOICE_TRANSCRIBE_URL = (
    os.environ.get("VOICE_TRANSCRIBE_URL") or f"{LITELLM_BASE_URL}/v1/audio/transcriptions"
).strip()
VOICE_MAX_BYTES = 4 * 1024 * 1024
_CHAT_SYSTEM = (
    "You are the assistant on this person's LifeForge home. "
    "Answer directly and briefly, in plain sentences, without markdown. "
    "When they ask about their day, overdue or due tasks, or files in the vault, "
    "call a tool before you answer. Then say what you found or did, using the task titles "
    "or file names the tool returned. Do not invent tasks or files. "
    "Mark a task done only when they ask you to complete one. "
    "If a tool returns an error, say that plainly. "
    "Never repeat API keys, tokens, or passwords."
)
_ASK_MAX_ROUNDS = 3
_CHAT_SLOT = threading.BoundedSemaphore(2)
LOG_LEVEL = (os.environ.get("LOG_LEVEL") or "INFO").upper()
TAILSCALE_SOCK = (os.environ.get("TAILSCALE_SOCK") or "/var/run/tailscale/tailscaled.sock").strip()
TAILSCALE_STATUS_CACHE = (os.environ.get("TAILSCALE_STATUS_CACHE") or "/tmp/lifeforge-tailscale-status.json").strip()
PROVIDER_VPN_STATUS_CACHE = (os.environ.get("PROVIDER_VPN_STATUS_CACHE") or "/tmp/lifeforge-provider-vpn.json").strip()
_tailscale_status_mem = {"at": 0.0, "data": None}
VPN_CONTROL_URL = (os.environ.get("VPN_CONTROL_URL") or "http://host.docker.internal:8000").rstrip("/")
VPN_CONFIGS_DIR = (os.environ.get("VPN_CONFIGS_DIR") or "/vpn-configs").strip()

try:
    import vpn_conf_lib as _vpn_conf
except ImportError:
    _vpn_conf = None


def _vpn_configs_root():
    if _vpn_conf:
        return _vpn_conf.ensure_layout(Path(VPN_CONFIGS_DIR))
    return Path(VPN_CONFIGS_DIR)


def _refresh_tailscale_status_cache():
    """Best-effort host Tailscale status → shared /tmp cache (sock mount often goes stale)."""
    cache = Path(TAILSCALE_STATUS_CACHE)
    try:
        proc = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network=host",
                "-v",
                "/var/run/tailscale:/var/run/tailscale:ro",
                "-v",
                "/usr/bin/tailscale:/usr/bin/tailscale:ro",
                "alpine:3.20",
                "tailscale",
                "status",
                "--json",
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        data = json.loads(proc.stdout.decode("utf-8"))
        # Persist when possible; always return live data even if /tmp perms block write.
        try:
            tmp = cache.with_name(cache.name + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(cache)
        except Exception:
            try:
                alt = cache.with_name(cache.stem + ".helper.json")
                alt.write_text(json.dumps(data), encoding="utf-8")
            except Exception:
                pass
        return data
    except Exception:
        return None


def _tailscale_status_json():
    """Best-effort Tailscale status: unix socket localapi, then /tmp cache file."""
    sock = TAILSCALE_SOCK
    if sock and Path(sock).exists():
        try:
            sess = requests_unixsocket.Session()
            url = "http+unix://" + requests.utils.quote(sock, safe="") + "/localapi/v0/status"
            r = sess.get(url, timeout=2)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    cache = Path(TAILSCALE_STATUS_CACHE)
    helper_cache = cache.with_name(cache.stem + ".helper.json")
    data = None
    age = None
    for path in (helper_cache, cache):
        if not path.is_file():
            continue
        try:
            path_age = time.time() - path.stat().st_mtime
        except Exception:
            continue
        try:
            path_data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data is None or age is None or path_age < age:
            data, age = path_data, path_age
    mem_age = time.time() - float(_tailscale_status_mem.get("at") or 0)
    if _tailscale_status_mem.get("data") is not None and (age is None or mem_age < (age or 1e9)):
        if data is None or mem_age <= 120:
            data = _tailscale_status_mem["data"]
            age = mem_age
    # Shared /tmp cache is only rewritten by enable-exit-node; after admin approves
    # 0.0.0.0/0, AllowedIPs go stale and exit_node_approved stays false. Refresh at
    # most every ~2 minutes (localapi sock bind often empty after Tailscale restart).
    if data is None or age is None or age > 120:
        if mem_age <= 120 and _tailscale_status_mem.get("data") is not None:
            return _tailscale_status_mem["data"]
        refreshed = _refresh_tailscale_status_cache()
        if refreshed is not None:
            _tailscale_status_mem["at"] = time.time()
            _tailscale_status_mem["data"] = refreshed
            return refreshed
    return data


def _provider_credentials_configured():
    """True if uploaded WireGuard conf pool or .env credentials exist. No secrets returned."""
    if _vpn_conf:
        try:
            dotenv = Path("/docker-project/.env")
            if _vpn_conf.has_wireguard_credentials(_vpn_configs_root(), dotenv if dotenv.is_file() else None):
                return True
        except Exception:
            pass
    env_path = Path("/docker-project/.env")
    if not env_path.is_file():
        env_path = Path("/app/../.env")
    if not env_path.is_file():
        # Uploaded files alone still count
        if _vpn_conf:
            try:
                return bool(_vpn_conf.list_pool_names(_vpn_configs_root()))
            except Exception:
                return None
        return None
    vals = {}
    try:
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            vals[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        return None
    vpn_type = (vals.get("VPN_TYPE") or "wireguard").lower()
    if vpn_type == "openvpn":
        return bool(vals.get("VPN_USER") and vals.get("VPN_PASSWORD"))
    if vals.get("WIREGUARD_PRIVATE_KEY"):
        return True
    if _vpn_conf:
        try:
            return bool(_vpn_conf.list_pool_names(_vpn_configs_root()))
        except Exception:
            return False
    return False


def _vpn_rotation_public():
    """Safe rotation/upload status for /status/full and UI."""
    if not _vpn_conf:
        return {
            "active": None,
            "primary": None,
            "pool_size": 0,
            "healthy": None,
            "last_failover_at": None,
            "rotation_policy": "failover_next_retry_previous_after_cooldown",
            "credentials_from_files": False,
        }
    try:
        st = _vpn_conf.status_public(_vpn_configs_root())
        # healthy inferred from provider probe separately; leave None here
        return {
            "active": st.get("active"),
            "primary": st.get("primary"),
            "pool_size": st.get("pool_size") or 0,
            "last_failover_at": st.get("last_failover_at"),
            "last_healthy_at": st.get("last_healthy_at"),
            "fail_count": st.get("fail_count") or 0,
            "cooldown_until": st.get("cooldown_until"),
            "rotation_policy": st.get("rotation_policy"),
            "credentials_from_files": bool(st.get("credentials_from_files")),
            "configs": [
                {
                    "name": c.get("name"),
                    "active": c.get("active"),
                    "primary": c.get("primary"),
                    "endpoint": c.get("endpoint"),
                    "address": c.get("address"),
                    "public_key_hint": c.get("public_key_hint"),
                    "valid": c.get("valid"),
                }
                for c in (st.get("configs") or [])
            ],
        }
    except Exception:
        return {
            "active": None,
            "primary": None,
            "pool_size": 0,
            "last_failover_at": None,
            "rotation_policy": "failover_next_retry_previous_after_cooldown",
            "credentials_from_files": False,
        }


def _provider_vpn_payload():
    """Provider VPN (Gluetun/Proton) status — live probe preferred, then cache. No secrets."""
    out = {
        "provider_up": False,
        "gluetun_running": False,
        "status": "unknown",
        "public_ip": None,
        "interface": None,
        "error": None,
        "credentials_configured": None,
        "egress_mode": "host",
    }
    creds = _provider_credentials_configured()
    if creds is not None:
        out["credentials_configured"] = creds

    # Live probe Gluetun HTTP control (host network → host.docker.internal:8000)
    try:
        r = requests.get(f"{VPN_CONTROL_URL}/v1/publicip/ip", timeout=2)
        if r.status_code == 200:
            body = r.json() if r.content else {}
            out["provider_up"] = True
            out["gluetun_running"] = True
            out["status"] = "connected"
            out["public_ip"] = body.get("public_ip") or body.get("ip")
            return out
    except Exception:
        pass

    cache = Path(PROVIDER_VPN_STATUS_CACHE)
    if cache.is_file():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            for k in ("provider_up", "gluetun_running", "status", "public_ip", "interface", "error", "egress_mode"):
                if k in data and data[k] is not None:
                    out[k] = data[k]
            if data.get("credentials_configured") is not None:
                out["credentials_configured"] = data["credentials_configured"]
            if out.get("provider_up") or out.get("status") not in (None, "unknown"):
                return out
        except Exception:
            pass

    # Container presence via docker sock
    try:
        insp = docker_inspect("gluetun")
        if insp and insp.get("State", {}).get("Running"):
            out["gluetun_running"] = True
            out["status"] = "starting_or_auth_failed"
            out["error"] = out.get("error") or "Gluetun up but control API not ready"
        else:
            if out.get("credentials_configured") is False:
                out["status"] = "needs_credentials"
                out["error"] = out.get("error") or "Upload a WireGuard .conf (VPN & DNS) or set WIREGUARD_PRIVATE_KEY / VPN_USER in .env"
            else:
                out["status"] = out.get("status") if out.get("status") not in (None, "unknown") else "stopped"
    except Exception:
        if out.get("credentials_configured") is False:
            out["status"] = "needs_credentials"
            out["error"] = out.get("error") or "Upload a WireGuard .conf (VPN & DNS) or set WIREGUARD_PRIVATE_KEY / VPN_USER in .env"
        elif out.get("status") in (None, "unknown"):
            out["status"] = "stopped"
    return out


def _vpn_dns_payload():
    """Tailscale exit node + provider VPN + Pi-hole DNS (additive /status field)."""
    out = {
        "tailscale_up": False,
        "tailscale_ip": None,
        "hostname": None,
        "exit_node_advertised": False,
        "exit_node_approved": False,
        "pihole_up": _tcp_up("pihole", 80),
        "provider_up": False,
        "provider_status": "unknown",
        "provider_public_ip": None,
        "gluetun_running": False,
        "credentials_configured": None,
        "egress_mode": "host",
        "note": "Device → Tailscale → LifeForge → provider VPN (e.g. Proton) → Internet. Encrypted + provider egress IP + filtered DNS — not Tor anonymity.",
    }
    data = _tailscale_status_json()
    if data:
        self_node = data.get("Self") or {}
        ips = self_node.get("TailscaleIPs") or data.get("TailscaleIPs") or []
        v4 = next((ip for ip in ips if ":" not in ip), None)
        out["tailscale_up"] = (data.get("BackendState") == "Running") or bool(self_node.get("Online"))
        out["tailscale_ip"] = v4
        out["hostname"] = self_node.get("HostName") or self_node.get("DNSName")
        allowed = self_node.get("AllowedIPs") or []
        out["exit_node_approved"] = any(a in ("0.0.0.0/0", "::/0") for a in allowed)
        out["exit_node_advertised"] = bool(self_node.get("ExitNodeOption")) or out["exit_node_approved"]
        if not out["exit_node_advertised"]:
            prefs_cache = Path("/tmp/lifeforge-tailscale-prefs.json")
            if prefs_cache.is_file():
                try:
                    prefs = json.loads(prefs_cache.read_text(encoding="utf-8"))
                    routes = prefs.get("AdvertiseRoutes") or []
                    out["exit_node_advertised"] = any(r in ("0.0.0.0/0", "::/0") for r in routes)
                except Exception:
                    pass
    try:
        prov = _provider_vpn_payload()
        out["provider_up"] = bool(prov.get("provider_up"))
        out["provider_status"] = prov.get("status") or "unknown"
        out["provider_public_ip"] = prov.get("public_ip")
        out["gluetun_running"] = bool(prov.get("gluetun_running"))
        out["credentials_configured"] = prov.get("credentials_configured")
        out["egress_mode"] = prov.get("egress_mode") or "host"
        if prov.get("error"):
            out["provider_error"] = prov.get("error")
    except Exception:
        pass
    try:
        rot = _vpn_rotation_public()
        out["vpn_active_conf"] = rot.get("active")
        out["vpn_primary_conf"] = rot.get("primary")
        out["vpn_pool_size"] = rot.get("pool_size") or 0
        out["vpn_last_failover_at"] = rot.get("last_failover_at")
        out["vpn_rotation_policy"] = rot.get("rotation_policy")
        out["vpn_credentials_from_files"] = bool(rot.get("credentials_from_files"))
        out["vpn_healthy"] = bool(out.get("provider_up"))
        out["vpn_rotation"] = rot
    except Exception:
        pass
    return out


def _ntfy_auth_headers():
    if NTFY_TOKEN:
        return {"Authorization": f"Bearer {NTFY_TOKEN}"}
    if NTFY_USER and NTFY_PASSWORD:
        import base64
        raw = f"{NTFY_USER}:{NTFY_PASSWORD}".encode("utf-8")
        return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}
    return {}


class _JsonLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "service": "helper_index",
            "msg": record.getMessage(),
        }
        for key in ("request_id", "correlation_id", "tool", "outcome", "latency_ms", "path"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        # Publish fields only. `name` is LogRecord's logger name, so callers use `app`.
        if record.getMessage() in ("publish", "publish_remove", "nginx_test", "publish_load", "publish_ensure"):
            for key in ("app", "port", "upstream", "updated", "error", "detail"):
                if hasattr(record, key):
                    payload[key] = getattr(record, key)
        # Ask tool logs: name, outcome, and latency only. Never message bodies or secrets.
        if record.getMessage() in ("ask_tool", "personal_chat"):
            for key in ("error", "rounds", "status"):
                if hasattr(record, key):
                    value = getattr(record, key)
                    if value not in (None, ""):
                        payload[key] = value
        # Voice: sizes and latencies only. Never audio, transcript, or reply text.
        if record.getMessage() == "personal_ask_voice":
            for key in ("error", "status", "audio_bytes", "audio_seconds", "transcribe_ms", "ask_ms"):
                if hasattr(record, key):
                    value = getattr(record, key)
                    if value not in (None, ""):
                        payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True, default=str)


_handler = logging.StreamHandler()
_handler.setFormatter(_JsonLogFormatter())
logging.root.handlers.clear()
logging.root.addHandler(_handler)
logging.root.setLevel(LOG_LEVEL)
log = logging.getLogger("helper_index")


def slog(level, msg, **fields):
    """Structured JSON log; never pass secrets (CONTROL_TOKEN, passwords, Authorization)."""
    banned = {
        "password", "token", "authorization", "secret", "control_token", "api_key",
        "privatekey", "private_key", "presharedkey", "wireguard_private_key",
    }
    safe = {k: v for k, v in fields.items() if k.lower() not in banned}
    if has_request_context() and getattr(g, "request_id", None) and "request_id" not in safe:
        safe["request_id"] = g.request_id
    record = logging.LogRecord(
        name="helper_index",
        level=getattr(logging, level.upper(), logging.INFO),
        pathname=__file__,
        lineno=0,
        msg=msg,
        args=(),
        exc_info=None,
    )
    for k, v in safe.items():
        setattr(record, k, v)
    log.handle(record)


@app.before_request
def _assign_request_id():
    rid = (
        request.headers.get("X-Request-ID")
        or request.headers.get("X-Correlation-ID")
        or str(uuid.uuid4())
    )
    g.request_id = rid
    g._started = time.perf_counter()


@app.after_request
def _log_request(response):
    started = getattr(g, "_started", None)
    latency_ms = int((time.perf_counter() - started) * 1000) if started is not None else None
    rid = getattr(g, "request_id", None)
    if rid:
        response.headers["X-Request-ID"] = rid
    # Skip noisy health probes in DEBUG only? Keep INFO for non-health.
    path = request.path or ""
    if path not in ("/health",) and not path.startswith("/status/oweb"):
        slog(
            "INFO",
            "request",
            path=path,
            method=request.method,
            status=response.status_code,
            outcome="ok" if response.status_code < 400 else "error",
            latency_ms=latency_ms,
        )
    return response

# Shared knowledge hub (MinIO kb-public/general-knowledge/)
KB_PUBLIC_BUCKET = (os.environ.get("KB_PUBLIC_BUCKET") or "kb-public").strip() or "kb-public"
KB_PREFIX = (os.environ.get("KB_PREFIX") or "general-knowledge").strip().strip("/") or "general-knowledge"
MINIO_ENDPOINT = (os.environ.get("MINIO_ENDPOINT") or "minio:9000").strip().replace("minio", "minio")
MINIO_ACCESS_KEY = (
    os.environ.get("MINIO_ACCESS_KEY")
    or os.environ.get("MINIO_ROOT_USER")
    or "admin"
).strip()
MINIO_SECRET_KEY = (
    os.environ.get("MINIO_SECRET_KEY")
    or os.environ.get("MINIO_ROOT_PASSWORD")
    or ""
).strip()
MCP_SHARED_DIR = os.environ.get("MCP_SHARED_DIR", "/mcp_shared")

# Reuse one session for Docker unix-socket calls
DOCKER_SESSION = requests_unixsocket.Session()

# Public host patterns: lf.lan (+ aliases), bare IPv4, <svc>.<ipv4>, api.minio.<ipv4>
_RE_API_MINIO_IP = re.compile(r"^api\.minio\.((?:\d{1,3}\.){3}\d{1,3})$", re.I)
_RE_BRANDED_IP = re.compile(
    r"^(?:lf|life|lifeforge|forge|tu)\.((?:\d{1,3}\.){3}\d{1,3})$", re.I
)
_RE_SVC_IP = re.compile(r"^(?:[a-z0-9-]+\.)?((?:\d{1,3}\.){3}\d{1,3})$", re.I)
_RE_BARE_IP = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_PRODUCT_SUFFIXES = ("lf.lan", "life.lan", "lifeforge.lan", "forge.lan", "tu.lan")


def _canonical_domain():
    return (os.environ.get("DOMAIN") or "lf.lan").strip() or "lf.lan"


def _domain_aliases():
    raw = (os.environ.get("DOMAIN_ALIASES") or "life.lan,lifeforge.lan,forge.lan,tu.lan").strip()
    canon = _canonical_domain()
    out = []
    for part in raw.replace(";", ",").split(","):
        a = part.strip().lower()
        if a and a != canon and a not in out:
            out.append(a)
    return out


def _pihole_dns_server():
    return (os.environ.get("PIHOLE_DNS") or "172.20.0.16").strip() or "172.20.0.16"


def _dns_query(name, qtype="A", server=None, timeout=2.0):
    """Minimal UDP DNS query (A=1, CNAME=5). Returns list of answer strings."""
    server = server or _pihole_dns_server()
    name = (name or "").strip().rstrip(".").lower()
    if not name or not re.match(r"^[a-z0-9._-]+$", name):
        return []
    qtypes = {"A": 1, "CNAME": 5}
    qt = qtypes.get((qtype or "A").upper())
    if qt is None:
        return []
    tid = os.urandom(2)
    packet = tid + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    for label in name.split("."):
        lb = label.encode("ascii")
        packet += bytes([len(lb)]) + lb
    packet += b"\x00" + qt.to_bytes(2, "big") + b"\x00\x01"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(packet, (server, 53))
        data, _ = sock.recvfrom(2048)
        sock.close()
    except Exception:
        return []
    if len(data) < 12:
        return []
    ancount = int.from_bytes(data[6:8], "big")
    i = 12
    while i < len(data) and data[i] != 0:
        i += 1 + data[i]
    i += 5
    answers = []

    def _read_name(buf, idx):
        labels = []
        jumped = False
        end = idx
        for _ in range(64):
            if idx >= len(buf):
                return "", end
            length = buf[idx]
            if length == 0:
                idx += 1
                if not jumped:
                    end = idx
                break
            if length & 0xC0 == 0xC0:
                if idx + 1 >= len(buf):
                    return "", end
                ptr = ((length & 0x3F) << 8) | buf[idx + 1]
                if not jumped:
                    end = idx + 2
                idx = ptr
                jumped = True
                continue
            idx += 1
            labels.append(buf[idx:idx + length].decode("ascii", errors="ignore"))
            idx += length
            if not jumped:
                end = idx
        return ".".join(labels), end

    for _ in range(ancount):
        _, i = _read_name(data, i)
        if i + 10 > len(data):
            break
        rtype = int.from_bytes(data[i:i + 2], "big")
        rdlength = int.from_bytes(data[i + 8:i + 10], "big")
        i += 10
        rdata_start = i
        i += rdlength
        if qt == 1 and rtype == 1 and rdlength == 4:
            answers.append(socket.inet_ntoa(data[rdata_start:rdata_start + 4]))
        elif qt == 5 and rtype == 5:
            cname, _ = _read_name(data, rdata_start)
            if cname:
                answers.append(cname.rstrip(".").lower())
    return answers


def _dns_status_payload():
    """Server-side hostname checks against Pi-hole (works even when client used bare IP Host)."""
    canon = _canonical_domain()
    aliases = _domain_aliases()
    server = _pihole_dns_server()
    service = f"oweb.{canon}"
    out = {
        "ok": False,
        "canonical": canon,
        "resolver": server,
        "lf_ok": False,
        "oweb_ok": False,
        "aliases_ok": False,
        "checks": {},
        "expected_ips": [],
    }
    try:
        canon_a = _dns_query(canon, "A", server=server)
        out["checks"][canon] = {"ok": bool(canon_a), "a": canon_a}
        out["lf_ok"] = bool(canon_a)
        out["expected_ips"] = list(canon_a)

        oweb_a = _dns_query(service, "A", server=server)
        out["checks"][service] = {"ok": bool(oweb_a), "a": oweb_a}
        if canon_a and oweb_a:
            out["oweb_ok"] = bool(set(oweb_a) & set(canon_a))
        else:
            out["oweb_ok"] = bool(oweb_a)

        alias_ok_count = 0
        for ad in aliases:
            cnames = _dns_query(ad, "CNAME", server=server)
            a_recs = _dns_query(ad, "A", server=server)
            target_ok = any(c.rstrip(".") == canon for c in cnames) or (
                bool(canon_a) and bool(set(a_recs) & set(canon_a))
            )
            svc_alias = f"oweb.{ad}"
            svc_cnames = _dns_query(svc_alias, "CNAME", server=server)
            svc_a = _dns_query(svc_alias, "A", server=server)
            svc_ok = any(c.rstrip(".") == service for c in svc_cnames) or (
                bool(oweb_a) and bool(set(svc_a) & set(oweb_a))
            ) or (bool(canon_a) and bool(set(svc_a) & set(canon_a)))
            out["checks"][ad] = {"ok": bool(target_ok), "cname": cnames, "a": a_recs}
            out["checks"][svc_alias] = {"ok": bool(svc_ok), "cname": svc_cnames, "a": svc_a}
            if target_ok:
                alias_ok_count += 1
        out["aliases_ok"] = (alias_ok_count == len(aliases)) if aliases else True
        out["ok"] = bool(out["lf_ok"] and out["oweb_ok"] and out["aliases_ok"])
        slog(
            "INFO",
            "dns_status",
            outcome="ok" if out["ok"] else "degraded",
            lf_ok=out["lf_ok"],
            oweb_ok=out["oweb_ok"],
            aliases_ok=out["aliases_ok"],
            resolver=server,
        )
    except Exception as e:
        out["error"] = type(e).__name__
        slog("ERROR", "dns_status", outcome="error", error=type(e).__name__)
    return out


def _request_hostname():
    """Hostname from the current request (no port), or empty when outside a request."""
    if not has_request_context():
        return ""
    host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip()
    return host.split(":")[0].strip().lower()


def _public_host_suffix(hostname=None):
    """
    Suffix used to build subdomain URLs for the client that called us.
    Examples: lf.lan, or a bare IP (from oweb.<ip> or the address itself).
    Falls back to DOMAIN when there is no request context.
    """
    host = (hostname or _request_hostname() or "").lower()
    if not host:
        return _canonical_domain()
    for suffix in _PRODUCT_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return suffix
    m = _RE_API_MINIO_IP.match(host)
    if m:
        return m.group(1)
    m = _RE_BRANDED_IP.match(host)
    if m:
        return m.group(1)
    m = _RE_SVC_IP.match(host)
    if m:
        return m.group(1)
    return _canonical_domain()


def _service_public_url(subdomain, path="/"):
    """https://[<subdomain>.]<suffix><path> derived from the request Host when possible.

    Bare-IP clients often lack DNS for oweb.<ip> (Tailscale MagicsDNS / public resolvers).
    Open WebUI is also on nginx :8443 for any Host — match the landing page serviceUrl().
    """
    suffix = _public_host_suffix()
    if not path.startswith("/"):
        path = "/" + path
    req_host = _request_hostname()
    if subdomain == "oweb" and req_host and _RE_BARE_IP.match(req_host):
        return f"https://{suffix}:8443{path}"
    host = f"{subdomain}.{suffix}" if subdomain else suffix
    return f"https://{host}{path}"


def _aws_sigv4_headers(method, host, canonical_uri, canonical_query, access_key, secret_key, region="us-east-1", service="s3", payload=b""):
    """Minimal AWS SigV4 headers for MinIO ListObjects (stdlib only)."""
    now = datetime.datetime.utcnow()
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()
    canonical_headers = f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join([
        method,
        canonical_uri,
        canonical_query,
        canonical_headers,
        signed_headers,
        payload_hash,
    ])
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])

    def _sign(key, msg):
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    signing_key = _sign(
        _sign(_sign(_sign(("AWS4" + secret_key).encode("utf-8"), date_stamp), region), service),
        "aws4_request",
    )
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Host": host,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": authorization,
    }


def _list_minio_prefix(bucket, prefix, max_keys=40):
    """List objects under bucket/prefix via MinIO S3 API. Returns (objects, error)."""
    if not MINIO_SECRET_KEY:
        return [], "minio credentials not configured"
    endpoint = MINIO_ENDPOINT
    if not endpoint.startswith("http://") and not endpoint.startswith("https://"):
        endpoint = "http://" + endpoint
    prefix = (prefix or "").lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    # SigV4 requires sorted, URI-encoded query params
    params = {
        "list-type": "2",
        "max-keys": str(max_keys),
        "prefix": prefix,
    }
    canonical_query = "&".join(
        f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(params[k], safe='-_.~')}"
        for k in sorted(params.keys())
    )
    parsed = urllib.parse.urlparse(endpoint)
    host = parsed.netloc
    canonical_uri = f"/{bucket}"
    url = f"{endpoint.rstrip('/')}{canonical_uri}?{canonical_query}"
    headers = _aws_sigv4_headers("GET", host, canonical_uri, canonical_query, MINIO_ACCESS_KEY, MINIO_SECRET_KEY)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:180]
        except Exception:
            pass
        return [], f"minio http {e.code}" + (f": {detail}" if detail else "")
    except Exception as e:
        return [], f"minio unreachable: {type(e).__name__}"

    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return [], "minio invalid xml"
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"
    objects = []
    for contents in root.findall(f"{ns}Contents"):
        key = (contents.findtext(f"{ns}Key") or "").strip()
        if not key:
            continue
        size_raw = contents.findtext(f"{ns}Size") or "0"
        try:
            size = int(size_raw)
        except ValueError:
            size = 0
        last_modified = (contents.findtext(f"{ns}LastModified") or "").strip() or None
        objects.append({"key": key, "size": size, "last_modified": last_modified})
    return objects, None


def _list_mirror_dir(root_dir, prefix):
    """List files from a local mirror directory (mcp_shared). Returns object-like dicts."""
    base = Path(root_dir) / prefix
    if not base.is_dir():
        return [], f"mirror missing: {base}"
    objects = []
    try:
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(base).as_posix()
            objects.append({
                "key": f"{prefix}/{rel}",
                "size": path.stat().st_size,
                "last_modified": None,
            })
            if len(objects) >= 40:
                break
    except Exception as e:
        return [], f"mirror read error: {type(e).__name__}"
    return objects, None


def knowledge_status_payload():
    """Status for shared docs hub: kb-public/general-knowledge/ (+ mcp_shared mirror)."""
    prefix = KB_PREFIX
    bucket = KB_PUBLIC_BUCKET
    minio_up = False
    try:
        s = socket.create_connection(("minio", 9000), timeout=2)
        s.close()
        minio_up = True
    except Exception:
        try:
            s = socket.create_connection(("minio", 9000), timeout=2)
            s.close()
            minio_up = True
        except Exception:
            minio_up = False

    objects, err = ([], "minio down")
    if minio_up:
        objects, err = _list_minio_prefix(bucket, prefix)

    mirror_objects, mirror_err = _list_mirror_dir(MCP_SHARED_DIR, prefix)

    # Prefer MinIO listing; fall back to mirror for display if MinIO list failed
    source = "minio"
    display = objects
    if err and mirror_objects:
        display = mirror_objects
        source = "mcp_shared_mirror"

    placeholders = {".gitkeep", ".keep", ".ds_store"}
    docs = []
    for obj in display:
        name = obj["key"].split("/")[-1]
        if not name or name.lower() in placeholders:
            continue
        docs.append({
            "name": name,
            "key": obj["key"],
            "size": obj.get("size", 0),
            "last_modified": obj.get("last_modified"),
        })

    # Folder is OK when MinIO listed the prefix successfully, or the mcp_shared mirror has content
    folder_ok = (minio_up and err is None) or bool(docs) or bool(mirror_objects)

    return {
        "ok": folder_ok,
        "bucket": bucket,
        "prefix": f"{prefix}/",
        "path": f"{bucket}/{prefix}/",
        "minio_up": minio_up,
        "source": source,
        "object_count": len(display),
        "doc_count": len(docs),
        "documents": docs[:20],
        "error": None if folder_ok and source == "minio" and err is None else (err or mirror_err),
        "mirror_count": len(mirror_objects),
        "mirror_error": mirror_err,
        "links": {
            "minio_console": _service_public_url("minio", "/"),
            "minio_browser": _service_public_url("minio", f"/browser/{bucket}/{prefix}"),
            "openwebui": _service_public_url("oweb", "/"),
            "landing": _service_public_url("", "/"),
            "public_community_documents": "https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/README.md",
            "community_knowledge_bases": "https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/knowledge-bases/README.md",
            "community_skills": "https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/skills/README.md",
        },
    }

def _authorized(req):
    # Header only: query-string tokens leak into access logs / browser history.
    token = req.headers.get('X-Control-Token') or ''
    if CONTROL_TOKEN:
        return hmac.compare_digest(token.encode('utf-8'), CONTROL_TOKEN.encode('utf-8'))
    return False  # if token not set, deny by default

def docker_post(path):
    url = f"http+unix://{requests.utils.quote(DOCKER_SOCK, safe='')}" + path
    return DOCKER_SESSION.post(url, timeout=5)

def docker_get(path):
    url = f"http+unix://{requests.utils.quote(DOCKER_SOCK, safe='')}" + path
    return DOCKER_SESSION.get(url, timeout=5)

def docker_kill(container, signal="HUP"):
    url = f"http+unix://{requests.utils.quote(DOCKER_SOCK, safe='')}" + f"/containers/{container}/kill?signal={signal}"
    return DOCKER_SESSION.post(url, timeout=5)

def docker_inspect(container):
    """Check if container exists and return its info, or None if not found."""
    try:
        r = docker_get(f"/containers/{container}/json")
        if r.status_code == 200:
            return r.json()
        return None
    except Exception:
        return None

def get_vm_ip():
    try:
        result = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        result.connect(("86.54.11.13", 80))
        ip = result.getsockname()[0]
        result.close()
        return ip
    except Exception:
        return "127.0.0.1"

def _client_ip():
    """
    Determine the real client IP when behind Nginx.
    Priority:
    - X-Real-IP (set by Nginx from $remote_addr; not client-controllable)
    - Flask remote_addr
    X-Forwarded-For is ignored: Nginx appends to the client-supplied value,
    so its first entry is spoofable.
    """
    xr = (request.headers.get("X-Real-IP") or "").strip()
    if xr:
        return xr
    return request.remote_addr or ""

def _normalize_allow_entry(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        if "/" in raw:
            return str(ipaddress.ip_network(raw, strict=False))
        return str(ipaddress.ip_address(raw))
    except Exception:
        return None

def _read_allowlist():
    p = Path(ALLOWLIST_FILE)
    if not p.exists():
        return []
    ips = []
    try:
        for line in p.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("allow "):
                val = line[len("allow "):].strip().rstrip(";").strip()
                normalized = _normalize_allow_entry(val)
                if normalized:
                    ips.append(normalized)
    except Exception:
        return []
    # de-dup preserving order
    seen = set()
    out = []
    for ip in ips:
        if ip not in seen:
            out.append(ip)
            seen.add(ip)
    return out

def _write_allowlist(ips):
    """
    Write allowlist in a stable, human-friendly way.
    - Validates IPs and CIDR networks
    - Preserves insertion order (after normalization)
    - Writes atomically
    """
    normalized = []
    seen = set()
    for raw in ips:
        entry = _normalize_allow_entry(raw)
        if not entry or entry in seen:
            continue
        normalized.append(entry)
        seen.add(entry)

    p = Path(ALLOWLIST_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    header = [
        "# Dynamic allowlist for sensitive endpoints (landing, /status/*, /control/); /whitelist* is CONTROL_TOKEN-gated",
        "# Managed by helper_index and/or lifeforge.sh.",
        "#",
        "# Format:",
        "#   allow 192.0.2.10;",
        "#   allow 2001:db8::1;",
        "#   deny all;",
        "",
    ]
    lines = header + [f"allow {ip};" for ip in normalized] + ["deny all;", ""]
    tmp.write_text("\n".join(lines))
    tmp.replace(p)

def _reload_nginx():
    # Send SIGHUP to nginx container so it reloads config/includes
    try:
        r = docker_kill("nginx", "HUP")
        return r.status_code in (204, 200, 304)
    except Exception:
        return False


# Self-service publish: one DNS label under lf.lan. *.lf.lan is already a wildcard,
# so this path never edits Pi-hole. Nginx runs in Docker, so 127.0.0.1 is not the host.
_PUBLISH_LOCK = threading.Lock()
_PUBLISH_RESERVED = frozenset({
    "oweb", "auth", "n8n", "affine", "pihole", "ollama", "minio", "api",
    "tasks", "ntfy", "lf", "www", "life", "forge", "lifeforge", "tu",
})
_PUBLISH_BLOCKED_HOSTS = frozenset({
    "localhost", "localhost.localdomain", "metadata", "metadata.google.internal",
    "metadata.google", "instance-data", "kubernetes", "kubernetes.default",
})
_PUBLISH_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
_PUBLISH_DNS_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?$")
_PUBLISH_PROXY_RE = re.compile(r"[a-z0-9][a-z0-9._:-]{0,79}")
_PUBLISH_RFC1918 = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_PUBLISH_UPSTREAM_ERROR = "upstream must be a private address, host.docker.internal, or a container name"
_PUBLISH_NAME_ERROR = "name must be one lowercase label under lf.lan"


def _publish_name(value):
    if not isinstance(value, str):
        raise ValueError(_PUBLISH_NAME_ERROR)
    name = value.strip().lower()
    if not _PUBLISH_NAME_RE.fullmatch(name):
        raise ValueError(_PUBLISH_NAME_ERROR)
    if name in _PUBLISH_RESERVED:
        raise ValueError("name is reserved")
    return name


def _publish_port(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("port must be between 1024 and 65535")
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value.strip()):
        port = int(value.strip())
    else:
        raise ValueError("port must be between 1024 and 65535")
    if port < 1024 or port > 65535:
        raise ValueError("port must be between 1024 and 65535")
    return port


def _publish_upstream(value):
    if not isinstance(value, str):
        raise ValueError(_PUBLISH_UPSTREAM_ERROR)
    host = value.strip().lower().rstrip(".")
    if (
        not host
        or any(ch in host for ch in "/\\ :@?#\"'`;$")
        or host in _PUBLISH_BLOCKED_HOSTS
        or host.endswith(".localdomain")
        or "metadata" in host
    ):
        raise ValueError(_PUBLISH_UPSTREAM_ERROR)
    if host == "host.docker.internal":
        return host
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if (
            not isinstance(ip, ipaddress.IPv4Address)
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_unspecified
            or ip.is_reserved
            or not any(ip in net for net in _PUBLISH_RFC1918)
        ):
            raise ValueError(_PUBLISH_UPSTREAM_ERROR)
        return str(ip)
    if not _PUBLISH_DNS_RE.fullmatch(host):
        raise ValueError(_PUBLISH_UPSTREAM_ERROR)
    return host


def _publish_proxy_host(upstream):
    # host.docker.internal is the host gateway on this compose network.
    # Nginx has no such alias, and 127.0.0.1 inside nginx is nginx itself.
    if upstream == "host.docker.internal":
        return "172.20.0.1"
    return upstream


def _publish_public(app):
    name = app["name"]
    proxy_host = _publish_proxy_host(app["upstream"])
    return {
        "name": name,
        "port": app["port"],
        "upstream": app["upstream"],
        "proxy_host": proxy_host,
        "host": f"{name}.lf.lan",
        "url": f"https://{name}.lf.lan/",
        "updated_at": app.get("updated_at"),
    }


def _publish_load():
    path = Path(PUBLISHED_APPS_STATE)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text() or "{}")
    except (OSError, json.JSONDecodeError) as exc:
        slog("ERROR", "publish_load", outcome="error", error=type(exc).__name__)
        raise ValueError("published apps state is unreadable") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("apps", []), list):
        raise ValueError("published apps state is unreadable")
    out = []
    for item in raw.get("apps") or []:
        if not isinstance(item, dict):
            continue
        try:
            name = _publish_name(item.get("name"))
            port = _publish_port(item.get("port"))
            upstream = _publish_upstream(item.get("upstream"))
        except ValueError:
            continue
        updated = item.get("updated_at")
        out.append({
            "name": name,
            "port": port,
            "upstream": upstream,
            "updated_at": updated if isinstance(updated, str) else None,
        })
    out.sort(key=lambda app: app["name"])
    return out


def _atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def _render_published_conf(apps):
    lines = [
        "# Published apps under lf.lan. Managed by helper_index.",
        "# One label each. DNS wildcard already points at this host; do not edit Pi-hole.",
        "#",
    ]
    if not apps:
        lines.append("# No apps published.")
        return "\n".join(lines) + "\n"
    lines.extend([
        "map $http_upgrade $published_connection_upgrade {",
        "    default upgrade;",
        "    ''      close;",
        "}",
        "",
    ])
    for app in apps:
        name = app["name"]
        port = int(app["port"])
        host = _publish_proxy_host(app["upstream"])
        if not _PUBLISH_NAME_RE.fullmatch(name):
            raise ValueError(_PUBLISH_NAME_ERROR)
        upstream = f"{host}:{port}"
        if not _PUBLISH_PROXY_RE.fullmatch(upstream) or '"' in upstream or "$" in upstream:
            raise ValueError(_PUBLISH_UPSTREAM_ERROR)
        server_names = (
            f"{name}.lf.lan "
            + '"~^' + name + r'\.(?:[0-9]{1,3}\.){3}[0-9]{1,3}$"'
        )
        lines.extend([
            "server {",
            "    listen 80;",
            f"    server_name {server_names};",
            "    location / {",
            "        return 301 https://$host$request_uri;",
            "    }",
            "}",
            "server {",
            "    listen 443 ssl;",
            "    http2 on;",
            f"    server_name {server_names};",
            "    ssl_certificate /etc/nginx/ssl/nginx.crt;",
            "    ssl_certificate_key /etc/nginx/ssl/nginx.key;",
            "    ssl_protocols TLSv1.2 TLSv1.3;",
            "    ssl_ciphers ECDHE-RSA-AES256-GCM-SHA512:DHE-RSA-AES256-GCM-SHA512:ECDHE-RSA-AES256-GCM-SHA384:DHE-RSA-AES256-GCM-SHA384;",
            "    ssl_prefer_server_ciphers off;",
            "    ssl_session_cache shared:SSL:10m;",
            "    ssl_session_timeout 10m;",
            '    add_header X-Content-Type-Options "nosniff" always;',
            '    add_header Referrer-Policy "no-referrer-when-downgrade" always;',
            "    location / {",
            "        resolver 127.0.0.11 valid=30s ipv6=off;",
            f'        set $published_upstream "{upstream}";',
            "        proxy_pass http://$published_upstream;",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Upgrade $http_upgrade;",
            "        proxy_set_header Connection $published_connection_upgrade;",
            "        proxy_set_header Host $host;",
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            "        proxy_set_header X-Forwarded-Proto $scheme;",
            "        proxy_connect_timeout 5s;",
            "        proxy_read_timeout 60s;",
            "        proxy_send_timeout 60s;",
            "        proxy_buffering off;",
            "        proxy_cache_bypass $http_upgrade;",
            "    }",
            "}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def _nginx_config_ok():
    try:
        proc = subprocess.run(
            ["docker", "exec", "nginx", "nginx", "-t"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except Exception as exc:
        slog("ERROR", "nginx_test", outcome="error", error=type(exc).__name__)
        return False
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")[-240:]
        slog("ERROR", "nginx_test", outcome="error", detail=detail)
        return False
    return True


def _publish_commit(apps):
    conf_path = Path(PUBLISHED_APPS_CONF)
    state_path = Path(PUBLISHED_APPS_STATE)
    prev_conf = conf_path.read_text() if conf_path.exists() else None
    prev_state = state_path.read_text() if state_path.exists() else None
    conf_text = _render_published_conf(apps)
    state_text = json.dumps({"apps": apps}, indent=2) + "\n"
    _atomic_write(conf_path, conf_text)
    _atomic_write(state_path, state_text)
    tested = _nginx_config_ok()
    reloaded = _reload_nginx() if tested else False
    if tested and reloaded:
        return
    if prev_conf is None:
        _atomic_write(conf_path, _render_published_conf([]))
    else:
        _atomic_write(conf_path, prev_conf)
    if prev_state is None:
        if state_path.exists():
            state_path.unlink()
    else:
        _atomic_write(state_path, prev_state)
    if not tested:
        raise ValueError("nginx config test failed")
    raise ValueError("nginx reload failed")


def _publish_ensure_placeholder():
    conf = Path(PUBLISHED_APPS_CONF)
    if conf.exists():
        return
    try:
        apps = _publish_load() if Path(PUBLISHED_APPS_STATE).exists() else []
        _atomic_write(conf, _render_published_conf(apps))
    except Exception as exc:
        slog("WARN", "publish_ensure", outcome="error", error=type(exc).__name__)


_publish_ensure_placeholder()

def _tcp_up(host, port, timeout=2):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def _container_running(name: str) -> bool:
    try:
        r = docker_get(f"/containers/{name}/json")
        if r.status_code != 200:
            return False
        return bool((r.json() or {}).get("State", {}).get("Running"))
    except Exception:
        return False


_vikunja_auth_lock = threading.Lock()
_vikunja_token_cache = {"token": "", "exp": 0.0, "fail_until": 0.0}


def _vikunja_auth_headers():
    """Bearer headers for Vikunja. Login is cached so Today and status polls do not trip the rate limit."""
    if VIKUNJA_TOKEN:
        return {"Authorization": f"Bearer {VIKUNJA_TOKEN}", "Content-Type": "application/json"}
    if not (VIKUNJA_USERNAME and VIKUNJA_PASSWORD):
        return None
    now = time.time()
    with _vikunja_auth_lock:
        cached = _vikunja_token_cache.get("token") or ""
        if cached and now < float(_vikunja_token_cache.get("exp") or 0):
            return {"Authorization": f"Bearer {cached}", "Content-Type": "application/json"}
        if now < float(_vikunja_token_cache.get("fail_until") or 0):
            return None
        try:
            r = requests.post(
                f"{VIKUNJA_INTERNAL_URL}/api/v1/login",
                json={"username": VIKUNJA_USERNAME, "password": VIKUNJA_PASSWORD},
                timeout=8,
            )
        except Exception as e:
            slog("WARN", "vikunja_login_error", outcome="error", error=type(e).__name__)
            _vikunja_token_cache["fail_until"] = time.time() + 15
            return None
        if r.status_code >= 400:
            slog("WARN", "vikunja_login_failed", status=r.status_code, outcome="error")
            # Back off so parallel status polls do not extend a rate-limit penalty.
            wait = 45 if r.status_code == 429 else 15
            _vikunja_token_cache["fail_until"] = time.time() + wait
            return None
        token = (r.json() or {}).get("token")
        if not token:
            return None
        _vikunja_token_cache["token"] = token
        _vikunja_token_cache["exp"] = time.time() + 20 * 60
        _vikunja_token_cache["fail_until"] = 0.0
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


_TODAY_RANK = {"overdue": 0, "today": 1, "upcoming": 2}
_EMAIL_HINTS = (
    "email", "e-mail", "reply", "respond", "write to", "send ",
    "mail", "landlord", "invoice", "letter", "message",
)


def _parse_due(raw):
    """Return an aware datetime, or None when the task has no real due date."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text or text.startswith("0001-01-01"):
        return None
    try:
        due_dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return None
    if due_dt.tzinfo is None:
        due_dt = due_dt.replace(tzinfo=datetime.timezone.utc)
    if due_dt.year < 1970:
        return None
    return due_dt


def _task_state(due_dt, now):
    """Calendar state in the server's local zone. The landing page recomputes this locally."""
    local_now = now.astimezone()
    local_due = due_dt.astimezone(local_now.tzinfo)
    if local_due.date() < local_now.date():
        return "overdue"
    if local_due.date() == local_now.date():
        return "today"
    return "upcoming"


def _suggested_action(title):
    text = (title or "").lower()
    if any(hint in text for hint in _EMAIL_HINTS):
        return "email"
    return "ask"


def _fetch_vikunja_tasks(headers):
    """Raw Vikunja tasks. Titles stay in the return value and are not logged."""
    tasks = []
    fetched_ok = False
    for page in range(1, 6):
        try:
            r = requests.get(
                f"{VIKUNJA_INTERNAL_URL}/api/v1/tasks/all",
                headers=headers,
                params={"per_page": 50, "page": page},
                timeout=8,
            )
        except Exception as e:
            slog("WARN", "vikunja_tasks_fetch", outcome="error", error=type(e).__name__)
            break
        if r.status_code >= 400:
            slog("WARN", "vikunja_tasks_fetch", outcome="error", status=r.status_code)
            break
        fetched_ok = True
        raw = r.json() if r.content else []
        if not isinstance(raw, list) or not raw:
            break
        tasks.extend(t for t in raw if isinstance(t, dict))
        if len(raw) < 50:
            break
    return tasks, fetched_ok


def _collect_today_items(headers):
    """Open, dated Vikunja tasks. Titles are returned to the caller and are not logged."""
    items = []
    now = datetime.datetime.now(datetime.timezone.utc)
    raw_tasks, fetched_ok = _fetch_vikunja_tasks(headers)
    for t in raw_tasks:
        if t.get("done"):
            continue
        due_dt = _parse_due(t.get("due_date") or t.get("dueDate"))
        if not due_dt:
            continue
        title = str(t.get("title") or "Untitled").strip()[:200] or "Untitled"
        due_iso = due_dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        items.append({
            "id": t.get("id"),
            "title": title,
            "due": due_iso,
            "state": _task_state(due_dt, now),
            "suggested_action": _suggested_action(title),
        })
    items.sort(key=lambda it: (_TODAY_RANK.get(it["state"], 9), it.get("due") or "", str(it.get("id") or "")))
    return items, fetched_ok


def _today_payload():
    """Personal OS snapshot for the landing Today checklist."""
    vikunja_up = _tcp_up("vikunja", 3456)
    ntfy_up = _tcp_up("ntfy", 80)
    items = []
    auth_ok = False
    can_complete = False
    if vikunja_up:
        headers = _vikunja_auth_headers()
        if headers:
            auth_ok = True
            items, can_complete = _collect_today_items(headers)
    due_count = sum(1 for it in items if it.get("state") in ("overdue", "today"))
    tasks = [
        {"id": it["id"], "title": it["title"], "dueDate": it["due"]}
        for it in items
        if it.get("state") in ("overdue", "today")
    ][:5]
    notify_ok = False
    if ntfy_up:
        try:
            r = requests.get(f"{NTFY_INTERNAL_URL}/v1/health", timeout=5)
            notify_ok = r.status_code < 500
        except Exception:
            notify_ok = False
    return {
        "ok": vikunja_up or ntfy_up,
        "vikunja_up": vikunja_up,
        "ntfy_up": ntfy_up,
        "auth_configured": auth_ok or bool(VIKUNJA_TOKEN or (VIKUNJA_USERNAME and VIKUNJA_PASSWORD)),
        "can_complete": can_complete,
        "due_count": due_count,
        "tasks": tasks,
        "items": items,
        "notify_ok": notify_ok,
        "topic": NTFY_DEFAULT_TOPIC,
        "links": {
            "tasks": _service_public_url("tasks", "/").rstrip("/"),
            "chat": _service_public_url("oweb", "/").rstrip("/"),
            "ntfy": _service_public_url("ntfy", "/").rstrip("/"),
        },
    }


@app.route('/status', methods=['GET'])
def status():
    vm_ip = os.environ.get('HOST_IP') or get_vm_ip()
    
    # Check key services (URLs follow request Host suffix: lf.lan or Tailscale/LAN IP)
    res = {
        'vm_ip': vm_ip,
        'services': {
            'landing': _service_public_url('', '/').rstrip('/'),
            'openwebui': _service_public_url('oweb', '/').rstrip('/'),
            'auth': _service_public_url('auth', '/').rstrip('/'),
            'mcp_gateway': _service_public_url('oweb', '/api/mcp/'),
            'langgraph_supervisor': _service_public_url('oweb', '/api/langgraph/'),
            'n8n': _service_public_url('n8n', '/').rstrip('/'),
            'affine': _service_public_url('affine', '/').rstrip('/'),
            'pihole': _service_public_url('pihole', '/').rstrip('/'),
            'vikunja': _service_public_url('tasks', '/').rstrip('/'),
            'ntfy': _service_public_url('ntfy', '/').rstrip('/'),
        }
    }
    
    # Lightweight hardware exposure (mobile-friendly)
    try:
        # CPU load averages
        if hasattr(os, 'getloadavg'):
            la1, la5, la15 = os.getloadavg()
            res['load_avg'] = {'1m': la1, '5m': la5, '15m': la15}
        # Memory via /proc/meminfo
        meminfo = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':', 1)
                meminfo[k.strip()] = v.strip()
        def to_mb(s):
            try:
                return int(s.split()[0]) // 1024
            except Exception:
                return 0
        total = to_mb(meminfo.get('MemTotal', '0 kB'))
        free = to_mb(meminfo.get('MemAvailable', '0 kB'))
        used = max(0, total - free)
        res['memory_mb'] = {'total': total, 'used': used, 'free': free}
        # Disk usage root
        st = os.statvfs('/')
        total_d = (st.f_blocks * st.f_frsize) // (1024*1024)
        free_d = (st.f_bavail * st.f_frsize) // (1024*1024)
        used_d = max(0, total_d - free_d)
        res['disk_mb'] = {'total': total_d, 'used': used_d, 'free': free_d}
        # CPU count
        res['cpu_cores'] = os.cpu_count() or 1
    except Exception:
        pass

    # Check service health
    # Postgres
    try:
        s = socket.create_connection(('postgres', 5432), timeout=2)
        s.close()
        res['postgres'] = True
    except Exception:
        res['postgres'] = False
    
    # Redis
    try:
        s = socket.create_connection(('redis', 6379), timeout=2)
        s.close()
        res['redis'] = True
    except Exception:
        res['redis'] = False
    
    # Qdrant
    try:
        s = socket.create_connection(('qdrant', 6333), timeout=2)
        s.close()
        res['qdrant'] = True
    except Exception:
        res['qdrant'] = False

    # Ollama
    try:
        s = socket.create_connection(('ollama', 11434), timeout=2)
        s.close()
        res['ollama'] = True
    except Exception:
        res['ollama'] = False
    
    # Tika
    try:
        s = socket.create_connection(('tika', 9998), timeout=2)
        s.close()
        res['tika'] = True
    except Exception:
        res['tika'] = False
    
    # MinIO
    try:
        s = socket.create_connection(('minio', 9000), timeout=2)
        s.close()
        res['minio'] = True
    except Exception:
        res['minio'] = False

    # Shared knowledge hub summary (non-breaking additive field)
    try:
        kb = knowledge_status_payload()
        res['knowledge'] = {
            'ok': kb.get('ok'),
            'path': kb.get('path'),
            'doc_count': kb.get('doc_count'),
            'object_count': kb.get('object_count'),
            'minio_up': kb.get('minio_up'),
        }
        slog(
            "INFO",
            "knowledge_status",
            outcome="ok" if kb.get("ok") else "degraded",
            doc_count=kb.get("doc_count"),
            object_count=kb.get("object_count"),
            minio_up=kb.get("minio_up"),
        )
    except Exception:
        res['knowledge'] = {'ok': False, 'path': f'{KB_PUBLIC_BUCKET}/{KB_PREFIX}/'}
        slog("ERROR", "knowledge_status", outcome="error")

    # Personal OS (additive; false when profile not running)
    res['vikunja'] = _tcp_up('vikunja', 3456)
    res['ntfy'] = _tcp_up('ntfy', 80)
    res['pocket_id'] = _tcp_up('pocket_id', 1411) or _container_running('pocket_id')
    res['n8n'] = _tcp_up('n8n', 5678)
    res['workshop'] = _container_running('workshop_sandbox')
    try:
        today = _today_payload()
        res['personal'] = {
            'ok': bool(today.get('ok')),
            'due_count': today.get('due_count', 0),
            'notify_ok': today.get('notify_ok'),
            'topic': today.get('topic'),
        }
    except Exception:
        res['personal'] = {'ok': False, 'due_count': 0, 'notify_ok': False, 'topic': NTFY_DEFAULT_TOPIC}
    res['assistant'] = {
        'sso': 'pocket_id' if res.get('pocket_id') else None,
        'chat_url': res['services'].get('openwebui'),
        'auth_url': res['services'].get('auth'),
        'oauth_signup': (os.environ.get('ENABLE_OAUTH_SIGNUP') or '').lower() in ('1', 'true', 'yes'),
    }

    try:
        res['vpn'] = _vpn_dns_payload()
        res['pihole'] = bool(res['vpn'].get('pihole_up'))
    except Exception:
        res['vpn'] = {
            'tailscale_up': False,
            'tailscale_ip': None,
            'exit_node_advertised': False,
            'exit_node_approved': False,
            'pihole_up': False,
            'provider_up': False,
            'provider_status': 'unknown',
            'provider_public_ip': None,
            'gluetun_running': False,
            'credentials_configured': None,
            'egress_mode': 'host',
            'note': 'Device → Tailscale → LifeForge → provider VPN → Internet. Not Tor anonymity.',
        }
        res['pihole'] = _tcp_up('pihole', 80)

    try:
        res['dns'] = _dns_status_payload()
    except Exception:
        res['dns'] = {
            'ok': False,
            'canonical': _canonical_domain(),
            'lf_ok': False,
            'oweb_ok': False,
            'aliases_ok': False,
            'checks': {},
        }

    return jsonify(res)

@app.route('/whitelist/auto', methods=['GET'])
def whitelist_auto():
    """
    Enroll the caller's IP into the nginx allowlist.
    - With a valid CONTROL_TOKEN: always enroll current client IP (even if allowlist non-empty).
    - Without a token: only when allowlist has no non-docker entries (first-visitor bootstrap).
    Nginx leaves this route ungated so token holders can break the chicken-and-egg.
    Prefer `./lifeforge.sh whitelist-add <ip>` when the caller cannot reach the dashboard yet.
    """
    try:
        docker_net = None
        try:
            docker_net = ipaddress.ip_network(DOCKER_SUBNET, strict=False)
        except Exception:
            docker_net = None

        current = _read_allowlist()
        # Treat a list that only contains docker-internal IPs as "empty" for bootstrap purposes.
        def is_docker_ip(s: str) -> bool:
            if not docker_net:
                return False
            try:
                return ipaddress.ip_address(s) in docker_net
            except Exception:
                return False

        ip = _client_ip()
        try:
            ip_obj = ipaddress.ip_address(ip)
            ip = str(ip_obj)
        except Exception:
            return jsonify({"ok": False, "error": f"invalid client ip '{ip}'"}), 400

        # Do not allow bootstrapping with docker-internal IPs (common when testing from inside containers).
        if is_docker_ip(ip):
            return jsonify({"ok": False, "error": f"refusing to bootstrap with docker-internal ip '{ip}'"}), 400

        # Valid control token can enroll the current client IP even when the allowlist already has entries
        # (e.g. stale Tailscale IP). Nginx still blocks /control until reload completes.
        if _authorized(request):
            if ip in current:
                return jsonify({"ok": True, "changed": False, "ips": current})
            updated = current + [ip]
            _write_allowlist(updated)
            reloaded = _reload_nginx()
            return jsonify({"ok": True, "changed": True, "added": ip, "reloaded": reloaded, "ips": _read_allowlist()})

        non_docker = [x for x in current if not is_docker_ip(x)]
        if non_docker:
            # Caller already allowlisted: harmless to confirm, but never leak the list without a token.
            if ip in current:
                return jsonify({"ok": True, "changed": False, "authorized": False})
            if request.headers.get('X-Control-Token'):
                return jsonify({"ok": False, "error": "invalid control token"}), 403
            return jsonify({"ok": False, "error": "control token required (allowlist already initialized)"}), 401

        # First visitor bootstrap when allowlist is empty (no token required).
        _write_allowlist([ip] + non_docker)
        reloaded = _reload_nginx()
        return jsonify({"ok": True, "changed": True, "added": ip, "reloaded": reloaded, "ips": _read_allowlist()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route('/whitelist', methods=['GET'])
def whitelist_list():
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    return jsonify({"ok": True, "ips": _read_allowlist()})

@app.route('/whitelist/add', methods=['POST'])
def whitelist_add():
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    ip = (data.get("ip") or request.args.get("ip") or "").strip()
    try:
        ip = str(ipaddress.ip_address(ip))
    except Exception:
        return jsonify({"ok": False, "error": "invalid ip"}), 400
    current = _read_allowlist()
    if ip not in current:
        current.append(ip)
        _write_allowlist(current)
        reloaded = _reload_nginx()
        return jsonify({"ok": True, "changed": True, "ips": _read_allowlist(), "reloaded": reloaded})
    return jsonify({"ok": True, "changed": False, "ips": current})

@app.route('/whitelist/remove', methods=['POST'])
def whitelist_remove():
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    ip = (data.get("ip") or request.args.get("ip") or "").strip()
    try:
        ip = str(ipaddress.ip_address(ip))
    except Exception:
        return jsonify({"ok": False, "error": "invalid ip"}), 400
    current = _read_allowlist()
    new_list = [x for x in current if x != ip]
    if new_list != current:
        _write_allowlist(new_list)
        reloaded = _reload_nginx()
        return jsonify({"ok": True, "changed": True, "ips": _read_allowlist(), "reloaded": reloaded})
    return jsonify({"ok": True, "changed": False, "ips": current})

@app.route('/updates', methods=['GET'])
def check_updates():
    """Check for available updates and return status"""
    try:
        # Daily cache file written by host script (or defaulted here)
        status_file = '/tmp/tu-vm-update-status.json'

        # If a recent status exists (<24h), return it as-is
        if os.path.exists(status_file):
            try:
                with open(status_file, 'r') as f:
                    status = json.load(f)
                last_check_str = status.get('last_check') or '1970-01-01T00:00:00'
                last_check = datetime.datetime.fromisoformat(last_check_str)
                if datetime.datetime.now() - last_check < datetime.timedelta(hours=24):
                    return jsonify(status)
            except Exception:
                pass

        # If stale or missing, emit a default once-per-day placeholder without running heavy checks here.
        # The host cron (daily-checkup.sh) should refresh this file within the day.
        status = {
            'updates_available': False,
            'last_check': datetime.datetime.now().isoformat(),
            'message': 'Awaiting daily update check (scheduled)',
            'details': '',
            'os_updates': 0,
            'docker_updates': 0,
            'docker_outdated': []
        }
        try:
            with open(status_file, 'w') as f:
                json.dump(status, f)
        except Exception:
            pass
        return jsonify(status)
    except Exception as e:
        return jsonify({
            'updates_available': False,
            'error': str(e),
            'last_check': datetime.datetime.now().isoformat()
        }), 500

PRIORITY_ORDER = {'critical': 0, 'high': 1, 'medium': 2, 'normal': 3, 'low': 4}

TIER1_CONTAINERS = {
    'postgres': 'PostgreSQL',
    'redis': 'Redis',
    'openwebui': 'Open WebUI',
    'pihole': 'Pi-hole',
    'nginx': 'Nginx',
    'helper_index': 'Helper API',
    'minio': 'MinIO',
    'tika': 'Tika',
    'tika_minio_processor': 'Tika-MinIO Processor',
    'qdrant': 'Qdrant',
    'langgraph_supervisor': 'LangGraph Supervisor',
    'mcp_gateway': 'MCP Gateway',
    'litellm': 'LiteLLM',
}
TIER2_CONTAINERS = {
    'ollama': 'Ollama',
    'open_terminal': 'Open Terminal',
    'n8n': 'n8n',
}

def _live_container_health():
    """Query Docker socket for real-time container health of all known services."""
    down = []
    unhealthy = []
    restarting = []
    high_restarts = []
    try:
        r = docker_get("/containers/json?all=true")
        if r.status_code != 200:
            return down, unhealthy, restarting, high_restarts
        containers = r.json()
        known_names = set(TIER1_CONTAINERS) | set(TIER2_CONTAINERS)
        name_lookup = {}
        for c in containers:
            for n in c.get('Names', []):
                clean = n.lstrip('/')
                if clean in known_names:
                    name_lookup[clean] = c
        for cname, label in TIER1_CONTAINERS.items():
            c = name_lookup.get(cname)
            if not c:
                down.append(label)
                continue
            state = c.get('State', '')
            health = (c.get('Status') or '').lower()
            if state == 'restarting':
                restarting.append(label)
            elif state != 'running':
                down.append(label)
            elif 'unhealthy' in health:
                unhealthy.append(label)
        for cname, label in TIER2_CONTAINERS.items():
            c = name_lookup.get(cname)
            if not c:
                continue
            state = c.get('State', '')
            health = (c.get('Status') or '').lower()
            if state == 'restarting':
                restarting.append(label)
            elif state == 'running' and 'unhealthy' in health:
                unhealthy.append(label)
        for cname in list(TIER1_CONTAINERS) + list(TIER2_CONTAINERS):
            try:
                info = docker_inspect(cname)
                if info and info.get('RestartCount', 0) > 5:
                    label = TIER1_CONTAINERS.get(cname) or TIER2_CONTAINERS.get(cname, cname)
                    high_restarts.append((label, info['RestartCount']))
            except Exception:
                pass
    except Exception:
        pass
    return down, unhealthy, restarting, high_restarts


@app.route('/announcements', methods=['GET'])
def announcements():
    """Dynamic announcements based on real-time container state, resource usage, and daily status files."""
    announcements_list = []
    now = datetime.datetime.now()

    # ── 1) Real-time container health (live Docker socket query) ──
    try:
        down, unhealthy, restarting, high_restarts = _live_container_health()

        if down:
            announcements_list.append({
                'title': 'Core Services Down',
                'message': f'{", ".join(down)} {"is" if len(down)==1 else "are"} not running. '
                           f'Run "./lifeforge.sh restart" or use the Start buttons above.',
                'type': 'critical',
                'timestamp': now.isoformat(),
                'priority': 'critical'
            })

        if restarting:
            announcements_list.append({
                'title': 'Services Crash-Looping',
                'message': f'{", ".join(restarting)} {"is" if len(restarting)==1 else "are"} restarting repeatedly. '
                           f'Check logs: docker logs <container>',
                'type': 'critical',
                'timestamp': now.isoformat(),
                'priority': 'critical'
            })

        if unhealthy:
            announcements_list.append({
                'title': 'Unhealthy Services',
                'message': f'{", ".join(unhealthy)} failed health checks. '
                           f'They may recover automatically, or check logs for errors.',
                'type': 'warning',
                'timestamp': now.isoformat(),
                'priority': 'high'
            })

        if high_restarts:
            names = ', '.join(f'{n} ({c}x)' for n, c in high_restarts)
            announcements_list.append({
                'title': 'Excessive Restarts',
                'message': f'High restart counts detected: {names}. '
                           f'This may indicate resource limits or config issues.',
                'type': 'warning',
                'timestamp': now.isoformat(),
                'priority': 'high'
            })
    except Exception:
        pass

    # ── 2) Daily log errors (from cached status file) ──
    try:
        log_file = '/tmp/tu-vm-log-status.json'
        if os.path.exists(log_file):
            with open(log_file, 'r') as f:
                log_status = json.load(f)
            critical_errors = log_status.get('critical_errors', 0)
            warning_errors = log_status.get('warning_errors', 0)

            if critical_errors > 0:
                sample = (log_status.get('error_details') or '')[:120]
                announcements_list.append({
                    'title': 'Critical Log Errors',
                    'message': f'{critical_errors} critical errors in last 24 h. '
                               f'{("Sample: " + sample) if sample else "Check logs immediately."}',
                    'type': 'critical',
                    'timestamp': log_status.get('last_check') or now.isoformat(),
                    'priority': 'critical'
                })
            elif warning_errors > 0:
                announcements_list.append({
                    'title': 'Log Warnings',
                    'message': f'{warning_errors} warnings in the last 24 h. '
                               f'Run "docker logs <container>" to investigate.',
                    'type': 'warning',
                    'timestamp': log_status.get('last_check') or now.isoformat(),
                    'priority': 'high'
                })
    except Exception:
        pass

    # ── 3) Updates available (from daily status file) ──
    try:
        status_file = '/tmp/tu-vm-update-status.json'
        if os.path.exists(status_file):
            with open(status_file, 'r') as f:
                ustatus = json.load(f)
            if bool(ustatus.get('updates_available')):
                os_n = ustatus.get('os_updates', 0)
                dk_n = ustatus.get('docker_updates', 0)
                parts = []
                if os_n:
                    parts.append(f'{os_n} OS packages')
                if dk_n:
                    parts.append(f'{dk_n} Docker images')
                detail = ' and '.join(parts) if parts else 'Updates'
                announcements_list.append({
                    'title': 'Updates Available',
                    'message': f'{detail} can be updated. Run: sudo ./lifeforge.sh update',
                    'type': 'update',
                    'timestamp': ustatus.get('last_check') or now.isoformat(),
                    'priority': 'high'
                })
    except Exception:
        pass

    # ── 4) Resource pressure (real-time) ──
    try:
        la1, la5, la15 = (0.0, 0.0, 0.0)
        if hasattr(os, 'getloadavg'):
            la1, la5, la15 = os.getloadavg()
        cores = os.cpu_count() or 1

        meminfo = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':', 1)
                meminfo[k.strip()] = v.strip()
        def to_mb(s):
            try:
                return int(s.split()[0]) // 1024
            except Exception:
                return 0
        total_mb = to_mb(meminfo.get('MemTotal', '0 kB'))
        avail_mb = to_mb(meminfo.get('MemAvailable', '0 kB'))
        used_mb = max(0, total_mb - avail_mb)

        st = os.statvfs('/')
        free_d = (st.f_bavail * st.f_frsize) // (1024 * 1024)

        if la5 > max(1.5, cores):
            announcements_list.append({
                'title': 'High CPU Load',
                'message': f'Load average {la5:.1f} on {cores} cores. '
                           f'Stop idle Tier 2 services to reduce load.',
                'type': 'warning',
                'timestamp': now.isoformat(),
                'priority': 'high'
            })

        if total_mb > 0 and (used_mb / max(1, total_mb)) > 0.85:
            announcements_list.append({
                'title': 'Memory Pressure',
                'message': f'Using {used_mb}/{total_mb} MB ({100*used_mb//total_mb}%). '
                           f'Stop unused services or increase VM memory.',
                'type': 'warning',
                'timestamp': now.isoformat(),
                'priority': 'high'
            })

        if free_d < 2048:
            announcements_list.append({
                'title': 'Low Disk Space',
                'message': f'Only {free_d} MB free. Run: ./lifeforge.sh cleanup',
                'type': 'warning',
                'timestamp': now.isoformat(),
                'priority': 'high'
            })

        try:
            with open('/sys/class/power_supply/BAT0/status', 'r') as f:
                bat_status = f.read().strip()
            with open('/sys/class/power_supply/BAT0/capacity', 'r') as f:
                bat_cap = int(f.read().strip())
            if bat_status == 'Discharging' and bat_cap < 20:
                announcements_list.append({
                    'title': 'Low Battery',
                    'message': f'Battery at {bat_cap}%. Stop Ollama and heavy services to extend runtime.',
                    'type': 'warning',
                    'timestamp': now.isoformat(),
                    'priority': 'high'
                })
            elif bat_status == 'Discharging' and bat_cap < 50:
                announcements_list.append({
                    'title': 'On Battery Power',
                    'message': f'Battery at {bat_cap}%. Tier 2 services consume extra power when running.',
                    'type': 'info',
                    'timestamp': now.isoformat(),
                    'priority': 'medium'
                })
        except (FileNotFoundError, ValueError, OSError):
            pass
    except Exception:
        pass

    # ── 5) Optional host-level security checks ──
    if ENABLE_HOST_CHECKS:
        try:
            try:
                if any(os.path.exists(p) for p in ["/usr/sbin/ufw", "/sbin/ufw", "/usr/bin/ufw"]):
                    ufw_res = subprocess.run(['ufw', 'status'], capture_output=True, text=True, timeout=5)
                    if ufw_res.returncode == 0:
                        out = (ufw_res.stdout or "").lower()
                        if 'inactive' in out:
                            announcements_list.append({
                                'title': 'Firewall Disabled',
                                'message': 'UFW is inactive. Run: sudo ./lifeforge.sh secure',
                                'type': 'warning',
                                'timestamp': now.isoformat(),
                                'priority': 'high'
                            })
                        elif 'allow 80/tcp' in out and 'allow 443/tcp' in out:
                            announcements_list.append({
                                'title': 'Public Access Enabled',
                                'message': 'Services reachable from the internet. '
                                           'Switch to secure mode: sudo ./lifeforge.sh secure',
                                'type': 'warning',
                                'timestamp': now.isoformat(),
                                'priority': 'medium'
                            })
            except Exception:
                pass
        except Exception:
            pass

    # ── 6) Sort by priority (critical first) then deduplicate by title ──
    seen_titles = set()
    unique = []
    for a in sorted(announcements_list, key=lambda x: PRIORITY_ORDER.get(x.get('priority', 'normal'), 3)):
        if a['title'] not in seen_titles:
            seen_titles.add(a['title'])
            unique.append(a)
    announcements_list = unique

    # ── 7) Default healthy status if nothing to report ──
    if not announcements_list:
        announcements_list.append({
            'title': 'All Systems Operational',
            'message': 'All core services are running and healthy.',
            'type': 'info',
            'timestamp': now.isoformat(),
            'priority': 'normal'
        })

    return jsonify({
        'announcements': announcements_list,
        'total': len(announcements_list),
        'last_updated': now.isoformat()
    })

@app.route('/control/<service>/<action>', methods=['POST'])
def control_service(service, action):
    """Start/stop a container by name via Docker socket; requires X-Control-Token."""
    try:
        if not _authorized(request):
            return jsonify({'ok': False, 'error': 'unauthorized'}), 401

        # Map logical service names (from compose) to container names and docker-compose service names
        # Compose sets container_name explicitly for core services
        name_map = {
            # Dashboard-controlled services (on-demand)
            'open-webui': ('openwebui', 'open-webui'),
            'n8n': ('n8n', 'n8n'),
            'n8n_mcp': ('n8n_mcp', 'n8n_mcp'),
            'n8n-mcp': ('n8n_mcp', 'n8n_mcp'),
            'affine': ('affine', 'affine'),
            'pihole': ('pihole', 'pihole'),
            'minio': ('minio', 'minio'),
            'ollama': ('ollama', 'ollama'),
            'open-terminal': ('open_terminal', 'open_terminal'),
            'open_terminal': ('open_terminal', 'open_terminal'),
            'tika': ('tika', 'tika'),
            'mcp_gateway': ('mcp_gateway', 'mcp_gateway'),
            'mcp-gateway': ('mcp_gateway', 'mcp_gateway'),
            'langgraph_supervisor': ('langgraph_supervisor', 'langgraph_supervisor'),
            'langgraph-supervisor': ('langgraph_supervisor', 'langgraph_supervisor'),
            'nginx': ('nginx', 'nginx'),
            # Core services (always running, but can be controlled)
            'postgres': ('postgres', 'postgres'),
            'redis': ('redis', 'redis'),
            'qdrant': ('qdrant', 'qdrant'),
            # Helper and processor services
            'helper_index': ('helper_index', 'helper_index'),
            'helper-index': ('helper_index', 'helper_index'),  # Alternative name
            'tika-minio-processor': ('tika_minio_processor', 'tika_minio_processor'),
            'tika_minio_processor': ('tika_minio_processor', 'tika_minio_processor'),
            'mcp-playwright': ('mcp_playwright', 'mcp-playwright'),
            'mcp-filesystem': ('mcp_filesystem', 'mcp-filesystem'),
            'mcp-fetch': ('mcp_fetch', 'mcp-fetch'),
            'mcp-memory': ('mcp_memory', 'mcp-memory'),
            'vikunja': ('vikunja', 'vikunja'),
            'ntfy': ('ntfy', 'ntfy'),
        }
        
        # Only stack services from name_map may be controlled (never arbitrary host containers).
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', service or '') or service not in name_map:
            return jsonify({'ok': False, 'error': 'unknown service'}), 400
        container, compose_service = name_map[service]

        # Validate action
        if action not in ('start', 'stop'):
            return jsonify({'ok': False, 'error': 'invalid action. Use "start" or "stop"'}), 400

        # Check if container exists before trying to start it
        if action == 'start':
            # mcp_gateway write paths depend on langgraph supervisor when strict mode is enabled.
            if compose_service == 'mcp_gateway':
                lg_info = docker_inspect('langgraph_supervisor')
                if lg_info and not lg_info.get('State', {}).get('Running', False):
                    docker_post("/containers/langgraph_supervisor/start")

            container_info = docker_inspect(container)
            if not container_info:
                create_hint = f'docker compose up -d --no-start {compose_service}'
                if compose_service == 'ollama':
                    create_hint = 'docker compose up -d --no-start ollama  # profile-gated CPU-only'
                return jsonify({
                    'ok': False,
                    'error': (
                        f'Container {container} does not exist. '
                        f'Create it on the host with: {create_hint}'
                    )
                }), 404
            
            # Check if already running
            if container_info.get('State', {}).get('Running', False):
                return jsonify({'ok': True, 'message': f'Container {container} is already running'})
            
            r = docker_post(f"/containers/{container}/start")
        elif action == 'stop':
            container_info = docker_inspect(container)
            if not container_info:
                return jsonify({
                    'ok': False,
                    'error': f'Container {container} not found'
                }), 404
            
            if not container_info.get('State', {}).get('Running', False):
                return jsonify({'ok': True, 'message': f'Container {container} is already stopped'})
            
            r = docker_post(f"/containers/{container}/stop")

        if r.status_code in (204, 304):
            return jsonify({'ok': True, 'message': f'Container {container} {action}ed successfully'})
        
        # Provide better error messages
        try:
            error_body = r.json() if r.text else {}
            error_msg = error_body.get('message', r.text) if r.text else 'Unknown error'
        except Exception:
            error_msg = r.text if r.text else 'Unknown error'
        
        if r.status_code == 404:
            error_msg = f"Container {container} not found. It may need to be created first."
        elif r.status_code == 409:
            error_msg = f"Container {container} is already in the desired state (already {action}ed)"
        elif r.status_code == 500:
            error_msg = f"Internal server error while {action}ing container {container}: {error_msg}"
        
        return jsonify({'ok': False, 'status': r.status_code, 'error': error_msg}), r.status_code if r.status_code >= 400 else 500
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

# Individual service status endpoints for dashboard
@app.route('/status/oweb', methods=['GET'])
def status_oweb():
    try:
        s = socket.create_connection(('openwebui', 8080), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/n8n', methods=['GET'])
def status_n8n():
    try:
        s = socket.create_connection(('n8n', 5678), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/affine', methods=['GET'])
def status_affine():
    try:
        s = socket.create_connection(('affine', 3010), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/mcp', methods=['GET'])
def status_mcp():
    try:
        s = socket.create_connection(('mcp_gateway', 9002), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/langgraph', methods=['GET'])
def status_langgraph():
    try:
        s = socket.create_connection(('langgraph_supervisor', 9010), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/pihole', methods=['GET'])
def status_pihole():
    try:
        s = socket.create_connection(('pihole', 80), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503


@app.route('/status/dns', methods=['GET'])
def status_dns():
    """Hostname resolution checks via Pi-hole (lf.lan + aliases)."""
    payload = _dns_status_payload()
    return jsonify(payload), (200 if payload.get('ok') else 503)


@app.route('/status/ollama', methods=['GET'])
def status_ollama():
    try:
        s = socket.create_connection(('ollama', 11434), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/litellm', methods=['GET'])
def status_litellm():
    try:
        s = socket.create_connection(('litellm', 4000), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/open-terminal', methods=['GET'])
def status_open_terminal():
    try:
        s = socket.create_connection(('open_terminal', 8000), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/minio', methods=['GET'])
def status_minio():
    try:
        s = socket.create_connection(('minio', 9000), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/qdrant', methods=['GET'])
def status_qdrant():
    try:
        s = socket.create_connection(('qdrant', 6333), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/tika', methods=['GET'])
def status_tika():
    try:
        s = socket.create_connection(('tika', 9998), timeout=2)
        s.close()
        return 'ok', 200
    except Exception:
        return 'error', 503

@app.route('/status/tika-processor', methods=['GET'])
def status_tika_processor():
    info = docker_inspect('tika_minio_processor')
    if info and info.get('State', {}).get('Running', False):
        return 'ok', 200
    return 'error', 503

@app.route('/status/knowledge', methods=['GET'])
def status_knowledge():
    """Shared document hub: MinIO kb-public/general-knowledge/ (+ mcp_shared mirror)."""
    try:
        payload = knowledge_status_payload()
        code = 200 if payload.get('ok') else 503
        slog(
            "INFO",
            "knowledge_status_endpoint",
            outcome="ok" if payload.get("ok") else "degraded",
            doc_count=payload.get("doc_count"),
            object_count=payload.get("object_count"),
        )
        return jsonify(payload), code
    except Exception as e:
        slog("ERROR", "knowledge_status_endpoint", outcome="error", error=type(e).__name__)
        return jsonify({
            'ok': False,
            'bucket': KB_PUBLIC_BUCKET,
            'prefix': f'{KB_PREFIX}/',
            'path': f'{KB_PUBLIC_BUCKET}/{KB_PREFIX}/',
            'error': f'unexpected: {type(e).__name__}',
            'documents': [],
            'doc_count': 0,
            'object_count': 0,
        }), 503


@app.route('/status/vikunja', methods=['GET'])
def status_vikunja():
    if _tcp_up('vikunja', 3456):
        return 'ok', 200
    return 'error', 503


@app.route('/status/ntfy', methods=['GET'])
def status_ntfy():
    if _tcp_up('ntfy', 80):
        return 'ok', 200
    return 'error', 503


@app.route('/status/today', methods=['GET'])
def status_today():
    """Simple Personal OS Today snapshot for the landing strip."""
    try:
        payload = _today_payload()
        slog(
            "INFO",
            "today_status",
            outcome="ok" if payload.get("ok") else "offline",
            due_count=payload.get("due_count"),
            notify_ok=payload.get("notify_ok"),
        )
        return jsonify(payload), 200
    except Exception as e:
        slog("ERROR", "today_status", outcome="error", error=type(e).__name__)
        return jsonify({
            "ok": False,
            "due_count": 0,
            "tasks": [],
            "items": [],
            "can_complete": False,
            "notify_ok": False,
            "topic": NTFY_DEFAULT_TOPIC,
            "error": type(e).__name__,
        }), 500


@app.route('/personal/tasks/<int:task_id>/done', methods=['POST'])
def personal_task_done(task_id):
    """Mark one Vikunja task done with the server's existing credentials. Does not log the title."""
    if task_id <= 0:
        return jsonify({"ok": False, "error": "invalid task"}), 400
    if not _tcp_up("vikunja", 3456):
        return jsonify({"ok": False, "error": "tasks offline"}), 503
    headers = _vikunja_auth_headers()
    if not headers:
        return jsonify({"ok": False, "error": "tasks not signed in"}), 503
    try:
        r = requests.post(
            f"{VIKUNJA_INTERNAL_URL}/api/v1/tasks/{task_id}",
            headers=headers,
            json={"done": True},
            timeout=8,
        )
    except Exception as e:
        slog("ERROR", "task_done", outcome="error", error=type(e).__name__)
        return jsonify({"ok": False, "error": type(e).__name__}), 502
    if r.status_code >= 400:
        slog("WARN", "task_done", outcome="error", status=r.status_code, task_id=task_id)
        return jsonify({"ok": False, "error": "could not complete"}), 502
    slog("INFO", "task_done", outcome="ok", task_id=task_id)
    return jsonify({"ok": True, "id": task_id})


def _inbox_read():
    """Personal inbox items. Returns [] if missing or unreadable. Never logs item text."""
    path = Path(PERSONAL_INBOX_FILE)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as e:
        slog("WARN", "inbox_read", outcome="error", error=type(e).__name__)
        return []
    items = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    clean = []
    for it in items:
        if not isinstance(it, dict) or not it.get("id") or not it.get("title"):
            continue
        clean.append({
            "id": str(it.get("id"))[:40],
            "title": str(it.get("title"))[:200],
            "detail": str(it.get("detail") or "")[:500],
            "source": str(it.get("source") or "")[:80],
            "created_at": str(it.get("created_at") or "")[:40],
            "seen": bool(it.get("seen")),
            "seen_at": str(it.get("seen_at") or "")[:40],
        })
    return clean


def _inbox_write(items):
    path = Path(PERSONAL_INBOX_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"items": list(items)[:200]}), encoding="utf-8")
    os.replace(tmp, path)


@app.route('/personal/inbox', methods=['GET'])
def personal_inbox_get():
    """Automations waiting on a person. Empty until something POSTs. No seeded items."""
    items = _inbox_read()
    unseen = sum(1 for it in items if not it.get("seen"))
    slog("INFO", "inbox_list", outcome="ok", count=len(items), unseen=unseen)
    return jsonify({"ok": True, "items": items, "unseen_count": unseen})


@app.route('/personal/inbox', methods=['POST'])
def personal_inbox_post():
    """Add one inbox item. Title only is required. Does not store token-like fields."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "invalid json"}), 400
    title = str(body.get("title") or "").strip()
    if not title:
        return jsonify({"ok": False, "error": "title required"}), 400
    item = {
        "id": uuid.uuid4().hex[:12],
        "title": title[:200],
        "detail": str(body.get("detail") or body.get("message") or "").strip()[:500],
        "source": str(body.get("source") or "").strip()[:80],
        "created_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        "seen": False,
        "seen_at": "",
    }
    items = _inbox_read()
    items.insert(0, item)
    try:
        _inbox_write(items[:200])
    except Exception as e:
        slog("ERROR", "inbox_add", outcome="error", error=type(e).__name__)
        return jsonify({"ok": False, "error": "store failed"}), 500
    slog("INFO", "inbox_add", outcome="ok", id=item["id"])
    return jsonify({"ok": True, "item": item}), 201


@app.route('/personal/inbox/seen', methods=['POST'])
def personal_inbox_seen():
    """Mark inbox items seen. Body: {id} or {ids:[]} or {all:true}."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "invalid json"}), 400
    mark_all = bool(body.get("all"))
    ids = body.get("ids")
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list):
        ids = []
    one = body.get("id")
    if isinstance(one, str) and one:
        ids.append(one)
    wanted = {str(i)[:40] for i in ids if isinstance(i, str) and i}
    if not mark_all and not wanted:
        return jsonify({"ok": False, "error": "id required"}), 400
    items = _inbox_read()
    updated = 0
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
    for it in items:
        if it.get("seen"):
            continue
        if mark_all or it.get("id") in wanted:
            it["seen"] = True
            it["seen_at"] = now
            updated += 1
    try:
        _inbox_write(items)
    except Exception as e:
        slog("ERROR", "inbox_seen", outcome="error", error=type(e).__name__)
        return jsonify({"ok": False, "error": "store failed"}), 500
    unseen = sum(1 for it in items if not it.get("seen"))
    slog("INFO", "inbox_seen", outcome="ok", updated=updated, unseen=unseen)
    return jsonify({"ok": True, "updated": updated, "unseen_count": unseen})


def _chat_key_configured():
    """True when the house has a real LiteLLM key. The key itself is never returned."""
    key = LITELLM_API_KEY
    if not key or key.startswith("CHANGE_ME") or "CHANGE_ME" in key:
        return False
    return key.startswith("sk-")


def _chat_gateway_up():
    parsed = urllib.parse.urlparse(LITELLM_BASE_URL)
    host = parsed.hostname or "litellm"
    if parsed.port:
        port = parsed.port
    elif parsed.scheme == "https":
        port = 443
    else:
        port = 4000
    return _tcp_up(host, port, timeout=2)


def _chat_availability():
    if not _chat_key_configured():
        return {
            "ok": True,
            "ready": False,
            "error": "no_model",
            "message": "Connect a model in House.",
        }
    if not _chat_gateway_up():
        return {
            "ok": True,
            "ready": False,
            "error": "offline",
            "message": "The model gateway is not reachable.",
        }
    return {"ok": True, "ready": True, "error": None, "message": None}


def _chat_clean_messages(raw):
    if not isinstance(raw, list) or not raw:
        raise ValueError("messages required")
    cleaned = []
    for item in raw[-12:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        cleaned.append({"role": role, "content": content[:4000]})
    if not cleaned or cleaned[-1]["role"] != "user":
        raise ValueError("a user message is required")
    return [{"role": "system", "content": _CHAT_SYSTEM}] + cleaned


def _chat_reply_text(data):
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts).strip()
    return ""


class _ChatStop(Exception):
    """Structured Ask failure. The route turns this into JSON and does not crash."""

    def __init__(self, status, error, message):
        super().__init__(error)
        self.status = status
        self.error = error
        self.message = message


class _ToolsUnsupported(Exception):
    """The configured model rejected the tools payload."""


_ASK_LABELS = {
    "list_due_tasks": "Checked tasks",
    "mark_task_done": "Marked done",
    "list_vault_objects": "Checked files",
}
_ASK_ERROR_LOG = {
    "tasks offline": "tasks_offline",
    "tasks not signed in": "not_signed_in",
    "tasks unavailable": "tasks_unavailable",
    "invalid task": "invalid_task",
    "not found": "not_found",
    "ambiguous": "ambiguous",
    "task id or title required": "invalid_task",
    "unknown tool": "unknown_tool",
    "tool failed": "tool_failed",
    "vault unavailable": "vault_unavailable",
    "could not complete": "not_completed",
}
_ASK_TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "list_due_tasks",
            "description": (
                "List this person's open tasks that have a due date. "
                "Use for questions about their day, what is due, or what is overdue."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "state": {
                        "type": "string",
                        "enum": ["overdue", "today", "upcoming", "due", "all"],
                        "description": "due means overdue or due today. all includes upcoming.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_task_done",
            "description": (
                "Mark one open task done. Use only when the person asked to complete a task. "
                "Pass the id from list_due_tasks, or the task title."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "integer"},
                    "title": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_vault_objects",
            "description": "List file names in the house knowledge vault. Use when they ask about files or documents.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
_ASK_TASK_HINT = re.compile(r"\b(tasks?|overdue|vikunja|checklist)\b|\bdue\b", re.I)
_ASK_DAY_HINT = re.compile(r"\b(my day|the day)\b", re.I)
_ASK_FILE_HINT = re.compile(r"\b(files?|vault|documents?|knowledge)\b", re.I)
_ASK_DONE_HINT = re.compile(r"\b(done|complete|completed|finish|finished|mark)\b", re.I)
_SECRET_TEXT = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.I,
)


def _redact_secrets(text):
    """Strip credentials from text that may be returned or sent back to the model."""
    if not isinstance(text, str) or not text:
        return ""
    out = _SECRET_TEXT.sub("[redacted]", text)
    for secret in (
        CONTROL_TOKEN,
        LITELLM_API_KEY,
        VIKUNJA_PASSWORD,
        VIKUNJA_TOKEN,
        MINIO_SECRET_KEY,
        NTFY_PASSWORD,
        NTFY_TOKEN,
    ):
        if secret and len(secret) >= 6 and secret in out:
            out = out.replace(secret, "[redacted]")
    return out


def _public_chat_model():
    name = LIFEFORGE_CHAT_MODEL
    if not re.fullmatch(r"[A-Za-z0-9_.:/@+-]{1,80}", name or ""):
        return "configured"
    lowered = name.lower()
    if lowered.startswith("sk-") or any(word in lowered for word in ("key", "token", "secret", "password")):
        return "configured"
    return name


def _ask_forced_tool(user_text):
    """Tool to run first when the question is about the day, tasks, or files."""
    text = user_text or ""
    if _ASK_DONE_HINT.search(text):
        return None
    wants_files = _ASK_FILE_HINT.search(text)
    wants_tasks = _ASK_TASK_HINT.search(text) or _ASK_DAY_HINT.search(text)
    if wants_files and not wants_tasks:
        return "list_vault_objects"
    if wants_tasks:
        return "list_due_tasks"
    return None


def _ask_forced_args(user_text, name):
    if name != "list_due_tasks":
        return {}
    low = (user_text or "").lower()
    if "overdue" in low:
        return {"state": "overdue"}
    if "upcoming" in low:
        return {"state": "upcoming"}
    if "my day" in low or "the day" in low:
        return {"state": "due"}
    if re.search(r"\btoday\b", low):
        return {"state": "today"}
    return {"state": "all"}


def _ask_user_text(messages):
    for item in reversed(messages or []):
        if isinstance(item, dict) and item.get("role") == "user" and isinstance(item.get("content"), str):
            return item["content"]
    return ""


def _parse_tool_args(raw):
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw[:2000])
        except ValueError:
            return {}
    else:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    if "state" in data:
        out["state"] = str(data.get("state") or "")[:20]
    if "task_id" in data and data.get("task_id") not in (None, ""):
        out["task_id"] = data.get("task_id")
    if "title" in data:
        out["title"] = str(data.get("title") or "")[:200]
    return out


def _ask_task_row(item):
    return {
        "id": item.get("id"),
        "title": item.get("title"),
        "due": item.get("due"),
        "state": item.get("state"),
    }


def _ask_list_due_tasks(args):
    state = str((args or {}).get("state") or "all").strip().lower()
    if state not in ("overdue", "today", "upcoming", "due", "all"):
        state = "all"
    if not _tcp_up("vikunja", 3456):
        return {"ok": False, "error": "tasks offline", "tasks": []}
    headers = _vikunja_auth_headers()
    if not headers:
        return {"ok": False, "error": "tasks not signed in", "tasks": []}
    items, fetched = _collect_today_items(headers)
    if not fetched:
        return {"ok": False, "error": "tasks unavailable", "tasks": []}
    if state == "due":
        wanted = {"overdue", "today"}
    elif state == "all":
        wanted = {"overdue", "today", "upcoming"}
    else:
        wanted = {state}
    picked = [it for it in items if it.get("state") in wanted][:20]
    return {"ok": True, "count": len(picked), "tasks": [_ask_task_row(it) for it in picked]}


def _ask_open_tasks(headers):
    raw, fetched = _fetch_vikunja_tasks(headers)
    if not fetched:
        return [], False
    now = datetime.datetime.now(datetime.timezone.utc)
    open_tasks = []
    for task in raw:
        if task.get("done"):
            continue
        try:
            task_id = int(task.get("id"))
        except (TypeError, ValueError):
            continue
        title = str(task.get("title") or "Untitled").strip()[:200] or "Untitled"
        due_dt = _parse_due(task.get("due_date") or task.get("dueDate"))
        if due_dt:
            due_iso = due_dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            state = _task_state(due_dt, now)
        else:
            due_iso = ""
            state = "undated"
        open_tasks.append({"id": task_id, "title": title, "due": due_iso, "state": state})
    return open_tasks, True


def _ask_pick_task(open_tasks, args):
    raw_id = (args or {}).get("task_id")
    title_q = str((args or {}).get("title") or "").strip()
    if raw_id not in (None, ""):
        try:
            want = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid task"}
        for task in open_tasks:
            if task["id"] == want:
                return task
        return {"ok": False, "error": "not found"}
    if not title_q:
        return {"ok": False, "error": "task id or title required"}
    low = title_q.lower()
    exact = [task for task in open_tasks if task["title"].lower() == low]
    matches = exact or [task for task in open_tasks if low in task["title"].lower()]
    if not matches:
        return {"ok": False, "error": "not found"}
    if len(matches) > 1:
        return {
            "ok": False,
            "error": "ambiguous",
            "matches": [{"id": task["id"], "title": task["title"]} for task in matches[:5]],
        }
    return matches[0]


def _ask_mark_task_done(args):
    if not _tcp_up("vikunja", 3456):
        return {"ok": False, "error": "tasks offline"}
    headers = _vikunja_auth_headers()
    if not headers:
        return {"ok": False, "error": "tasks not signed in"}
    open_tasks, fetched = _ask_open_tasks(headers)
    if not fetched:
        return {"ok": False, "error": "tasks unavailable"}
    chosen = _ask_pick_task(open_tasks, args)
    if chosen.get("error"):
        return chosen
    try:
        response = requests.post(
            f"{VIKUNJA_INTERNAL_URL}/api/v1/tasks/{chosen['id']}",
            headers=headers,
            json={"done": True},
            timeout=8,
        )
    except Exception as exc:
        slog("ERROR", "task_done", outcome="error", error=type(exc).__name__)
        return {"ok": False, "error": "tool failed"}
    if response.status_code >= 400:
        slog("WARN", "task_done", outcome="error", status=response.status_code)
        return {"ok": False, "error": "could not complete"}
    slog("INFO", "task_done", outcome="ok")
    return {"ok": True, "id": chosen["id"], "title": chosen["title"]}


def _ask_list_vault(_args):
    try:
        payload = knowledge_status_payload()
    except Exception:
        return {"ok": False, "error": "vault unavailable", "names": []}
    docs = payload.get("documents") if isinstance(payload, dict) else None
    if not isinstance(docs, list):
        docs = []
    names = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        name = str(doc.get("name") or "").strip()
        if not name:
            continue
        names.append(name[:180])
        if len(names) >= 20:
            break
    if not (isinstance(payload, dict) and payload.get("ok")) and not names:
        return {"ok": False, "error": "vault unavailable", "names": []}
    return {"ok": True, "count": len(names), "names": names}


def _ask_execute(name, args):
    """Run one house tool. Logs name, outcome, and latency — not arguments or titles."""
    started = time.perf_counter()
    known = name in _ASK_LABELS
    err_code = ""
    try:
        if name == "list_due_tasks":
            result = _ask_list_due_tasks(args)
        elif name == "mark_task_done":
            result = _ask_mark_task_done(args)
        elif name == "list_vault_objects":
            result = _ask_list_vault(args)
        else:
            result = {"ok": False, "error": "unknown tool"}
        if not isinstance(result, dict):
            result = {"ok": False, "error": "tool failed"}
    except Exception as exc:
        result = {"ok": False, "error": "tool failed"}
        err_code = type(exc).__name__
    else:
        if not result.get("ok"):
            err_code = _ASK_ERROR_LOG.get(str(result.get("error") or ""), "error")
    fields = {
        "tool": name if known else "unknown",
        "outcome": "ok" if result.get("ok") else "error",
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
    if err_code:
        fields["error"] = err_code[:40]
    slog("INFO" if result.get("ok") else "WARN", "ask_tool", **fields)
    return result


def _public_tool_result(result):
    if not isinstance(result, dict):
        return {"ok": False, "error": "tool failed"}
    out = {}
    for key in ("ok", "error", "count", "tasks", "names", "id", "title", "matches"):
        if key in result:
            out[key] = result[key]
    return out


def _ask_plain_reply(executed):
    parts = []
    for name, result in executed:
        if not isinstance(result, dict):
            continue
        if not result.get("ok"):
            if name == "list_due_tasks":
                parts.append("I could not check tasks.")
            elif name == "mark_task_done":
                parts.append("I could not mark that task done.")
            elif name == "list_vault_objects":
                parts.append("I could not check files.")
            continue
        if name == "list_due_tasks":
            tasks = [task for task in (result.get("tasks") or []) if isinstance(task, dict)]
            if not tasks:
                parts.append("No matching tasks.")
            else:
                bits = []
                for task in tasks[:8]:
                    title = str(task.get("title") or "Untitled")
                    state = str(task.get("state") or "")
                    bits.append(f"{title} ({state})" if state else title)
                parts.append("Tasks: " + "; ".join(bits) + ".")
        elif name == "mark_task_done":
            parts.append("Marked done: " + str(result.get("title") or "That task") + ".")
        elif name == "list_vault_objects":
            names = [str(item) for item in (result.get("names") or []) if item][:8]
            parts.append("The vault has no files." if not names else "Files: " + ", ".join(names) + ".")
    return " ".join(parts).strip()


def _ask_concrete_names(executed):
    names = []
    for name, result in executed:
        if not isinstance(result, dict) or not result.get("ok"):
            continue
        if name == "list_due_tasks":
            for task in (result.get("tasks") or [])[:8]:
                if isinstance(task, dict):
                    title = str(task.get("title") or "").strip()
                    if title:
                        names.append(title)
        elif name == "mark_task_done":
            title = str(result.get("title") or "").strip()
            if title:
                names.append(title)
        elif name == "list_vault_objects":
            for item in (result.get("names") or [])[:8]:
                text = str(item or "").strip()
                if text:
                    names.append(text)
    return names


def _plain_chat_text(text):
    """Dashboard Ask is plain text. Drop markdown emphasis the model sometimes adds."""
    cleaned = _redact_secrets(text or "")
    cleaned = cleaned.replace("**", "").replace("__", "")
    lines = [re.sub(r"^\s{0,3}#{1,6}\s+", "", line) for line in cleaned.splitlines()]
    return "\n".join(lines).strip()


def _reply_from_turn(text, executed):
    cleaned = _plain_chat_text(text)
    if not executed:
        return cleaned
    needed = _ask_concrete_names(executed)
    facts = _plain_chat_text(_ask_plain_reply(executed))
    folded = cleaned.casefold()
    if needed and not any(label.casefold() in folded for label in needed):
        return facts
    return cleaned or facts


def _choice_message(payload):
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return {}
    message = choices[0].get("message")
    return message if isinstance(message, dict) else {}


def _message_text(message):
    return _chat_reply_text({"choices": [{"message": message if isinstance(message, dict) else {}}]})


def _safe_call_id(raw):
    if isinstance(raw, str):
        cleaned = re.sub(r"[^A-Za-z0-9_\-]", "", raw)[:80]
        if cleaned:
            return cleaned
    return "call_" + uuid.uuid4().hex[:12]


def _normalize_tool_calls(message):
    calls = []
    raw_calls = message.get("tool_calls") if isinstance(message, dict) else None
    if isinstance(raw_calls, list):
        for call in raw_calls[:4]:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") if isinstance(call.get("function"), dict) else {}
            name = fn.get("name") if isinstance(fn.get("name"), str) else call.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            args = fn.get("arguments")
            if args is None:
                args = call.get("arguments")
            if not isinstance(args, str):
                try:
                    args = json.dumps(args or {})
                except TypeError:
                    args = "{}"
            calls.append({
                "id": _safe_call_id(call.get("id")),
                "type": "function",
                "function": {"name": name.strip()[:64], "arguments": args[:2000]},
            })
    if calls:
        return calls
    legacy = message.get("function_call") if isinstance(message, dict) else None
    if isinstance(legacy, dict) and isinstance(legacy.get("name"), str):
        args = legacy.get("arguments")
        if not isinstance(args, str):
            try:
                args = json.dumps(args or {})
            except TypeError:
                args = "{}"
        calls.append({
            "id": "call_" + uuid.uuid4().hex[:12],
            "type": "function",
            "function": {"name": legacy["name"].strip()[:64], "arguments": args[:2000]},
        })
    return calls


def _synthetic_call(name, args):
    return {
        "id": "call_" + uuid.uuid4().hex[:12],
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args or {})},
    }


def _record_ask_actions(actions, name, result):
    if isinstance(result, dict) and result.get("ok"):
        label = _ASK_LABELS.get(name)
        if label and label not in actions:
            actions.append(label)


def _args_for_question(name, args, user_text):
    """Keep a due-date question on the matching task list."""
    args = dict(args or {})
    if name != "list_due_tasks":
        return args
    wanted = _ask_forced_args(user_text, name).get("state")
    state = str(args.get("state") or "").strip().lower()
    if wanted == "overdue" and state in ("", "all", "due"):
        args["state"] = "overdue"
    elif wanted == "today" and state in ("", "all"):
        args["state"] = "today"
    elif wanted and not state:
        args["state"] = wanted
    return args


def _append_tool_results(messages, calls, actions, executed, user_text):
    for call in calls:
        name = call["function"]["name"]
        args = _args_for_question(name, _parse_tool_args(call["function"]["arguments"]), user_text)
        result = _ask_execute(name, args)
        executed.append((name, result))
        _record_ask_actions(actions, name, result)
        blob = _redact_secrets(json.dumps(_public_tool_result(result), ensure_ascii=False)[:4000])
        messages.append({
            "role": "tool",
            "tool_call_id": call["id"],
            "content": blob or "{}",
        })


def _upstream_refused_tools(upstream):
    if upstream.status_code not in (400, 404, 422):
        return False
    try:
        text = (upstream.text or "")[:800].lower()
    except Exception:
        return False
    if "model" in text and any(word in text for word in ("not found", "invalid", "does not exist", "unknown model")):
        return False
    return any(word in text for word in ("tool", "function", "tools"))


def _post_chat(messages, chars, with_tools, tool_choice):
    body = {
        "model": LIFEFORGE_CHAT_MODEL,
        "messages": messages,
        "temperature": 0.4,
        "max_tokens": 800,
    }
    if with_tools:
        body["tools"] = _ASK_TOOL_DEFS
        body["tool_choice"] = tool_choice or "auto"
    try:
        upstream = requests.post(
            f"{LITELLM_BASE_URL}/v1/chat/completions",
            json=body,
            headers={
                "Authorization": f"Bearer {LITELLM_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=20,
        )
    except requests.Timeout:
        slog("WARN", "personal_chat", outcome="timeout", rounds=1)
        raise _ChatStop(503, "offline", "The model gateway is not reachable.")
    except requests.RequestException as exc:
        slog("WARN", "personal_chat", outcome="error", error=type(exc).__name__)
        raise _ChatStop(503, "offline", "The model gateway is not reachable.")
    if upstream.status_code in (401, 403):
        slog("WARN", "personal_chat", outcome="unauthorized", status=upstream.status_code)
        raise _ChatStop(401, "unauthorized", "The house key was refused.")
    if upstream.status_code >= 400:
        if with_tools and _upstream_refused_tools(upstream):
            raise _ToolsUnsupported()
        slog("WARN", "personal_chat", outcome="refused", status=upstream.status_code)
        raise _ChatStop(503, "model_error", "The model gateway refused the request.")
    try:
        payload = upstream.json()
    except ValueError:
        slog("WARN", "personal_chat", outcome="bad_payload")
        raise _ChatStop(503, "model_error", "The model gateway refused the request.")
    if not isinstance(payload, dict):
        slog("WARN", "personal_chat", outcome="bad_payload")
        raise _ChatStop(503, "model_error", "The model gateway refused the request.")
    return payload


def _finish_ask_text(text, executed, chars, rounds):
    reply = _reply_from_turn(text, executed)
    if not reply:
        slog("WARN", "personal_chat", outcome="empty", rounds=rounds)
        raise _ChatStop(503, "model_error", "The reply was empty.")
    slog("INFO", "personal_chat", outcome="ok", rounds=rounds)
    return reply


def _ask_tool_choice(user_text, forced, used_forced):
    """Force a lookup for day, task, and file questions. Leave ordinary chat as plain text."""
    wants_done = bool(_ASK_DONE_HINT.search(user_text or ""))
    if forced and not used_forced:
        return {"type": "function", "function": {"name": forced}}
    if wants_done:
        return "auto"
    if used_forced:
        return "none"
    if _ASK_FILE_HINT.search(user_text or "") or _ASK_TASK_HINT.search(user_text or "") or _ASK_DAY_HINT.search(user_text or ""):
        return "auto"
    return "none"


def _ask_complete(messages, chars):
    actions = []
    executed = []
    user_text = _ask_user_text(messages)
    forced = _ask_forced_tool(user_text)
    used_forced = False
    for round_i in range(_ASK_MAX_ROUNDS):
        tool_choice = _ask_tool_choice(user_text, forced, used_forced)
        payload = _post_chat(messages, chars, True, tool_choice)
        message = _choice_message(payload)
        calls = _normalize_tool_calls(message)
        if forced and not used_forced and not calls:
            calls = [_synthetic_call(forced, _ask_forced_args(user_text, forced))]
        if not calls:
            reply = _finish_ask_text(_message_text(message), executed, chars, round_i + 1)
            return reply, actions, round_i + 1
        used_forced = True
        messages.append({
            "role": "assistant",
            "content": _redact_secrets(_message_text(message)) or None,
            "tool_calls": calls,
        })
        _append_tool_results(messages, calls, actions, executed, user_text)
        if round_i == _ASK_MAX_ROUNDS - 1:
            reply = _finish_ask_text("", executed, chars, _ASK_MAX_ROUNDS)
            return reply, actions, _ASK_MAX_ROUNDS
    reply = _finish_ask_text("", executed, chars, _ASK_MAX_ROUNDS)
    return reply, actions, _ASK_MAX_ROUNDS


def _ask_complete_without_tools(messages, chars):
    """One plain completion. House questions still run the matching read tool first."""
    actions = []
    executed = []
    user_text = _ask_user_text(messages)
    name = _ask_forced_tool(user_text)
    if name:
        result = _ask_execute(name, _ask_forced_args(user_text, name))
        executed.append((name, result))
        _record_ask_actions(actions, name, result)
        note = _redact_secrets(json.dumps(_public_tool_result(result), ensure_ascii=False)[:4000])
        messages.append({
            "role": "system",
            "content": "House data you already checked. Use these titles or file names in the reply. " + (note or "{}"),
        })
    payload = _post_chat(messages, chars, False, None)
    reply = _finish_ask_text(_message_text(_choice_message(payload)), executed, chars, 1)
    return reply, actions, 1


def _ask_turn(messages):
    """One Ask turn. Same tool loop typed chat uses."""
    chars = sum(len(item.get("content") or "") for item in messages if isinstance(item.get("content"), str))
    try:
        return _ask_complete(messages, chars)
    except _ToolsUnsupported:
        return _ask_complete_without_tools(messages, chars)


_VOICE_MIME = {
    "audio/webm": "audio.webm",
    "video/webm": "audio.webm",
    "audio/wav": "audio.wav",
    "audio/wave": "audio.wav",
    "audio/x-wav": "audio.wav",
    "audio/mp4": "audio.mp4",
    "video/mp4": "audio.mp4",
    "audio/m4a": "audio.m4a",
    "audio/x-m4a": "audio.m4a",
    "audio/aac": "audio.m4a",
    "audio/mpeg": "audio.mp3",
    "audio/mp3": "audio.mp3",
    "audio/ogg": "audio.ogg",
    "application/ogg": "audio.ogg",
}
_VOICE_FAIL = {
    "unavailable": (503, "transcription_unavailable", "Voice transcription is not available."),
    "unauthorized": (503, "transcription_unavailable", "Voice transcription is not available."),
    "timeout": (503, "transcription_failed", "This recording could not be transcribed."),
    "error": (503, "transcription_failed", "This recording could not be transcribed."),
    "refused": (503, "transcription_failed", "This recording could not be transcribed."),
    "bad_payload": (503, "transcription_failed", "This recording could not be transcribed."),
}


def _voice_log(outcome, **fields):
    slog("INFO" if outcome == "ok" else "WARN", "personal_ask_voice", outcome=outcome, **fields)


def _wav_seconds(blob):
    if len(blob) < 44 or blob[0:4] != b"RIFF" or blob[8:12] != b"WAVE":
        return None
    i = 12
    rate = channels = bits = None
    data_len = None
    while i + 8 <= len(blob):
        cid = blob[i:i + 4]
        size = int.from_bytes(blob[i + 4:i + 8], "little")
        start = i + 8
        if cid == b"fmt " and size >= 16 and start + 16 <= len(blob):
            channels = int.from_bytes(blob[start + 2:start + 4], "little")
            rate = int.from_bytes(blob[start + 4:start + 8], "little")
            bits = int.from_bytes(blob[start + 14:start + 16], "little")
        elif cid == b"data":
            data_len = size if start + size <= len(blob) else max(0, len(blob) - start)
            break
        step = size + (size & 1)
        if step <= 0:
            break
        i = start + step
    if not rate or not channels or not bits or data_len is None or bits % 8:
        return None
    frame = rate * channels * (bits // 8)
    if frame <= 0:
        return None
    return round(data_len / float(frame), 2)


def _sniff_audio(blob):
    if len(blob) >= 12 and blob[0:4] == b"RIFF" and blob[8:12] == b"WAVE":
        return "audio/wav", "audio.wav"
    if blob.startswith(b"\x1aE\xdf\xa3"):
        return "audio/webm", "audio.webm"
    if len(blob) > 11 and blob[4:8] == b"ftyp":
        return "audio/mp4", "audio.mp4"
    if blob.startswith(b"OggS"):
        return "audio/ogg", "audio.ogg"
    if blob.startswith(b"ID3") or (len(blob) > 1 and blob[0] == 0xFF and (blob[1] & 0xE0) == 0xE0):
        return "audio/mpeg", "audio.mp3"
    return None, None


def _voice_named(content_type, blob):
    raw = (content_type or "").split(";", 1)[0].strip().lower()
    if raw in _VOICE_MIME:
        return raw, _VOICE_MIME[raw]
    if raw in ("", "application/octet-stream"):
        return _sniff_audio(blob)
    return None, None


def _voice_take_upload():
    """Return ((blob, content_type, filename, wav_seconds), None) or (None, (response, status))."""
    length = request.content_length
    if length is not None and length > VOICE_MAX_BYTES + 65536:
        return None, (jsonify({
            "ok": False,
            "error": "too_large",
            "message": "The clip is too large.",
        }), 413)
    upload = request.files.get("audio") or request.files.get("file")
    if upload is None:
        return None, (jsonify({
            "ok": False,
            "error": "invalid_audio",
            "message": "Send an audio clip.",
        }), 400)
    blob = upload.read(VOICE_MAX_BYTES + 1) or b""
    if not blob:
        return None, (jsonify({
            "ok": False,
            "error": "invalid_audio",
            "message": "The recording was empty.",
        }), 400)
    if len(blob) > VOICE_MAX_BYTES:
        return None, (jsonify({
            "ok": False,
            "error": "too_large",
            "message": "The clip is too large.",
        }), 413)
    content_type, filename = _voice_named(getattr(upload, "content_type", "") or "", blob)
    if not filename:
        return None, (jsonify({
            "ok": False,
            "error": "unsupported_audio",
            "message": "This recording format is not supported.",
        }), 415)
    return (blob, content_type, filename, _wav_seconds(blob)), None


def _voice_prior_messages():
    raw = request.form.get("messages") or ""
    if not raw or len(raw) > 100000:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def _transcribe_clip(blob, filename, content_type):
    """Transcribe via LiteLLM. Returns text, duration, latency_ms, error code.
    The text is never logged.
    """
    if not LITELLM_API_KEY or not VOICE_TRANSCRIBE_URL:
        return "", None, 0, "unavailable"
    started = time.perf_counter()
    try:
        upstream = requests.post(
            VOICE_TRANSCRIBE_URL,
            files={"file": (filename, blob, content_type)},
            data={"model": VOICE_TRANSCRIBE_MODEL, "response_format": "verbose_json"},
            headers={"Authorization": f"Bearer {LITELLM_API_KEY}"},
            timeout=60,
        )
    except requests.Timeout:
        return "", None, int((time.perf_counter() - started) * 1000), "timeout"
    except requests.RequestException:
        return "", None, int((time.perf_counter() - started) * 1000), "error"
    elapsed = int((time.perf_counter() - started) * 1000)
    if upstream.status_code in (401, 403):
        return "", None, elapsed, "unauthorized"
    if upstream.status_code >= 400:
        return "", None, elapsed, "refused"
    try:
        payload = upstream.json()
    except ValueError:
        return "", None, elapsed, "bad_payload"
    if not isinstance(payload, dict):
        return "", None, elapsed, "bad_payload"
    text = payload.get("text") if isinstance(payload.get("text"), str) else ""
    duration = payload.get("duration")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        duration = None
    elif duration < 0 or duration > 3600:
        duration = None
    else:
        duration = float(duration)
    return text.strip(), duration, elapsed, None


@app.route('/personal/chat', methods=['GET'])
def personal_chat_status():
    """Whether Ask can call LiteLLM. Never includes the key."""
    status = _chat_availability()
    slog(
        "INFO",
        "personal_chat_status",
        outcome="ready" if status.get("ready") else "unavailable",
        error=status.get("error"),
    )
    return jsonify(status)


@app.route('/personal/chat', methods=['POST'])
def personal_chat():
    """Ask turn via LiteLLM, with a short tool loop for tasks and vault names. Message text is not logged."""
    status = _chat_availability()
    if not status.get("ready"):
        slog("INFO", "personal_chat", outcome="unavailable", error=status.get("error"))
        return jsonify({
            "ok": False,
            "error": status.get("error"),
            "message": status.get("message"),
        }), 503
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({
            "ok": False,
            "error": "invalid json",
            "message": "Send a JSON object with messages.",
        }), 400
    try:
        messages = _chat_clean_messages(body.get("messages"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": "invalid message", "message": str(exc)}), 400
    if not _CHAT_SLOT.acquire(blocking=False):
        return jsonify({
            "ok": False,
            "error": "busy",
            "message": "The house is already answering.",
        }), 503
    try:
        text, actions, _rounds = _ask_turn(messages)
    except _ChatStop as stop:
        return jsonify({
            "ok": False,
            "error": stop.error,
            "message": stop.message,
        }), stop.status
    except Exception as exc:
        slog("ERROR", "personal_chat", outcome="error", error=type(exc).__name__)
        return jsonify({
            "ok": False,
            "error": "model_error",
            "message": "The model gateway refused the request.",
        }), 503
    finally:
        _CHAT_SLOT.release()
    return jsonify({
        "ok": True,
        "message": {"role": "assistant", "content": text[:12000]},
        "model": _public_chat_model(),
        "actions": actions,
    })


@app.route('/personal/ask/voice', methods=['POST'])
def personal_ask_voice():
    """Transcribe a short clip through LiteLLM, then the same Ask turn as typed chat.

    Same gate as /personal/chat (nginx allowlist; no control token). Logs sizes and
    latencies only — never the audio, the transcript, or the reply.
    """
    taken, err = _voice_take_upload()
    if err is not None:
        _voice_log("rejected", status=err[1])
        return err
    blob, content_type, filename, wav_seconds = taken
    text, api_seconds, transcribe_ms, terr = _transcribe_clip(blob, filename, content_type)
    audio_seconds = api_seconds if api_seconds is not None else wav_seconds
    fields = {"audio_bytes": len(blob), "transcribe_ms": transcribe_ms}
    if audio_seconds is not None:
        fields["audio_seconds"] = audio_seconds
    if terr:
        status, error, message = _VOICE_FAIL.get(terr, _VOICE_FAIL["error"])
        _voice_log("error", error=error, status=status, **fields)
        return jsonify({"ok": False, "error": error, "message": message}), status
    if not text:
        _voice_log("empty", error="empty_transcript", **fields)
        return jsonify({
            "ok": False,
            "error": "empty_transcript",
            "message": "No speech was heard.",
        }), 422
    spoken = text[:4000]
    try:
        messages = _chat_clean_messages(_voice_prior_messages() + [{"role": "user", "content": spoken}])
    except ValueError:
        try:
            messages = _chat_clean_messages([{"role": "user", "content": spoken}])
        except ValueError:
            _voice_log("error", error="invalid_message", **fields)
            return jsonify({
                "ok": False,
                "error": "invalid_message",
                "message": "That recording could not be asked.",
                "transcript": spoken,
            }), 400
    if not _CHAT_SLOT.acquire(blocking=False):
        _voice_log("busy", error="busy", **fields)
        return jsonify({
            "ok": False,
            "error": "busy",
            "message": "The house is already answering.",
            "transcript": spoken,
        }), 503
    ask_started = time.perf_counter()
    try:
        reply, actions, _rounds = _ask_turn(messages)
    except _ChatStop as stop:
        _voice_log(
            "error",
            error=stop.error,
            status=stop.status,
            ask_ms=int((time.perf_counter() - ask_started) * 1000),
            **fields,
        )
        return jsonify({
            "ok": False,
            "error": stop.error,
            "message": stop.message,
            "transcript": spoken,
        }), stop.status
    except Exception as exc:
        _voice_log(
            "error",
            error=type(exc).__name__,
            ask_ms=int((time.perf_counter() - ask_started) * 1000),
            **fields,
        )
        return jsonify({
            "ok": False,
            "error": "model_error",
            "message": "The model gateway refused the request.",
            "transcript": spoken,
        }), 503
    finally:
        _CHAT_SLOT.release()
    _voice_log("ok", ask_ms=int((time.perf_counter() - ask_started) * 1000), **fields)
    return jsonify({
        "ok": True,
        "transcript": spoken,
        "message": {"role": "assistant", "content": reply[:12000]},
        "model": _public_chat_model(),
        "actions": actions,
    })


@app.route('/personal/notify-test', methods=['POST'])
def personal_notify_test():
    """Send a short test notification to the default ntfy topic (CONTROL_TOKEN required)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    if not _tcp_up('ntfy', 80):
        return jsonify({'ok': False, 'error': 'ntfy offline — start with: docker compose --profile personal-os up -d ntfy'}), 503
    headers = _ntfy_auth_headers()
    headers['Title'] = 'TU Personal OS'
    headers['Tags'] = 'white_check_mark'
    try:
        r = requests.post(
            f"{NTFY_INTERNAL_URL}/{NTFY_DEFAULT_TOPIC}",
            data=b"Test notification from LifeForge Personal OS",
            headers=headers,
            timeout=10,
        )
        if r.status_code >= 400:
            slog("ERROR", "notify_test", outcome="error", status=r.status_code)
            return jsonify({'ok': False, 'error': f'ntfy HTTP {r.status_code}'}), 502
        slog("INFO", "notify_test", outcome="ok", topic=NTFY_DEFAULT_TOPIC)
        return jsonify({'ok': True, 'topic': NTFY_DEFAULT_TOPIC})
    except Exception as e:
        slog("ERROR", "notify_test", outcome="error", error=type(e).__name__)
        return jsonify({'ok': False, 'error': type(e).__name__}), 502


def _restart_gluetun_if_running():
    """Best-effort restart so Gluetun reloads gluetun.env after activate/upload."""
    try:
        info = docker_inspect("gluetun")
        if not info or not info.get("State", {}).get("Running"):
            return False
        r = docker_post("/containers/gluetun/restart?t=10")
        return r.status_code in (200, 204, 304)
    except Exception:
        return False


@app.route('/assistant/artifacts', methods=['GET'])
def assistant_artifacts():
    """Landing artifact panel: tables + simple chart series from live status (no secrets)."""
    today = {}
    try:
        today = _today_payload()
    except Exception:
        today = {}
    mem_total = mem_used = disk_free = disk_total = 0
    try:
        meminfo = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':', 1)
                meminfo[k.strip()] = v.strip()

        def _mb(s):
            try:
                return int(s.split()[0]) // 1024
            except Exception:
                return 0

        mem_total = _mb(meminfo.get('MemTotal', '0 kB'))
        mem_free = _mb(meminfo.get('MemAvailable', '0 kB'))
        mem_used = max(0, mem_total - mem_free)
        st = os.statvfs('/')
        disk_total = (st.f_blocks * st.f_frsize) // (1024 * 1024)
        disk_free = (st.f_bavail * st.f_frsize) // (1024 * 1024)
    except Exception:
        pass

    rows = [
        {"service": "Open WebUI", "up": _tcp_up("openwebui", 8080), "role": "chat"},
        {"service": "MCP Gateway", "up": _tcp_up("mcp_gateway", 9002), "role": "tools"},
        {"service": "LangGraph", "up": _tcp_up("langgraph_supervisor", 9010), "role": "HITL"},
        {"service": "n8n", "up": _tcp_up("n8n", 5678), "role": "automations"},
        {"service": "Vikunja", "up": _tcp_up("vikunja", 3456), "role": "tasks"},
        {"service": "ntfy", "up": _tcp_up("ntfy", 80), "role": "notify"},
        {"service": "Pocket ID", "up": _tcp_up("pocket_id", 1411) or _container_running("pocket_id"), "role": "SSO"},
        {"service": "Workshop", "up": _container_running("workshop_sandbox"), "role": "sandbox"},
        {"service": "MinIO", "up": _tcp_up("minio", 9000), "role": "KB"},
        {"service": "Pi-hole", "up": _tcp_up("pihole", 80), "role": "DNS"},
    ]
    up_count = sum(1 for r in rows if r["up"])
    payload = {
        "ok": True,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "table": {
            "columns": ["service", "up", "role"],
            "rows": rows,
        },
        "charts": [
            {
                "id": "service_health",
                "title": "Services up",
                "type": "bar",
                "labels": ["up", "down"],
                "values": [up_count, max(0, len(rows) - up_count)],
                "unit": "count",
            },
            {
                "id": "memory",
                "title": "Memory used",
                "type": "bar",
                "labels": ["used_mb", "free_mb"],
                "values": [mem_used, max(0, mem_total - mem_used)],
                "unit": "MB",
            },
            {
                "id": "disk",
                "title": "Disk free",
                "type": "bar",
                "labels": ["used_mb", "free_mb"],
                "values": [max(0, disk_total - disk_free), disk_free],
                "unit": "MB",
            },
        ],
        "today": {
            "due_count": today.get("due_count", 0),
            "notify_ok": today.get("notify_ok"),
            "ok": today.get("ok"),
        },
    }
    slog("INFO", "assistant_artifacts", outcome="ok", up=up_count, total=len(rows))
    return jsonify(payload)


@app.route('/personal/vpn/status', methods=['GET'])
@app.route('/vpn/status', methods=['GET'])
def personal_vpn_status():
    """List stored WireGuard configs + rotation state (CONTROL_TOKEN). Never returns PrivateKey."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    if not _vpn_conf:
        return jsonify({'ok': False, 'error': 'vpn_conf_lib unavailable'}), 503
    try:
        rot = _vpn_rotation_public()
        prov = _provider_vpn_payload()
        rot["healthy"] = bool(prov.get("provider_up"))
        rot["provider_status"] = prov.get("status")
        rot["provider_public_ip"] = prov.get("public_ip")
        rot["gluetun_running"] = bool(prov.get("gluetun_running"))
        slog("INFO", "vpn_status", outcome="ok", pool_size=rot.get("pool_size"), active=rot.get("active"))
        return jsonify({'ok': True, **rot})
    except Exception as e:
        slog("ERROR", "vpn_status", outcome="error", error=type(e).__name__)
        return jsonify({'ok': False, 'error': type(e).__name__}), 500


@app.route('/personal/vpn/upload', methods=['POST'])
@app.route('/vpn/upload', methods=['POST'])
def personal_vpn_upload():
    """Upload a WireGuard .conf into the pool (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    if not _vpn_conf:
        return jsonify({'ok': False, 'error': 'vpn_conf_lib unavailable'}), 503
    try:
        f = request.files.get('file') or request.files.get('conf')
        filename = None
        text = None
        if f and f.filename:
            filename = Path(f.filename).name
            text = f.read().decode('utf-8', errors='replace')
        else:
            body = request.get_json(silent=True) or {}
            text = body.get('content') or body.get('conf')
            filename = body.get('filename') or body.get('name') or 'uploaded.conf'
        if not text:
            return jsonify({'ok': False, 'error': 'missing file or content'}), 400
        if not filename.lower().endswith('.conf'):
            filename = f"{filename}.conf" if '.' not in filename else filename
        make_primary = str(request.form.get('primary') or (request.get_json(silent=True) or {}).get('primary') or '').lower() in (
            '1', 'true', 'yes',
        )
        # Auto-primary when pool empty
        root = _vpn_configs_root()
        if not _vpn_conf.list_pool_names(root):
            make_primary = True
        summary = _vpn_conf.store_conf(text, filename, root, make_primary=make_primary)
        restarted = False
        if summary.get('active'):
            restarted = _restart_gluetun_if_running()
        slog("INFO", "vpn_upload", outcome="ok", name=summary.get("name"), active=summary.get("active"))
        return jsonify({'ok': True, 'config': summary, 'gluetun_restarted': restarted})
    except ValueError as e:
        slog("WARN", "vpn_upload", outcome="reject", error=str(e)[:120])
        return jsonify({'ok': False, 'error': str(e)}), 400
    except Exception as e:
        slog("ERROR", "vpn_upload", outcome="error", error=type(e).__name__)
        return jsonify({'ok': False, 'error': type(e).__name__}), 500


@app.route('/personal/vpn/activate', methods=['POST'])
@app.route('/vpn/activate', methods=['POST'])
def personal_vpn_activate():
    """Set active (and primary) WireGuard conf; rewrite gluetun.env (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    if not _vpn_conf:
        return jsonify({'ok': False, 'error': 'vpn_conf_lib unavailable'}), 503
    body = request.get_json(silent=True) or {}
    name = (body.get('name') or body.get('filename') or request.form.get('name') or '').strip()
    as_primary = str(body.get('primary', True)).lower() not in ('0', 'false', 'no')
    if not name:
        return jsonify({'ok': False, 'error': 'name required'}), 400
    try:
        summary = _vpn_conf.activate_conf(name, _vpn_configs_root(), as_primary=as_primary)
        restarted = _restart_gluetun_if_running()
        slog("INFO", "vpn_activate", outcome="ok", name=summary.get("name"), gluetun_restarted=restarted)
        return jsonify({'ok': True, 'config': summary, 'gluetun_restarted': restarted})
    except FileNotFoundError:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    except ValueError as e:
        return jsonify({'ok': False, 'error': str(e)}), 400
    except Exception as e:
        slog("ERROR", "vpn_activate", outcome="error", error=type(e).__name__)
        return jsonify({'ok': False, 'error': type(e).__name__}), 500


@app.route('/personal/vpn/delete', methods=['POST'])
@app.route('/vpn/delete', methods=['POST'])
def personal_vpn_delete():
    """Remove a WireGuard conf from the pool (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    if not _vpn_conf:
        return jsonify({'ok': False, 'error': 'vpn_conf_lib unavailable'}), 503
    body = request.get_json(silent=True) or {}
    name = (body.get('name') or body.get('filename') or request.form.get('name') or '').strip()
    if not name:
        return jsonify({'ok': False, 'error': 'name required'}), 400
    try:
        result = _vpn_conf.delete_conf(name, _vpn_configs_root())
        restarted = False
        if result.get('active'):
            restarted = _restart_gluetun_if_running()
        slog("INFO", "vpn_delete", outcome="ok", name=name, active=result.get("active"))
        return jsonify({'ok': True, **result, 'gluetun_restarted': restarted})
    except FileNotFoundError:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    except ValueError as e:
        return jsonify({'ok': False, 'error': str(e)}), 400
    except Exception as e:
        slog("ERROR", "vpn_delete", outcome="error", error=type(e).__name__)
        return jsonify({'ok': False, 'error': type(e).__name__}), 500

@app.route('/personal/publish', methods=['GET'])
def personal_publish_list():
    """List published lf.lan apps (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    with _PUBLISH_LOCK:
        try:
            apps = _publish_load()
        except ValueError as exc:
            return jsonify({'ok': False, 'error': str(exc)}), 500
    return jsonify({'ok': True, 'apps': [_publish_public(app) for app in apps]})


@app.route('/personal/publish', methods=['POST'])
def personal_publish_add():
    """Publish or update one label under lf.lan (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'expected a JSON object'}), 400
    try:
        name = _publish_name(body.get("name"))
        port = _publish_port(body.get("port"))
        upstream = _publish_upstream(body.get("upstream"))
    except ValueError as exc:
        raw_name = body.get("name")
        log_app = None
        if isinstance(raw_name, str):
            candidate = raw_name.strip().lower()
            if candidate and len(candidate) <= 40 and re.fullmatch(r"[a-z0-9.-]+", candidate):
                log_app = candidate
        slog("WARN", "publish", outcome="reject", error=str(exc)[:160], **({"app": log_app} if log_app else {}))
        return jsonify({'ok': False, 'error': str(exc)}), 400
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with _PUBLISH_LOCK:
        try:
            apps = _publish_load()
        except ValueError as exc:
            return jsonify({'ok': False, 'error': str(exc)}), 500
        updated = False
        for app in apps:
            if app["name"] == name:
                app["port"] = port
                app["upstream"] = upstream
                app["updated_at"] = now
                updated = True
                break
        if not updated:
            if len(apps) >= PUBLISH_MAX_APPS:
                return jsonify({'ok': False, 'error': 'too many published apps'}), 400
            apps.append({
                "name": name,
                "port": port,
                "upstream": upstream,
                "updated_at": now,
            })
        apps.sort(key=lambda app: app["name"])
        try:
            _publish_commit(apps)
        except ValueError as exc:
            slog("ERROR", "publish", outcome="error", app=name, port=port, error=str(exc)[:160])
            return jsonify({'ok': False, 'error': str(exc)}), 500
        public = _publish_public(next(app for app in apps if app["name"] == name))
    slog("INFO", "publish", outcome="ok", app=name, port=port, upstream=upstream, updated=updated)
    return jsonify({'ok': True, 'app': public})


@app.route('/personal/publish/remove', methods=['POST'])
def personal_publish_remove():
    """Remove one published label (CONTROL_TOKEN)."""
    if not _authorized(request):
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'expected a JSON object'}), 400
    try:
        name = _publish_name(body.get("name"))
    except ValueError as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 400
    with _PUBLISH_LOCK:
        try:
            apps = _publish_load()
        except ValueError as exc:
            return jsonify({'ok': False, 'error': str(exc)}), 500
        kept = [app for app in apps if app["name"] != name]
        if len(kept) == len(apps):
            return jsonify({'ok': False, 'error': 'not found'}), 404
        try:
            _publish_commit(kept)
        except ValueError as exc:
            slog("ERROR", "publish_remove", outcome="error", app=name, error=str(exc)[:160])
            return jsonify({'ok': False, 'error': str(exc)}), 500
    slog("INFO", "publish_remove", outcome="ok", app=name)
    return jsonify({'ok': True, 'removed': name})


@app.route('/status/pdf-processing', methods=['GET'])
def status_pdf_processing():
    """Get current PDF processing status from tika-minio-processor"""
    try:
        status_file = '/tmp/tika-processing-status.json'
        if os.path.exists(status_file):
            try:
                with open(status_file, 'r') as f:
                    status = json.load(f)
                # Check if status is recent (within last 30 minutes)
                last_update_str = status.get('last_update') or '1970-01-01T00:00:00'
                try:
                    last_update = datetime.datetime.fromisoformat(last_update_str.replace('Z', '+00:00'))
                except ValueError:
                    # Fallback for older Python versions
                    last_update = datetime.datetime.strptime(last_update_str.split('.')[0], '%Y-%m-%dT%H:%M:%S')
                
                # If status is stale (older than 30 minutes), mark as idle
                if datetime.datetime.now() - last_update < datetime.timedelta(minutes=30):
                    return jsonify(status)
                else:
                    # Stale status - return idle
                    return jsonify({
                        'processing': False,
                        'current_file': None,
                        'progress': 0,
                        'status': 'idle',
                        'error': None
                    })
            except (json.JSONDecodeError, ValueError) as e:
                # Invalid JSON or date format
                return jsonify({
                    'processing': False,
                    'current_file': None,
                    'progress': 0,
                    'status': 'idle',
                    'error': f'Invalid status file format: {str(e)}'
                })
            except (IOError, OSError) as e:
                # File read error
                return jsonify({
                    'processing': False,
                    'current_file': None,
                    'progress': 0,
                    'status': 'idle',
                    'error': f'Failed to read status file: {str(e)}'
                })
        
        # Return empty status if no file
        return jsonify({
            'processing': False,
            'current_file': None,
            'progress': 0,
            'status': 'idle',
            'error': None
        })
    except Exception as e:
        return jsonify({
            'processing': False,
            'current_file': None,
            'progress': 0,
            'status': 'idle',
            'error': f'Unexpected error: {str(e)}'
        }), 500

@app.route('/health', methods=['GET'])
def health():
    return 'ok', 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=9001)