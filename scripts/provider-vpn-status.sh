#!/usr/bin/env bash
# Write /tmp/lifeforge-provider-vpn.json for helper/dashboard (no secrets).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
OUT="${PROVIDER_VPN_STATUS_FILE:-/tmp/lifeforge-provider-vpn.json}"
CONTROL_URL="${VPN_CONTROL_URL_HOST:-http://127.0.0.1:8000}"
EGRESS_MODE="${VPN_EGRESS_MODE:-host}"

provider_up=false
public_ip=""
vpn_status="unknown"
error=""
gluetun_running=false
credentials_ok=false

env_val() {
  local key="$1"
  [[ -f "$ENV_FILE" ]] || return 0
  grep -E "^${key}=" "$ENV_FILE" 2>/dev/null | head -1 | sed -E "s/^${key}=//" | tr -d '"' | tr -d "'" || true
}

vpn_type="$(env_val VPN_TYPE)"
vpn_type="$(echo "${vpn_type:-wireguard}" | tr '[:upper:]' '[:lower:]')"
wg_key="$(env_val WIREGUARD_PRIVATE_KEY)"
ovpn_user="$(env_val VPN_USER)"
ovpn_pass="$(env_val VPN_PASSWORD)"
if [[ "$vpn_type" == "openvpn" ]]; then
  [[ -n "$ovpn_user" && -n "$ovpn_pass" ]] && credentials_ok=true
elif [[ -n "$wg_key" ]]; then
  credentials_ok=true
fi
# Uploaded WireGuard confs / gluetun.env count as credentials
if [[ "$credentials_ok" != "true" ]]; then
  if python3 "${ROOT}/scripts/vpn_conf_lib.py" --root "${ROOT}/vpn/configs" sync-env --dotenv "$ENV_FILE" >/tmp/vpn-sync.json 2>/dev/null; then
    if python3 -c 'import json,sys; d=json.load(open("/tmp/vpn-sync.json")); sys.exit(0 if d.get("source") else 1)' 2>/dev/null; then
      credentials_ok=true
    fi
  fi
  # pool files alone
  if [[ "$credentials_ok" != "true" ]] && ls "${ROOT}/vpn/configs/pool/"*.conf >/dev/null 2>&1; then
    credentials_ok=true
  fi
fi

# Rotation metadata (no secrets)
active_conf=""
pool_size=0
last_failover=""
if [[ -f "${ROOT}/vpn/configs/state.json" ]]; then
  active_conf="$(python3 -c 'import json;d=json.load(open("'"${ROOT}/vpn/configs/state.json"'"));print(d.get("active") or "")' 2>/dev/null || true)"
  last_failover="$(python3 -c 'import json;d=json.load(open("'"${ROOT}/vpn/configs/state.json"'"));print(d.get("last_failover_at") or "")' 2>/dev/null || true)"
  pool_size="$(ls "${ROOT}/vpn/configs/pool/"*.conf 2>/dev/null | wc -l | tr -d ' ')"
fi

if command -v docker >/dev/null 2>&1; then
  if docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
    gluetun_running=true
  fi
fi

if curl -fsS --max-time 3 "${CONTROL_URL}/v1/publicip/ip" -o /tmp/gluetun-publicip.json 2>/dev/null; then
  public_ip="$(python3 -c 'import json;d=json.load(open("/tmp/gluetun-publicip.json"));print(d.get("public_ip") or d.get("ip") or "")' 2>/dev/null || true)"
  provider_up=true
  vpn_status="connected"
elif curl -fsS --max-time 3 "${CONTROL_URL}/v1/openvpn/status" -o /tmp/gluetun-status.json 2>/dev/null; then
  vpn_status="$(python3 -c 'import json;d=json.load(open("/tmp/gluetun-status.json"));print(d.get("status") or "unknown")' 2>/dev/null || echo unknown)"
  if echo "$vpn_status" | grep -qiE 'running|connected'; then
    provider_up=true
  fi
else
  if [[ "$gluetun_running" == "true" ]]; then
    vpn_status="starting_or_auth_failed"
    error="Gluetun running but control API unreachable or VPN not ready"
  elif [[ "$credentials_ok" != "true" ]]; then
    vpn_status="needs_credentials"
    error="Upload a WireGuard .conf via VPN & DNS or set WIREGUARD_PRIVATE_KEY / VPN_USER in .env"
  else
    vpn_status="stopped"
    error="gluetun container not running (./lifeforge.sh start-provider-vpn)"
  fi
fi

iface=""
for cand in tun0 wg0 gluetun0; do
  if ip link show "$cand" >/dev/null 2>&1; then
    iface="$cand"
    break
  fi
done

export OUT CONTROL_URL EGRESS_MODE provider_up gluetun_running credentials_ok vpn_status public_ip error iface
export active_conf pool_size last_failover
python3 <<'PY'
import json, os, datetime
payload = {
  "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
  "provider_up": os.environ.get("provider_up") == "true",
  "gluetun_running": os.environ.get("gluetun_running") == "true",
  "credentials_configured": os.environ.get("credentials_ok") == "true",
  "status": os.environ.get("vpn_status") or "unknown",
  "public_ip": os.environ.get("public_ip") or None,
  "interface": os.environ.get("iface") or None,
  "control_url": os.environ.get("CONTROL_URL"),
  "error": os.environ.get("error") or None,
  "egress_mode": os.environ.get("EGRESS_MODE") or "host",
  "active_conf": os.environ.get("active_conf") or None,
  "pool_size": int(os.environ.get("pool_size") or "0"),
  "last_failover_at": os.environ.get("last_failover") or None,
  "note": "Provider VPN egress (e.g. Proton via Gluetun). Host-wide with network_mode=host. Not Tor anonymity.",
}
path = os.environ["OUT"]
with open(path, "w", encoding="utf-8") as f:
    json.dump(payload, f)
print(json.dumps(payload))
PY
