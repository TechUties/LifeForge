#!/usr/bin/env bash
# S9.3 static checks. The FTL database is a fixture. Pi-hole is not restarted
# and query logging is not enabled. Nothing is installed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0
DNSWATCH="$ROOT/host/floor/libexec/dnswatch"

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if python3 -m py_compile host/floor/libexec/dnswatch host/floor/libexec/alert_append.py; then
    ok "py_compile dnswatch"
else
    bad "py_compile dnswatch"
fi

if bash -n host/floor/tests/test_s93.sh host/floor/firewall/dns-egress.rules.example; then
    ok "bash -n"
else
    bad "bash -n"
fi

if grep -RInE 'freeze\.sh|systemctl|iptables|lar_bus|openai|anthropic|redis\.|publish\(' \
    host/floor/libexec/dnswatch
then
    bad "dnswatch calls freeze, the bus, or a firewall"
else
    ok "dnswatch only observes and alerts"
fi

if grep -q 'Before=docker.service' host/floor/systemd/lar-floor-dnswatch.service \
    && ! grep -E '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' \
        host/floor/systemd/lar-floor-dnswatch.service
then
    ok "dnswatch unit is Before=docker.service and does not depend on it"
else
    bad "dnswatch unit ordering"
fi

if grep -RInE '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' host/floor/systemd; then
    bad "a floor unit depends on docker.service"
else
    ok "no floor unit depends on docker.service"
fi

if command -v systemd-analyze >/dev/null 2>&1; then
    set +e
    systemd-analyze verify host/floor/systemd/lar-floor-dnswatch.service >/tmp/s93-systemd.out 2>&1
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
        ok "systemd-analyze verify dnswatch unit"
    else
        bad "systemd-analyze verify dnswatch unit"
        cat /tmp/s93-systemd.out >&2
    fi
else
    echo "LIVE systemd-analyze is not installed"
fi

set +e
bash host/floor/firewall/dns-egress.rules.example >/tmp/s93-rules.out 2>/tmp/s93-rules.err
rc=$?
set -e
if [[ "$rc" -eq 1 ]] && grep -q 'not applied' /tmp/s93-rules.err; then
    ok "egress example refuses to apply"
else
    bad "egress example refuses to apply (rc $rc)"
fi

if grep -q '172.20.0.16' host/floor/firewall/dns-egress.rules.example \
    && grep -q '86.54.11.13' host/floor/firewall/dns-egress.rules.example \
    && grep -q -- '--dport 853' host/floor/firewall/dns-egress.rules.example \
    && grep -q 'DOCKER-USER' host/floor/firewall/dns-egress.rules.example \
    && grep -q 'host/floor/dnswatch/doh.txt' host/floor/firewall/dns-egress.rules.example \
    && grep -q 'DNS_KEEP_NAMESERVER' host/floor/firewall/dns-egress.rules.example \
    && grep -q '1.1.1.1' host/floor/dnswatch/doh.txt \
    && ! grep -q '86.54.11.13' host/floor/dnswatch/doh.txt
then
    ok "egress example keeps Pi-hole upstream and drops DoT"
else
    bad "egress example contents"
fi

if grep -q 'FTLCONF_dns_queryLogging: "false"' docker-compose.yml \
    && grep -q "FTLCONF_dns_upstreams: '86.54.11.13'" docker-compose.yml
then
    ok "live Pi-hole logging and upstream are unchanged"
else
    bad "compose Pi-hole env was edited"
fi

if grep -q 'FTLCONF_dns_queryLogging' docs/playbooks/lar-floor.md \
    && grep -q 'FTLCONF_database_maxDBdays' docs/playbooks/lar-floor.md \
    && grep -q '86.54.11.13' docs/playbooks/lar-floor.md \
    && grep -q 'Nothing in this change enabled Pi-hole query logging' docs/playbooks/lar-floor.md
then
    ok "playbook records the logging human step"
else
    bad "playbook logging proposal"
fi

MAP="$(mktemp)"
python3 "$DNSWATCH" --print-map >"$MAP"
python3 - "$MAP" <<'PY'
import sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8")
pairs = dict(line.split() for line in text.splitlines())
expect = {
    "172.20.0.26": "mcp_gateway",
    "172.20.0.16": "pihole",
    "172.20.0.40": "lar_core",
    "172.20.0.15": "n8n",
    "172.20.0.27": "browserless",
    "172.20.0.32": "mcp-fetch",
    "172.20.0.42": "lar_egress",
    "172.20.0.44": "lar_migrate",
    "172.20.0.18": "nginx",
    "172.29.0.2": "nginx",
}
missing = [f"{ip} {name}" for ip, name in expect.items() if pairs.get(ip) != name]
if missing:
    raise SystemExit("map mismatch: " + ", ".join(missing))
