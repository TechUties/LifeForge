#!/usr/bin/env bash
# Render personal-assistant/vikunja-openid.yml from env (no secrets printed).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${ROOT}/personal-assistant/vikunja-openid.yml"
CLIENT_ID="${VIKUNJA_OIDC_CLIENT_ID:-}"
CLIENT_SECRET="${VIKUNJA_OIDC_CLIENT_SECRET:-}"
AUTH_URL="${POCKET_ID_APP_URL:-https://auth.lf.lan}"
AUTH_URL="${AUTH_URL%/}"

if [[ -z "$CLIENT_ID" || -z "$CLIENT_SECRET" ]]; then
  echo "Set VIKUNJA_OIDC_CLIENT_ID and VIKUNJA_OIDC_CLIENT_SECRET (Pocket ID OIDC client)." >&2
  exit 1
fi

umask 077
cat >"$OUT" <<EOF
auth:
  local:
    enabled: true
  openid:
    enabled: true
    providers:
      pocketid:
        name: pocketid
        authurl: "${AUTH_URL}"
        clientid: "${CLIENT_ID}"
        clientsecret: "${CLIENT_SECRET}"
        logouturl: "${AUTH_URL}"
EOF
echo "Wrote ${OUT} (mode 600). Recreate Vikunja with VIKUNJA_OIDC_ENABLED=true."
