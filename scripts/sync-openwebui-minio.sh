#!/bin/bash
set -euo pipefail

# Reliable, cron-safe sync for the shared document / knowledge pipeline:
# 1) Open WebUI uploads  -> MinIO bucket tika-pipe (Tika processor input)
# 2) Ensure shared KB buckets/prefixes (kb-public/general-knowledge, kb-private)
# 3) Mirror kb-public/general-knowledge -> Open WebUI uploads + mcp_shared (n8n/MCP FS)
# 4) Mirror extracted .txt from tika-pipe back into Open WebUI volume
#
# Uses MinIO mc via host-published API (127.0.0.1:9000).

# Single instance: cron fires every 2 min; skip if a previous run is still busy.
exec 9>"${TMPDIR:-/tmp}/sync-openwebui-minio.lock"
if ! flock -n 9; then
  echo "[sync-openwebui-minio] Another sync is running. Skipping."
  exit 0
fi

echo "[sync-openwebui-minio] Starting sync..."

# Config
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT_DIR="$SCRIPT_DIR"
ENV_FILE="$ROOT_DIR/.env"
BUCKET="tika-pipe"
KB_PUBLIC_BUCKET="${KB_PUBLIC_BUCKET:-kb-public}"
KB_PRIVATE_BUCKET="${KB_PRIVATE_BUCKET:-kb-private}"
KB_PREFIX="general-knowledge"
ACCESS_KEY="admin"

SRC_VOL="${OPENWEBUI_UPLOADS_VOLUME:-}"
if [ -z "$SRC_VOL" ]; then
  SRC_VOL=$(docker inspect openwebui --format '{{range .Mounts}}{{if eq .Destination "/app/backend/data/uploads"}}{{.Name}}{{end}}{{end}}' 2>/dev/null || true)
fi
SRC_VOL="${SRC_VOL:-tu-vm_openwebui_files}"

MCP_VOL="${MCP_SHARED_VOLUME:-}"
if [ -z "$MCP_VOL" ]; then
  MCP_VOL=$(docker volume ls --format '{{.Name}}' | grep -E '(^|_)mcp_shared$' | head -n1 || true)
fi
MCP_VOL="${MCP_VOL:-tu-vm_mcp_shared}"

# Read KEY=VALUE from .env without executing it (last match wins; strips
# optional surrounding quotes and CR).
env_file_get() {
  local key="$1" val
  [ -f "$ENV_FILE" ] || return 0
  val=$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$ENV_FILE" 2>/dev/null | tail -n1 | sed -E "s/^[[:space:]]*(export[[:space:]]+)?${key}=//" | tr -d '\r') || true
  val="${val#\"}"; val="${val%\"}"
  val="${val#\'}"; val="${val%\'}"
  printf '%s' "$val"
}

# Resolve MinIO password with precedence:
# 1) MINIO_SYNC_PASSWORD env
# 2) .env MINIO_ROOT_PASSWORD
# 3) env of minio container
MINIO_PASS="${MINIO_SYNC_PASSWORD:-}"
if [ -z "$MINIO_PASS" ] && [ -f "$ENV_FILE" ]; then
  MINIO_PASS="${MINIO_ROOT_PASSWORD:-$(env_file_get MINIO_ROOT_PASSWORD)}"
  _kb=$(env_file_get KB_PUBLIC_BUCKET); KB_PUBLIC_BUCKET="${_kb:-$KB_PUBLIC_BUCKET}"
  _kb=$(env_file_get KB_PRIVATE_BUCKET); KB_PRIVATE_BUCKET="${_kb:-$KB_PRIVATE_BUCKET}"
fi
if [ -z "$MINIO_PASS" ]; then
  MINIO_PASS=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' minio | awk -F= '$1=="MINIO_ROOT_PASSWORD"{print $2; exit}') || true
fi
if [ -z "$MINIO_PASS" ]; then
  echo "[sync-openwebui-minio] ERROR: Could not resolve MinIO password. Set MINIO_SYNC_PASSWORD or MINIO_ROOT_PASSWORD in .env" >&2
  exit 1
fi

MC_ENV="MC_HOST_local=http://${ACCESS_KEY}:${MINIO_PASS}@127.0.0.1:9000"