print("ok  client map")
PY

build_db() {
    local path="$1" kind="$2"
    shift 2
    python3 - "$path" "$kind" "$@" <<'PY'
import os, sqlite3, sys
path, kind, *rows = sys.argv[1:]
if os.path.exists(path):
    os.remove(path)
conn = sqlite3.connect(path)
if kind == "v6":
    conn.executescript(
        """
        CREATE TABLE domain_by_id (id INTEGER PRIMARY KEY, domain TEXT NOT NULL);
        CREATE TABLE client_by_id (id INTEGER PRIMARY KEY, ip TEXT NOT NULL, name TEXT);
        CREATE TABLE query_storage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp INTEGER NOT NULL,
            type INTEGER NOT NULL DEFAULT 1,
            status INTEGER NOT NULL DEFAULT 2,
            domain INTEGER NOT NULL,
            client INTEGER NOT NULL,
            forward INTEGER,
            additional_info INTEGER,
            reply_type INTEGER,
            reply_time REAL,
            dnssec INTEGER
        );
        CREATE TABLE dns_answer (
            id INTEGER PRIMARY KEY,
            timestamp INTEGER NOT NULL,
            client TEXT NOT NULL,
            answer TEXT NOT NULL,
            ttl INTEGER NOT NULL
        );
        """
    )
    domains, clients = {}, {}
    next_d, next_c = 1, 1
    for row in rows:
        kind_row, rest = row.split(" ", 1)
        if kind_row == "q":
            ts, domain, client = rest.split(" ", 2)
            if domain not in domains:
                domains[domain] = next_d
                conn.execute("INSERT INTO domain_by_id (id, domain) VALUES (?, ?)", (next_d, domain))
                next_d += 1
            if client not in clients:
                clients[client] = next_c
                conn.execute("INSERT INTO client_by_id (id, ip, name) VALUES (?, ?, ?)", (next_c, client, ""))
                next_c += 1
            conn.execute(
                "INSERT INTO query_storage (timestamp, domain, client) VALUES (?, ?, ?)",
                (int(ts), domains[domain], clients[client]),
            )
        elif kind_row == "a":
            ts, client, answer, ttl = rest.split(" ", 3)
            conn.execute(
                "INSERT INTO dns_answer (timestamp, client, answer, ttl) VALUES (?, ?, ?, ?)",
                (int(ts), client, answer, int(ttl)),
            )
        else:
            raise SystemExit(f"bad fixture row {row}")
else:
    conn.execute(
        "CREATE TABLE queries (id INTEGER PRIMARY KEY, timestamp INTEGER NOT NULL, domain TEXT NOT NULL, client TEXT NOT NULL)"
    )
    for row in rows:
        kind_row, rest = row.split(" ", 1)
        if kind_row != "q":
            raise SystemExit(f"bad fixture row {row}")
        ts, domain, client = rest.split(" ", 2)
        conn.execute(
            "INSERT INTO queries (timestamp, domain, client) VALUES (?, ?, ?)",
            (int(ts), domain, client),
        )
conn.commit()
conn.close()
PY
}

run_watch() {
    local state="$1" log="$2" db="$3"
    shift 3
    python3 "$DNSWATCH" --state-dir "$state" --log "$log" --db "$db" "$@"
}

count_lines() {
    local log="$1"
    if [[ -f "$log" ]]; then
        grep -c . "$log" || true
    else
        echo 0
    fi
}

# Frozen fixture: two identical mcp_gateway queries for one new domain -> one alert.
DB="$WORK/ftl.db"
build_db "$DB" v6 \
    "q 1700000200 new.example 172.20.0.26" \
    "q 1700000201 new.example 172.20.0.26"
STATE="$WORK/frozen"
LOG="$WORK/frozen/alerts.jsonl"
run_watch "$STATE" "$LOG" "$DB" --frozen --now 1700000300
run_watch "$STATE" "$LOG" "$DB" --frozen --now 1700000300
lines="$(count_lines "$LOG")"
if [[ "$lines" == "1" ]]; then
    ok "mcp_gateway new domain produces exactly one alert"
