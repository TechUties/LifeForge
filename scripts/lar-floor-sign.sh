#!/usr/bin/env bash
# Wrap minisign -Sm. The secret key is an argument and is never written here.
set -euo pipefail

key=""
file=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --key|-s)
            key="${2:-}"
            shift 2
            ;;
        -h|--help)
            echo "usage: lar-floor-sign.sh --key <secret.key> <file>" >&2
            exit 0
            ;;
        --)
            shift
            break
            ;;
        -*)
            echo "unknown argument: $1" >&2
            exit 2
            ;;
        *)
            file="$1"
            shift
            ;;
    esac
done

if [[ -z "$key" || -z "$file" ]]; then
    echo "usage: lar-floor-sign.sh --key <secret.key> <file>" >&2
    exit 2
fi
if [[ ! -f "$key" ]]; then
    echo "signing key not found; the offline key is never stored in the repo" >&2
    exit 1
fi
if [[ ! -f "$file" ]]; then
    echo "file not found: $file" >&2
    exit 1
fi
exec minisign -Sm "$file" -s "$key"
