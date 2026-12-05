#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${SAFE_UPDATE_PROJECT_DIR:-$(dirname "$SCRIPT_DIR")}"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lar-compose-env.sh"
if command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="docker-compose"
else
    COMPOSE="docker compose"
fi
LOG_FILE="$PROJECT_DIR/tu-vm.log"
BACKUP_DIR="$PROJECT_DIR/backups"
WEEKLY_UPDATE_SCRIPT="${SAFE_UPDATE_WEEKLY_SCRIPT:-$SCRIPT_DIR/weekly-stack-update.sh}"
LIFEFORGE="$PROJECT_DIR/lifeforge.sh"

# Service -> upstream tag used to refresh pinned digest refs in docker-compose.yml.
# If a service image is pinned by digest (image@sha256:...), we pull this source tag,
# then rewrite that service's image to the new repo digest.
declare -A PINNED_IMAGE_SOURCES=(
    ["postgres"]="postgres:15-alpine"
    ["redis"]="redis:alpine"
    ["qdrant"]="qdrant/qdrant:latest"
    ["ollama"]="ollama/ollama:latest"
    ["open_terminal"]="ghcr.io/open-webui/open-terminal:latest"
    ["litellm"]="ghcr.io/berriai/litellm:main-stable"
    ["open-webui"]="ghcr.io/open-webui/open-webui:latest"
    ["tika"]="apache/tika:latest"
    ["minio"]="minio/minio:latest"
    ["n8n"]="n8nio/n8n:latest"
    ["n8n_mcp"]="ghcr.io/czlonkowski/n8n-mcp:latest"
    ["affine"]="ghcr.io/toeverything/affine:stable"
    ["affine_migration"]="ghcr.io/toeverything/affine:stable"
    ["affine_postgres"]="pgvector/pgvector:pg16"
    ["affine_redis"]="redis:alpine"
    ["browserless"]="ghcr.io/browserless/chromium:v2.46.0"
    ["pihole"]="pihole/pihole:latest"
    ["nginx"]="nginx:alpine"
)

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] [safe-update] $1" | tee -a "$LOG_FILE"; }

usage() {
    cat <<'EOF'
Usage: safe-update.sh [--check | --apply | --rollback]

  --check     Show available updates without applying
  --apply     Back up, lar_migrate verify, then stage via weekly-stack-update.sh (S9; fail-closed)
  --rollback  lifeforge.sh update promote --lock <signed-lock> only

Scope: full COMPOSE_FILE set via scripts/lar-compose-env.sh

--apply never runs build --pull, compose up/down, or digest rewrites. Image changes happen
only through the signed promote flow (lifeforge.sh update promote).

Note: --check uses remote digest inspection (no image pulls), matching daily-checkup.sh.
EOF
    exit 0
}

ensure_backup_dir() { mkdir -p "$BACKUP_DIR"; }

prune_backup_history_keep_latest() {
    ensure_backup_dir
    log "Pruning backup history (keeping latest snapshot files only)..."

    # Keep only the newest file in each backup family.
    # This preserves one complete rollback snapshot while preventing disk growth.
    for pattern in "db_*.sql" "docker-compose_*.yml" "custom_config_*.json" "digests_*.txt"; do
        local matches
        matches=$(ls -1t "$BACKUP_DIR"/$pattern 2>/dev/null || true)
        if [ -n "$matches" ]; then
            printf "%s\n" "$matches" | tail -n +2 | while read -r old_file; do
                [ -f "$old_file" ] && rm -f "$old_file"
            done
        fi
    done
}

backup_db() {
    log "Backing up PostgreSQL database..."
    ensure_backup_dir
    local ts user db
    ts=$(date +%Y%m%d_%H%M%S)
    user="${POSTGRES_USER:-ai_admin}"
    db="${POSTGRES_DB:-ai_platform}"
    docker exec postgres pg_dump -U "$user" "$db" \
        > "$BACKUP_DIR/db_${ts}.sql" 2>/dev/null
    log "  DB backup: $BACKUP_DIR/db_${ts}.sql ($(du -h "$BACKUP_DIR/db_${ts}.sql" | cut -f1))"
}

