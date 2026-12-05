#!/bin/bash
# Print DOCKER-USER rules or the NO_PROXY name list. Installing the rules is a human step.
set -euo pipefail
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
source "$root/scripts/lar-compose-env.sh"
if [[ "${LAR_QDRANT_OUTSIDE:-0}" != "1" ]]; then
  case ":${COMPOSE_FILE:-}:" in
    *"/compose/lar/s9-holdback.yml:"*) ;;
    *) COMPOSE_FILE="${COMPOSE_FILE}:${root}/compose/lar/s9-holdback.yml" ;;
  esac
  export COMPOSE_FILE
fi
export AFFINE_DB_PASSWORD="${AFFINE_DB_PASSWORD:-dummy}"
mode="${1:-}"
if [[ "$mode" != "--print" && "$mode" != "--no-proxy" ]]; then
  echo "usage: lar-egress-rules.sh --print|--no-proxy" >&2
  exit 2
fi
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
profile_args=()
for profile in ollama open-terminal personal-os provider-vpn personal-assistant tailnet lar-ops legacy-qdrant; do
  profile_args+=(--profile "$profile")
done
docker compose "${profile_args[@]}" config --format json > "$tmp"
python3 - "$mode" "$tmp" <<'PY'
import json, sys
mode, path = sys.argv[1], sys.argv[2]
doc = json.load(open(path, encoding="utf-8"))
services = doc.get("services") or {}
subjects = ["lar_core", "litellm", "mcp-fetch", "mcp-playwright", "agent_runner", "lar_sandbox"]
fetchers = {"mcp-fetch", "mcp-playwright"}

def ip_of(name):
    svc = services.get(name) or {}
    nets = svc.get("networks") or {}
    if not isinstance(nets, dict):
        return None
    cfg = nets.get("ai_network") or {}
    if isinstance(cfg, dict):
        return cfg.get("ipv4_address")
    return None

if mode == "--no-proxy":
    names = set()
    for name, svc in services.items():
        nets = svc.get("networks") or {}
        netnames = set(nets) if isinstance(nets, dict) else set(nets or [])
        if netnames & {"ai_network", "lar_egress_net"}:
            names.add(name)
            if svc.get("container_name"):
                names.add(svc["container_name"])
    print(",".join(sorted(names)))
    raise SystemExit(0)

egress = ip_of("lar_egress")
if egress != "172.20.0.42":
    sys.stderr.write("lar_egress must be 172.20.0.42\n")
    raise SystemExit(1)
lines = [f"-A DOCKER-USER -s {egress} -j RETURN"]
for name in subjects:
    if name not in services:
        continue
    ip = ip_of(name)
    if not ip:
        continue
    if name in fetchers:
        lines.append(f"-A DOCKER-USER -s {ip} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN")
        lines.append(f"-A DOCKER-USER -s {ip} -d {egress} -p tcp --dport 3128 -j RETURN")
        lines.append(f"-A DOCKER-USER -s {ip} -d 172.20.0.0/16 -j DROP")
    lines.append(f"-A DOCKER-USER -s {ip} ! -d 172.20.0.0/16 -j DROP")
print("\n".join(lines))
PY
