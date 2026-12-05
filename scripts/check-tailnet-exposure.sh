#!/usr/bin/env bash
# Fail if Tailscale Serve or the ts_lar sidecars expose anything outside the S1 allowlist.
# S1.4: also fail if Taildrive shares leave /srv/lar, include the repo, or can write
# without the owner applying the example policy. This script never shares a path.
# Usage: scripts/check-tailnet-exposure.sh [--compose FILE] [--serve DIR] [--policy FILE] [--shares FILE]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 - "$ROOT" "$@" <<'PY'
import json
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

root = Path(sys.argv[1])
args = sys.argv[2:]
compose_path = root / "docker-compose.yml"
serve_dir = root / "tailscale" / "serve"
policy_path = root / "tailscale" / "policy.example.hujson"
shares_path = root / "tailscale" / "drive" / "shares.json"
default_serve = True
i = 0
while i < len(args):
    if args[i] == "--compose" and i + 1 < len(args):
        compose_path = Path(args[i + 1])
        i += 2
        continue
    if args[i] == "--serve" and i + 1 < len(args):
        serve_dir = Path(args[i + 1])
        default_serve = False
        i += 2
        continue
    if args[i] == "--policy" and i + 1 < len(args):
        policy_path = Path(args[i + 1])
        i += 2
        continue
    if args[i] == "--shares" and i + 1 < len(args):
        shares_path = Path(args[i + 1])
        i += 2
        continue
    print(f"unknown argument: {args[i]}", file=sys.stderr)
    sys.exit(2)

# handler path, upstream host:port, proxy path
ALLOW = {
    "lar.json": {
        ("/", "172.20.0.14:8080", "/"),
        ("/v1/", "172.20.0.28:4000", "/v1/"),
        ("/lar/", "172.29.0.2:8088", "/lar/"),
        ("/d/", "172.29.0.2:8088", "/d/"),
    },
    "lar-app.json": {
        ("/", "172.29.0.2:8088", "/"),
    },
}
LITELLM = "172.20.0.28:4000"


class Node(dict):
    def __init__(self, pairs):
        super().__init__()
        self.dup_keys = []
        seen = set()
        for key, value in pairs:
            if key in seen:
                self.dup_keys.append(key)
            seen.add(key)
            self[key] = value


def loads(text):
    return json.loads(text, object_pairs_hook=Node)


def norm_path(path):
    if not path or path == "":
        return "/"
    return path if path.startswith("/") else "/" + path


violations = []

if default_serve:
    for name in ("lar.json", "lar-app.json"):
        if not (serve_dir / name).is_file():
            violations.append(f"missing tailscale/serve/{name}")

files = sorted(serve_dir.glob("*.json")) if serve_dir.is_dir() else []
if not files:
    violations.append(f"no serve config in {serve_dir}")

for path in files:
    try:
        doc = loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        violations.append(f"{path.name}: invalid JSON ({exc.msg})")
        continue
    if path.name not in ALLOW:
        violations.append(f"{path.name}: unknown serve config")
        continue
    allow = ALLOW[path.name]
    funnel = doc.get("AllowFunnel")
    if isinstance(funnel, dict):
        for host, flag in funnel.items():
            if flag is True:
                violations.append(f"{path.name}: AllowFunnel true for {host}")
    web = doc.get("Web")
    if not isinstance(web, dict):
        violations.append(f"{path.name}: missing Web handlers")
        continue
    for endpoint, block in web.items():
        if not isinstance(block, dict):
            continue
        handlers = block.get("Handlers")
        if not isinstance(handlers, Node) and not isinstance(handlers, dict):
            violations.append(f"{path.name}: {endpoint} has no Handlers")
            continue
        if isinstance(handlers, Node):
            for dup in handlers.dup_keys:
                violations.append(f"{path.name}: path {dup} claimed twice")
        for handler_path, spec in handlers.items():
            proxy = spec.get("Proxy") if isinstance(spec, dict) else None
            if not isinstance(proxy, str):
                violations.append(f"{path.name}: {handler_path} has no Proxy")
                continue
            parsed = urlparse(proxy)
            host = parsed.netloc
            proxy_path = norm_path(parsed.path)
            if host == LITELLM and handler_path != "/v1/":
                violations.append(f"{path.name}: LiteLLM mounted on {handler_path} instead of /v1/")
            if (handler_path, host, proxy_path) not in allow:
                violations.append(f"{path.name}: upstream {proxy} for {handler_path} is not allowlisted")


def service_block(text, name):
    lines = text.splitlines()
    start = None
    prefix = f"  {name}:"
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            start = index + 1
            break
    if start is None:
        return None
    block = []
    for line in lines[start:]:
        if line.startswith("  ") and not line.startswith("   ") and line.strip() and not line.strip().startswith("#"):
            break
        block.append(line)
    return "\n".join(block)


if not compose_path.is_file():
    violations.append(f"missing compose file {compose_path}")
