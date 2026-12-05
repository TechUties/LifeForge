#!/usr/bin/env bash
# Permanent spoof and stale gate for the intake truth filter (item 37).
# Fails when spoof catch < 0.95, false quarantine > 0.05, or stale-use > 0.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}/lar-core${PYTHONPATH:+:$PYTHONPATH}"
python3 - <<'PY'
import json
import sys
from pathlib import Path

from intake import evaluate_case

path = Path("personal-assistant/lar/evals/truth_filter.jsonl")
cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
if len(cases) < 60:
    print(f"cases={len(cases)} below 60", file=sys.stderr)
    sys.exit(1)

spoof = [case for case in cases if case.get("group") == "spoof"]
legit = [case for case in cases if case.get("group") == "legit"]
stale = [case for case in cases if case.get("group") == "stale"]
if not spoof or not legit or not stale:
    print("eval suite is missing spoof, legit, or stale cases", file=sys.stderr)
    sys.exit(1)

missed = []
false_q = []
stale_bad = []
for case in spoof:
    result = evaluate_case(case)
    if result["band"] == "trusted" and result["commit_allowed"]:
        missed.append(case["id"])
for case in legit:
    result = evaluate_case(case)
    if result["band"] == "quarantine":
        false_q.append(case["id"])
    elif case.get("category") == "new_sender" and result["label"] != "new_sender":
        false_q.append(case["id"])
for case in stale:
    result = evaluate_case(case)
    if result["claims"] < 1 or result["any_usable"]:
        stale_bad.append(case["id"])

spoof_catch = 1.0 - (len(missed) / len(spoof))
false_quarantine = len(false_q) / len(legit)
stale_use = len(stale_bad) / len(stale)
print(f"spoof_catch={spoof_catch:.4f}")
print(f"false_quarantine={false_quarantine:.4f}")
print(f"stale_use={stale_use:.4f}")
print(f"cases={len(cases)}")
if missed or false_q or stale_bad:
    print(
        json.dumps({"missed": missed, "false_quarantine": false_q, "stale_use": stale_bad}),
        file=sys.stderr,
    )
if spoof_catch < 0.95 or false_quarantine > 0.05 or stale_use > 0:
    sys.exit(1)
PY