backup_lar_db() {
    log "Backing up Lar PostgreSQL database..."
    if ! docker ps --format '{{.Names}}' | grep -qx postgres; then
        log "  postgres not running; skip lar DB backup"
        return 0
    fi
    ensure_backup_dir
    local ts user lar_db
    ts=$(date +%Y%m%d_%H%M%S)
    user="${POSTGRES_USER:-ai_admin}"
    lar_db="${LAR_DB_NAME:-lar}"
    if ! docker exec postgres psql -U "$user" -d postgres -tc \
        "SELECT 1 FROM pg_database WHERE datname='${lar_db}'" 2>/dev/null | grep -q 1; then
        log "  database ${lar_db} not present; skip lar dump"
        return 0
    fi
    mkdir -p "$BACKUP_DIR/lar"
    docker exec postgres pg_dump -U "$user" -Fc "$lar_db" \
        > "$BACKUP_DIR/lar/lar_${ts}.dump" 2>/dev/null || {
        log "  WARNING: lar DB backup failed"
        return 0
    }
    log "  Lar DB backup: $BACKUP_DIR/lar/lar_${ts}.dump"
}

run_lar_migrate_verify() {
    if [[ "${SAFE_UPDATE_SKIP_VERIFY:-}" == "1" ]]; then
        log "Skipping lar_migrate verify (SAFE_UPDATE_SKIP_VERIFY=1)"
        return 0
    fi
    log "Running lar_migrate verify..."
    if PYTHONPATH="$PROJECT_DIR/lar-core" python3 -m lar_migrate verify >>"$LOG_FILE" 2>&1; then
        log "  lar_migrate verify: OK"
        return 0
    fi
    log "  FAIL: lar_migrate verify"
    return 1
}

weekly_stage_flow_ready() {
    if [[ ! -f "$WEEKLY_UPDATE_SCRIPT" ]]; then
        log "ERROR: staging script missing: $WEEKLY_UPDATE_SCRIPT"
        return 1
    fi
    if ! grep -qF '# lar-stage-flow: v1' "$WEEKLY_UPDATE_SCRIPT"; then
        log "ERROR: $WEEKLY_UPDATE_SCRIPT lacks marker '# lar-stage-flow: v1' (S9.1); refusing staged apply"
        return 1
    fi
    return 0
}

invoke_weekly_stage() {
    weekly_stage_flow_ready
    log "Handing off to staged update flow: $WEEKLY_UPDATE_SCRIPT --stage"
    "$WEEKLY_UPDATE_SCRIPT" --stage
}

backup_compose() {
    ensure_backup_dir
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    cp "$PROJECT_DIR/docker-compose.yml" "$BACKUP_DIR/docker-compose_${ts}.yml"
    log "  Compose backup: $BACKUP_DIR/docker-compose_${ts}.yml"
}

backup_custom_config() {
    ensure_backup_dir
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    log "Backing up custom configurations..."

    docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT json_build_object(
            'model_profiles', (SELECT json_agg(row_to_json(m)) FROM model m),
            'functions', (SELECT json_agg(json_build_object('id', f.id, 'name', f.name, 'type', f.type,
                'is_active', f.is_active, 'is_global', f.is_global, 'content', f.content, 'meta', f.meta))
                FROM function f),
            'knowledge', (SELECT json_agg(row_to_json(k)) FROM knowledge k)
        );
    " > "$BACKUP_DIR/custom_config_${ts}.json" 2>/dev/null

    log "  Custom config: $BACKUP_DIR/custom_config_${ts}.json"
}

record_digests() {
    ensure_backup_dir
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    log "Recording current image digests..."
    for svc in openwebui n8n qdrant minio postgres redis nginx; do
        local img digest
        img=$(docker inspect "$svc" --format '{{.Config.Image}}' 2>/dev/null || echo "not-running")
        digest=$(docker inspect "$svc" --format '{{.Image}}' 2>/dev/null || echo "unknown")
        echo "$svc|$img|$digest"
    done > "$BACKUP_DIR/digests_${ts}.txt"
    log "  Digests: $BACKUP_DIR/digests_${ts}.txt"
}

list_compose_services() {
    $COMPOSE config --services 2>/dev/null
}

list_running_services() {
    $COMPOSE ps --services --status running 2>/dev/null || true
}

list_service_specs() {
    $COMPOSE config --format json | python3 -c '
import json,sys
cfg=json.load(sys.stdin)
for name, svc in sorted(cfg.get("services", {}).items()):
    image = svc.get("image", "")
    has_build = "yes" if "build" in svc else "no"
    print(f"{name}|{image}|{has_build}")
'
}