else:
    text = compose_path.read_text(encoding="utf-8")
    for name in ("ts_lar", "ts_lar_app"):
        block = service_block(text, name)
        if block is None:
            violations.append(f"docker-compose.yml: missing service {name}")
            continue
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("ports:"):
                violations.append(f"docker-compose.yml: {name} has a ports key")
                break
        userspace = None
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("TS_USERSPACE:"):
                userspace = stripped.split(":", 1)[1].strip().strip("\"'")
                break
        if userspace != "true":
            violations.append(f"docker-compose.yml: {name} TS_USERSPACE is {userspace!r}, want \"true\"")
        for line in block.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "/srv/lar" in stripped or "/home/srv/tu-vm" in stripped:
                violations.append(
                    f"docker-compose.yml: {name} mounts a Taildrive or repo path ({stripped})"
                )
            if re.match(r"^[A-Za-z0-9_]*DRIVE[A-Za-z0-9_]*\s*:", stripped):
                violations.append(
                    f"docker-compose.yml: {name} sets a Taildrive env ({stripped})"
                )


# Two named shares. Anything else, including a writable mount, is a violation.
EXPECTED_SHARES = {
    "lar-inbox": ("/srv/lar/inbox", "rw"),
    "lar-outbox": ("/srv/lar/outbox", "ro"),
}
REQUIRED_DENY = ["/home/srv/tu-vm", ".env", "ssl/", "vpn/", "volumes"]
SHARE_KEYS = {"version", "apply", "human_gate", "shares", "deny", "note"}
SHARE_ENTRY_KEYS = {"name", "path", "access", "human_gate"}
APPLY_NEVER = "never"
GATE_POLICY = "admin_console_policy"
GATE_REQUIRED = "required"


def strip_hujson(text):
    out = []
    i = 0
    in_str = False
    esc = False
    while i < len(text):
        char = text[i]
        if in_str:
            out.append(char)
            if esc:
                esc = False
            elif char == "\\":
                esc = True
            elif char == '"':
                in_str = False
            i += 1
            continue
        if char == '"':
            in_str = True
            out.append(char)
            i += 1
            continue
        if text.startswith("//", i):
            newline = text.find("\n", i)
            if newline < 0:
                break
            i = newline
            continue
        out.append(char)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def denied_share_path(path):
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        return "path is not an absolute directory"
    parts = path.split("/")
    if ".." in parts or "." in parts:
        return "path traversal"
    norm = posixpath.normpath(path)
    if norm == "/home/srv/tu-vm" or norm.startswith("/home/srv/tu-vm/"):
        return "repo checkout /home/srv/tu-vm"
    named = [part for part in norm.split("/") if part]
    if any(part == ".env" or part.startswith(".env") for part in named):
        return ".env"
    if "ssl" in named:
        return "ssl/"
    if "vpn" in named:
        return "vpn/"
    if "volumes" in named:
        return "volumes"
    if norm not in ("/srv/lar/inbox", "/srv/lar/outbox"):
        if not norm.startswith("/srv/lar/"):
            return "not under /srv/lar"
        return "not one of the two named shares"
    return None


def check_shares(path):
    if not path.is_file():
        violations.append(f"missing Taildrive shares {path}")
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        violations.append(f"{path.name}: invalid JSON ({exc.msg})")
        return None
    if not isinstance(doc, dict):
        violations.append(f"{path.name}: shares file must be an object")
        return None
    for key in doc:
        if key not in SHARE_KEYS:
            violations.append(f"{path.name}: unexpected key {key}")
    if doc.get("version") != 1:
        violations.append(f"{path.name}: version must be 1")
    if doc.get("apply") != APPLY_NEVER:
        violations.append(
            f"{path.name}: apply is {doc.get('apply')!r}; a share would mount without the owner step"
        )
    if doc.get("human_gate") != GATE_POLICY:
        violations.append(
            f"{path.name}: human_gate must be {GATE_POLICY} (owner applies the tailnet policy)"
        )
    deny = doc.get("deny")
    if not isinstance(deny, list):
        violations.append(f"{path.name}: deny list missing")
    else:
        for required in REQUIRED_DENY:
            if required not in deny:
                violations.append(f"{path.name}: repo path not on guard deny list ({required})")
    shares = doc.get("shares")
    if not isinstance(shares, list):
        violations.append(f"{path.name}: shares must be a list")
        return doc
    seen = {}
    for entry in shares:
        if not isinstance(entry, dict):
            violations.append(f"{path.name}: share entry is not an object")
            continue
        for key in entry:
            if key not in SHARE_ENTRY_KEYS:
                violations.append(f"{path.name}: share has unexpected key {key}")
        name = entry.get("name")
        share_path = entry.get("path")
        access = entry.get("access")
        gate = entry.get("human_gate")
        if name in seen:
            violations.append(f"{path.name}: share {name} claimed twice")
        seen[name] = entry
        reason = denied_share_path(share_path)
        if reason:
            violations.append(f"{path.name}: share {name} denied ({reason})")
        expected = EXPECTED_SHARES.get(name)
        if expected is None:
            violations.append(f"{path.name}: share {name} is not lar-inbox or lar-outbox")
        elif isinstance(share_path, str) and posixpath.normpath(share_path) != expected[0]:
            violations.append(f"{path.name}: share {name} path must be {expected[0]}")
        if access != (expected[1] if expected else None) and expected is not None:
            violations.append(f"{path.name}: share {name} access must be {expected[1]}")
        writable = access in ("rw", "write")
        if gate != GATE_REQUIRED:
            if writable:
                violations.append(
                    f"{path.name}: writable Taildrive mount ships without the human gate ({name})"
                )
            else:
                violations.append(f"{path.name}: share {name} is missing the human gate")
        elif doc.get("apply") != APPLY_NEVER and writable:
            violations.append(
                f"{path.name}: writable Taildrive mount ships without the human gate ({name})"
            )
    for name in EXPECTED_SHARES:
        if name not in seen:
            violations.append(f"{path.name}: missing share {name}")
    return doc


