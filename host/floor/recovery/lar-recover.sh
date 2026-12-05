#!/usr/bin/env bash
# Air-gapped recovery (item 46). Human gate: a local console (or the button unit, freeze only).
# Exactly three actions. Un-freeze and data restore are not actions. No learning, no listener.
set -euo pipefail

ROOT="/srv/lar-recovery"
PUB="${LAR_RECOVERY_PUB:-/etc/lar/recovery.pub}"
LOG_DIR="${LAR_FLOOR_LOG_DIR:-/var/log/lar-floor}"
ENV_FILE="${LAR_ENV_FILE:-/home/srv/tu-vm/.env}"
FREEZE="${LAR_FREEZE_SH:-/usr/local/libexec/lar-floor/freeze.sh}"
DRY=0
ACTION=""
ROT_IDENT=""
ROT_TMP=""

refuse() { echo "lar-recover: $*" >&2; exit 1; }

log_line() {
    mkdir -p "$LOG_DIR"
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >>"$LOG_DIR/recovery.log"
}

console_only() {
    if [[ -n "${SSH_CONNECTION:-}${SSH_CLIENT:-}${SSH_TTY:-}" ]]; then
        refuse "SSH session is not the local console"
    fi
    local tty_path
    tty_path="$(tty 2>/dev/null || true)"
    case "$tty_path" in
        /dev/tty[1-6]|/dev/ttyS*) ;;
        *) refuse "not a local console" ;;
    esac
}

mounted_ro() {
    local opts token
    opts="$(findmnt -n -o OPTIONS -T "$ROOT" 2>/dev/null || true)"
    [[ -n "$opts" ]] || refuse "recovery volume is not mounted read-only"
    IFS=',' read -r -a tokens <<<"$opts"
    for token in "${tokens[@]}"; do
        [[ "$token" == "ro" ]] && return 0
    done
    refuse "recovery volume is not mounted read-only"
}

from_volume() {
    local here
    here="$(readlink -f "$0")"
    [[ "$here" == "$ROOT/lar-recover.sh" ]] || refuse "must run from $ROOT/lar-recover.sh"
}

self_check() {
    minisign -Vm "$ROOT/lar-recover.sh" -p "$PUB" || refuse "script signature failed"
    (cd "$ROOT" && sha256sum -c SHA256SUMS) || refuse "SHA256SUMS failed"
}

set_number() {
    local raw
    [[ -f "$ROOT/secrets/SET" ]] || refuse "secret set number missing"
    raw="$(tr -d '[:space:]' <"$ROOT/secrets/SET")"
    [[ "$raw" =~ ^[0-9]+$ ]] || refuse "secret set number is not a fixed integer"
    printf '%s\n' "$raw"
}

cleanup_rotate() {
    if [[ -n "${ROT_IDENT:-}" && -f "$ROT_IDENT" ]]; then
        shred -u "$ROT_IDENT" 2>/dev/null || rm -f "$ROT_IDENT"
    fi
    if [[ -n "${ROT_TMP:-}" && -f "$ROT_TMP" ]]; then
        shred -u "$ROT_TMP" 2>/dev/null || rm -f "$ROT_TMP"
    fi
    true
}

do_freeze() {
    local -a args=(--trigger console)
    [[ "$DRY" -eq 1 ]] && args+=(--dry-run)
    log_line "freeze"
    exec "$FREEZE" "${args[@]}"
}

