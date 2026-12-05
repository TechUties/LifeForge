#!/usr/bin/env bash
# Idempotently create the Lar database in the stack Postgres service.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lar-compose-env.sh"

LAR_DB_NAME="${LAR_DB_NAME:-lar}"
POSTGRES_USER="${POSTGRES_USER:-ai_admin}"

if ! docker ps --format '{{.Names}}' | grep -qx postgres; then
  echo "postgres container not running; start Tier 1 postgres first" >&2
  exit 1
fi

if docker exec postgres psql -U "$POSTGRES_USER" -d postgres -tc \
  "SELECT 1 FROM pg_database WHERE datname='${LAR_DB_NAME}'" 2>/dev/null | grep -q 1; then
  echo "database ${LAR_DB_NAME} already exists"
  exit 0
fi

docker exec postgres psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE ${LAR_DB_NAME};"
echo "created database ${LAR_DB_NAME}"