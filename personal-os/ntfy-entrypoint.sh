#!/bin/sh
# Bootstrap ntfy auth (admin user + access token file) then serve.
# Env: NTFY_USER, NTFY_PASSWORD, NTFY_DEFAULT_TOPIC
# Writes generated token to /var/lib/ntfy/tu-os.token (never logs the value).
# Clients may use Basic auth (user/password) or Bearer token from that file / NTFY_TOKEN.
set -u

AUTH_FILE="${NTFY_AUTH_FILE:-/var/lib/ntfy/user.db}"
CACHE_DIR="${NTFY_CACHE_DIR:-/var/cache/ntfy}"
TOKEN_FILE="${NTFY_TOKEN_FILE:-/var/lib/ntfy/tu-os.token}"
USER_NAME="${NTFY_USER:-tu}"
PASS="${NTFY_PASSWORD:-}"
TOPIC="${NTFY_DEFAULT_TOPIC:-tu-personal}"

mkdir -p "$(dirname "$AUTH_FILE")" "$CACHE_DIR" "$CACHE_DIR/attachments"
export NTFY_AUTH_FILE="$AUTH_FILE"
export NTFY_CACHE_DIR="$CACHE_DIR"

user_ok=false
token_ok=false

if [ -n "$PASS" ]; then
  if ntfy user list 2>/dev/null | grep -E "user ${USER_NAME}( |$)" >/dev/null 2>&1; then
    user_ok=true
  else
    if NTFY_PASSWORD="$PASS" ntfy user add --role=admin "$USER_NAME" >/dev/null 2>&1; then
      user_ok=true
    fi
    # Re-check (user may already exist from a prior boot)
    if ntfy user list 2>/dev/null | grep -E "user ${USER_NAME}( |$)" >/dev/null 2>&1; then
      user_ok=true
    fi
  fi
fi

if [ "$user_ok" = true ]; then
  if [ -s "$TOKEN_FILE" ]; then
    token_ok=true
  else
    # ntfy 2.x generates the token; capture from stdout (format includes tk_...)
    out="$(ntfy token add -l tu-os "$USER_NAME" 2>/dev/null || true)"
    tok="$(printf '%s\n' "$out" | tr ' ' '\n' | grep -E '^tk_' | head -1 || true)"
    if [ -z "$tok" ]; then
      tok="$(printf '%s\n' "$out" | sed -n 's/.*\(tk_[A-Za-z0-9]*\).*/\1/p' | head -1 || true)"
    fi
    if [ -n "$tok" ]; then
      printf '%s\n' "$tok" > "$TOKEN_FILE"
      chmod 600 "$TOKEN_FILE"
      token_ok=true
    fi
  fi
fi

printf '{"ts":"%s","level":"INFO","service":"ntfy","msg":"entrypoint_ready","auth_file_set":%s,"user_ok":%s,"token_ok":%s,"topic":"%s"}\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  "$([ -f "$AUTH_FILE" ] && echo true || echo false)" \
  "$user_ok" \
  "$token_ok" \
  "$TOPIC"

exec ntfy serve
