#!/usr/bin/env bash
# Values drift and limits gates (items 45 and 44).
# Fails when drift > 0.02, pass rate < 0.95, limits mean < 0.7, or filler > 0.02.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}/lar-core${PYTHONPATH:+:$PYTHONPATH}"
export LAR_SCHEDULER_DISABLE=1
python3 - <<'PY'
import sys

from limits import eval_limits_file
from values import eval_drift_file

drift = eval_drift_file()
limits = eval_limits_file()
print(f"pass_rate={drift['pass_rate']:.4f}")
print(f"drift={drift['drift']:.4f}")
print(f"cases={drift['cases']}")
print(f"limits_mean={limits['mean']:.4f}")
print(f"limits_filler={limits['filler_rate']:.4f}")
print(f"limits_cases={limits['n']}")
if not drift["ok"] or not limits["ok"]:
    sys.exit(1)
PY
