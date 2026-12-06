#!/usr/bin/env bash
# Non-interactive S7.1 onboarding checks. No live database and no Compose lifecycle.
# LAR_ONBOARD_DRY_RUN=1 walks every step against scripts/fixtures/lar-onboard.json.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "lar-onboard-check: bash -n"
bash -n "$ROOT/lifeforge.sh"
bash -n "$ROOT/scripts/lar-onboard-check.sh"

if command -v shellcheck >/dev/null 2>&1; then
  echo "lar-onboard-check: shellcheck scripts/lar-onboard-check.sh"
  shellcheck "$ROOT/scripts/lar-onboard-check.sh"
else
  echo "lar-onboard-check: shellcheck not installed; not installed by this script"
fi

echo "lar-onboard-check: dispatch, help, gitignore, functions"
grep -q 'lar-onboard)' "$ROOT/lifeforge.sh"
grep -q 'lar-onboard \[step\]' "$ROOT/lifeforge.sh"
grep -q 'personal-assistant/lar/onboard.state.json' "$ROOT/.gitignore"
git check-ignore -q -- personal-assistant/lar/onboard.state.json
for step in preflight identity models tailnet connectors budgets character first_value; do
  grep -q "lar_onboard_${step}()" "$ROOT/lifeforge.sh"
done
region="$(sed -n '/^# >>> lar:S7$/,/^# <<< lar:S7$/p' "$ROOT/lifeforge.sh")"
if printf '%s\n' "$region" | grep -q 'bootstrap.py'; then
  echo "lar-onboard-check: S7 region must not call bootstrap" >&2
  exit 1
fi

STEPS=(preflight identity models tailnet connectors budgets character first_value)
fixture="$ROOT/scripts/fixtures/lar-onboard.json"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

sha() {
  sha256sum "$1" | awk '{print $1}'
}

budget_before="$(sha personal-assistant/lar/budgets.yaml)"
litellm_before="$(sha litellm/config.yaml)"
hardware_before="$(sha personal-assistant/lar/hardware.json)"
policy_before="$(sha personal-assistant/lar/policy.yaml)"
env_existed=0
if [[ -e .env ]]; then
  env_existed=1
  env_before="$(sha .env)"
fi

run_wizard() {
  local state="$1"
  local fix="$2"
  shift 2
  env \
    LAR_ONBOARD_DRY_RUN=1 \
    LAR_ONBOARD_STATE="$state" \
    LAR_ONBOARD_FIXTURE="$fix" \
    LAR_ONBOARD_CORE_URL="http://127.0.0.1:9" \
    LAR_ONBOARD_CONFIRM_TIMEOUT_S="${LAR_ONBOARD_CONFIRM_TIMEOUT_S:-600}" \
    LAR_ONBOARD_POLL_S="${LAR_ONBOARD_POLL_S:-5}" \
    OPENAI_API_KEY="supersecret-should-not-print" \
    TS_LAR_AUTHKEY="tskey-should-not-print" \
    LAR_ONBOARD_TAILNET_LOGIN="person@example.com" \
    LAR_ONBOARD_POCKET_SUB="pocket-subject-should-not-print" \
    LAR_DATABASE_URL="" \
    LAR_DB_URL="" \
    "$ROOT/lifeforge.sh" lar-onboard "$@"
}

assert_clean() {
  local blob="$1"
  local file="$2"
  local banned
  for banned in supersecret-should-not-print tskey-should-not-print person@example.com pocket-subject-should-not-print; do
    if printf '%s\n' "$blob" | grep -q "$banned"; then
      echo "lar-onboard-check: leaked $banned in output" >&2
      exit 1
    fi
    if [[ -f "$file" ]] && grep -q "$banned" "$file"; then
      echo "lar-onboard-check: leaked $banned in state" >&2
      exit 1
    fi
  done
}

echo "lar-onboard-check: dry-run"
out1="$(run_wizard "$tmp/state.json" "$fixture")"
printf '%s\n' "$out1"
assert_clean "$out1" "$tmp/state.json"
printf '%s\n' "$out1" | grep -q 'lar-onboard: provider=fixture'
printf '%s\n' "$out1" | grep -q 'openai=not_set'
printf '%s\n' "$out1" | grep -q 'ts_lar_authkey=set'
printf '%s\n' "$out1" | grep -q 'owner-command ./lifeforge.sh firewall-docker'
printf '%s\n' "$out1" | grep -q 'owner-command ./lifeforge.sh start-service ts_lar'
printf '%s\n' "$out1" | grep -q 'vikunja status=bundled intent=internal_reversible_delete_proposed'
printf '%s\n' "$out1" | grep -q 'ntfy status=bundled intent=default_topic_allow_else_proposal'
printf '%s\n' "$out1" | grep -q 'state=PROPOSED tier=read'
printf '%s\n' "$out1" | grep -q 'kind=morning_brief'
printf '%s\n' "$out1" | grep -q 'lar-onboard: done'
for step in "${STEPS[@]}"; do
  printf '%s\n' "$out1" | grep -q "lar-onboard: step ${step} status=completed"
  printf '%s\n' "$out1" | grep -q "lar-onboard: event lar.onboard.step.completed subject=${step} status=completed namespace=fixture"
done
printf '%s\n' "$out1" | grep -q 'lar-onboard: event lar.onboard.first_value.reached subject=first_value status=reached namespace=fixture'

python3 - "$tmp/state.json" "$ROOT" <<'PY'
import json, sys, warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=DeprecationWarning)
from jsonschema import Draft202012Validator
from jsonschema.validators import RefResolver

