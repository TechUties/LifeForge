#!/usr/bin/env bash
# Fail if Tailscale Serve or the ts_lar sidecars expose anything outside the S1 allowlist.
# Usage: scripts/check-tailnet-exposure.sh [--compose FILE] [--serve DIR]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 - "$ROOT" "$@" <<'PY'
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

root = Path(sys.argv[1])
args = sys.argv[2:]
compose_path = root / "docker-compose.yml"
serve_dir = root / "tailscale" / "serve"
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

if violations:
    for item in violations:
        print(item)
    sys.exit(1)
PY
