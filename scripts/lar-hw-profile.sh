#!/usr/bin/env bash
# Record the Ollama hardware profile at personal-assistant/lar/hardware.json.
# Default is --check (compose memory and CPU caps). --write rewrites the static
# profile. --live probes nvidia-smi and Ollama /api/tags; that probe is not
# part of the static gate.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/litellm/hardware_profile.py" --root "$ROOT" "$@"
