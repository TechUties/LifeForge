#!/usr/bin/env bash
# LifeForge smoke checks: static validation + optional live HTTPS probes.
# Usage:
#   ./scripts/smoke-test.sh           # static only (compose render, bash -n, check-config)
#   ./scripts/smoke-test.sh --live    # also curl Nginx via localhost (tier 1 assumed up)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
# >>> lar:coordinator
# shellcheck disable=SC1091
source "$ROOT_DIR/scripts/lar-compose-env.sh"
# <<< lar:coordinator
# >>> lar:S0
python3 -m py_compile \
    "$ROOT_DIR"/lar-core/*.py \
    "$ROOT_DIR"/lar-core/stages/*.py \
    "$ROOT_DIR"/lar-core/routers/*.py \
    "$ROOT_DIR"/lar-core/lar_migrate/*.py \
    "$ROOT_DIR"/mcp-gateway/lar_bus.py \
    "$ROOT_DIR"/langgraph-supervisor/lar_bus.py
ROOT_DIR="$ROOT_DIR" python3 - <<'PY'
import json
import os
from pathlib import Path
from jsonschema import Draft202012Validator
from jsonschema.validators import RefResolver

root = Path(os.environ["ROOT_DIR"])
store = {}
for path in (root / "personal-assistant/lar/schemas").rglob("*.json"):
    data = json.loads(path.read_text(encoding="utf-8"))
    if "$id" in data:
        store[data["$id"]] = data
schema = store["lar://schemas/envelope/1"]
sample = {
    "specversion": "lar.1",
    "id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
    "type": "lar.ops.stage.loaded",
    "source": "lar://core/boot",
    "time": "2026-01-01T00:00:00Z",
    "namespace": "system:ops",
    "actor": {"kind": "system", "principal": "svc:lar_core"},
    "privacy": {"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
    "data": {
        "slot": "clearance",
        "impl_module": "stages.placeholders",
        "sha256": "sha256:" + ("ab" * 32),
    },
}
validator = Draft202012Validator(schema, resolver=RefResolver.from_schema(schema, store=store))
validator.validate(sample)
Draft202012Validator(store["lar://schemas/events/lar.ops.stage.loaded/1"]).validate(sample["data"])
PY
# <<< lar:S0
# >>> lar:S1
lar_s1_phase_a() {
    compose_cmd --profile tailnet config --quiet || exit 1
    compose_cmd --profile ollama config --quiet || exit 1
    compose_cmd --profile agent-runners config --quiet || exit 1
    bash -n "$ROOT_DIR/scripts/check-tailnet-exposure.sh" || exit 1
    bash -n "$ROOT_DIR/scripts/lar-route-check.sh" || exit 1
    bash -n "$ROOT_DIR/scripts/lar-nginx-test.sh" || exit 1
    bash -n "$ROOT_DIR/scripts/lar-hw-profile.sh" || exit 1
    python3 -m py_compile "$ROOT_DIR/litellm/provider_auth.py" "$ROOT_DIR/litellm/hardware_profile.py" "$ROOT_DIR/tailscale/edge_firewall.py" || exit 1
    python3 -m py_compile "$ROOT_DIR/agent-runner/app.py" "$ROOT_DIR/agent-runner/policy.py" "$ROOT_DIR/agent-runner/events.py" "$ROOT_DIR/agent-runner/identity_token.py" "$ROOT_DIR/agent-runner/ids.py" || exit 1
    python3 "$ROOT_DIR/litellm/provider_auth.py" check || exit 1
    "$ROOT_DIR/scripts/lar-hw-profile.sh" --check || exit 1
    "$ROOT_DIR/scripts/check-tailnet-exposure.sh" || exit 1
}

lar_s1_arm() {
    [[ "${BASH_COMMAND:-}" == 'echo "[smoke] Phase A — compose + shell syntax"' ]] || return 0
    trap - DEBUG
    lar_s1_phase_a
    return 0
}

trap lar_s1_arm DEBUG
# <<< lar:S1
# >>> lar:S2
lar_s2_arm() {
    if [[ "${BASH_COMMAND:-}" == 'echo "[smoke] Phase A — compose + shell syntax"' ]]; then
        "$ROOT_DIR/scripts/lar-gate-check.sh" || exit 1
    fi
    declare -F lar_s1_arm >/dev/null && lar_s1_arm
}
trap lar_s2_arm DEBUG
# <<< lar:S2
# >>> lar:S3
python3 - <<'PY'
import os
import sys
from pathlib import Path

root = Path(os.environ.get("ROOT_DIR", "."))
sys.path.insert(0, str(root / "lar-core"))
from projector import lint_reduced_motion

text = (root / "nginx/html/index.html").read_text(encoding="utf-8")
start = text.index("<!-- >>> lar:S3 -->")
end = text.index("<!-- <<< lar:S3 -->", start)
errors = lint_reduced_motion(text[start:end])
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
PY
# <<< lar:S3
# >>> lar:S4
# <<< lar:S4
# >>> lar:S5
# <<< lar:S5
# >>> lar:S6
# <<< lar:S6
# >>> lar:S7
if [[ "${LAR_ONBOARD_CHECK:-0}" == "1" ]]; then
  "$ROOT_DIR/scripts/lar-onboard-check.sh"
fi
# <<< lar:S7
# >>> lar:S8
python3 -m py_compile "$ROOT_DIR/host/lar-hostd/lar_hostd.py" "$ROOT_DIR/scripts/lar-privilege-lint.py"
python3 "$ROOT_DIR/scripts/lar-privilege-lint.py"
# <<< lar:S8
# >>> lar:S9
if [[ "${LAR_QDRANT_OUTSIDE:-0}" != "1" ]]; then
    case ":${COMPOSE_FILE:-}:" in
        *"/compose/lar/s9-holdback.yml:"*) ;;
        *) COMPOSE_FILE="${COMPOSE_FILE}:${ROOT_DIR}/compose/lar/s9-holdback.yml" ;;
    esac
    export COMPOSE_FILE
    if [[ -z "${LAR_QDRANT_URI:-}" ]]; then
        export LAR_QDRANT_URI="http://qdrant:6333"
    fi
fi
# <<< lar:S9
# >>> lar:S10
# <<< lar:S10
# >>> lar:S11
# <<< lar:S11
# >>> lar:S12
# <<< lar:S12
# >>> lar:S13
# <<< lar:S13

LIVE=0
[[ "${1:-}" == "--live" ]] && LIVE=1

compose_cmd() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    docker compose "$@"
  elif command -v docker-compose >/dev/null 2>&1; then
    docker-compose "$@"
  else
    echo "[smoke] ERROR: docker compose not available"
    exit 1
  fi
}

echo "[smoke] Phase A — compose + shell syntax"
compose_cmd config --quiet
compose_cmd --profile personal-os config --quiet
bash -n lifeforge.sh
bash -n personal-os/ntfy-entrypoint.sh
while IFS= read -r script_file; do
  bash -n "$script_file"
done < <(find scripts -maxdepth 1 -name '*.sh' -type f 2>/dev/null | sort)
python3 -m py_compile mcp-gateway/app.py mcp-gateway/personal_os.py helper/uploader.py langgraph-supervisor/app.py
python3 scripts/validate_status_full_contract.py

echo "[smoke] Phase B — check-config (non-strict)"
"$ROOT_DIR/scripts/check-config.sh"

if [[ "$LIVE" -eq 1 ]]; then
  echo "[smoke] Phase C — live probes (127.0.0.1, SNI tu.lan / oweb.tu.lan)"
  curl -fsSk -o /dev/null -w "tu.lan /health -> %{http_code}\n" -H "Host: tu.lan" "https://127.0.0.1/health" || {
    echo "[smoke] WARN: landing /health failed (is Nginx up?)"
    exit 1
  }
  curl -fsSk -o /dev/null -w "oweb /health/db -> %{http_code}\n" -H "Host: oweb.tu.lan" "https://127.0.0.1/health/db" || {
    echo "[smoke] WARN: Open WebUI health failed"
    exit 1
  }
  code="$(curl -fsSk -o /dev/null -w '%{http_code}' -H "Host: tu.lan" "https://127.0.0.1/status/full" || echo 000)"
  if [[ "$code" != "200" ]]; then
    echo "[smoke] ERROR: /status/full -> $code"
    exit 1
  fi
  echo "[smoke] /status/full -> 200"
  code_today="$(curl -fsSk -o /dev/null -w '%{http_code}' -H "Host: tu.lan" "https://127.0.0.1/status/today" || echo 000)"
  if [[ "$code_today" != "200" ]]; then
    echo "[smoke] ERROR: /status/today -> $code_today"
    exit 1
  fi
  echo "[smoke] /status/today -> 200"
  # Personal OS vhosts (may be 502 if profile not started — warn only)
  for host in tasks.tu.lan ntfy.tu.lan; do
    c="$(curl -sk -o /dev/null -w '%{http_code}' -H "Host: $host" "https://127.0.0.1/" || echo 000)"
    echo "[smoke] $host -> $c"
  done
fi

echo "[smoke] OK"