update_service_image_in_compose() {
    local service="$1"
    local new_ref="$2"
    python3 - "$PROJECT_DIR/docker-compose.yml" "$service" "$new_ref" <<'PY'
import re
import sys
from pathlib import Path

compose_path = Path(sys.argv[1])
service = sys.argv[2]
new_ref = sys.argv[3]
content = compose_path.read_text()

pattern = re.compile(
    rf"(^\s{{2}}{re.escape(service)}:\n(?:\s{{4}}.*\n)*?\s{{4}}image:\s*)([^\n]+)",
    re.MULTILINE,
)
match = pattern.search(content)
if not match:
    print(f"WARN: could not find image line for service {service}")
    sys.exit(0)

updated = content[:match.start(2)] + new_ref + content[match.end(2):]
compose_path.write_text(updated)
print(f"Updated {service} image to {new_ref}")
PY
}

refresh_service_image_if_pinned() {
    local service="$1"
    local image_ref="$2"
    local source_tag="${PINNED_IMAGE_SOURCES[$service]:-}"

    if [[ "$image_ref" != *"@sha256:"* ]] || [[ -z "$source_tag" ]]; then
        return 0
    fi

    docker pull "$source_tag" --quiet >/dev/null 2>&1 || {
        log "WARNING: Failed to pull source tag for $service: $source_tag"
        return 1
    }

    local new_ref
    new_ref=$(docker image inspect "$source_tag" --format '{{index .RepoDigests 0}}' 2>/dev/null || true)
    if [[ -n "$new_ref" ]] && [[ "$new_ref" != "$image_ref" ]]; then
        update_service_image_in_compose "$service" "$new_ref" >/dev/null
        log "  Pinned $service to $new_ref"
    fi
}

# Resolve remote manifest digest for a tag without pulling the image.
# Returns the top-level (multi-arch index / manifest list) digest, i.e. the
# same kind of digest stored in compose pins and local RepoDigests.
# Mirrors scripts/daily-checkup.sh to avoid filling /var during --check.
# $2 (platform) is kept for call-site compatibility but is not needed.
get_registry_index_digest() {
    local img="$1"
    local name="${img%@*}" registry repo tag="latest"
    if [[ "${name##*/}" == *:* ]]; then
        tag="${name##*:}"
        name="${name%:*}"
    fi
    if [[ "$name" == */* && ( "${name%%/*}" == *.* || "${name%%/*}" == *:* || "${name%%/*}" == localhost ) ]]; then
        registry="${name%%/*}"
        repo="${name#*/}"
    else
        registry="registry-1.docker.io"
        repo="$name"
        [[ "$repo" != */* ]] && repo="library/$repo"
    fi
    local accept="application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json"
    local url="https://${registry}/v2/${repo}/manifests/${tag}"
    local headers www realm service token
    headers=$(curl -sSI --max-time 20 -H "Accept: $accept" "$url" 2>/dev/null || true)
    if ! grep -qi '^docker-content-digest:' <<<"$headers"; then
        # Anonymous bearer token (Docker Hub, ghcr.io, ...)
        www=$(grep -i '^www-authenticate:' <<<"$headers" | head -n1 | tr -d '\r' || true)
        realm=$(sed -n 's/.*realm="\([^"]*\)".*/\1/p' <<<"$www")
        service=$(sed -n 's/.*service="\([^"]*\)".*/\1/p' <<<"$www")
        [[ -z "$realm" ]] && return 0
        token=$(curl -fsS --max-time 20 -G "$realm" --data-urlencode "service=$service" --data-urlencode "scope=repository:${repo}:pull" 2>/dev/null \
            | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("token") or d.get("access_token") or "")' 2>/dev/null || true)
        [[ -z "$token" ]] && return 0
        headers=$(curl -sSI --max-time 20 -H "Accept: $accept" -H "Authorization: Bearer $token" "$url" 2>/dev/null || true)
    fi
    grep -i '^docker-content-digest:' <<<"$headers" | head -n1 | awk '{print $2}' | tr -d '\r' || true
}

get_remote_digest() {
    local img="$1"
    local digest=""

    if docker buildx imagetools inspect "$img" >/dev/null 2>&1; then
        digest=$(docker buildx imagetools inspect "$img" --format '{{json .Manifest}}' 2>/dev/null \
            | python3 -c 'import json,sys; print(json.load(sys.stdin).get("digest",""))' 2>/dev/null || true)
    fi
    if [[ -z "$digest" ]]; then
        digest=$(get_registry_index_digest "$img")
    fi
    echo "$digest"
}

host_platform() {
    case "$(uname -m)" in
        x86_64) echo "linux/amd64" ;;
        aarch64|arm64) echo "linux/arm64" ;;
        armv7l) echo "linux/arm/v7" ;;
        *) echo "linux/amd64" ;;
    esac
}

