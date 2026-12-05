#!/usr/bin/env bash
# lar-stage-flow: v1
# Stage image updates. Do not swap the running stack.
# Promote and --apply-now are console-only and refuse an unsigned candidate.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAGED="${LAR_STAGED_DIR:-/var/lib/lifeforge/staged}"
ARCHIVE="${LAR_LOCK_ARCHIVE:-/var/lib/lifeforge/locks}"
PIN_FILE="${LAR_PIN_FILE:-$ROOT/docker-compose.yml}"
LOCK_DEST="${LAR_FLOOR_LOCK:-/srv/lar-recovery/digests.lock}"
PUB="${LAR_FLOOR_PUBKEY:-/etc/lar/recovery.pub}"
LOCKFILE="${LAR_STAGE_LOCK:-/tmp/lar-weekly-stage.lock}"

# shellcheck disable=SC1091
source "$ROOT/scripts/lar-compose-env.sh"

take_lock() {
    local cmd="$1"
    mkdir -p "$(dirname "$LOCKFILE")"
    exec 9>"$LOCKFILE"
    if ! flock -n 9; then
        if [[ "$cmd" == "--stage" || "$cmd" == "stage" ]]; then
            echo "stage skipped: lock busy" >&2
            exit 0
        fi
        echo "lock busy" >&2
        exit 1
    fi
}

console_only() {
    if [[ -n "${SSH_CONNECTION:-}" || -n "${SSH_CLIENT:-}" || -n "${SSH_TTY:-}" ]]; then
        echo "refusing: SSH session is not the local console" >&2
        exit 1
    fi
    local tty_path
    tty_path="$(tty 2>/dev/null || true)"
    case "$tty_path" in
        /dev/tty[1-6]|/dev/ttyS*|/dev/ttyAMA*|/dev/ttyUSB*) ;;
        *)
            echo "refusing: not a local console (${tty_path:-no tty})" >&2
            exit 1
            ;;
    esac
    if [[ -n "${SUDO_USER:-}" ]]; then
        case "$tty_path" in
            /dev/tty[1-6]|/dev/ttyS*|/dev/ttyAMA*|/dev/ttyUSB*) ;;
            *)
                echo "refusing: sudo from a non-console session" >&2
                exit 1
                ;;
        esac
    fi
}

