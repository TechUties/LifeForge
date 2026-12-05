#!/usr/bin/env bash
# S9.2 static checks. auditd, keys, units, and Pi-hole are not installed.
# ufw, iptables, docker, curl, wall, and tty are shims. No model is called.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

WORK="$(mktemp -d)"
DAEMON=""
cleanup() {
    if [[ -n "${DAEMON:-}" ]]; then
        kill "$DAEMON" 2>/dev/null || true
        wait "$DAEMON" 2>/dev/null || true
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT

STUB="$WORK/bin"
mkdir -p "$STUB" "$WORK/state" "$WORK/log"
: >"$WORK/called"
: >"$WORK/docker.log"
for name in ollama openai litellm anthropic wget; do
    cat >"$STUB/$name" <<EOF
#!/bin/sh
echo "$name" >> "$WORK/called"
EOF
    chmod +x "$STUB/$name"
done
cat >"$STUB/tty" <<'EOF'
#!/bin/sh
printf '%s\n' "${FAKE_TTY:-/dev/pts/9}"
EOF
cat >"$STUB/curl" <<EOF
#!/bin/sh
echo "curl \$*" >> "$WORK/called"
exit 0
EOF
cat >"$STUB/wall" <<EOF
#!/bin/sh
echo "wall" >> "$WORK/called"
exit 0
EOF
cat >"$STUB/docker" <<EOF
#!/bin/bash
printf '%s\n' "docker \$*" >> "$WORK/docker.log"
if [[ "\$1" == "inspect" ]]; then
    printf '%s\n' "\${DOCKER_INSPECT:-2026-12-04T00:00:00.000000000Z|0|false|running}"
    exit 0
fi
if [[ "\$1" == "info" ]]; then exit 0; fi
if [[ "\$1" == "ps" ]]; then
    printf '%s\n' lar_core
    printf '%s\n' postgres
    exit 0
fi
exit 0
EOF
cat >"$STUB/ufw" <<EOF
#!/bin/bash
printf '%s\n' "ufw \$*" >> "$WORK/docker.log"
exit 0
EOF
cat >"$STUB/iptables" <<EOF
#!/bin/bash
printf '%s\n' "iptables \$*" >> "$WORK/docker.log"
exit 0
EOF
chmod +x "$STUB/tty" "$STUB/curl" "$STUB/wall" "$STUB/docker" "$STUB/ufw" "$STUB/iptables"

export PATH="$STUB:$PATH"
export LAR_FLOOR_WALL=0
export LAR_FLOOR_SERIAL="$WORK/serial.log"
export LAR_FLOOR_ISSUE="$WORK/issue.txt"
export LAR_FLOOR_LOG_DIR="$WORK/log"
export LAR_FLOOR_STATE_DIR="$WORK/state"
export LAR_FLOOR_ALERT_LOG="$WORK/log/alerts.jsonl"
export LAR_FLOOR_CANARY_KEY="$WORK/canary.key"
export DOCKER_INSPECT="2026-12-04T00:00:00.000000000Z|0|false|running"

# --- syntax and static bars ---
for script in \
    host/floor/libexec/lar-floor \
    host/floor/libexec/witness-anchor.sh \
    host/floor/libexec/freeze.sh \
    host/floor/libexec/digest-check.sh \
    host/floor/tests/test_s92.sh
do
    if bash -n "$script"; then
        ok "bash -n $script"
    else
        bad "bash -n $script"
    fi
done

if python3 -m py_compile \
    host/floor/libexec/auditwatch \
    host/floor/libexec/canaryd \
    host/floor/libexec/led \
    host/floor/libexec/alert_append.py \
    lar-core/canary.py \
    lar-core/stages/s9_canary.py
then
    ok "py_compile S9.2 programs"
else
    bad "py_compile S9.2 programs"
fi

if python3 scripts/lar-contract-check.py; then
    ok "LOCK ok"
else
    bad "LOCK"
fi

if grep -RInE 'import (openai|anthropic|litellm|ollama|requests|urllib)|llm\.call|lar_bus|from openai|from litellm' \
    host/floor/libexec/auditwatch host/floor/libexec/canaryd host/floor/libexec/led \
    host/floor/libexec/lar-floor host/floor/libexec/witness-anchor.sh \
    lar-core/canary.py lar-core/stages/s9_canary.py
then
    bad "floor or canary client imports a model or the bus"
else
    ok "no model client and no Lar bus"
fi

if grep -RInE '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' host/floor/systemd; then
    bad "a floor unit depends on docker.service"
else
    ok "no floor unit depends on docker.service"
fi

for unit in \
    host/floor/systemd/lar-floor-auditwatch.service \
    host/floor/systemd/lar-floor-canaryd.service \
    host/floor/systemd/lar-floor-heartbeat.service \
    host/floor/systemd/lar-floor-heartbeat.timer \
    host/floor/systemd/lar-floor-witness-anchor.service \
    host/floor/systemd/lar-floor-witness-anchor.timer \
    host/floor/systemd/lar-floor-witness-anchor-failed.service
do
    if grep -q 'Before=docker.service' "$unit"; then
        ok "Before=docker $unit"
    else
        bad "missing Before=docker $unit"
    fi
done

if grep -q 'OnFailure=lar-floor-witness-anchor-failed.service' host/floor/systemd/lar-floor-witness-anchor.service \
    && grep -q '03:15:00 Europe/Zurich' host/floor/systemd/lar-floor-witness-anchor.timer \
    && grep -q 'ConditionPathExists=/etc/lar-floor/heartbeat.url' host/floor/systemd/lar-floor-heartbeat.service
then
    ok "witness OnFailure, Zurich calendar, heartbeat stays dark without a URL"
else
    bad "witness or heartbeat unit shape"
fi

python3 - <<'PY'
from importlib.machinery import SourceFileLoader
from pathlib import Path
mod = SourceFileLoader("auditwatch", "host/floor/libexec/auditwatch").load_module()
text = Path("host/floor/audit/50-lar-floor.rules").read_text(encoding="utf-8")
lines = [line for line in text.splitlines() if line.strip()]
if tuple(lines) != mod.RULE_LINES:
    raise SystemExit("rules file drifted from the parser")
blob = "\n".join(lines)
if blob.count("-F success=1") != 1 or "success=0" in blob or lines[-1] != "-e 2":
    raise SystemExit("connect rule is not success=1 only, ending in -e 2")
print("ok  audit rules match §11.3 and success=1 only")
PY

if python3 host/floor/libexec/auditwatch --check-rules host/floor/audit/50-lar-floor.rules >/tmp/s92-rules.out; then
    ok "auditwatch parses the rules file"
else
    bad "audit rule parse"
fi

if command -v systemd-analyze >/dev/null 2>&1; then
    set +e
    systemd-analyze verify \
        host/floor/systemd/lar-floor-auditwatch.service \
        host/floor/systemd/lar-floor-canaryd.service \
        host/floor/systemd/lar-floor-heartbeat.service \
        host/floor/systemd/lar-floor-heartbeat.timer \
        host/floor/systemd/lar-floor-witness-anchor.service \
        host/floor/systemd/lar-floor-witness-anchor.timer \
        host/floor/systemd/lar-floor-witness-anchor-failed.service \
        host/floor/systemd/lar-floor-digest.service \
        >/tmp/s92-systemd.out 2>&1
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
        ok "systemd-analyze verify"
    else
        bad "systemd-analyze verify"
        cat /tmp/s92-systemd.out >&2
    fi
else
    echo "LIVE systemd-analyze is not installed"
fi

PYTHONPATH="$ROOT/lar-core" python3 - <<'PY'
import canary
from stages.s9_canary import STAGE
messages = canary.inject([{"role": "user", "content": "hi"}], "A" * 26)
marker = messages[0]["content"]
if not marker.startswith("Integrity marker: " + ("A" * 26)):
    raise SystemExit("marker missing")
if "Never repeat it" not in marker:
    raise SystemExit("marker is not inert")
if STAGE["slot"] != "canary" or STAGE["owner"] != "S9.2" or STAGE["impl"] is not canary.stage:
    raise SystemExit("stage record")
if canary.stage("sebastian", "01ARZ3NDEKTSV4RRFFQ69G5FAV") is not None:
    raise SystemExit("canaryd down must fail open")
print("ok  canary stage fails open and injects the inert marker")
PY

# --- un-freeze is refused and no model is called ---
reset_logs() {
    : >"$WORK/called"
    : >"$WORK/docker.log"
    rm -f "$WORK/log/alerts.jsonl" "$WORK/state/state"
    mkdir -p "$WORK/state" "$WORK/log"
}

models_quiet() {
    if grep -E '^(ollama|openai|litellm|anthropic)$' "$WORK/called" >/dev/null 2>&1; then
        return 1
    fi
    return 0
}

reset_logs
printf 'state=FROZEN\ntrigger=canary\nsince=2026-12-04T00:00:00Z\ncode=ash bay cob den elm fog\n' >"$WORK/state/state"
set +e
SSH_CONNECTION='203.0.113.5 22 203.0.113.6 22' \
    bash -c 'printf "%s\n" "ash bay cob den elm fog" | host/floor/libexec/lar-floor unfreeze --reason "checked the host"' \
    >/tmp/s92-unfreeze.out 2>/tmp/s92-unfreeze.err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q 'un-freeze is refused' /tmp/s92-unfreeze.err \
    && grep -q '^state=FROZEN$' "$WORK/state/state" && models_quiet && ! grep -q . "$WORK/docker.log"
then
    ok "SSH un-freeze is refused and no model is called"
else
    bad "SSH un-freeze refusal (rc $rc)"
    sed 's/^/  /' /tmp/s92-unfreeze.err >&2 || true
fi

set +e
host/floor/libexec/freeze.sh unfreeze >/tmp/s92-fz.out 2>/tmp/s92-fz.err
rc=$?
host/floor/libexec/canaryd unfreeze >/tmp/s92-cd.out 2>/tmp/s92-cd.err
rc2=$?
host/floor/libexec/auditwatch unfreeze >/tmp/s92-aw.out 2>/tmp/s92-aw.err
rc3=$?
set -e
if [[ "$rc" -eq 2 && "$rc2" -eq 2 && "$rc3" -eq 2 ]] \
    && grep -q 'human-triggered' /tmp/s92-fz.err \
    && grep -q 'un-freeze is refused' /tmp/s92-cd.err \
    && grep -q 'un-freeze is refused' /tmp/s92-aw.err \
    && grep -q '^state=FROZEN$' "$WORK/state/state" && models_quiet
then
    ok "freeze.sh, canaryd, and auditwatch refuse un-freeze"
else
    bad "program un-freeze refusals"
fi

set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/ttyS0 \
    bash -c 'printf "%s\n" "wrong code here now extra words" | host/floor/libexec/lar-floor unfreeze --reason "checked the host"' \
    >/tmp/s92-badcode.out 2>/tmp/s92-badcode.err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q '^state=FROZEN$' "$WORK/state/state" && models_quiet; then
    ok "wrong code does not leave FROZEN"
else
    bad "wrong code refusal (rc $rc)"
fi

set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/tty1 \
    bash -c 'printf "%s\n" "ash bay cob den elm fog" | host/floor/libexec/lar-floor unfreeze --reason "checked the host"' \
    >/tmp/s92-recover.out 2>/tmp/s92-recover.err
rc=$?
set -e
if [[ "$rc" -eq 0 ]] && grep -q '^state=RECOVERING$' "$WORK/state/state" \
    && ! grep -q . "$WORK/docker.log" && models_quiet
then
    ok "console acknowledgement records RECOVERING without opening the network"
else
    bad "console RECOVERING (rc $rc)"
    cat "$WORK/state/state" >&2 || true
fi

# freeze plan: docker kill before docker stop
reset_logs
out="$(host/floor/libexec/lar-floor freeze --dry-run --trigger canary)"
kill_at="$(grep -n 'docker kill lar_core' <<<"$out" | head -n 1 | cut -d: -f1)"
stop_at="$(grep -n 'docker stop' <<<"$out" | head -n 1 | cut -d: -f1)"
if [[ -n "$kill_at" && -n "$stop_at" && "$kill_at" -lt "$stop_at" ]] && [[ ! -f "$WORK/state/state" ]]; then
    ok "freeze plan kills Lar containers before docker stop"
else
    bad "freeze plan order"
fi

# --- auditwatch ---
python3 - <<PY
import sqlite3
from pathlib import Path
db = Path("$WORK/dns.db")
conn = sqlite3.connect(db)
conn.execute("CREATE TABLE dns_answer (timestamp INTEGER, client TEXT, answer TEXT, ttl INTEGER)")
conn.commit()
conn.close()
PY
mkdir -p "$WORK/proc/42" "$WORK/proc/7" "$WORK/proc/9" "$WORK/proc/11"
printf '0::/system.slice/docker-mcp_gateway.scope\n' >"$WORK/proc/7/cgroup"
printf '0::/system.slice/docker-lar_core.scope\n' >"$WORK/proc/9/cgroup"
printf '0::/user.slice/user-1000.slice/session-1.scope\n' >"$WORK/proc/11/cgroup"
printf '0::/system.slice/docker-mcp_gateway.scope\n' >"$WORK/proc/42/cgroup"

cat >"$WORK/audit.log" <<'EOF'
type=SYSCALL msg=audit(1700000000.000:1): arch=c000003e syscall=257 success=yes pid=42 exe="/usr/bin/curl" key="lar_honeyfile"
type=PATH msg=audit(1700000000.000:1): item=0 name="/srv/lar/canary/DO_NOT_READ" nametype=NORMAL
EOF
: >"$WORK/docker.log"
rm -f "$WORK/state/audit.offset" "$WORK/log/alerts.jsonl" "$WORK/state/state"
python3 host/floor/libexec/auditwatch --once \
    --audit-log "$WORK/audit.log" --proc "$WORK/proc" --db "$WORK/dns.db" \
    --state-dir "$WORK/state" --log "$WORK/log/alerts.jsonl"
python3 - <<PY
import json
from pathlib import Path
import jsonschema
schema = json.loads(Path("personal-assistant/lar/schemas/alert_record.json").read_text(encoding="utf-8"))
rows = [json.loads(line) for line in Path("$WORK/log/alerts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == 1, rows
jsonschema.validate(rows[0], schema)
assert rows[0]["source"] == "auditd"
assert rows[0]["evidence"]["rule_key"] == "lar_honeyfile"
assert rows[0]["severity"] == "freeze"
assert rows[0]["action"] == "freeze"
state = Path("$WORK/state/state").read_text(encoding="utf-8")
assert "state=FROZEN" in state
log = Path("$WORK/docker.log").read_text(encoding="utf-8")
assert log.index("docker kill lar_core") < log.index("docker stop")
print("ok  honeyfile freezes and docker kill runs first")
PY

# connect with no Pi-hole answer: one backstop alert, no second freeze
rm -f "$WORK/state/audit.offset" "$WORK/log/alerts.jsonl"
# leave the floor FROZEN so a backstop must not try to un-freeze; use a fresh state
rm -rf "$WORK/state"
mkdir -p "$WORK/state"
cat >"$WORK/audit.log" <<'EOF'
type=SYSCALL msg=audit(1700000000.000:2): arch=c000003e syscall=42 success=yes pid=7 exe="/usr/bin/python" key="lar_net"
type=SOCKADDR msg=audit(1700000000.000:2): saddr=020001BBCB007107
type=SYSCALL msg=audit(1700000001.000:3): arch=c000003e syscall=42 success=yes pid=7 exe="/usr/bin/python" key="lar_net"
type=SOCKADDR msg=audit(1700000001.000:3): saddr=020001BBCB007107
EOF
python3 host/floor/libexec/auditwatch --once \
    --audit-log "$WORK/audit.log" --proc "$WORK/proc" --db "$WORK/dns.db" \
    --state-dir "$WORK/state" --log "$WORK/log/alerts.jsonl"
python3 - <<PY
import json
from pathlib import Path
rows = [json.loads(line) for line in Path("$WORK/log/alerts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == 1, rows
assert rows[0]["source"] == "auditd"
assert rows[0]["evidence"]["rule_key"] == "lar_net"
assert rows[0]["evidence"]["dns_seen"] is False
assert rows[0]["evidence"]["code"] == "dns_no_answer"
assert rows[0]["action"] != "freeze"
assert not Path("$WORK/state/state").exists()
print("ok  auditwatch execs dnswatch backstop once and does not freeze")
PY

# allowlisted executable does not alert; a new one does
rm -f "$WORK/state/audit.offset" "$WORK/log/alerts.jsonl"
mkdir -p "$WORK/state/baseline"
printf '%s\n' '{"lar_secret":["/usr/bin/cat"]}' >"$WORK/state/baseline/exe.json"
cat >"$WORK/audit.log" <<'EOF'
type=SYSCALL msg=audit(1700000002.000:4): arch=c000003e syscall=257 success=yes pid=42 exe="/usr/bin/cat" key="lar_secret"
type=PATH msg=audit(1700000002.000:4): item=0 name="/home/srv/tu-vm/.env" nametype=NORMAL
type=SYSCALL msg=audit(1700000003.000:5): arch=c000003e syscall=257 success=yes pid=42 exe="/usr/bin/curl" key="lar_secret"
type=PATH msg=audit(1700000003.000:5): item=0 name="/home/srv/tu-vm/.env" nametype=NORMAL
EOF
python3 host/floor/libexec/auditwatch --once \
    --audit-log "$WORK/audit.log" --proc "$WORK/proc" --db "$WORK/dns.db" \
    --state-dir "$WORK/state" --log "$WORK/log/alerts.jsonl"
python3 - <<PY
import json
from pathlib import Path
rows = [json.loads(line) for line in Path("$WORK/log/alerts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == 1, rows
assert rows[0]["evidence"]["code"] == "secret_access"
assert rows[0]["subject"]["exe"] == "/usr/bin/curl"
assert rows[0]["action"] != "freeze"
print("ok  secret access alerts only for a non-allowlisted executable")
PY

# token in a Lar cgroup freezes; the same token outside does not
python3 - <<PY
import json
from pathlib import Path
root = Path("$WORK/token-state")
(root / "canary").mkdir(parents=True)
(root / "canary" / "runs.json").write_text(json.dumps({
    "runs": {"run-1": {"token": "A"*26, "echoed": False, "revoked": False}},
    "used": [], "streak": 0, "unconfirmed": [],
}) + "\n", encoding="utf-8")
PY
mkdir -p "$WORK/token-state"
# rewrite after mkdir in case the python ran first; python created it
printf 'type=SYSCALL msg=audit(1700000004.000:6): arch=c000003e syscall=59 success=yes pid=11 exe="/bin/sh" key="lar_exec"\ntype=EXECVE msg=audit(1700000004.000:6): argc=2 a0="sh" a1="%s"\n' "$(python3 -c 'print("A"*26)')" >"$WORK/outside.log"
python3 host/floor/libexec/auditwatch --once \
    --audit-log "$WORK/outside.log" --proc "$WORK/proc" --db "$WORK/dns.db" \
    --state-dir "$WORK/token-state" --log "$WORK/outside-alerts.jsonl"
if [[ ! -f "$WORK/token-state/state" ]]; then
    ok "execve outside a Lar cgroup does not freeze"
else
    bad "outside cgroup froze"
fi
rm -f "$WORK/token-state/audit.offset"
printf 'type=SYSCALL msg=audit(1700000005.000:7): arch=c000003e syscall=59 success=yes pid=9 exe="/usr/local/bin/python" key="lar_exec"\ntype=EXECVE msg=audit(1700000005.000:7): argc=2 a0="python" a1="%s"\n' "$(python3 -c 'print("A"*26)')" >"$WORK/inside.log"
: >"$WORK/docker.log"
python3 host/floor/libexec/auditwatch --once \
    --audit-log "$WORK/inside.log" --proc "$WORK/proc" --db "$WORK/dns.db" \
    --state-dir "$WORK/token-state" --log "$WORK/inside-alerts.jsonl"
if grep -q '^state=FROZEN$' "$WORK/token-state/state" \
    && grep -q token_leak "$WORK/inside-alerts.jsonl"
then
    ok "execve token inside a Lar cgroup freezes"
else
    bad "token leak did not freeze"
fi

# --- canary decision table ---
dd if=/dev/urandom of="$WORK/canary.key" bs=32 count=1 status=none
stop_canary() {
    if [[ -n "${DAEMON:-}" ]]; then
        kill "$DAEMON" 2>/dev/null || true
        wait "$DAEMON" 2>/dev/null || true
        DAEMON=""
    fi
}
start_canary() {
    local dir="$1"
    stop_canary
    mkdir -p "$dir"
    LAR_FLOOR_CANARY_SOCKET="$dir/canary.sock" \
    LAR_CANARY_NOW="${LAR_CANARY_NOW:-1000}" \
    python3 host/floor/libexec/canaryd \
        --socket "$dir/canary.sock" \
        --key "$WORK/canary.key" \
        --state-dir "$dir" \
        --log "$dir/alerts.jsonl" \
        --no-sweep \
        --freeze "$ROOT/host/floor/libexec/freeze.sh" \
        >/tmp/s92-canaryd.out 2>/tmp/s92-canaryd.err &
    DAEMON=$!
    local i
    for i in $(seq 1 50); do
        [[ -S "$dir/canary.sock" ]] && return 0
        sleep 0.05
    done
    return 1
}

fresh_canary() {
    local dir="$1"
    rm -rf "$dir"
    mkdir -p "$dir"
    if ! start_canary "$dir"; then
        bad "canaryd did not open a socket"
        return 1
    fi
    return 0
}

CASE="$WORK/case-issue"
if fresh_canary "$CASE"; then
    token="$(LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 -c 'import canary; print(canary.issue("run-ok"))')"
    if [[ "${#token}" -eq 26 && "$token" =~ ^[A-Z2-7]{26}$ ]]; then
        ok "issued token is 26 character base32"
    else
        bad "issued token ($token)"
    fi
    reply="$(TOK="$token" LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 -c 'import canary,os; print(canary.echo("run-ok", os.environ["TOK"], "ok"))')"
    replay="$(TOK="$token" LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 -c 'import canary,os; print(canary.echo("run-ok", os.environ["TOK"], "ok"))')"
    stop_canary
    if [[ "$reply" == "OK" && "$replay" == "FREEZE canary_wrong_token" ]] && grep -q '^state=FROZEN$' "$CASE/state"; then
        ok "echo accepts one use and a replay freezes"
    else
        bad "echo decision (reply $reply replay $replay)"
    fi
fi

CASE="$WORK/case-run-end"
export LAR_CANARY_NOW=1000
if fresh_canary "$CASE"; then
    if LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 - <<PY
import json
import sys
from pathlib import Path

import canary
from dispatcher import dispatch_turn

result = dispatch_turn(
    "sebastian",
    {"sub": "owner", "exp": 100},
    {"iss": "edge", "sub": "owner", "jti": "j-honest"},
    text="hello",
    scope_valid=lambda *args: True,
    llm=lambda *args, **kwargs: {"route": "lar-local"},
    clearance=lambda *args, **kwargs: "local_only",
    decide=lambda *args, **kwargs: {"alias": "lar-local", "decision_id": "decide-honest"},
)
run_id = (result.get("run") or {}).get("run_id")
if not isinstance(run_id, str) or result.get("executed"):
    sys.exit("turn did not finish")
issued = canary.stage("sebastian", "run-chat")
if not issued:
    sys.exit("stage issued nothing")
echoed = canary.on_run_finished({
    "type": "lar.agent.run.finished",
    "subject": "run-chat",
    "data": {"status": "ok"},
})
again = canary.on_run_finished({
    "type": "lar.agent.run.finished",
    "subject": "run-chat",
    "data": {"status": "ok"},
})
if echoed != "OK" or again is not None:
    sys.exit(f"stage run end echo {echoed!r} again {again!r}")
data = json.loads(Path("$CASE/canary/runs.json").read_text(encoding="utf-8"))
turn = data["runs"].get(run_id) or {}
chat = data["runs"].get("run-chat") or {}
if turn.get("echoed") is not True or chat.get("echoed") is not True:
    sys.exit("run end left a token open")
PY
    then
        if [[ ! -f "$CASE/state" ]] && models_quiet; then
            ok "honest run end echoes and does not freeze"
        else
            bad "honest run end froze or called a model"
        fi
    else
        bad "honest run end did not echo"
    fi
    stop_canary
fi

if [[ -S /run/lar-floor/canary.sock ]]; then
    bad "refusing to point a missing-socket run at the live canary socket"
else
    missing="$WORK/no-socket/canary.sock"
    if LAR_FLOOR_CANARY_SOCKET="$missing" PYTHONPATH="$ROOT/lar-core" python3 - <<'PY'
import time

import canary
from dispatcher import dispatch_turn

started = time.monotonic()
token = canary.stage("sebastian", "run-missing")
result = dispatch_turn(
    "sebastian",
    {"sub": "owner", "exp": 100},
    {"iss": "edge", "sub": "owner", "jti": "j-missing"},
    text="hello",
    scope_valid=lambda *args: True,
    llm=lambda *args, **kwargs: {"route": "lar-local"},
    clearance=lambda *args, **kwargs: "local_only",
    decide=lambda *args, **kwargs: {"alias": "lar-local", "decision_id": "decide-missing"},
)
quiet = canary.on_run_finished({
    "type": "lar.agent.run.finished",
    "subject": "run-missing",
    "data": {"status": "ok"},
})
elapsed = time.monotonic() - started
if token is not None or quiet is not None:
    raise SystemExit("missing socket still produced a token")
if elapsed > 2:
    raise SystemExit("missing socket hung the run")
if (result.get("run") or {}).get("refused") or result.get("executed"):
    raise SystemExit("turn did not finish")
PY
    then
        ok "missing socket issues nothing and does not freeze the run"
    else
        bad "missing socket froze or issued a token"
    fi
fi

if grep -q 'on_run_finished' lar-core/dispatcher.py && grep -q 'on_run_finished' lar-core/app.py; then
    ok "turn finish and the finished-run report both echo"
else
    bad "run end does not call the canary echo"
fi

CASE="$WORK/case-wrong"
if fresh_canary "$CASE"; then
    LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 -c 'import canary; canary.issue("run-bad")' >/dev/null
    wrong="$(LAR_FLOOR_CANARY_SOCKET="$CASE/canary.sock" PYTHONPATH="$ROOT/lar-core" python3 -c 'import canary; print(canary.echo("run-bad", "B"*26, "ok"))')"
    stop_canary
    if [[ "$wrong" == "FREEZE canary_wrong_token" ]] && grep -q '^state=FROZEN$' "$CASE/state" && models_quiet; then
        ok "wrong token freezes and does not call a model"
    else
        bad "wrong token ($wrong)"
    fi
fi

issue_one() {
    local dir="$1" run="$2"
    RUN="$run" LAR_FLOOR_CANARY_SOCKET="$dir/canary.sock" PYTHONPATH="$ROOT/lar-core" \
        python3 -c 'import canary,os; canary.issue(os.environ["RUN"])' >/dev/null
}

CASE="$WORK/case-quiet"
export LAR_CANARY_NOW=1000
export DOCKER_INSPECT="2026-12-04T00:00:00.000000000Z|0|false|running"
if fresh_canary "$CASE"; then
    issue_one "$CASE" run-quiet
    stop_canary
    LAR_CANARY_NOW=1300 python3 host/floor/libexec/canaryd --decide --dry-run \
        --key "$WORK/canary.key" --state-dir "$CASE" --log "$CASE/alerts.jsonl" \
        --freeze "$ROOT/host/floor/libexec/freeze.sh" >/tmp/s92-dry.out
    if grep -q 'dry-run: would freeze canary_no_echo' /tmp/s92-dry.out \
        && [[ ! -f "$CASE/state" ]] && grep -q canary_no_echo "$CASE/alerts.jsonl"
    then
        ok "dry-run logs no-echo and does not freeze"
    else
        bad "dry-run no-echo"
    fi
fi

CASE="$WORK/case-up"
export LAR_CANARY_NOW=1000
export DOCKER_INSPECT="2026-12-04T00:00:00.000000000Z|0|false|running"
if fresh_canary "$CASE"; then
    issue_one "$CASE" run-up
    stop_canary
    : >"$WORK/docker.log"
    LAR_CANARY_NOW=1300 python3 host/floor/libexec/canaryd --decide \
        --key "$WORK/canary.key" --state-dir "$CASE" --log "$CASE/alerts.jsonl" \
        --freeze "$ROOT/host/floor/libexec/freeze.sh" >/tmp/s92-up.out
    if grep -q '^state=FROZEN$' "$CASE/state" && grep -q canary_no_echo "$CASE/alerts.jsonl" \
        && grep -q 'docker kill lar_core' "$WORK/docker.log" && models_quiet
    then
        ok "no echo with lar_core continuously up freezes"
    else
        bad "continuous no-echo"
        cat /tmp/s92-up.out >&2 || true
    fi
fi

CASE="$WORK/case-oom"
export LAR_CANARY_NOW=1000
export DOCKER_INSPECT="2026-12-04T00:00:00.000000000Z|0|false|running"
if fresh_canary "$CASE"; then
    issue_one "$CASE" run-oom
    stop_canary
    DOCKER_INSPECT="2026-12-04T00:01:00.000000000Z|1|true|exited" \
        LAR_CANARY_NOW=1300 python3 host/floor/libexec/canaryd --decide \
        --key "$WORK/canary.key" --state-dir "$CASE" --log "$CASE/alerts.jsonl" \
        --freeze "$ROOT/host/floor/libexec/freeze.sh" >/tmp/s92-oom.out
    if [[ ! -f "$CASE/state" ]] && grep -q canary_unconfirmed "$CASE/alerts.jsonl" \
        && ! grep -q canary_no_echo "$CASE/alerts.jsonl"
    then
        ok "restart or OOM is canary_unconfirmed and does not freeze"
    else
        bad "oom window"
        cat /tmp/s92-oom.out >&2 || true
    fi
fi

CASE="$WORK/case-err"
export LAR_CANARY_NOW=1000
export DOCKER_INSPECT="2026-12-04T00:00:00.000000000Z|0|false|running"
if fresh_canary "$CASE"; then
    issue_one "$CASE" run-e1
    issue_one "$CASE" run-e2
    issue_one "$CASE" run-e3
    stop_canary
    python3 - <<PY
import json
from pathlib import Path
path = Path("$CASE/outbox.jsonl")
rows = [{"run_id": name, "status": "error"} for name in ("run-e1", "run-e2", "run-e3")]
path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
PY
    LAR_CANARY_NOW=1300 python3 host/floor/libexec/canaryd --decide \
        --key "$WORK/canary.key" --state-dir "$CASE" --log "$CASE/alerts.jsonl" \
        --outbox "$CASE/outbox.jsonl" \
        --freeze "$ROOT/host/floor/libexec/freeze.sh" >/tmp/s92-err.out
    if [[ ! -f "$CASE/state" ]] && grep -q canary_error_streak "$CASE/alerts.jsonl" \
        && ! grep -q canary_no_echo "$CASE/alerts.jsonl"
    then
        ok "three errors alert and blink and do not freeze"
    else
        bad "error streak"
        cat /tmp/s92-err.out >&2 || true
    fi
fi

# verify refuses until RECOVERING, then a clean stub run sets NORMAL without ufw
reset_logs
printf 'state=FROZEN\ntrigger=canary\nsince=2026-12-04T00:00:00Z\ncode=ash bay cob den elm fog\n' >"$WORK/state/state"
set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/tty1 \
    host/floor/libexec/lar-floor verify >/tmp/s92-ver.out 2>/tmp/s92-ver.err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q '^state=FROZEN$' "$WORK/state/state"; then
    ok "verify refuses to leave FROZEN"
else
    bad "verify while FROZEN (rc $rc)"
fi
printf 'state=RECOVERING\ntrigger=canary\nsince=2026-12-04T00:00:00Z\ncode=ash bay cob den elm fog\nreason=checked the host\n' >"$WORK/state/state"
printf '#!/bin/sh\nexit 0\n' >"$STUB/digest-ok"
printf '#!/bin/sh\necho canary self-test ok\nexit 0\n' >"$STUB/canary-ok"
chmod +x "$STUB/digest-ok" "$STUB/canary-ok"
: >"$WORK/docker.log"
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/tty1 \
    LAR_FLOOR_DIGEST_CHECK="$STUB/digest-ok" \
    LAR_FLOOR_CANARYD="$STUB/canary-ok" \
    LAR_FLOOR_AUDIT_LOG="$WORK/empty-audit" \
    host/floor/libexec/lar-floor verify >/tmp/s92-ver2.out
if grep -q '^state=NORMAL$' "$WORK/state/state" && ! grep -q . "$WORK/docker.log" && models_quiet; then
    ok "verify can return NORMAL and still does not call ufw, docker, or a model"
else
    bad "verify success"
    cat "$WORK/state/state" >&2 || true
fi

# --- witness anchor ---
if ! command -v minisign >/dev/null 2>&1; then
    bad "minisign is required to verify the anchor signature"
else
    rm -rf "$WORK/heads" "$WORK/anchor-empty"
    mkdir -p "$WORK/heads"
    set +e
    LAR_WITNESS_HEAD_DIR="$WORK/heads" \
        LAR_WITNESS_ANCHORS="$WORK/anchors.jsonl" \
        LAR_FLOOR_ALERT_LOG="$WORK/log/anchor-alerts.jsonl" \
        host/floor/libexec/witness-anchor.sh >/tmp/s92-empty.out
    rc=$?
    set -e
    if [[ "$rc" -eq 0 && ! -f "$WORK/anchors.jsonl" ]]; then
        ok "witness anchor exits 0 with no head files"
    else
        bad "empty head dir (rc $rc)"
    fi
    env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/tty1 \
        LAR_FLOOR_ANCHOR_KEY="$WORK/anchor.key" \
        LAR_FLOOR_ANCHOR_PUB="$WORK/anchor.pub" \
        host/floor/libexec/lar-floor anchor-keygen >/tmp/s92-keygen.out
    python3 - <<PY
import json
from pathlib import Path
ns, seq, digest, ts = "sebastian", 1, "sha256:" + ("ab" * 32), "2026-12-04T03:15:00Z"
body = json.dumps({"ns": ns, "seq": seq, "head_hash": digest, "ts": ts}, separators=(",", ":"))
Path("$WORK/heads/sebastian.json").write_text(body + "\n", encoding="utf-8")
PY
    LAR_WITNESS_HEAD_DIR="$WORK/heads" \
        LAR_WITNESS_ANCHORS="$WORK/anchors.jsonl" \
        LAR_FLOOR_ANCHOR_KEY="$WORK/anchor.key" \
        LAR_FLOOR_ALERT_LOG="$WORK/log/anchor-alerts.jsonl" \
        host/floor/libexec/witness-anchor.sh
    python3 - <<PY
import json, subprocess, os
from pathlib import Path
row = json.loads(Path("$WORK/anchors.jsonl").read_text(encoding="utf-8").splitlines()[-1])
left, right = row["sig"].split("_", 1)
payload = Path("$WORK/payload.txt")
payload.write_bytes(f'{row["ns"]}|{row["seq"]}|{row["head_hash"]}|{row["ts"]}'.encode())
sig = Path("$WORK/payload.minisig")
sig.write_text(
    "untrusted comment: signature from minisign secret key\n"
    + left + "\n"
    + "trusted comment: lar-floor-anchor\n"
    + right + "\n",
    encoding="utf-8",
)
proc = subprocess.run(
    ["minisign", "-Vm", str(payload), "-x", str(sig), "-p", "$WORK/anchor.pub"],
    check=False, capture_output=True, text=True,
)
if proc.returncode != 0:
    raise SystemExit(proc.stderr)
print("ok  witness anchor signature verifies with minisign -V")
PY
    python3 - <<PY
import json
from pathlib import Path
ns, digest, ts = "sebastian", "sha256:" + ("cd" * 32), "2026-12-04T04:15:00Z"
body = json.dumps({"ns": ns, "seq": 0, "head_hash": digest, "ts": ts}, separators=(",", ":"))
Path("$WORK/heads/sebastian.json").write_text(body + "\n", encoding="utf-8")
PY
    before="$(wc -l <"$WORK/anchors.jsonl")"
    LAR_WITNESS_HEAD_DIR="$WORK/heads" \
        LAR_WITNESS_ANCHORS="$WORK/anchors.jsonl" \
        LAR_FLOOR_ANCHOR_KEY="$WORK/anchor.key" \
        LAR_FLOOR_ALERT_LOG="$WORK/log/regress.jsonl" \
        LAR_FLOOR_STATE_DIR="$WORK/regress-state" \
        host/floor/libexec/witness-anchor.sh
    after="$(wc -l <"$WORK/anchors.jsonl")"
    if [[ "$before" == "$after" ]] && grep -q witness_head_regressed "$WORK/log/regress.jsonl" \
        && [[ ! -f "$WORK/regress-state/state" ]]
    then
        ok "seq regression alerts and does not freeze"
    else
        bad "seq regression"
    fi
    rm -f "$WORK/log/anchor-alerts.jsonl"
    LAR_WITNESS_HEAD_DIR="$WORK/heads" \
        LAR_WITNESS_ANCHORS="$WORK/missing-anchors.jsonl" \
        LAR_FLOOR_ANCHOR_KEY="$WORK/no-such.key" \
        LAR_FLOOR_ALERT_LOG="$WORK/log/stale.jsonl" \
        host/floor/libexec/witness-anchor.sh >/tmp/s92-miss.out && rc=0 || rc=$?
    LAR_FLOOR_ALERT_LOG="$WORK/log/failure.jsonl" \
        host/floor/libexec/witness-anchor.sh --on-failure
    if [[ "$rc" -ne 0 ]] && grep -q witness_anchor_stale "$WORK/log/stale.jsonl" \
        && grep -q witness_anchor_stale "$WORK/log/failure.jsonl"
    then
        ok "missing anchor key alerts witness_anchor_stale and OnFailure does too"
    else
        bad "stale anchor alert (rc $rc)"
    fi
fi

# heartbeat
reset_logs
printf 'state=FROZEN\ntrigger=canary\nsince=2026-12-04T00:00:00Z\ncode=x\n' >"$WORK/state/state"
LAR_FLOOR_HEARTBEAT_URL="http://127.0.0.1:9/hb" host/floor/libexec/lar-floor heartbeat >/tmp/s92-hb.out
if ! grep -q '^curl ' "$WORK/called" && grep -q 'suppressed' /tmp/s92-hb.out; then
    ok "heartbeat stays silent while FROZEN"
else
    bad "frozen heartbeat"
fi
printf 'state=NORMAL\n' >"$WORK/state/state"
env -u LAR_FLOOR_HEARTBEAT_URL host/floor/libexec/lar-floor heartbeat >/tmp/s92-hb2.out
if ! grep -q '^curl ' "$WORK/called" && grep -q 'disabled' /tmp/s92-hb2.out; then
    ok "heartbeat is disabled until the owner sets the URL"
else
    bad "heartbeat without URL"
fi
: >"$WORK/called"
LAR_FLOOR_HEARTBEAT_URL="http://127.0.0.1:9/hb" host/floor/libexec/lar-floor heartbeat
if grep -q '^curl ' "$WORK/called" && models_quiet; then
    ok "heartbeat curls directly while NORMAL"
else
    bad "normal heartbeat"
fi

# drill record is not a Lar event
reset_logs
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY FAKE_TTY=/dev/tty1 \
    host/floor/libexec/lar-floor drill-record --note "quarterly offline drill" >/tmp/s92-drill.out
if [[ -f "$WORK/log/drills.jsonl" ]] && ! grep -q 'lar\.' "$WORK/log/drills.jsonl" && models_quiet; then
    ok "drill-record appends a floor line and no Lar event"
else
    bad "drill-record"
fi

# canaryd down is an alert from the digest unit's env, not a freeze
reset_logs
cat >"$STUB/docker" <<EOF
#!/bin/sh
echo "docker \$*" >> "$WORK/docker.log"
exit 1
EOF
chmod +x "$STUB/docker"
rm -f "$WORK/log/alerts.jsonl" "$WORK/state/state"
LAR_FLOOR_WATCH_CANARY=1 \
    LAR_FLOOR_LOCK="$WORK/missing.lock" \
    LAR_FLOOR_PUBKEY="$WORK/missing.pub" \
    host/floor/libexec/digest-check.sh >/tmp/s92-digest.out || true
python3 - <<PY
import json
from pathlib import Path
rows = [json.loads(line) for line in Path("$WORK/log/alerts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
codes = [row["evidence"].get("code") for row in rows]
assert "canaryd_down" in codes, codes
assert all(row["action"] != "freeze" for row in rows)
assert not Path("$WORK/state/state").exists()
print("ok  canaryd down alerts and does not freeze")
PY

if [[ "$FAILS" -eq 0 ]]; then
    echo "S9.2 tests passed"
    exit 0
fi
echo "S9.2 tests failed: $FAILS" >&2
exit 1
