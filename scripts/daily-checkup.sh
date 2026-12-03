#!/bin/bash
# Daily checkup script for LifeForge
# This script runs once per day to check for updates and store the status

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATUS_FILE="/tmp/tu-vm-update-status.json"
LOG_FILE="$SCRIPT_DIR/tu-vm.log"

# Function to log messages
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG_FILE"
}

# Safely escape arbitrary strings for JSON values
json_escape() {
    python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))'
}

# Function to check container health and service status
check_container_health() {
    local unhealthy_services=()
    local down_services=()
    local ondemand_stopped=()
    local restart_count=0
    local health_details=""
    
    # Tier 2 (on-demand) services are allowed to be stopped; do not treat as "down".
    local ondemand=("ollama" "n8n" "affine" "affine_postgres" "affine_redis" "mcp_gateway" "langgraph_supervisor")
    local containers=("postgres" "redis" "qdrant" "ollama" "openwebui" "n8n" "tika" "minio" "pihole" "nginx" "helper_index" "tika_minio_processor" "affine" "affine_postgres" "affine_redis" "mcp_gateway" "langgraph_supervisor")

    is_ondemand() {
        local c="$1"
        for x in "${ondemand[@]}"; do
            if [[ "$x" == "$c" ]]; then
                return 0
            fi
        done
        return 1
    }
    
    for container in "${containers[@]}"; do
        # Check if container exists
        if ! docker ps -a --format "{{.Names}}" | grep -q "^${container}$"; then
            continue
        fi
        
        # Get container status
        local status=$(docker ps --format "{{.Status}}" --filter "name=${container}" 2>/dev/null || echo "not running")
        local health=$(docker inspect --format='{{.State.Health.Status}}' "${container}" 2>/dev/null || echo "none")
        local restart_count_container=$(docker inspect --format='{{.RestartCount}}' "${container}" 2>/dev/null || echo "0")
        
        # Check for unhealthy containers
        if [[ "$health" == "unhealthy" ]]; then
            unhealthy_services+=("${container}")
            health_details="${health_details}${container}: unhealthy; "
        fi
        
        # Check for down containers
        if [[ "$status" == "not running" ]] || [[ "$status" == *"Exited"* ]]; then
            if is_ondemand "$container"; then
                ondemand_stopped+=("${container}")
                health_details="${health_details}${container}: stopped (on-demand); "
            else
                down_services+=("${container}")
                health_details="${health_details}${container}: down; "
            fi
        fi
        
        # Check for excessive restarts
        if [[ "$restart_count_container" -gt 3 ]]; then
            restart_count=$((restart_count + restart_count_container))
            health_details="${health_details}${container}: ${restart_count_container} restarts; "
        fi
    done
    
    local health_details_json
    health_details_json=$(printf "%s" "$health_details" | json_escape)

    cat > "/tmp/tu-vm-health-status.json" << EOF
{
    "unhealthy_services": [$(printf '"%s",' "${unhealthy_services[@]}" | sed 's/,$//')],
    "down_services": [$(printf '"%s",' "${down_services[@]}" | sed 's/,$//')],
    "ondemand_stopped": [$(printf '"%s",' "${ondemand_stopped[@]}" | sed 's/,$//')],
    "total_restarts": $restart_count,
    "last_check": "$(date -Iseconds)",
    "health_details": $health_details_json,
    "containers_checked": ${#containers[@]}
}
EOF
    
    if [ ${#unhealthy_services[@]} -gt 0 ] || [ ${#down_services[@]} -gt 0 ] || [ $restart_count -gt 0 ]; then
        log "Container health check: Found ${#unhealthy_services[@]} unhealthy, ${#down_services[@]} down, $restart_count total restarts"
    else
        log "Container health check: All containers healthy"
    fi
}

# Function to check container logs for errors
check_log_errors() {
    local error_count=0
    local error_details=""
    local critical_errors=0
    local warning_errors=0
    local openwebui_audio_stt_errors=0
    local openwebui_audio_stt_details=""
    local containers=("postgres" "redis" "qdrant" "ollama" "openwebui" "n8n" "tika" "minio" "pihole" "nginx" "helper_index" "tika_minio_processor" "affine" "affine_postgres" "affine_redis" "mcp_gateway" "langgraph_supervisor")
    
    for container in "${containers[@]}"; do
        # Check if container exists and is running
        if ! docker ps --format "{{.Names}}" | grep -q "^${container}$"; then
            continue
        fi
        
        # Get last 24 hours of logs and check for error patterns
        local critical=$(docker logs --since 24h "${container}" 2>&1 | grep -i -E "(fatal|panic|out of memory|disk full|connection refused)" | wc -l)
        local warnings=$(docker logs --since 24h "${container}" 2>&1 | grep -i -E "(error|exception|failed|timeout)" | wc -l)
        
        if [ "$critical" -gt 0 ] || [ "$warnings" -gt 0 ]; then
            error_count=$((error_count + critical + warnings))
            critical_errors=$((critical_errors + critical))
            warning_errors=$((warning_errors + warnings))
            
            # Get a sample error for context
            local sample_error=$(docker logs --since 24h "${container}" 2>&1 | grep -i -E "(fatal|panic|out of memory|disk full|connection refused|error|exception|failed|timeout)" | tail -1 | cut -c1-100)
            if [ -n "$sample_error" ]; then
                error_details="${error_details}${container}: ${sample_error}...; "
            fi
        fi

        # Open WebUI-specific STT issues: missing model parameter / chunk transcription failures
        if [[ "$container" == "openwebui" ]]; then
            local stt_count
            stt_count=$(docker logs --since 24h "${container}" 2>&1 | grep -i -E "(you must provide a model parameter|Error transcribing chunk|/audio/transcriptions.*400)" | wc -l)
            if [ "$stt_count" -gt 0 ]; then
                openwebui_audio_stt_errors=$((openwebui_audio_stt_errors + stt_count))
                local stt_sample
                stt_sample=$(docker logs --since 24h "${container}" 2>&1 | grep -i -E "(you must provide a model parameter|Error transcribing chunk|/audio/transcriptions.*400)" | tail -1 | cut -c1-140)
                if [ -n "$stt_sample" ]; then
                    openwebui_audio_stt_details="openwebui: ${stt_sample}..."
                fi
            fi
        fi
    done
    
    # Safely JSON-escape free-form log snippets
    local error_details_json
    local openwebui_audio_stt_details_json
    error_details_json=$(printf "%s" "$error_details" | json_escape)
    openwebui_audio_stt_details_json=$(printf "%s" "$openwebui_audio_stt_details" | json_escape)

    # Create log status file
    cat > "/tmp/tu-vm-log-status.json" << EOF
{
    "errors_found": $error_count,
    "critical_errors": $critical_errors,
    "warning_errors": $warning_errors,
    "openwebui_audio_stt_errors": $openwebui_audio_stt_errors,
    "openwebui_audio_stt_details": $openwebui_audio_stt_details_json,
    "last_check": "$(date -Iseconds)",
    "error_details": $error_details_json,
    "containers_checked": ${#containers[@]}
}
EOF
    
    if [ "$error_count" -gt 0 ] || [ "$openwebui_audio_stt_errors" -gt 0 ]; then
        log "Daily log check: Found $error_count errors ($critical_errors critical, $warning_errors warnings) across containers; OpenWebUI STT issues: $openwebui_audio_stt_errors"
    else
        log "Daily log check: No errors found in container logs"
    fi
}

# Function to check for updates using remote digests (no image downloads)
check_for_updates() {
    local updates_available=false
    local message=""
    local details_msg=""
    local platform="linux/amd64"
    local status_file_target="$STATUS_FILE"

    # If status file is not writable (e.g. root-owned), use a user-local fallback.
    if { [ -e "$STATUS_FILE" ] && [ ! -w "$STATUS_FILE" ]; } || { [ ! -e "$STATUS_FILE" ] && [ ! -w "$(dirname "$STATUS_FILE")" ]; }; then
        status_file_target="/tmp/tu-vm-update-status-${USER}.json"
        log "Update status file not writable at $STATUS_FILE, using fallback: $status_file_target"
    fi

    case "$(uname -m)" in
        x86_64) platform="linux/amd64" ;;
        aarch64|arm64) platform="linux/arm64" ;;
        armv7l) platform="linux/arm/v7" ;;
    esac

    # Check for OS updates
    local os_updates=$(apt list --upgradable 2>/dev/null | wc -l)
    local os_updates_num=$((os_updates-1))
    if [ "$os_updates_num" -gt 0 ]; then
        updates_available=true
        message="System updates available"
        details_msg="$os_updates_num packages can be updated"
    fi

    # Images to check
    local docker_images=(
        "postgres:15-alpine"
        "redis:alpine"
        "qdrant/qdrant:latest"
        "ollama/ollama:latest"
        "ghcr.io/open-webui/open-webui:latest"
        "apache/tika:latest"
        "minio/minio:latest"
        "n8nio/n8n:latest"
        "ghcr.io/toeverything/affine:stable"
        "pgvector/pgvector:pg16"
        "pihole/pihole:latest"
        "nginx:alpine"
    )

    # Helper: get local repo digest (manifest list / index digest, same kind
    # as the remote digest below) without pulling. Empty if not present or
    # the image has no RepoDigests (e.g. locally built).
    get_local_digest() {
        local img="$1"
        local ref
        ref=$(docker image inspect --format='{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' "$img" 2>/dev/null || true)
        [ -n "$ref" ] && echo "${ref##*@}"
    }

    # Helper: true if any local RepoDigest of $1 equals digest $2
    has_local_digest() {
        docker image inspect --format='{{range .RepoDigests}}{{.}}{{"\n"}}{{end}}' "$1" 2>/dev/null \
            | grep -q "@$2\$"
    }

    # Helper: get remote top-level (index / manifest list) digest without pulling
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

    # Helper: get remote digest without pulling ($2 platform kept for the
    # JSON report; the top-level digest is platform independent)
    get_remote_digest() {
        local img="$1"
        local digest=""
        # Prefer buildx imagetools if available
        if docker buildx imagetools inspect "$img" >/dev/null 2>&1; then
            digest=$(docker buildx imagetools inspect "$img" --format '{{json .Manifest}}' 2>/dev/null \
                | python3 -c 'import json,sys; print(json.load(sys.stdin).get("digest",""))' 2>/dev/null || true)
        fi
        if [ -z "$digest" ]; then
            digest=$(get_registry_index_digest "$img")
        fi
        echo "$digest"
    }

    local updates_json="[]"
    local docker_updates=0

    for image in "${docker_images[@]}"; do
        # Skip if image not present locally (no update needed yet)
        local local_digest
        local_digest=$(get_local_digest "$image")
        if [ -z "$local_digest" ]; then
            continue
        fi
        local remote_digest
        remote_digest=$(get_remote_digest "$image" "$platform")
        if [ -n "$remote_digest" ] && [ "$local_digest" != "$remote_digest" ] && ! has_local_digest "$image" "$remote_digest"; then
            updates_available=true
            docker_updates=$((docker_updates+1))
            # Append to JSON list
            updates_json=$(python3 - <<PY
import json
arr=json.loads('''$updates_json''')
arr.append({
  "image": "$image",
  "platform": "$platform",
  "local_digest": "$local_digest",
  "remote_digest": "$remote_digest"
})
print(json.dumps(arr))
PY
)
        fi
    done

    if [ "$docker_updates" -gt 0 ]; then
        if [ -n "$message" ]; then
            message="$message, Docker image updates available"
        else
            message="Docker image updates available"
        fi
        if [ -n "$details_msg" ]; then
            details_msg="$details_msg, $docker_updates images outdated"
        else
            details_msg="$docker_updates images outdated"
        fi
    fi

    local message_json details_json
    message_json=$(printf "%s" "$message" | json_escape)
    details_json=$(printf "%s" "$details_msg" | json_escape)

    cat > "$status_file_target" << EOF
{
    "updates_available": $updates_available,
    "last_check": "$(date -Iseconds)",
    "message": $message_json,
    "details": $details_json,
    "os_updates": $os_updates_num,
    "docker_updates": $docker_updates,
    "docker_outdated": $updates_json
}
EOF

    if [ "$updates_available" = true ]; then
        log "Daily checkup: Updates available - $message"
    else
        log "Daily checkup: No updates available"
    fi
}

# Refresh n8n node type definitions if containers are running
refresh_node_types() {
    if docker inspect n8n --format '{{.State.Running}}' 2>/dev/null | grep -q "true"; then
        if docker inspect mcp_gateway --format '{{.State.Running}}' 2>/dev/null | grep -q "true"; then
            log "Refreshing n8n node type definitions..."
            if "$SCRIPT_DIR/scripts/extract-n8n-node-types.sh" >> "$LOG_FILE" 2>&1; then
                local GW_TOKEN
                GW_TOKEN=$(docker exec mcp_gateway printenv MCP_GATEWAY_TOKEN 2>/dev/null)
                if [ -n "$GW_TOKEN" ]; then
                    docker exec mcp_gateway curl -sf -X POST http://localhost:9002/admin/reload-node-types \
                        -H "Authorization: Bearer $GW_TOKEN" >> "$LOG_FILE" 2>&1
                    log "Node types refreshed and reloaded in MCP Gateway"
                fi
            else
                log "WARNING: Node type extraction failed"
            fi
        fi
    fi
}

check_pipeline_integrity() {
    if ! docker inspect mcp_gateway --format '{{.State.Running}}' 2>/dev/null | grep -q "true"; then
        return
    fi

    log "Checking pipeline integrity..."
    local issues=0

    local gw_health
    gw_health=$(docker exec mcp_gateway curl -sf http://localhost:9002/health 2>/dev/null || echo '{}')
    local node_count
    node_count=$(echo "$gw_health" | python3 -c "import sys,json; print(json.loads(sys.stdin.read()).get('nodeTypesCount',0))" 2>/dev/null || echo "0")
    if [ "$node_count" -lt 100 ]; then
        log "WARNING: MCP Gateway has only $node_count node types (expected 400+). Refreshing..."
        refresh_node_types
        issues=$((issues + 1))
    fi

    local rag_sync
    rag_sync=$(docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT data::jsonb->'rag'->'embedding_engine' FROM config WHERE id=1;" 2>/dev/null)
    if [ "$rag_sync" = '"ollama"' ]; then
        log "WARNING: RAG config in DB still points to ollama. Fixing..."
        docker exec postgres psql -U ai_admin -d ai_platform -c "
            UPDATE config SET data = (jsonb_set(jsonb_set(data::jsonb,
                '{rag,embedding_engine}', '\"\"'::jsonb),
                '{rag,embedding_model}', '\"sentence-transformers/all-MiniLM-L6-v2\"'::jsonb))::json
            WHERE id = 1;" >/dev/null 2>&1
        issues=$((issues + 1))
    fi

    local model_ok
    model_ok=$(docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT count(*) FROM model WHERE id='workflow-operator' AND base_model_id IS NOT NULL;" 2>/dev/null)
    if [ "$model_ok" != "1" ]; then
        log "WARNING: workflow-operator model profile is missing or has no base_model_id"
        issues=$((issues + 1))
    fi

    local pipe_ok
    pipe_ok=$(docker exec postgres psql -U ai_admin -d ai_platform -t -A -c "
        SELECT count(*) FROM function WHERE id='anthropic' AND is_active=true;" 2>/dev/null)
    if [ "$pipe_ok" != "1" ]; then
        log "WARNING: Anthropic pipe function is missing or inactive"
        issues=$((issues + 1))
    fi

    if [ "$issues" -eq 0 ]; then
        log "Pipeline integrity: OK"
    else
        log "Pipeline integrity: $issues issue(s) detected"
    fi
}

# Main execution
log "Starting daily checkup..."
check_container_health
check_log_errors
check_for_updates
refresh_node_types
check_pipeline_integrity
log "Daily checkup completed"
