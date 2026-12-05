#!/usr/bin/env bash
# Throwaway nginx -t for the Lar edge listener. Does not touch the running stack.
# Attaches the pinned nginx image at 172.29.0.2 on a temporary 172.29.0.0/28 network
# so `listen 172.29.0.2:8088` can bind. Dummy include files stand in for gitignored ones.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMG="$(python3 - "$ROOT/docker-compose.yml" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r"\n  nginx:\n(?:.*\n)*?    image: (\S+)", text)
if not match:
    sys.exit("nginx image not found")
print(match.group(1))
PY
)"

tmpdir="$(mktemp -d)"
net="lar-nginx-test-$$"
cname="lar-nginx-test-$$"

cleanup() {
  docker rm -f "$cname" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$tmpdir"
}
trap cleanup EXIT

mkdir -p "$tmpdir/dynamic" "$tmpdir/ssl"
printf 'allow 127.0.0.1;\ndeny all;\n' >"$tmpdir/dynamic/control_allowlist.conf"
printf '# published apps\n' >"$tmpdir/dynamic/published-apps.conf"
cat >"$tmpdir/dynamic/lar_edge_key.conf" <<'EOF'
map $remote_addr $lar_edge_key {
    default "";
}
EOF
openssl req -x509 -nodes -newkey rsa:2048 \
  -keyout "$tmpdir/ssl/nginx.key" \
  -out "$tmpdir/ssl/nginx.crt" \
  -days 1 -subj "/CN=lar-nginx-test" >/dev/null 2>&1

docker network create --driver bridge --subnet 172.29.0.0/28 "$net" >/dev/null
# helper_index is the only hostname upstream. nginx -t resolves it at load time.
docker run --name "$cname" --network "$net" --ip 172.29.0.2 \
  --add-host helper_index:172.29.0.14 \
  -v "$ROOT/nginx/nginx.conf:/etc/nginx/nginx.conf:ro" \
  -v "$ROOT/nginx/conf.d:/etc/nginx/conf.d:ro" \
  -v "$tmpdir/dynamic:/etc/nginx/dynamic:ro" \
  -v "$tmpdir/ssl:/etc/nginx/ssl:ro" \
  "$IMG" nginx -t
echo "lar-nginx-test: ok"