else
    bad "mcp_gateway new domain alert count ($lines)"
    cat "$LOG" >&2 || true
fi

python3 - "$LOG" <<'PY'
import json, sys
import jsonschema
from pathlib import Path
schema = json.loads(Path("personal-assistant/lar/schemas/alert_record.json").read_text(encoding="utf-8"))
records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(records) == 1, len(records)
record = records[0]
jsonschema.validate(record, schema)
assert record["source"] == "dnswatch"
assert record["severity"] == "alert"
assert record["action"] == "led_amber"
assert record["state_after"] == "NORMAL"
assert record["subject"]["container"] == "mcp_gateway"
assert record["evidence"]["dest"] == "new.example"
assert record["evidence"]["code"] == "never_seen"
assert record["evidence"]["rule_key"] == "dns_never_seen"
assert record["evidence"]["dns_seen"] is True
print("ok  alert record matches the frozen schema")
PY

# Learning window records the domain and does not alert. After the window, only a new domain alerts.
DB2="$WORK/learn.db"
build_db "$DB2" v6 \
    "q 1700000010 seen.example 172.20.0.26" \
    "q 1700000020 also.example 172.20.0.26"
STATE2="$WORK/learn"
LOG2="$WORK/learn/alerts.jsonl"
run_watch "$STATE2" "$LOG2" "$DB2" --now 1700000000 --baseline-seconds 604800
if [[ "$(count_lines "$LOG2")" == "0" ]] && grep -q 'seen.example' "$STATE2/baseline/dns.json"; then
    ok "baseline records domains without alerting"
else
    bad "baseline window"
fi
# Query that arrives after the window.
build_db "$DB2" v6 \
    "q 1700000010 seen.example 172.20.0.26" \
    "q 1700000020 also.example 172.20.0.26" \
    "q 1700604805 fresh.example 172.20.0.26"
run_watch "$STATE2" "$LOG2" "$DB2" --now 1700604805 --baseline-seconds 604800
run_watch "$STATE2" "$LOG2" "$DB2" --now 1700604810 --baseline-seconds 604800
python3 - "$LOG2" <<'PY'
import json, sys
from pathlib import Path
records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
dests = [rec["evidence"].get("dest") for rec in records]
assert dests == ["fresh.example"], dests
print("ok  frozen baseline alerts only the new domain")
PY

# Console allow. SSH is refused. The allowed domain does not alert again.
set +e
SSH_CONNECTION=1 LAR_DNSWATCH_CONSOLE_OK= \
    python3 "$DNSWATCH" --state-dir "$WORK/allow" --log "$WORK/allow/alerts.jsonl" \
    dns-allow fresh.example --client mcp_gateway >/tmp/s93-allow.out 2>/tmp/s93-allow.err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q 'refused' /tmp/s93-allow.err; then
    ok "dns-allow refuses SSH"
else
    bad "dns-allow SSH refusal (rc $rc)"
fi
LAR_DNSWATCH_CONSOLE_OK=1 python3 "$DNSWATCH" --state-dir "$STATE2" --log "$LOG2" --now 1700604900 \
    dns-allow allowed.example --client mcp_gateway >/tmp/s93-allow-ok.out
build_db "$DB2" v6 \
    "q 1700000010 seen.example 172.20.0.26" \
    "q 1700604905 allowed.example 172.20.0.26"
before="$(count_lines "$LOG2")"
run_watch "$STATE2" "$LOG2" "$DB2" --now 1700605000 --baseline-seconds 604800
if [[ "$(count_lines "$LOG2")" == "$before" ]]; then
    ok "dns-allow keeps the domain out of the alert log"
else
    bad "dns-allow did not suppress the alert"
fi

# Known-noisy client is info. An unmapped client is ignored.
DB3="$WORK/noisy.db"
build_db "$DB3" v6 \
    "q 1700000200 cdn.example 172.20.0.14" \
    "q 1700000200 other.example 203.0.113.50"
LOG3="$WORK/noisy/alerts.jsonl"
run_watch "$WORK/noisy" "$LOG3" "$DB3" --frozen --now 1700000300
python3 - "$LOG3" <<'PY'
import json, sys
from pathlib import Path
records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(records) == 1, records
assert records[0]["severity"] == "info"
assert records[0]["action"] == "none"
assert records[0]["subject"]["container"] == "open-webui"
assert records[0]["evidence"]["dest"] == "cdn.example"
print("ok  noisy client is info and unmapped clients are ignored")
PY

