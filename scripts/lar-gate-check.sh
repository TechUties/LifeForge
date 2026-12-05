#!/usr/bin/env bash
# S2.1 static gate: compile the registry modules, run their tests, check sovereignty.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 -m py_compile \
  "$ROOT/mcp-gateway/app.py" \
  "$ROOT/mcp-gateway/personal_os.py" \
  "$ROOT/mcp-gateway/lar_registry.py" \
  "$ROOT/mcp-gateway/lar_policy.py" \
  "$ROOT/mcp-gateway/lar_proposals.py" \
  "$ROOT/mcp-gateway/lar_gate.py" \
  "$ROOT/mcp-gateway/lar_identity.py" \
  "$ROOT/mcp-gateway/lar_memory.py" \
  "$ROOT/mcp-gateway/lar_connectors.py" \
  "$ROOT/scripts/lar-sovereignty-check.py"
python3 "$ROOT/scripts/lar-sovereignty-check.py"
python3 -m pytest -q "$ROOT/mcp-gateway/tests"
