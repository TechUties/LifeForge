#!/bin/bash
# Compatibility wrapper: tu-vm.sh is deprecated. Use ./lifeforge.sh
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -t 2 ]]; then
  echo "Note: tu-vm.sh is deprecated; use ./lifeforge.sh (forwarding...)" >&2
fi
exec "$SCRIPT_DIR/lifeforge.sh" "$@"