lookup_source_tag() {
    local want="$1" line pair rest
    while IFS= read -r line; do
        line="${line//\"/}"
        line="${line//[[:space:]]/}"
        [[ "$line" == *"|"* ]] || continue
        pair="${line%%|*}"
        rest="${line#*|}"
        if [[ "$pair" == "$want" ]]; then
            printf '%s' "${rest%%|*}"
            return 0
        fi
    done < <(awk '
        /OFFICIAL_UPDATE_IMAGE_PAIRS=\(/ {p=1; next}
        p && /^\)/ {exit}
        p {print}
    ' "$ROOT/lifeforge.sh")
    return 1
}

list_services() {
    docker compose config --format json | python3 -c '
import json, sys
cfg = json.loads(sys.stdin.read())
for name, svc in sorted(cfg.get("services", {}).items()):
    image = svc.get("image") or ""
    has_build = "yes" if "build" in svc else "no"
    container = svc.get("container_name") or name
    print("|".join((name, image, has_build, container)))
'
}

cmd_stage() {
    local date spec manifest svc image has_build container id source inspect_ref repo
    date="$(date -u +%Y%m%d)"
    spec="$(mktemp)"
    manifest="$(mktemp)"
    : >"$spec"
    : >"$manifest"
    while IFS='|' read -r svc image has_build container; do
        [[ -z "$svc" ]] && continue
        if [[ "$has_build" == "yes" ]]; then
            docker compose build "$svc"
            id="$(docker compose images -q "$svc" | head -n 1 || true)"
            if [[ -z "$id" ]]; then
                echo "build produced no image id for $svc" >&2
                exit 1
            fi
            docker tag "$id" "lifeforge-staged/${svc}:${date}"
            printf '%s local %s\n' "$svc" "$id" >>"$spec"
            printf '%s|local|%s|%s|%s|lifeforge-staged/%s:%s\n' \
                "$svc" "$id" "$id" "$container" "$svc" "$date" >>"$manifest"
            continue
        fi
        if [[ -z "$image" ]]; then
            continue
        fi
        source=""
        source="$(lookup_source_tag "$svc" || true)"
        inspect_ref="$image"
        if [[ -n "$source" ]]; then
            docker pull "$source"
            inspect_ref="$source"
        fi
        id="$(docker image inspect --format '{{.Id}}' "$inspect_ref")"
        repo="$(docker image inspect --format '{{index .RepoDigests 0}}' "$inspect_ref" || true)"
        if [[ -z "$repo" || "$repo" == "<no value>" ]]; then
            echo "no repo digest for $svc; refusing to invent one" >&2
            exit 1
        fi
        docker tag "$id" "lifeforge-staged/${svc}:${date}"
        printf '%s pulled %s %s\n' "$svc" "$repo" "$id" >>"$spec"
        printf '%s|pulled|%s|%s|%s|lifeforge-staged/%s:%s\n' \
            "$svc" "$repo" "$id" "$container" "$svc" "$date" >>"$manifest"
    done < <(list_services)
    mkdir -p "$STAGED"
    "$ROOT/scripts/lar-digests-lock.sh" --from-spec "$spec" --out "$STAGED/digests.lock.candidate"
    cp "$manifest" "$STAGED/manifest.tsv"
    rm -f "$STAGED/digests.lock.candidate.minisig" "$STAGED/union.json"
    python3 - "$STAGED/READY.json" "$date" "$STAGED/manifest.tsv" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path
ready, date, manifest = sys.argv[1:]
services = []
for line in Path(manifest).read_text(encoding="utf-8").splitlines():
    if line.strip():
        services.append(line.split("|", 1)[0])
Path(ready).write_text(json.dumps({
    "ready": True,
    "staged_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "date": date,
    "candidate": "digests.lock.candidate",
    "message": "staged update ready; sign at the console",
    "services": services,
}, indent=2) + "\n", encoding="utf-8")
PY
    rm -f "$spec" "$manifest"
    echo "staged; sign at the console with: $ROOT/lifeforge.sh update promote"
}

apply_pins() {
    local lock_file="$1"
    python3 - "$PIN_FILE" "$lock_file" <<'PY'
import re, sys
from pathlib import Path
pin_path, lock_path = sys.argv[1:]
text = Path(pin_path).read_text(encoding="utf-8")
for line in Path(lock_path).read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    parts = line.split()
    if len(parts) < 4 or parts[1] != "pulled":
        continue
    service, image = parts[0], parts[2]
    pattern = re.compile(
        r"(^  " + re.escape(service) + r":\n(?:    .*\n)*?    image:\s*)(\S+)",
        re.M,
    )
    match = pattern.search(text)
    if not match:
        continue
    text = text[:match.start(2)] + image + text[match.end(2):]
Path(pin_path).write_text(text, encoding="utf-8")
PY
}

write_union() {
    local current="$1" candidate="$2" dest="$3"
    python3 - "$current" "$candidate" "$dest" "$STAGED/union.json" <<'PY'
import hashlib, json, sys
from pathlib import Path

current_path, candidate_path, dest, marker_path = sys.argv[1:]

def body(path):
    file = Path(path)
    if not file.is_file():
        return []
    lines = []
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        lines.append(line)
    return lines

def header_from(path):
    file = Path(path)
    if not file.is_file():
        return ""
    for line in file.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            return line
    return ""

candidate_lines = body(candidate_path)
digest = hashlib.sha256("\n".join(candidate_lines).encode()).hexdigest()
committed = Path(marker_path)
pending = Path(str(marker_path) + ".pending")
phase = "union"
if committed.is_file():
    state = json.loads(committed.read_text(encoding="utf-8"))
    if state.get("phase") == "union" and state.get("candidate_sha256") == digest:
        phase = "retire"
kept = candidate_lines if phase == "retire" else []
if phase == "union":
    seen = set()
    for line in body(current_path) + candidate_lines:
        if line not in seen:
            seen.add(line)
            kept.append(line)
header = header_from(candidate_path) or header_from(current_path)
text = (header + "\n" if header else "") + "\n".join(kept) + ("\n" if kept else "")
Path(dest).write_text(text, encoding="utf-8")
pending.write_text(json.dumps({"phase": phase, "candidate_sha256": digest}) + "\n", encoding="utf-8")
print(phase)
PY
}

rows_from_lock() {
    local lock_file="$1" dest="$2"
    python3 - "$lock_file" "$dest" <<'PY'
import sys
from pathlib import Path
lock_path, dest = sys.argv[1:]
rows = []
for line in Path(lock_path).read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    parts = line.split()
    if len(parts) < 3:
        continue
    service, kind = parts[0], parts[1]
    if kind == "pulled" and len(parts) >= 4 and parts[3].startswith("id="):
        image, image_id = parts[2], parts[3].split("=", 1)[1]
    elif kind == "local":
        image = image_id = parts[2]
    else:
        continue
    rows.append(f"{service}|{kind}|{image}|{image_id}|{service}|")
Path(dest).write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
PY
}

recreate_from_manifest() {
    local lock_file="$1"
    local manifest="${2:-$STAGED/manifest.tsv}"
    [[ -f "$manifest" ]] || return 0
    local svc kind image id container staged phase_line
    while IFS='|' read -r svc kind image id container staged; do
        [[ -z "$svc" ]] && continue
        LAR_FLOOR_LOCK="$lock_file" LAR_FLOOR_PUBKEY="$PUB" \
            "$ROOT/host/floor/libexec/digest-check.sh" --preflight "$id"
        if [[ -n "$staged" ]]; then
            docker tag "$staged" "$image" || true
        fi
        docker compose up -d --no-deps "$svc"
        local status
        status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container")"
        if [[ "$status" != "healthy" && "$status" != "running" ]]; then
            echo "health check failed for $svc ($status)" >&2
            exit 1
        fi
    done <"$manifest"
}

install_signed_lock() {
    local signed="$1"
    local dest_dir
    dest_dir="$(dirname "$LOCK_DEST")"
    if mkdir -p "$dest_dir" 2>/dev/null && [[ -w "$dest_dir" ]]; then
        if [[ -f "$LOCK_DEST" ]]; then
            mkdir -p "$ARCHIVE"
            local stamp
            stamp="$(date -u +%Y%m%dT%H%M%SZ)"
            cp "$LOCK_DEST" "$ARCHIVE/${stamp}.lock"
            if [[ -f "$LOCK_DEST.minisig" ]]; then
                cp "$LOCK_DEST.minisig" "$ARCHIVE/${stamp}.lock.minisig"
            fi
        fi
        cp "$signed" "$LOCK_DEST"
        cp "$signed.minisig" "$LOCK_DEST.minisig"
    else
        cp "$signed" "$STAGED/digests.lock.signed"
        cp "$signed.minisig" "$STAGED/digests.lock.signed.minisig"
        echo "signed lock left at $STAGED/digests.lock.signed"
        echo "copy it to /srv/lar-recovery/digests.lock at the console"
    fi
}

sign_or_refuse() {
    local file="$1" key="$2"
    if [[ -z "$key" ]]; then
        echo "refusing: unsigned candidate" >&2
        exit 1
    fi
    if [[ ! -f "$key" ]]; then
        echo "refusing: unsigned candidate" >&2
        exit 1
    fi
    "$ROOT/scripts/lar-floor-sign.sh" --key "$key" "$file"
    if [[ ! -f "$file.minisig" ]]; then
        echo "refusing: unsigned candidate" >&2
        exit 1
    fi
}

cmd_promote() {
    local key="" use_lock=""
    console_only
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --key) key="${2:-}"; shift 2 ;;
            --lock) use_lock="${2:-}"; shift 2 ;;
            *) echo "unknown argument: $1" >&2; exit 2 ;;
        esac
    done
    key="${key:-${LAR_FLOOR_SIGN_KEY:-}}"
    mkdir -p "$STAGED"
    local union="$STAGED/digests.lock.union"
    if [[ -n "$use_lock" ]]; then
        if [[ ! -f "$use_lock" || ! -f "$use_lock.minisig" ]]; then
            echo "refusing: unsigned lock" >&2
            exit 1
        fi
        minisign -Vm "$use_lock" -p "$PUB"
        cp "$use_lock" "$union"
        cp "$use_lock.minisig" "$union.minisig"
        apply_pins "$use_lock"
        local rows
        rows="$(mktemp)"
        rows_from_lock "$use_lock" "$rows"
        recreate_from_manifest "$union" "$rows"
        rm -f "$rows"
        install_signed_lock "$union"
        echo "promoted the signed lock; no rebuild and no compose backup restore"
        return 0
    else
        local candidate="$STAGED/digests.lock.candidate"
        if [[ ! -f "$candidate" ]]; then
            echo "no staged candidate" >&2
            exit 1
        fi
        local current="$LOCK_DEST"
        [[ -f "$current" ]] || current="$candidate"
        write_union "$current" "$candidate" "$union" >/dev/null
        sign_or_refuse "$union" "$key"
        if [[ -f "$STAGED/union.json.pending" ]]; then
            mv "$STAGED/union.json.pending" "$STAGED/union.json"
        fi
        if [[ -x "$ROOT/scripts/lar-supply-chain.sh" ]]; then
            "$ROOT/scripts/lar-supply-chain.sh" --lock "$union" || true
        fi
        apply_pins "$candidate"
    fi
    recreate_from_manifest "$union"
    install_signed_lock "$union"
    echo "promoted one service at a time; the running project was not stopped as a group"
}

