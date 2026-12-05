#!/usr/bin/env bash
# Compare running containers to a signed digests.lock v2.
# Image ID only (docker inspect {{.Image}}). RepoDigests is never required.
# Floor alerts go to the alert log. They are not lar.* bus events.
set -euo pipefail

LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$LIB/../../.." && pwd)"
LOCK="${LAR_FLOOR_LOCK:-/srv/lar-recovery/digests.lock}"
PUB="${LAR_FLOOR_PUBKEY:-/etc/lar/recovery.pub}"
LOG_DIR="${LAR_FLOOR_LOG_DIR:-/var/log/lar-floor}"
ALERT_LOG="${LAR_FLOOR_ALERT_LOG:-$LOG_DIR/alerts.jsonl}"
STATE_DIR="${LAR_FLOOR_STATE_DIR:-/var/lib/lar-floor}"
FREEZE="${LAR_FLOOR_FREEZE:-$LIB/freeze.sh}"
MINISIGN="${LAR_FLOOR_MINISIGN:-minisign}"

DRY=0
MODE="check"
PREFLIGHT_SERVICE=""
PREFLIGHT_IDS=()

usage() {
    echo "usage: digest-check.sh [--dry-run]" >&2
    echo "       digest-check.sh --preflight <image-id>..." >&2
    echo "       digest-check.sh --preflight-compose" >&2
    echo "       digest-check.sh --preflight-service <service>" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY=1; shift ;;
        --preflight)
            MODE="preflight"
            shift
            while [[ $# -gt 0 && "$1" != --* ]]; do
                PREFLIGHT_IDS+=("$1")
                shift
            done
            ;;
        --preflight-compose) MODE="preflight-compose"; shift ;;
        --preflight-service)
            MODE="preflight-service"
            PREFLIGHT_SERVICE="${2:-}"
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

declare -A LOCK_IDS=()

norm_id() {
    local value="${1,,}"
    value="${value//$'\r'/}"
    value="${value//$'\n'/}"
    if [[ "$value" =~ ^[0-9a-f]{64}$ ]]; then
        value="sha256:${value}"
    fi
    printf '%s' "$value"
}

parse_lock() {
    LOCK_IDS=()
    local line kind id
    [[ -f "$LOCK" ]] || return 1
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*# ]] && continue
        line="${line%%#*}"
        [[ -z "${line//[[:space:]]/}" ]] && continue
        read -r _ kind _ <<<"$line"
        if [[ "$kind" == "pulled" ]]; then
            if [[ "$line" =~ id=(sha256:[0-9a-fA-F]{64}) ]]; then
                id="$(norm_id "${BASH_REMATCH[1]}")"
                LOCK_IDS["$id"]=1
            fi
        elif [[ "$kind" == "local" ]]; then
            if [[ "$line" =~ (sha256:[0-9a-fA-F]{64}) ]]; then
                id="$(norm_id "${BASH_REMATCH[1]}")"
                LOCK_IDS["$id"]=1
            fi
        fi
    done <"$LOCK"
}

emit_alert() {
    python3 "$LIB/alert_append.py" --log "$ALERT_LOG" "$@"
}

resign_hint() {
    echo "refusing to start an image that is not in the signed lock" >&2
    echo "re-sign at the console: scripts/lar-digests-lock.sh && scripts/lar-floor-sign.sh --key <offline-key> $LOCK" >&2
}

signature_ok() {
    [[ -f "$LOCK" && -f "$PUB" ]] || return 1
    "$MINISIGN" -Vm "$LOCK" -p "$PUB" >/dev/null 2>&1
}

state_now() {
    local state_file="$STATE_DIR/state"
    if [[ -f "$state_file" ]]; then
        local line
        line="$(grep -E '^state=' "$state_file" | tail -n 1 || true)"
        printf '%s' "${line#state=}"
    else
        printf '%s' "NORMAL"
    fi
}

freeze_for() {
    local trigger="$1"
    if [[ "$DRY" -eq 1 ]]; then
        echo "dry-run: would freeze ($trigger)"
        return 0
    fi
    if [[ "$(state_now)" == "FROZEN" ]]; then
        echo "already FROZEN; not repeating freeze"
        return 0
    fi
    LAR_FLOOR_STATE_DIR="$STATE_DIR" \
        LAR_FLOOR_LOG_DIR="$LOG_DIR" \
        LAR_FLOOR_ALERT_LOG="$ALERT_LOG" \
        "$FREEZE" --trigger "$trigger" --no-alert
}

docker_up() {
    docker info >/dev/null 2>&1
}

collect_compose_ids() {
    local target="${1:-}"
    local config
    # shellcheck disable=SC1091
    source "$ROOT/scripts/lar-compose-env.sh"
    config="$(docker compose config --format json)"
    LAR_PREFLIGHT_SERVICE="$target" python3 -c '
import json, os, sys
cfg = json.loads(sys.stdin.read())
enabled = {p for p in os.environ.get("COMPOSE_PROFILES", "").split(",") if p}
target = os.environ.get("LAR_PREFLIGHT_SERVICE", "")
for name, svc in sorted(cfg.get("services", {}).items()):
    profiles = svc.get("profiles") or []
    if target:
        if name != target:
            continue
    elif profiles and not (set(profiles) & enabled):
        continue
    image = svc.get("image") or ""
    print("|".join((name, image)))
' <<<"$config" | while IFS='|' read -r name image; do
        local id=""
        if [[ -n "$image" ]]; then
            id="$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null || true)"
        else
            id="$(docker compose images -q "$name" 2>/dev/null | head -n 1 || true)"
        fi
        if [[ -z "$id" ]]; then
            echo "UNRESOLVED $name"
        else
            echo "ID $(norm_id "$id")"
        fi
    done
}

