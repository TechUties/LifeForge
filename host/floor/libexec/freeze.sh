#!/usr/bin/env bash
# Floor freeze action (roadmap §11.2). Un-freeze stays human-triggered.
# S9.2 wraps this in the full FREEZING/FROZEN/RECOVERING/VERIFYING machine.
set -euo pipefail

LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="${LAR_FLOOR_STATE_DIR:-/var/lib/lar-floor}"
LOG_DIR="${LAR_FLOOR_LOG_DIR:-/var/log/lar-floor}"
ALERT_LOG="${LAR_FLOOR_ALERT_LOG:-$LOG_DIR/alerts.jsonl}"
TRIGGER="console"
DRY=0
NO_ALERT=0

usage() {
    echo "usage: freeze.sh [--dry-run] [--trigger digest|honeyfile|canary|button|console] [--no-alert]" >&2
    echo "       freeze.sh unfreeze   # refused; un-freeze is a console human step" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        unfreeze)
            echo "un-freeze is human-triggered at the console; this program does not leave FROZEN" >&2
            exit 2
            ;;
        --dry-run) DRY=1; shift ;;
        --trigger) TRIGGER="${2:-}"; shift 2 ;;
        --no-alert) NO_ALERT=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

case "$TRIGGER" in
    digest|honeyfile|canary|button|console) ;;
    *) echo "unknown trigger: $TRIGGER" >&2; exit 2 ;;
esac

run_cmd() {
    if [[ "$DRY" -eq 1 ]]; then
        printf 'dry-run:'
        printf ' %q' "$@"
        printf '\n'
        return 0
    fi
    "$@"
}

gen_code() {
    local -a words=(ash bay cob den elm fog gem hop ivy jot keg law mud nib oak peg rim sag tar urn vow wax yew zed)
    local -A used=()
    local picked=() word
    while [[ ${#picked[@]} -lt 6 ]]; do
        word="${words[$((RANDOM % ${#words[@]}))]}"
        [[ -n "${used[$word]:-}" ]] && continue
        used[$word]=1
        picked+=("$word")
    done
    printf '%s\n' "${picked[*]}"
}

write_state() {
    local state="$1" code="$2"
    mkdir -p "$STATE_DIR"
    local tmp
    tmp="$(mktemp "$STATE_DIR/.state.XXXXXX")"
    cat >"$tmp" <<EOF
state=$state
trigger=$TRIGGER
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
code=$code
EOF
    mv "$tmp" "$STATE_DIR/state"
}

append_log() {
    local line="$1"
    mkdir -p "$LOG_DIR"
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$line" >>"$LOG_DIR/recovery.log"
}

emit_alert() {
    local severity="$1" action="$2" state_after="$3" code="$4"
    [[ "$NO_ALERT" -eq 1 ]] && return 0
    python3 "$LIB/alert_append.py" \
        --log "$ALERT_LOG" \
        --source recovery \
        --severity "$severity" \
        --action "$action" \
        --state-after "$state_after" \
        --code "$code"
}

CODE="$(gen_code)"
if [[ "$DRY" -eq 1 ]]; then
    echo "dry-run: would freeze trigger=$TRIGGER"
    echo "dry-run: freeze code withheld until a real freeze"
else
    write_state FREEZING "$CODE"
    echo "freeze code: $CODE"
    append_log "FREEZING trigger=$TRIGGER"
fi

# Firewall first (UFW does not cover Docker published ports).
run_cmd ufw default deny incoming
run_cmd ufw default deny outgoing
run_cmd ufw allow in on lo
run_cmd ufw allow out on lo
run_cmd iptables -I DOCKER-USER 1 -j DROP

# Host qdrant.service and lar-qdrant.service are not containers; leave them running.
# Reachability collapses to loopback because the rules above allow lo only.
KILL_FIRST=(lar_core lar_egress agent_runner lar_sandbox mcp_gateway ts_lar ts_lar_app)
if [[ "$DRY" -eq 1 ]]; then
    for name in "${KILL_FIRST[@]}"; do
        run_cmd docker kill "$name"
    done
    echo "dry-run: docker stop -t 5 <every other running container>"
    exit 0
fi

if ! docker info >/dev/null 2>&1; then
    emit_alert alert led_amber FROZEN docker_unavailable
    write_state FROZEN "$CODE"
    append_log "FROZEN trigger=$TRIGGER docker_unavailable"
    exit 0
fi

mapfile -t running < <(docker ps --format '{{.Names}}')
declare -A running_set=()
for name in "${running[@]}"; do
    [[ -n "$name" ]] && running_set["$name"]=1
done
for name in "${KILL_FIRST[@]}"; do
    if [[ -n "${running_set[$name]:-}" ]]; then
        docker kill "$name"
        unset "running_set[$name]"
    fi
done
for name in "${!running_set[@]}"; do
    docker stop -t 5 "$name"
done

write_state FROZEN "$CODE"
append_log "FROZEN trigger=$TRIGGER"
emit_alert freeze freeze FROZEN "freeze_${TRIGGER}"