cmd_apply_now() {
    # Console-only. Signing is required. Services are recreated one at a time.
    cmd_promote "$@"
}

cmd_rollback() {
    local use_lock=""
    console_only
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --lock) use_lock="${2:-}"; shift 2 ;;
            *) echo "unknown argument: $1" >&2; exit 2 ;;
        esac
    done
    if [[ -z "$use_lock" ]]; then
        use_lock="$(find "$ARCHIVE" -maxdepth 1 -type f -name '*.lock' ! -name '*.minisig' 2>/dev/null | sort | tail -n 1 || true)"
    fi
    if [[ -z "$use_lock" ]]; then
        echo "no previous signed lock" >&2
        exit 1
    fi
    cmd_promote --lock "$use_lock"
}

main() {
    local cmd="${1:---stage}"
    take_lock "$cmd"
    case "$cmd" in
        --stage|stage)
            if [[ $# -gt 0 ]]; then
                shift
            fi
            cmd_stage "$@"
            ;;
        promote)
            shift
            cmd_promote "$@"
            ;;
        --apply-now)
            shift
            cmd_apply_now "$@"
            ;;
        rollback)
            shift
            cmd_rollback "$@"
            ;;
        -h|--help)
            echo "usage: weekly-stack-update.sh [--stage | promote | --apply-now | rollback]" >&2
            ;;
        *)
            echo "unknown command: $cmd" >&2
            exit 2
            ;;
    esac
}

main "$@"