# minio/mc is no longer pullable from Docker Hub; the pinned MinIO server image ships mc.
MC_IMAGE="${MC_IMAGE:-$(docker inspect minio --format '{{.Config.Image}}' 2>/dev/null || echo minio/minio@sha256:14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e)}"

mc() {
  docker run --rm --network host -e "$MC_ENV" --entrypoint mc "$MC_IMAGE" "$@"
}

# MinIO must be running (Tier 1)
if ! docker ps --format "{{.Names}}" | grep -q "^minio$"; then
  echo "[sync-openwebui-minio] MinIO container is not running. Skipping sync."
  exit 0
fi

echo "[sync-openwebui-minio] Ensuring buckets exist..."
mc mb --ignore-existing "local/${BUCKET}" >/dev/null
mc mb --ignore-existing "local/${KB_PUBLIC_BUCKET}" >/dev/null
mc mb --ignore-existing "local/${KB_PRIVATE_BUCKET}" >/dev/null

# Seed shared knowledge prefixes (idempotent placeholders)
echo "[sync-openwebui-minio] Ensuring ${KB_PUBLIC_BUCKET}/${KB_PREFIX}/ prefix..."
printf '' | mc pipe "local/${KB_PUBLIC_BUCKET}/${KB_PREFIX}/.gitkeep" >/dev/null 2>&1 || true
printf '' | mc pipe "local/${KB_PRIVATE_BUCKET}/${KB_PREFIX}/.gitkeep" >/dev/null 2>&1 || true
printf '' | mc pipe "local/${KB_PUBLIC_BUCKET}/.index/.gitkeep" >/dev/null 2>&1 || true

# Quick check: source volume may be empty; do not treat as error
HAS_FILES=$(docker run --rm -v "$SRC_VOL":/src:ro alpine:latest sh -c 'ls -A /src 2>/dev/null | head -n1 || true') || true
if [ -z "$HAS_FILES" ]; then
  echo "[sync-openwebui-minio] No files found in source volume '$SRC_VOL'. Skipping uploads->tika-pipe sync."
else
  echo "[sync-openwebui-minio] Syncing uploads -> MinIO bucket '$BUCKET' (excluding .txt outputs)..."
  docker run --rm --network host -e "$MC_ENV" -v "$SRC_VOL":/source:ro --entrypoint mc "$MC_IMAGE" \
    mirror --overwrite --exclude '*.txt' --exclude 'general-knowledge/**' /source "local/${BUCKET}" >/dev/null
fi

echo "[sync-openwebui-minio] Reverse sync (.txt from MinIO tika-pipe -> Open WebUI volume)..."
# mc mirror has no --include; find the .txt extracts and copy them individually.
docker run --rm --network host -e "$MC_ENV" -e "BUCKET=$BUCKET" -v "$SRC_VOL":/dest --entrypoint sh "$MC_IMAGE" -c '
  mc find "local/$BUCKET" --name "*.txt" | while IFS= read -r obj; do
    rel="${obj#local/$BUCKET/}"
    mkdir -p "/dest/$(dirname "$rel")"
    mc cp --quiet "$obj" "/dest/$rel" >/dev/null || echo "copy failed: $rel" >&2
  done
' >/dev/null

echo "[sync-openwebui-minio] Syncing shared knowledge ${KB_PUBLIC_BUCKET}/${KB_PREFIX}/ -> Open WebUI uploads/general-knowledge/..."
docker run --rm --network host -e "$MC_ENV" -v "$SRC_VOL":/dest --entrypoint mc "$MC_IMAGE" \
  mirror --overwrite "local/${KB_PUBLIC_BUCKET}/${KB_PREFIX}" "/dest/${KB_PREFIX}/" >/dev/null || true

if docker volume inspect "$MCP_VOL" >/dev/null 2>&1; then
  echo "[sync-openwebui-minio] Syncing shared knowledge -> mcp_shared/${KB_PREFIX}/ (MCP filesystem / n8n agents)..."
  docker run --rm --network host -e "$MC_ENV" -v "$MCP_VOL":/dest --entrypoint mc "$MC_IMAGE" \
    mirror --overwrite "local/${KB_PUBLIC_BUCKET}/${KB_PREFIX}" "/dest/${KB_PREFIX}/" >/dev/null || true
else
  echo "[sync-openwebui-minio] mcp_shared volume '$MCP_VOL' not found; skipping MCP filesystem sync."
fi

echo "[sync-openwebui-minio] Sync completed successfully."