def check_policy(path):
    if not path.is_file():
        violations.append(f"missing tailnet policy {path}")
        return
    try:
        doc = json.loads(strip_hujson(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        violations.append(f"{path.name}: invalid HUJSON ({exc.msg})")
        return
    if not isinstance(doc, dict):
        violations.append(f"{path.name}: policy must be an object")
        return
    drive_grants = []
    for grant in doc.get("grants") or []:
        if not isinstance(grant, dict):
            continue
        app = grant.get("app")
        if isinstance(app, dict) and "tailscale.com/cap/drive" in app:
            drive_grants.append(grant)
    if len(drive_grants) != 1:
        violations.append(f"{path.name}: expected one Taildrive grant, found {len(drive_grants)}")
        return
    grant = drive_grants[0]
    if grant.get("src") != ["group:lar-owner"] or grant.get("dst") != ["lf-host"]:
        violations.append(f"{path.name}: Taildrive grant must be group:lar-owner to lf-host")
    caps = (grant.get("app") or {}).get("tailscale.com/cap/drive")
    if not isinstance(caps, list):
        violations.append(f"{path.name}: Taildrive grant has no capability list")
        caps = []
    found = {}
    for cap in caps:
        if not isinstance(cap, dict):
            violations.append(f"{path.name}: Taildrive capability is not an object")
            continue
        names = cap.get("shares")
        access = cap.get("access")
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            violations.append(f"{path.name}: Taildrive shares must be a list of names")
            continue
        if "*" in names:
            violations.append(f"{path.name}: wildcard Taildrive share is denied")
        if len(names) != 1:
            violations.append(f"{path.name}: each Taildrive capability names one share")
            continue
        name = names[0]
        if name in found:
            violations.append(f"{path.name}: Taildrive share {name} claimed twice")
        found[name] = access
        expected = EXPECTED_SHARES.get(name)
        if expected is None:
            violations.append(f"{path.name}: Taildrive share {name} is not lar-inbox or lar-outbox")
        elif access != expected[1]:
            violations.append(f"{path.name}: Taildrive share {name} access must be {expected[1]}")
        if access in ("rw", "write") and name != "lar-inbox":
            violations.append(
                f"{path.name}: writable Taildrive mount ships without the human gate ({name})"
            )
    for name in EXPECTED_SHARES:
        if name not in found:
            violations.append(f"{path.name}: Taildrive grant missing {name}")
    share_targets = []
    access_targets = []
    for item in doc.get("nodeAttrs") or []:
        if not isinstance(item, dict):
            continue
        attr = item.get("attr") or []
        if any(isinstance(flag, str) and "funnel" in flag.lower() for flag in attr):
            violations.append(f"{path.name}: funnel nodeAttr")
        if "drive:share" in attr:
            share_targets.append(item.get("target"))
        if "drive:access" in attr:
            access_targets.append(item.get("target"))
    if share_targets != [["lf-host"]]:
        violations.append(f"{path.name}: drive:share must target only lf-host")
    if access_targets != [["group:lar-owner"]]:
        violations.append(f"{path.name}: drive:access must target only group:lar-owner")


def scan_share_commands(path, label):
    if not path.is_file():
        return
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        code = line.split("#", 1)[0]
        if "tailscale drive" in code or re.search(r"\bdrive\s+share\b", code):
            violations.append(
                f"{label}:{lineno}: Taildrive share command would run without the owner step"
            )


check_shares(shares_path)
check_policy(policy_path)
scan_share_commands(compose_path, compose_path.name)
scan_share_commands(root / "compose" / "lar" / "s1.yml", "compose/lar/s1.yml")
scan_share_commands(root / "lifeforge.sh", "lifeforge.sh")

if violations:
    for item in violations:
        print(item)
    sys.exit(1)
PY
