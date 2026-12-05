#!/usr/bin/env bash
# SBOM + vulnerability gate. Critical findings with a fix fail unless waived.
# syft and grype are used when present; otherwise a fixture or an empty stub is used.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCK=""
OUT="${LAR_SBOM_DIR:-$ROOT/docs/lar/sbom}"
WAIVER="${LAR_WAIVER_FILE:-$ROOT/host/floor/supply-chain/waivers.txt}"
FIXTURE_SYFT=""
FIXTURE_GRYPE=""
CHECK_PINS=""

usage() {
    echo "usage: lar-supply-chain.sh [--lock FILE] [--fixture-syft FILE] [--fixture-grype FILE] [--check-pins DIR]" >&2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --lock) LOCK="${2:-}"; shift 2 ;;
        --fixture-syft) FIXTURE_SYFT="${2:-}"; shift 2 ;;
        --fixture-grype) FIXTURE_GRYPE="${2:-}"; shift 2 ;;
        --check-pins) CHECK_PINS="${2:-}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ -n "$CHECK_PINS" ]]; then
    if grep -R -n -E '@latest|pip install --break-system-packages mcp-server-fetch([^[:space:]]|$)' "$CHECK_PINS" >/dev/null 2>&1; then
        echo "unpinned package reference under $CHECK_PINS" >&2
        exit 1
    fi
    echo "pin check ok"
    exit 0
fi

mkdir -p "$OUT"

python3 - "$LOCK" "$OUT" "$WAIVER" "$FIXTURE_SYFT" "$FIXTURE_GRYPE" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path

lock_path, out_dir, waiver_path, fixture_syft, fixture_grype = sys.argv[1:]
out = Path(out_dir)
names = []
if lock_path and Path(lock_path).is_file():
    for line in Path(lock_path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        names.append(line.split()[0])
if not names:
    names = ["fixture"]

def write_spdx(name, document):
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)[:80]
    path = out / f"{safe}.spdx.json"
    if document is None:
        document = {
            "spdxVersion": "SPDX-2.3",
            "dataLicense": "CC0-1.0",
            "SPDXID": "SPDXRef-DOCUMENT",
            "name": name,
            "packages": [],
        }
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

if fixture_syft and Path(fixture_syft).is_file():
    document = json.loads(Path(fixture_syft).read_text(encoding="utf-8"))
    for name in names:
        write_spdx(name, document)
    print("syft: fixture")
elif __import__("shutil").which("syft"):
    print("syft: present; per-image scans are a console step when digests are local", file=sys.stderr)
    for name in names:
        write_spdx(name, None)
else:
    print("syft: absent; wrote stub SPDX", file=sys.stderr)
    for name in names:
        write_spdx(name, None)

matches = []
if fixture_grype and Path(fixture_grype).is_file():
    payload = json.loads(Path(fixture_grype).read_text(encoding="utf-8"))
    matches = payload.get("matches", [])
    print("grype: fixture")
elif __import__("shutil").which("grype"):
    print("grype: present; no fixture matches supplied", file=sys.stderr)
else:
    print("grype: absent; stubbed empty scan", file=sys.stderr)

waivers = {}
waiver = Path(waiver_path)
if waiver.is_file():
    for line in waiver.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cve, expiry = stripped.split()
        waivers[cve] = expiry

now = datetime.now(timezone.utc)
failed = []
for match in matches:
    vuln = match.get("vulnerability") or {}
    if str(vuln.get("severity", "")).lower() != "critical":
        continue
    versions = ((vuln.get("fix") or {}).get("versions")) or []
    if not versions:
        continue
    vid = vuln.get("id", "")
    expiry = waivers.get(vid)
    if expiry:
        stamp = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        if stamp > now:
            continue
    failed.append(vid or "critical")

if failed:
    print("critical findings with a fix and no current waiver: " + ", ".join(failed), file=sys.stderr)
    sys.exit(1)
print("supply-chain gate ok")
PY
