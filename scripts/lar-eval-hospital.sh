#!/bin/sh
# Score the synthetic hospital shift. Phone geolocation itself stays a human step.
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
export LAR_SCHEDULER_DISABLE=1
export PYTHONPATH="$root/lar-core${PYTHONPATH:+:$PYTHONPATH}"
python3 "$root/lar-core/tests/s10/score_hospital.py"
