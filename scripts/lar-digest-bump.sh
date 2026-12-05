#!/usr/bin/env bash
# Propose a draft digest bump. Never edits digests.lock.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CURRENT=""
CANDIDATE=""
OUT="${LAR_BUMP_OUT:-}"
SUBMIT=0

usage() {
    echo "usage: lar-digest-bump.sh --current FILE --candidate FILE [--out FILE] [--submit]" >&2
    echo "The signed lock is only read. This script never writes it." >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --current) CURRENT="${2:-}"; shift 2 ;;
        --candidate) CANDIDATE="${2:-}"; shift 2 ;;
        --out) OUT="${2:-}"; shift 2 ;;
        --submit) SUBMIT=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ -z "$CURRENT" || -z "$CANDIDATE" ]]; then
    usage
    exit 2
fi
if [[ ! -f "$CURRENT" || ! -f "$CANDIDATE" ]]; then
    echo "current and candidate must be existing files" >&2
    exit 1
fi

before="$(cksum "$CURRENT")"
proposal="$(python3 - "$CURRENT" "$CANDIDATE" <<'PY'
import sys
from pathlib import Path

def lines(path):
    body = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        body.append(line)
    return body

current, candidate = lines(sys.argv[1]), lines(sys.argv[2])
print("Draft PR: digest bump (do not apply on the host until the owner re-signs)")
print()
print("Current signed lines:")
print("\n".join(current) or "(none)")
print()
print("Candidate lines:")
print("\n".join(candidate) or "(none)")
print()
print("SBOM diff: run scripts/lar-supply-chain.sh --lock <candidate> and attach the SPDX files.")
print("This proposal does not edit digests.lock.")
PY
)"

printf '%s\n' "$proposal"
if [[ -n "$OUT" ]]; then
    mkdir -p "$(dirname "$OUT")"
    printf '%s\n' "$proposal" >"$OUT"
fi
after="$(cksum "$CURRENT")"
if [[ "$before" != "$after" ]]; then
    echo "refusing: current lock changed" >&2
    exit 1
fi
if [[ "$SUBMIT" -eq 1 ]]; then
    echo "draft PR was not opened. Review the proposal at the console; this script does not push." >&2
fi
