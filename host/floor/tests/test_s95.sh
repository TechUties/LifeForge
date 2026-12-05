#!/usr/bin/env bash
# S9.5 static checks. Spool files and the lar_ident log are fixtures.
# Nothing is installed. Pi-hole is not restarted and query logging stays off.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0
WATCH="$ROOT/host/floor/libexec/sessionwatch"
NOW=1700000000

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STUB="$WORK/bin"
mkdir -p "$STUB"
: >"$WORK/called"
for name in ollama curl wget litellm openai; do
    cat >"$STUB/$name" <<EOF
#!/bin/sh
echo "$name" >> "$WORK/called"
EOF
    chmod +x "$STUB/$name"
done

if python3 -m py_compile host/floor/libexec/sessionwatch host/floor/libexec/alert_append.py; then
    ok "py_compile sessionwatch"
else
    bad "py_compile sessionwatch"
fi

if bash -n host/floor/tests/test_s95.sh; then
    ok "bash -n"
else
    bad "bash -n"
fi

if grep -RInE 'freeze\.sh|systemctl|iptables|ufw|urllib|openai|anthropic|ollama|llm\.call|lar_bus|redis' \
    host/floor/libexec/sessionwatch
then
    bad "sessionwatch reaches freeze, a model, or the bus"
else
    ok "sessionwatch source stays on the floor"
fi

