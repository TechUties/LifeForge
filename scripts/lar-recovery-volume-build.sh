#!/usr/bin/env bash
# Assemble an offline LARRECOVERY tree. Does not mount a volume, generate a key,
# install a unit, or start the stack. The owner copies the tree onto the disk.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dest=""
lock=""
age_file=""
set_number=""
images=""
key=""

usage() {
    echo "usage: lar-recovery-volume-build.sh --dest DIR --lock FILE --age FILE --set N [--images DIR] [--key FILE]" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dest) dest="${2:-}"; shift 2 ;;
        --lock) lock="${2:-}"; shift 2 ;;
        --age) age_file="${2:-}"; shift 2 ;;
        --set) set_number="${2:-}"; shift 2 ;;
        --images) images="${2:-}"; shift 2 ;;
        --key) key="${2:-}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ -z "$dest" || -z "$lock" || -z "$age_file" || -z "$set_number" ]]; then
    usage
    exit 2
fi
if [[ "$dest" == "/srv/lar-recovery" || "$dest" == "/etc" || "$dest" == /etc/* ]]; then
    echo "refusing to write the live recovery mount or /etc; this script only fills a staging directory" >&2
    exit 1
fi
if [[ ! "$set_number" =~ ^[0-9]+$ ]]; then
    echo "set number must be an integer" >&2
    exit 2
fi
if [[ ! -f "$lock" || ! -f "$age_file" ]]; then
    echo "lock and age file must exist" >&2
    exit 1
fi
if [[ -e "$dest" && -n "$(ls -A "$dest" 2>/dev/null || true)" ]]; then
    echo "dest is not empty: $dest" >&2
    exit 1
fi

mkdir -p "$dest/secrets" "$dest/images"
cp "$ROOT/host/floor/recovery/lar-recover.sh" "$dest/lar-recover.sh"
chmod 755 "$dest/lar-recover.sh"
cp "$lock" "$dest/digests.lock"
cp "$age_file" "$dest/secrets/next.env.age"
printf '%s\n' "$set_number" >"$dest/secrets/SET"
if [[ -n "$images" ]]; then
    if [[ ! -d "$images" ]]; then
        echo "images directory not found" >&2
        exit 1
    fi
    shopt -s nullglob
    copied=0
    for tar in "$images"/*.tar; do
        cp "$tar" "$dest/images/$(basename "$tar")"
        copied=1
    done
    if [[ "$copied" -eq 0 ]]; then
        echo "no images/*.tar to copy" >&2
        exit 1
    fi
fi

(
    cd "$dest"
    files=(lar-recover.sh digests.lock secrets/SET secrets/next.env.age)
    shopt -s nullglob
    files+=(images/*.tar)
    sha256sum "${files[@]}" >SHA256SUMS
)

if [[ -z "$key" ]]; then
    echo "signatures were NOT created: no signing key was provided" >&2
    echo "staged $dest"
    exit 2
fi
if [[ ! -f "$key" ]]; then
    echo "signing key not found; the offline key is never stored in the repo" >&2
    exit 1
fi
"$ROOT/scripts/lar-floor-sign.sh" --key "$key" "$dest/lar-recover.sh"
"$ROOT/scripts/lar-floor-sign.sh" --key "$key" "$dest/SHA256SUMS"
"$ROOT/scripts/lar-floor-sign.sh" --key "$key" "$dest/digests.lock"
echo "staged $dest"
echo "signatures were created with the supplied offline key; the key was not copied into the tree"