do_rotate() {
    local setn ident_line
    setn="$(set_number)"
    if [[ "$DRY" -eq 1 ]]; then
        echo "dry-run: age -d secrets/next.env.age"
        echo "dry-run: replace $ENV_FILE as a whole file"
        log_line "rotate dry-run secret-set=$setn"
        return 0
    fi
    [[ -f "$ROOT/secrets/next.env.age" ]] || refuse "secrets/next.env.age missing"
    [[ -r /dev/tty ]] || refuse "offline key must be typed at the console"
    ROT_IDENT="$(mktemp -p /dev/shm lar-recover-age.XXXXXX)"
    ROT_TMP="$(mktemp -p /dev/shm lar-recover-env.XXXXXX)"
    chmod 600 "$ROT_IDENT" "$ROT_TMP"
    trap cleanup_rotate EXIT
    printf 'Offline age identity (one line, not echoed). Press enter.\n' >/dev/tty
    IFS= read -r -s ident_line </dev/tty || refuse "no identity entered"
    printf '\n' >/dev/tty
    [[ -n "$ident_line" ]] || refuse "no identity entered"
    printf '%s\n' "$ident_line" >"$ROT_IDENT"
    ident_line=""
    age -d -i "$ROT_IDENT" -o "$ROT_TMP" "$ROOT/secrets/next.env.age" || refuse "age decrypt failed"
    chmod 600 "$ROT_TMP"
    mv -f "$ROT_TMP" "$ENV_FILE"
    log_line "rotate secret-set=$setn"
}

do_restore() {
    local tar svc id ref loaded name
    local -a tars fields
    minisign -Vm "$ROOT/digests.lock" -p "$PUB" || refuse "digests.lock signature failed"
    shopt -s nullglob
    tars=("$ROOT/images/"*.tar)
    if [[ ${#tars[@]} -eq 0 ]]; then
        log_line "restore-images none"
        echo "no images to load; nothing started"
        return 0
    fi
    for tar in "${tars[@]}"; do
        svc="$(basename "$tar" .tar)"
        grep -F -q "  images/${svc}.tar" "$ROOT/SHA256SUMS" || refuse "$svc tar is not in SHA256SUMS"
        mapfile -t fields < <(awk -v svc="$svc" '
            $1 == svc && $2 == "pulled" {
                id = ""
                for (i = 4; i <= NF; i++) if ($i ~ /^id=sha256:[0-9a-f]{64}$/) id = substr($i, 4)
                print id
                print $3
                exit
            }
            $1 == svc && $2 == "local" { print $3; print ""; exit }
        ' "$ROOT/digests.lock")
        id="${fields[0]:-}"
        ref="${fields[1]:-}"
        [[ "$id" =~ ^sha256:[0-9a-f]{64}$ ]] || refuse "no image id in the signed lock for $svc"
        if [[ "$DRY" -eq 1 ]]; then
            echo "dry-run: docker load -i images/${svc}.tar"
            echo "dry-run: docker tag $id ${svc}:lar-recovery"
            continue
        fi
        loaded="$(docker load -i "$tar" | awk '/^Loaded image ID:/{print $4; exit}')"
        [[ "$loaded" == "$id" ]] || refuse "loaded image id does not match the signed lock for $svc"
        docker tag "$loaded" "${svc}:lar-recovery"
        if [[ -n "$ref" && "$ref" == *@* ]]; then
            name="${ref%%@*}"
            [[ -n "$name" && "$name" != "$svc" ]] && docker tag "$loaded" "${name}:lar-recovery"
        fi
    done
    log_line "restore-images"
    echo "images retagged; nothing started"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY=1; shift ;;
        freeze|rotate|restore-images)
            [[ -z "$ACTION" ]] || refuse "exactly one action"
            ACTION="$1"
            shift
            ;;
        *) refuse "unknown action: $1" ;;
    esac
done
[[ -n "$ACTION" ]] || refuse "usage: lar-recover.sh [--dry-run] freeze|rotate|restore-images"

if [[ "${LAR_RECOVERY_FIXTURE:-}" == "1" ]]; then
    ROOT="${LAR_RECOVERY_ROOT:-}"
    case "$ROOT" in
        /tmp/*|/dev/shm/*) ;;
        *) refuse "fixture root must be under /tmp" ;;
    esac
    if [[ "$ACTION" == "rotate" ]]; then
        case "$ENV_FILE" in
            /tmp/*|/dev/shm/*) ;;
            *) refuse "fixture rotate refuses the installed env file" ;;
        esac
    fi
fi

console_only
from_volume
mounted_ro
self_check
case "$ACTION" in
    freeze) do_freeze ;;
    rotate) do_rotate ;;
    restore-images) do_restore ;;
    *) refuse "unknown action: $ACTION" ;;
esac