python3 - <<'PY'
import ast
from pathlib import Path
tree = ast.parse(Path("host/floor/libexec/sessionwatch").read_text(encoding="utf-8"))
allowed = {
    "__future__", "argparse", "base64", "datetime", "ipaddress", "json", "os",
    "pathlib", "re", "shutil", "subprocess", "sys", "time",
}
found = set()
for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        found.update(alias.name.split(".")[0] for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        found.add((node.module or "").split(".")[0])
extra = found - allowed
if extra:
    raise SystemExit(f"imports outside the floor watcher: {sorted(extra)}")
print("ok  sessionwatch imports do not include a model client")
PY

if grep -q 'Before=docker.service' host/floor/systemd/lar-floor-sessionwatch.service \
    && grep -q 'Before=docker.service' host/floor/systemd/lar-floor-sessionwatch.path \
    && ! grep -E '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' \
        host/floor/systemd/lar-floor-sessionwatch.service \
        host/floor/systemd/lar-floor-sessionwatch.path
then
    ok "sessionwatch units are Before=docker.service and do not depend on it"
else
    bad "sessionwatch unit ordering"
fi

if grep -RInE '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' host/floor/systemd; then
    bad "a floor unit depends on docker.service"
else
    ok "no floor unit depends on docker.service"
fi

if command -v systemd-analyze >/dev/null 2>&1; then
    set +e
    systemd-analyze verify \
        host/floor/systemd/lar-floor-sessionwatch.service \
        host/floor/systemd/lar-floor-sessionwatch.path \
        >/tmp/s95-systemd.out 2>&1
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
        ok "systemd-analyze verify sessionwatch units"
    else
        bad "systemd-analyze verify sessionwatch units"
        cat /tmp/s95-systemd.out >&2
    fi
else
    echo "LIVE systemd-analyze is not installed"
fi

if grep -q 'FTLCONF_dns_queryLogging: "false"' docker-compose.yml \
    && grep -q "FTLCONF_dns_upstreams: '86.54.11.13'" docker-compose.yml
then
    ok "live Pi-hole logging and upstream are unchanged"
else
    bad "compose Pi-hole env was edited"
fi

fresh() {
    CASE="$WORK/cases/$1"
    rm -rf "$CASE"
    mkdir -p "$CASE/state" "$CASE/inbox"
    INBOX="$CASE/inbox"
    STATE="$CASE/state"
    LOG="$CASE/alerts.jsonl"
    ACCESS="$CASE/access.log"
}

run_watch() {
    set +e
    PATH="$STUB:/usr/bin:/bin" python3 "$WATCH" \
        --state-dir "$STATE" \
        --inbox "$INBOX" \
        --log "$LOG" \
        --access-log "$ACCESS" \
        --now "$NOW" \
        "$@" >"$CASE/out" 2>"$CASE/err"
    RC=$?
    set -e
}

gen_log() {
    python3 - "$ACCESS" "$@" <<'PY'
import base64, json, sys
from datetime import datetime, timezone
path, *rows = sys.argv[1:]

def token(sub, iss):
    payload = {
        "aud": "lar_core", "exp": 1700000060, "iat": 1700000000, "iss": iss,
        "jti": "j", "joint": [], "ns": "sebastian", "sub": sub,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return f"v1.{body}.c2ln"

lines = []
for row in rows:
    ip, epoch, sub, iss = row.split(",")
    stamp = datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    lines.append(f'{ip} [{stamp}] "POST /lar/v1/ns/switch HTTP/1.1" 200 ident={token(sub, iss)}')
open(path, "w", encoding="utf-8").write("\n".join(lines) + ("\n" if lines else ""))
PY
}

write_spool() {
    local name="$1" switches="$2" overlap="$3" severity="$4"
    python3 - "$INBOX/$name.json" "$name" "$switches" "$overlap" "$severity" <<'PY'
import json, sys
path, spool_id, switches, overlap, severity = sys.argv[1:]
record = {
    "device_id": "tablet-1",
    "id": spool_id,
    "kind": "lar.ns.session.suspicious",
    "namespace": "sebastian",
    "overlap": overlap == "true",
    "severity": severity,
    "switch_count": int(switches),
    "ts": "2026-12-05T16:00:00Z",
    "window_s": 600,
}
open(path, "w", encoding="utf-8").write(json.dumps(record, sort_keys=True) + "\n")
PY
}

expect_alerts() {
    local n="$1" code="$2" container="$3" action="$4" after="$5" name="$6"
    if python3 - "$LOG" "$n" "$code" "$container" "$action" "$after" "$ROOT" <<'PY'
import json, sys
from pathlib import Path
import jsonschema
log, n, code, container, action, after, root = sys.argv[1:]
path = Path(log)
text = path.read_text(encoding="utf-8") if path.is_file() else ""
if "lar.ns." in text:
    raise SystemExit("alert log contains a bus event type")
rows = [json.loads(line) for line in text.splitlines() if line]
if len(rows) != int(n):
    raise SystemExit(f"alert count {len(rows)} != {n}: {rows}")
if int(n) == 0:
    raise SystemExit(0)
schema = json.loads((Path(root) / "personal-assistant/lar/schemas/alert_record.json").read_text(encoding="utf-8"))
for row in rows:
    jsonschema.validate(row, schema)
    if row["source"] not in {"digest", "auditd", "canary", "dnswatch", "recovery"}:
        raise SystemExit("source outside the frozen enum")
    if row["source"] != "auditd" or row["evidence"]["rule_key"] != "sessionwatch":
        raise SystemExit(f"not a sessionwatch alert: {row}")
    if row["severity"] != "alert" or row["action"] == "freeze" or row["severity"] == "freeze":
        raise SystemExit(f"freeze leaked into the alert: {row}")
    if code != "*" and row["evidence"]["code"] != code:
        raise SystemExit(f"code {row['evidence']['code']} != {code}")
    if container != "*" and row["subject"]["container"] != container:
        raise SystemExit(f"container {row['subject']} != {container}")
    if action != "*" and row["action"] != action:
        raise SystemExit(f"action {row['action']} != {action}")
    if after != "*" and row["state_after"] != after:
        raise SystemExit(f"state_after {row['state_after']} != {after}")
PY
    then
        ok "$name"
    else
        bad "$name"
    fi
}

# --- access log: more than 3 switches ---
fresh switches
gen_log \
    "10.0.0.1,$((NOW - 100)),ada,edge" \
    "10.0.0.1,$((NOW - 80)),bea,owui" \
    "10.0.0.1,$((NOW - 60)),cy,edge" \
    "10.0.0.1,$((NOW - 40)),dee,edge" \
    "10.0.0.1,$((NOW - 20)),eve,edge"
run_watch --once
if [[ "$RC" -eq 0 ]]; then ok "switch run exits 0"; else bad "switch run rc $RC"; fi
expect_alerts 1 session_switch nginx led_amber NORMAL "four switches in 10 minutes alert"
run_watch --once
expect_alerts 1 session_switch nginx led_amber NORMAL "the same log is not alerted twice"

# --- three switches do not alert ---
fresh three
gen_log \
    "10.0.0.1,$((NOW - 100)),ada,edge" \
    "10.0.0.1,$((NOW - 80)),bea,edge" \
    "10.0.0.1,$((NOW - 60)),cy,edge" \
    "10.0.0.1,$((NOW - 40)),dee,edge"
run_watch --once
expect_alerts 0 '*' '*' '*' '*' "three switches stay quiet"

# --- overlap ---
fresh overlap
gen_log \
    "10.0.0.1,$((NOW - 30)),ada,edge" \
    "10.0.0.1,$((NOW - 20)),bea,edge" \
    "10.0.0.1,$((NOW - 10)),ada,edge"
run_watch --once
expect_alerts 1 session_overlap nginx led_amber NORMAL "a returning principal is an overlap"

# --- outside the window ---
fresh old
gen_log \
    "10.0.0.1,$((NOW - 1000)),ada,edge" \
    "10.0.0.1,$((NOW - 980)),bea,edge" \
    "10.0.0.1,$((NOW - 960)),cy,edge" \
    "10.0.0.1,$((NOW - 940)),dee,edge" \
    "10.0.0.1,$((NOW - 920)),eve,edge"
run_watch --once
expect_alerts 0 '*' '*' '*' '*' "switches older than 10 minutes stay quiet"

# --- service tokens are not principals ---
fresh svc
gen_log \
    "10.0.0.1,$((NOW - 50)),ada,edge" \
    "10.0.0.1,$((NOW - 40)),ada,svc:lar_core" \
    "10.0.0.1,$((NOW - 30)),ada,edge"
run_watch --once
expect_alerts 0 '*' '*' '*' '*' "service tokens are not a second principal"

# --- a second device does not hide the one that tripped ---
fresh devices
gen_log \
    "10.0.0.1,$((NOW - 100)),ada,edge" \
    "10.0.0.1,$((NOW - 80)),bea,edge" \
    "10.0.0.1,$((NOW - 60)),cy,edge" \
    "10.0.0.1,$((NOW - 40)),dee,edge" \
    "10.0.0.1,$((NOW - 20)),eve,edge" \
    "10.0.0.2,$((NOW - 20)),ada,edge" \
    "10.0.0.2,$((NOW - 10)),bea,edge"
run_watch --once
expect_alerts 1 session_switch nginx led_amber NORMAL "only the device over the limit alerts"

# --- spool validation ---
fresh spool-ok
write_spool spoolswitch01 4 false alert
run_watch --once
expect_alerts 1 session_switch lar_core led_amber NORMAL "a valid spool record alerts once"
write_spool spoolswitch01 4 false alert
run_watch --once
expect_alerts 1 session_switch lar_core led_amber NORMAL "a replayed spool id does not alert again"

fresh spool-low
write_spool spoollow01 3 false alert
run_watch --once
expect_alerts 0 '*' '*' '*' '*' "a spool under the limit is rejected"
if [[ -f "$STATE/sessionwatch/rejected/spoollow01.json" ]]; then
    ok "under-limit spool is kept as rejected"
else
    bad "under-limit spool was not rejected"
fi

fresh spool-overlap
write_spool spooloverlap01 0 true alert
run_watch --once
expect_alerts 1 session_overlap lar_core led_amber NORMAL "a spool overlap alerts"

fresh spool-bad
printf 'not-json\n' >"$INBOX/bad.json"
run_watch --once
if [[ "$RC" -eq 0 ]]; then ok "malformed spool does not crash"; else bad "malformed spool rc $RC"; fi
expect_alerts 0 '*' '*' '*' '*' "malformed spool does not alert"

# --- does not un-freeze, does not call a model ---
fresh frozen
printf 'state=FROZEN\ntrigger=console\nsince=2026-12-04T20:41:07Z\ncode=ash bay cob den elm fog\n' >"$STATE/state"
cp "$STATE/state" "$CASE/state.before"
write_spool spoolfreeze01 4 false freeze
write_spool spoolswitch01 4 false alert
run_watch --dry-run
if [[ "$RC" -eq 0 ]] && grep -q 'does not freeze' "$CASE/err" && grep -q 'does not call a model' "$CASE/err"; then
    ok "dry-run records the alert and names the limits"
else
    bad "dry-run message (rc $RC)"
fi
if cmp -s "$CASE/state.before" "$STATE/state"; then
    ok "does not un-freeze"
else
    bad "does not un-freeze"
fi
expect_alerts 1 session_switch lar_core none FROZEN "a frozen floor stays alert severity with no freeze action"
if [[ ! -s "$WORK/called" ]]; then
    ok "does not call a model"
else
    bad "does not call a model ($(cat "$WORK/called"))"
fi
if [[ -f "$STATE/sessionwatch/rejected/spoolfreeze01.json" ]] && ! grep -q '"severity":"freeze"' "$LOG"; then
    ok "a freeze spool is rejected and not copied into the alert"
else
    bad "freeze spool was not rejected"
fi

fresh unfreeze
printf 'state=FROZEN\ntrigger=console\nsince=2026-12-04T20:41:07Z\ncode=ash bay cob den elm fog\n' >"$STATE/state"
cp "$STATE/state" "$CASE/state.before"
run_watch unfreeze
if [[ "$RC" -eq 2 ]] && grep -q 'does not leave FROZEN' "$CASE/err" && cmp -s "$CASE/state.before" "$STATE/state"; then
    ok "unfreeze is refused and the state file stays FROZEN"
else
    bad "unfreeze refusal (rc $RC)"
fi
if [[ ! -f "$LOG" ]]; then
    ok "unfreeze writes no alert"
else
    bad "unfreeze wrote an alert"
fi

# --- missing log is the deferred shipping step, not an alert ---
fresh missing
run_watch --once
if [[ "$RC" -eq 0 ]]; then
    ok "absent lar_ident log exits 0"
else
    bad "absent lar_ident log rc $RC"
fi
expect_alerts 0 '*' '*' '*' '*' "absent lar_ident log does not alert"

# --- spool and log are independent ---
fresh both
write_spool spoolswitch01 4 false alert
gen_log \
    "10.0.0.1,$((NOW - 30)),ada,edge" \
    "10.0.0.1,$((NOW - 20)),bea,edge" \
    "10.0.0.1,$((NOW - 10)),ada,edge"
run_watch --once
if python3 - "$LOG" <<'PY'
import json, sys
from pathlib import Path
rows = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line]
got = {(row["subject"]["container"], row["evidence"]["code"]) for row in rows}
want = {("lar_core", "session_switch"), ("nginx", "session_overlap")}
if got != want:
    raise SystemExit(f"{got} != {want}")
PY
then
    ok "spool and access log each alert"
else
    bad "spool and access log each alert"
fi

if [[ "$FAILS" -eq 0 ]]; then
    echo "S9.5 tests passed"
else
    echo "S9.5 tests failed: $FAILS" >&2
    exit 1
fi