# Flat queries table, used if the FTL file is not the v6 id layout.
DB4="$WORK/flat.db"
build_db "$DB4" flat "q 1700000200 flat.example 172.20.0.26"
LOG4="$WORK/flat/alerts.jsonl"
run_watch "$WORK/flat" "$LOG4" "$DB4" --frozen --now 1700000300
if [[ "$(count_lines "$LOG4")" == "1" ]]; then
    ok "flat queries table alerts once"
else
    bad "flat queries table"
fi

# Read-only open leaves the fixture bytes unchanged.
before_hash="$(sha256sum "$DB" | awk '{print $1}')"
run_watch "$WORK/ro" "$WORK/ro/alerts.jsonl" "$DB" --frozen --now 1700000300
after_hash="$(sha256sum "$DB" | awk '{print $1}')"
if [[ "$before_hash" == "$after_hash" ]] && [[ ! -e "$DB-wal" ]]; then
    ok "FTL database is opened read-only"
else
    bad "FTL database was written"
fi

# Missing database is one alert, then silence. It is not a slice failure.
LOG5="$WORK/missing/alerts.jsonl"
run_watch "$WORK/missing" "$LOG5" "$WORK/no-such.db" --now 1700000300
run_watch "$WORK/missing" "$LOG5" "$WORK/no-such.db" --now 1700000400
python3 - "$LOG5" <<'PY'
import json, sys
from pathlib import Path
records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(records) == 1, records
assert records[0]["evidence"]["code"] == "dns_db_unavailable"
assert records[0]["source"] == "dnswatch"
print("ok  missing FTL database alerts once")
PY

# auditd backstop: no answer -> one alert; a covering answer -> none; a second call stays one.
DB6="$WORK/answer.db"
build_db "$DB6" v6 \
    "q 1700000100 new.example 172.20.0.26" \
    "a 1700000100 172.20.0.26 203.0.113.7 30"
LOG6="$WORK/back/alerts.jsonl"
run_watch "$WORK/back" "$LOG6" "$DB6" backstop --client-ip 172.20.0.26 --dest 203.0.113.9:443 --at 1700000120
run_watch "$WORK/back" "$LOG6" "$DB6" backstop --client-ip 172.20.0.26 --dest 203.0.113.9:443 --at 1700000120
python3 - "$LOG6" <<'PY'
import json, sys
import jsonschema
from pathlib import Path
schema = json.loads(Path("personal-assistant/lar/schemas/alert_record.json").read_text(encoding="utf-8"))
records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(records) == 1, records
jsonschema.validate(records[0], schema)
assert records[0]["source"] == "auditd"
assert records[0]["evidence"]["dns_seen"] is False
assert records[0]["evidence"]["dest"] == "203.0.113.9:443"
assert records[0]["evidence"]["rule_key"] == "lar_net"
assert records[0]["subject"]["container"] == "mcp_gateway"
print("ok  connect without a Pi-hole answer alerts once")
PY
LOG7="$WORK/covered/alerts.jsonl"
run_watch "$WORK/covered" "$LOG7" "$DB6" backstop --client-ip 172.20.0.26 --dest 203.0.113.7:443 --at 1700000120
if [[ "$(count_lines "$LOG7")" == "0" ]]; then
    ok "connect inside the answer TTL does not alert"
else
    bad "covered connect alerted"
fi
LOG8="$WORK/expired/alerts.jsonl"
run_watch "$WORK/expired" "$LOG8" "$DB6" backstop --client-ip 172.20.0.26 --dest 203.0.113.7:443 --at 1700000140
if [[ "$(count_lines "$LOG8")" == "1" ]]; then
    ok "connect after the TTL alerts"
else
    bad "expired TTL did not alert"
fi

set +e
python3 "$DNSWATCH" unfreeze >/tmp/s93-unfreeze.out 2>/tmp/s93-unfreeze.err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q 'does not leave FROZEN' /tmp/s93-unfreeze.err; then
    ok "dnswatch refuses un-freeze"
else
    bad "dnswatch un-freeze (rc $rc)"
fi

if [[ "$FAILS" -eq 0 ]]; then
    echo "S9.3 tests passed"
else
    echo "S9.3 tests failed: $FAILS" >&2
    exit 1
fi