state_path, root = sys.argv[1:]
root = Path(root)
doc = json.loads(Path(state_path).read_text(encoding="utf-8"))
store = {}
for path in (root / "personal-assistant/lar/schemas").rglob("*.json"):
    data = json.loads(path.read_text(encoding="utf-8"))
    if "$id" in data:
        store[data["$id"]] = data
envelope = store["lar://schemas/envelope/1"]
resolver = RefResolver.from_schema(envelope, store=store)
steps = ["preflight", "identity", "models", "tailnet", "connectors", "budgets", "character", "first_value"]
events = doc["events"]
if len(events) != 9:
    raise SystemExit(f"expected 9 events, got {len(events)}")
seen = []
reached = 0
blob = json.dumps(events)
for banned in ("Try Lar", "supersecret", "tskey", "person@", "gpt", "claude", "sebastian"):
    if banned.lower() in blob.lower():
        raise SystemExit(f"event content leaked {banned}")
for event in events:
    Draft202012Validator(envelope, resolver=resolver).validate(event)
    data_schema = store[event["data_schema"]]
    Draft202012Validator(data_schema, resolver=resolver).validate(event["data"])
    if event["data"] != {}:
        raise SystemExit("event data must be empty")
    if event["namespace"] != "fixture":
        raise SystemExit("namespace")
    if event["subject"] not in steps:
        raise SystemExit("subject")
    if event["type"] == "lar.onboard.step.completed":
        if event["idempotency_key"] != f"onboard.{event['subject']}.completed":
            raise SystemExit("step status")
        seen.append(event["subject"])
    elif event["type"] == "lar.onboard.first_value.reached":
        if event["idempotency_key"] != "onboard.first_value.reached":
            raise SystemExit("reached status")
        reached += 1
    else:
        raise SystemExit(event["type"])
if seen != steps or reached != 1:
    raise SystemExit(f"event order {seen} reached={reached}")
if doc["routing"]["default_route"] != "lar-local":
    raise SystemExit("routing")
if doc["budgets"]["subscription_limits"] != "unset":
    raise SystemExit("budgets")
PY

echo "lar-onboard-check: idempotent re-run"
out2="$(run_wizard "$tmp/state.json" "$fixture")"
printf '%s\n' "$out2"
assert_clean "$out2" "$tmp/state.json"
if printf '%s\n' "$out2" | grep -q 'lar-onboard: event '; then
  echo "lar-onboard-check: re-run posted events" >&2
  exit 1
fi
for step in "${STEPS[@]}"; do
  printf '%s\n' "$out2" | grep -q "lar-onboard: skip ${step} status=completed"
done
python3 - "$tmp/state.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
if len(doc["events"]) != 9:
    raise SystemExit("event count changed")
PY

echo "lar-onboard-check: tailnet stops when the auth key is not set"
python3 - "$fixture" "$tmp/tailnet.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
doc["tailnet"]["ts_lar_authkey"] = "not_set"
json.dump(doc, open(sys.argv[2], "w", encoding="utf-8"))
PY
out3="$(run_wizard "$tmp/tailnet-state.json" "$tmp/tailnet.json")"
printf '%s\n' "$out3"
printf '%s\n' "$out3" | grep -q 'lar-onboard: paused at tailnet'
printf '%s\n' "$out3" | grep -q 'ts_lar_authkey=not_set'
if printf '%s\n' "$out3" | grep -q 'lar.onboard.first_value.reached'; then
  echo "lar-onboard-check: tailnet stop still reached first value" >&2
  exit 1
fi

echo "lar-onboard-check: proposal poll times out without confirming"
python3 - "$fixture" "$tmp/pending.json" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
doc["provider"]["GET /proposals/01ARZ3NDEKTSV4RRFFQ69G5FB0"]["status"] = "pending"
json.dump(doc, open(sys.argv[2], "w", encoding="utf-8"))
PY
out4="$(LAR_ONBOARD_CONFIRM_TIMEOUT_S=0 LAR_ONBOARD_POLL_S=30 run_wizard "$tmp/pending-state.json" "$tmp/pending.json")"
printf '%s\n' "$out4"
printf '%s\n' "$out4" | grep -q 'status=timeout'
if printf '%s\n' "$out4" | grep -q 'lar.onboard.first_value.reached'; then
  echo "lar-onboard-check: timeout still reached first value" >&2
  exit 1
fi

if [[ "$(sha personal-assistant/lar/budgets.yaml)" != "$budget_before" ]]; then
  echo "lar-onboard-check: budgets.yaml changed" >&2
  exit 1
fi
if [[ "$(sha litellm/config.yaml)" != "$litellm_before" ]]; then
  echo "lar-onboard-check: litellm config changed" >&2
  exit 1
fi
if [[ "$(sha personal-assistant/lar/hardware.json)" != "$hardware_before" ]]; then
  echo "lar-onboard-check: hardware profile changed" >&2
  exit 1
fi
if [[ "$(sha personal-assistant/lar/policy.yaml)" != "$policy_before" ]]; then
  echo "lar-onboard-check: policy.yaml changed" >&2
  exit 1
fi
if [[ "$env_existed" -eq 0 && -e .env ]]; then
  echo "lar-onboard-check: .env was created" >&2
  exit 1
fi
if [[ "$env_existed" -eq 1 && "$(sha .env)" != "$env_before" ]]; then
  echo "lar-onboard-check: .env changed" >&2
  exit 1
fi
if [[ -e personal-assistant/lar/onboard.state.json ]]; then
  echo "lar-onboard-check: default state file was written" >&2
  exit 1
fi

echo "lar-onboard-check: OK"