preflight_ids() {
    local id
    if ! signature_ok || ! parse_lock; then
        resign_hint
        emit_alert --source digest --severity alert --action none --state-after NORMAL --code bad_signature
        exit 1
    fi
    if [[ ${#PREFLIGHT_IDS[@]} -eq 0 ]]; then
        resign_hint
        emit_alert --source digest --severity alert --action none --state-after NORMAL --code unsigned_image
        exit 1
    fi
    for id in "${PREFLIGHT_IDS[@]}"; do
        id="$(norm_id "$id")"
        if [[ -z "${LOCK_IDS[$id]:-}" ]]; then
            echo "refusing to start: $id is not in the signed lock" >&2
            resign_hint
            emit_alert --source digest --severity alert --action none --state-after NORMAL --code unsigned_image
            exit 1
        fi
    done
    exit 0
}

load_preflight_from_compose() {
    local line kind value
    PREFLIGHT_IDS=()
    while IFS= read -r line; do
        kind="${line%% *}"
        value="${line#* }"
        if [[ "$kind" == "UNRESOLVED" ]]; then
            echo "refusing to start: service $value has no image id in the signed lock" >&2
            resign_hint
            emit_alert --source digest --severity alert --action none --state-after NORMAL --code unsigned_image
            exit 1
        fi
        if [[ "$kind" == "ID" ]]; then
            PREFLIGHT_IDS+=("$value")
        fi
    done < <(collect_compose_ids "$PREFLIGHT_SERVICE")
    MODE="preflight"
    preflight_ids
}

watch_canary() {
    # The digest unit sets this. A down canaryd is an alert, not a freeze.
    [[ "${LAR_FLOOR_WATCH_CANARY:-}" == "1" ]] || return 0
    local sock="${LAR_FLOOR_CANARY_SOCKET:-/run/lar-floor/canary.sock}"
    if [[ -S "$sock" ]]; then
        return 0
    fi
    local after="NORMAL" action="led_amber"
    if [[ "$(state_now)" == "FROZEN" ]]; then
        after="FROZEN"
        action="none"
    fi
    emit_alert --source canary --severity alert --action "$action" --state-after "$after" --code canaryd_down
}

check_running() {
    watch_canary
    if ! docker_up; then
        emit_alert --source digest --severity alert --action led_amber --state-after NORMAL --code docker_unavailable
        echo "docker unavailable"
        exit 0
    fi
    local after="NORMAL" action="none" severity="alert"
    if ! signature_ok || ! parse_lock; then
        if [[ "$DRY" -eq 0 ]]; then
            freeze_for digest || true
            after="FROZEN"
            action="freeze"
            severity="freeze"
        fi
        emit_alert --source digest --severity "$severity" --action "$action" --state-after "$after" --code bad_signature
        [[ "$DRY" -eq 1 ]] && exit 0
        exit 3
    fi
    local cid image name mismatch=0
    while IFS= read -r cid; do
        [[ -z "$cid" ]] && continue
        image="$(docker inspect --format '{{.Image}}' "$cid")"
        name="$(docker inspect --format '{{.Name}}' "$cid")"
        name="${name#/}"
        image="$(norm_id "$image")"
        # docker load leaves RepoDigests empty. The comparison never uses it.
        docker image inspect --format '{{json .RepoDigests}}' "$image" >/dev/null 2>&1 || true
        if [[ -z "${LOCK_IDS[$image]:-}" ]]; then
            mismatch=1
            if [[ "$DRY" -eq 0 ]]; then
                freeze_for digest || true
                emit_alert --source digest --severity freeze --action freeze --state-after FROZEN \
                    --container "$name" --code digest_mismatch
            else
                echo "dry-run: mismatch container=$name image=$image"
                emit_alert --source digest --severity alert --action none --state-after NORMAL \
                    --container "$name" --code digest_mismatch
            fi
            # One freeze is enough; keep scanning only in dry-run.
            [[ "$DRY" -eq 1 ]] && continue
            exit 3
        fi
    done < <(docker ps --format '{{.ID}}')
    if [[ "$mismatch" -eq 0 ]]; then
        exit 0
    fi
    exit 0
}

export LAR_FLOOR_LOCK LOCK
case "$MODE" in
    preflight) preflight_ids ;;
    preflight-compose)
        PREFLIGHT_SERVICE=""
        load_preflight_from_compose
        ;;
    preflight-service)
        if [[ -z "$PREFLIGHT_SERVICE" ]]; then
            usage
            exit 2
        fi
        load_preflight_from_compose
        ;;
    check) check_running ;;
    *) usage; exit 2 ;;
esac
