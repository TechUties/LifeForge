#!/bin/sh
# Frozen credential wrapper (CONTRACT.0). Do not edit in later slices.
set -eu
svc="${LAR_EGRESS_SERVICE:-}"
secret="/run/secrets/egress_${svc}"
if [ -n "$svc" ] && [ -r "$secret" ]; then
  cred=$(cat "$secret")
  proxy="http://${svc}:${cred}@lar_egress:3128"
  export HTTPS_PROXY="$proxy" HTTP_PROXY="$proxy"
  export https_proxy="$proxy" http_proxy="$proxy"
fi
exec "$@"
