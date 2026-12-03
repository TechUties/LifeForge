#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
COMPOSE="docker compose -f $PROJECT_DIR/docker-compose.yml"
LOG_FILE="$PROJECT_DIR/tu-vm.log"
BACKUP_DIR="$PROJECT_DIR/backups"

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
  --apply     Back up, update all compose services, refresh node types
  --rollback  Restore docker-compose.yml from last backup and restart

Scope: all services in docker-compose.yml

This script:
  1. Backs up docker-compose.yml, DB dumps, model profiles, and pipe functions
  2. Pulls latest images and rebuilds build-based services
  3. Recreates running services and refreshes stopped services without starting them
  4. Re-extracts n8n node types after n8n update
  5. Verifies the MCP Gateway, tool connections, and model profiles still work
  6. Prunes dangling/unused images and builder cache (never volumes)
  7. Provides rollback instructions if anything fails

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
    local ts; ts=$(date +%Y%m%d_%H%M%S)
    docker exec postgres pg_dump -U ai_admin ai_platform \
        > "$BACKUP_DIR/db_${ts}.sql" 2>/dev/null
    log "  DB backup: $BACKUP_DIR/db_${ts}.sql ($(du -h "$BACKUP_DIR/db_${ts}.sql" | cut -f1))"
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
    log "=== Starting safe update ==="

    backup_compose
    backup_db
    backup_custom_config
    record_digests

    log "Capturing current runtime state..."
    local -a all_services running_services stopped_services build_services
    local running_set

    mapfile -t all_services < <(list_compose_services)
    mapfile -t running_services < <(list_running_services)
    running_set="$(printf "%s\n" "${running_services[@]}")"

    for svc in "${all_services[@]}"; do
        if printf "%s\n" "$running_set" | grep -x "$svc" >/dev/null; then
            continue
        fi
        stopped_services+=("$svc")
    done

    log "Updating service images..."
    while IFS='|' read -r svc image_ref has_build; do
        if [[ "$has_build" == "yes" ]]; then
            build_services+=("$svc")
            continue
        fi
        if [[ -z "$image_ref" ]]; then
            continue
        fi

        if [[ "$image_ref" == *"@sha256:"* ]]; then
            refresh_service_image_if_pinned "$svc" "$image_ref" || true
        else
            docker pull "$image_ref" --quiet >/dev/null 2>&1 || log "WARNING: Failed to pull $image_ref"
        fi
    done < <(list_service_specs)

    if [[ ${#build_services[@]} -gt 0 ]]; then
        log "Rebuilding build-based services..."
        for svc in "${build_services[@]}"; do
            log "  Building $svc..."
            $COMPOSE build --pull "$svc" >/dev/null 2>&1 || log "WARNING: Build failed for $svc"
        done
    fi

    log "Recreating previously running services..."
    if [[ ${#running_services[@]} -gt 0 ]]; then
        $COMPOSE up -d "${running_services[@]}" 2>&1 | grep -v "^$" || true
    fi

    log "Refreshing stopped services without starting them..."
    if [[ ${#stopped_services[@]} -gt 0 ]]; then
        for svc in "${stopped_services[@]}"; do
            $COMPOSE up -d --no-start "$svc" >/dev/null 2>&1 || log "WARNING: Failed to refresh stopped service $svc"
        done
    fi

    if printf "%s\n" "${running_services[@]}" | grep -x "n8n" >/dev/null && \
        docker inspect n8n --format '{{.State.Running}}' 2>/dev/null | grep -q "true"; then
        log "n8n is running. Refreshing node types..."
        "$SCRIPT_DIR/extract-n8n-node-types.sh" 2>&1 | grep -v "^$" | tail -2
    fi

    log "Running post-update verification..."
    local verify_rc=0
    verify_pipeline || verify_rc=$?

    # Always prune after apply — do not gate on verification (disk-fill prevention).
    perform_docker_cleanup

    prune_backup_history_keep_latest

    log "=== Update complete ==="
    return "$verify_rc"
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
    log "=== Starting rollback ==="
    local latest_compose latest_db

    latest_compose=$(ls -t "$BACKUP_DIR"/docker-compose_*.yml 2>/dev/null | head -1)
    latest_db=$(ls -t "$BACKUP_DIR"/db_*.sql 2>/dev/null | head -1)

    if [ -z "$latest_compose" ]; then
        log "ERROR: No compose backup found in $BACKUP_DIR"
        exit 1
    fi

    log "Restoring $latest_compose..."
    cp "$latest_compose" "$PROJECT_DIR/docker-compose.yml"

    log "Restarting all services with previous config..."
    $COMPOSE up -d 2>&1 | tail -5

    if [ -n "$latest_db" ]; then
        log "DB backup available at: $latest_db"
        log "To restore DB: docker exec -i postgres psql -U ai_admin ai_platform < $latest_db"
    fi

    log "=== Rollback complete ==="
}

case "${1:-}" in
    --check)    check_updates ;;
    --apply)    apply_updates ;;
    --rollback) rollback ;;
    --help|-h)  usage ;;
    *)          usage ;;
esac
