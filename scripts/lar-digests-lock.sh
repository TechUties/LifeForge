#!/usr/bin/env bash
# Generate digests.lock v2. Does not sign and does not contact a registry.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT=""
SPEC=""
DISCOVER=0

usage() {
    echo "usage: lar-digests-lock.sh (--from-spec FILE | --discover) [--out FILE]" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --from-spec) SPEC="${2:-}"; shift 2 ;;
        --discover) DISCOVER=1; shift ;;
        --out) OUT="${2:-}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ "$DISCOVER" -eq 1 && -n "$SPEC" ]]; then
    echo "use either --discover or --from-spec" >&2
    exit 2
fi
if [[ "$DISCOVER" -eq 0 && -z "$SPEC" ]]; then
    usage
    exit 2
fi

header() {
    local utc sha
    utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    sha="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    printf '# lar digests.lock v2 — generated %s from docker-compose.yml @ %s\n' "$utc" "$sha"
}

emit_spec() {
    local spec="$1"
    header
    local svc kind a b
    while read -r svc kind a b; do
        [[ -z "${svc:-}" ]] && continue
        [[ "$svc" == \#* ]] && continue
        if [[ "$kind" == "pulled" ]]; then
            if [[ -z "${a:-}" || -z "${b:-}" ]]; then
                echo "pulled spec line needs an image ref and an image id" >&2
                exit 1
            fi
            printf '%-12s pulled  %s  id=%s\n' "$svc" "$a" "$b"
        elif [[ "$kind" == "local" ]]; then
            if [[ -z "${a:-}" ]]; then
                echo "local spec line needs an image id" >&2
                exit 1
            fi
            printf '%-12s local   %s\n' "$svc" "$a"
        else
            echo "unknown lock kind: ${kind:-}" >&2
            exit 1
        fi
    done <"$spec"
}

discover_spec() {
    local dest="$1"
    # shellcheck disable=SC1091
    source "$ROOT/scripts/lar-compose-env.sh"
    local config svc image has_build id
    config="$(docker compose config --format json)"
    : >"$dest"
    while IFS='|' read -r svc image has_build; do
        [[ -z "$svc" ]] && continue
        if [[ "$has_build" == "yes" ]]; then
            id="$(docker compose images -q "$svc" 2>/dev/null | head -n 1 || true)"
            if [[ -z "$id" ]]; then
                echo "no local image id for build service $svc" >&2
                exit 1
            fi
            printf '%s local %s\n' "$svc" "$id" >>"$dest"
            continue
        fi
        if [[ -z "$image" ]]; then
            continue
        fi
        id="$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null || true)"
        if [[ -z "$id" ]]; then
            echo "no local image id for $svc" >&2
            exit 1
        fi
        if [[ "$image" == *"@sha256:"* ]]; then
            printf '%s pulled %s %s\n' "$svc" "$image" "$id" >>"$dest"
        else
            printf '%s local %s\n' "$svc" "$id" >>"$dest"
        fi
    done < <(python3 -c '
import json, sys
cfg = json.loads(sys.stdin.read())
for name, svc in sorted(cfg.get("services", {}).items()):
    image = svc.get("image") or ""
    has_build = "yes" if "build" in svc else "no"
    print("|".join((name, image, has_build)))
' <<<"$config")
}

render() {
    if [[ "$DISCOVER" -eq 1 ]]; then
        local tmp
        tmp="$(mktemp)"
        discover_spec "$tmp"
        emit_spec "$tmp"
        rm -f "$tmp"
    else
        emit_spec "$SPEC"
    fi
}

if [[ -n "$OUT" ]]; then
    mkdir -p "$(dirname "$OUT")"
    render >"$OUT"
else
    render
fi