# Local digest helper: prefer RepoDigest sha, fall back to image id.
get_local_repo_digest() {
    local img="$1"
    local digest
    digest=$(docker image inspect "$img" --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' 2>/dev/null || true)
    if [[ -n "$digest" && "$digest" == *"@sha256:"* ]]; then
        echo "${digest##*@}"
        return
    fi
    docker image inspect "$img" --format '{{.Id}}' 2>/dev/null || true
}

check_updates() {
    # Digest-only: inspect remote manifests without docker pull (disk-safe).
    log "Checking for available updates (digest-only, no image pulls)..."
    local updates_found=0
    local platform
    platform=$(host_platform)

    while IFS='|' read -r svc image_ref has_build; do
        if [[ "$has_build" == "yes" ]]; then
            log "  Build-based service: $svc (will rebuild on --apply)"
            continue
        fi
        if [[ -z "$image_ref" ]]; then
            log "  No image configured for $svc (skipped)"
            continue
        fi

        if [[ "$image_ref" == *"@sha256:"* ]]; then
            local source_tag="${PINNED_IMAGE_SOURCES[$svc]:-}"
            if [[ -z "$source_tag" ]]; then
                log "  Pinned image without source mapping: $svc ($image_ref)"
                continue
            fi
            local pinned_digest remote_digest
            pinned_digest="${image_ref##*@}"
            remote_digest=$(get_remote_digest "$source_tag" "$platform")
            if [[ -z "$remote_digest" ]]; then
                log "  WARNING: Could not resolve remote digest for $svc ($source_tag)"
                continue
            fi
            if [[ "$remote_digest" != "$pinned_digest" ]]; then
                log "  UPDATE AVAILABLE: $svc -> ${source_tag%@*}@$remote_digest"
                updates_found=$((updates_found + 1))
            else
                log "  Up to date: $svc"
            fi
            continue
        fi

        local local_digest remote_digest
        local_digest=$(get_local_repo_digest "$image_ref")
        if [[ -z "$local_digest" ]]; then
            log "  Not present locally: $svc ($image_ref) — will pull on --apply"
            updates_found=$((updates_found + 1))
            continue
        fi
        remote_digest=$(get_remote_digest "$image_ref" "$platform")
        if [[ -z "$remote_digest" ]]; then
            log "  WARNING: Could not resolve remote digest for $svc ($image_ref)"
            continue
        fi
        if [[ "$local_digest" == "$remote_digest" ]] || \
            docker image inspect "$image_ref" --format '{{range .RepoDigests}}{{.}}{{"\n"}}{{end}}' 2>/dev/null \
                | grep -q "@${remote_digest}$"; then
            log "  Up to date: $svc"
        else
            log "  UPDATE AVAILABLE: $svc ($image_ref)"
            updates_found=$((updates_found + 1))
        fi
    done < <(list_service_specs)

    if [[ "$updates_found" -eq 0 ]]; then
        log "All services are up to date."
    else
        log "$updates_found update(s) available. Run with --apply to update."
    fi
}

# Post-apply reclaim of superseded images/build cache. Never prunes volumes.
perform_docker_cleanup() {
    log "Pruning Docker images and build cache..."
    docker image prune -f >/dev/null 2>&1 || log "WARNING: dangling image prune failed"
    docker builder prune -f >/dev/null 2>&1 || log "WARNING: builder prune failed"

    local running_count
    running_count=$(docker ps -q | wc -l | tr -d ' ')
    if [[ "${running_count:-0}" -eq 0 ]]; then
        log "No running containers; skipping unused-image prune."
        return 0
    fi

    # Unused tagged images not referenced by any container (running or stopped).
    docker image prune -a -f >/dev/null 2>&1 || log "WARNING: unused image prune failed"
    log "Docker image/builder cleanup complete (volumes preserved)."
}

apply_updates() {
    log "=== Starting safe update (staged apply) ==="

    backup_compose
    backup_db
    backup_lar_db
    backup_custom_config
    record_digests

    run_lar_migrate_verify

    if ! weekly_stage_flow_ready; then
        log "=== Apply refused (staging flow not ready) ==="
        return 1
    fi

    invoke_weekly_stage

    prune_backup_history_keep_latest

    log "staged; promote at the console with lifeforge.sh update promote"
    log "=== Staged apply complete ==="
    return 0
}

verify_pipeline() {
    local failures=0

    log "  Checking MCP Gateway health..."
    local gw_health
    gw_health=$(docker exec mcp_gateway curl -sf http://localhost:9002/health 2>/dev/null || echo '{"ok":false}')
    if echo "$gw_health" | python3 -c "import sys,json; sys.exit(0 if json.loads(sys.stdin.read()).get('ok') else 1)" 2>/dev/null; then
        local node_count
        node_count=$(echo "$gw_health" | python3 -c "import sys,json; print(json.loads(sys.stdin.read()).get('nodeTypesCount',0))")
        log "    MCP Gateway: OK ($node_count node types)"

        if [ "$node_count" -lt 100 ]; then
            log "    WARNING: Low node type count ($node_count). Refreshing..."
            GW_TOKEN=$(docker exec mcp_gateway printenv MCP_GATEWAY_TOKEN 2>/dev/null)
            docker exec mcp_gateway curl -sf -X POST http://localhost:9002/admin/reload-node-types \
                -H "Authorization: Bearer $GW_TOKEN" >/dev/null 2>&1 || true
        fi
    else
        log "    FAIL: MCP Gateway not healthy"
        failures=$((failures + 1))
    fi

    log "  Checking Open WebUI..."
    if docker exec openwebui curl -sf http://localhost:8080/health >/dev/null 2>&1; then
        log "    Open WebUI: OK"
    else
        log "    FAIL: Open WebUI not healthy"
        failures=$((failures + 1))
    fi

    log "  Checking n8n..."
    local n8n_key
    n8n_key=$(docker exec mcp_gateway printenv N8N_API_KEY 2>/dev/null)
    if docker exec mcp_gateway curl -sf http://n8n:5678/api/v1/workflows?limit=1 \
        -H "X-N8N-API-KEY: $n8n_key" >/dev/null 2>&1; then
        log "    n8n API: OK"
    else
        log "    FAIL: n8n API not responding"
        failures=$((failures + 1))
    fi

    log "  Checking model profiles..."
    local model_check
    model_check=$(docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT id, base_model_id FROM model WHERE id='workflow-operator';
    " 2>/dev/null)
    if [ -n "$model_check" ]; then
        log "    Model profiles: OK ($model_check)"
    else
        log "    WARNING: workflow-operator model profile missing"
        failures=$((failures + 1))
    fi

    log "  Checking Anthropic pipe function..."
    local pipe_check
    pipe_check=$(docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT id, is_active FROM function WHERE id='anthropic';
    " 2>/dev/null)
    if [ -n "$pipe_check" ]; then
        log "    Anthropic pipe: OK ($pipe_check)"
    else
        log "    WARNING: Anthropic pipe function missing"
        failures=$((failures + 1))
    fi

    if [ "$failures" -gt 0 ]; then
        log "  $failures verification failure(s). Check logs and consider --rollback."
        return 1
    fi
    log "  All checks passed."
    return 0
}

rollback() {
    log "=== Starting rollback (signed lock promote) ==="
    local lock="${SAFE_UPDATE_ROLLBACK_LOCK:-${2:-}}"
    if [[ -z "$lock" ]]; then
        log "ERROR: --rollback requires a previous signed lock: lifeforge.sh update promote --lock <file>"
        exit 1
    fi
    if [[ ! -x "$LIFEFORGE" ]]; then
        log "ERROR: lifeforge.sh not found at $LIFEFORGE"
        exit 1
    fi
    "$LIFEFORGE" update promote --lock "$lock"
    log "=== Rollback promote invoked ==="
}

case "${1:-}" in
    --check)    check_updates ;;
    --apply)    apply_updates ;;
    --rollback) rollback ;;
    --help|-h)  usage ;;
    *)          usage ;;
esac
