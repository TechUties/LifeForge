#!/usr/bin/env bash
# S9.1 static checks. Docker, minisign, ufw and tty are shims. Nothing is installed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

hex() { python3 -c 'import sys; print(sys.argv[1] * 64)' "$1"; }

assert_eq() {
    local got="$1" want="$2" name="$3"
    if [[ "$got" == "$want" ]]; then
        ok "$name"
    else
        bad "$name (got $(printf %q "$got"))"
    fi
}

assert_rc() {
    local want="$1" name="$2"
    shift 2
    set +e
    "$@" >/tmp/s91-out 2>/tmp/s91-err
    local rc=$?
    set -e
    if [[ "$rc" -eq "$want" ]]; then
        ok "$name"
    else
        bad "$name (rc $rc)"
        sed 's/^/  /' /tmp/s91-err >&2 || true
    fi
}

# --- syntax and static lint ---
for script in \
    host/floor/libexec/digest-check.sh \
    host/floor/libexec/freeze.sh \
    host/floor/libexec/lar0-up.sh \
    scripts/lar-digests-lock.sh \
    scripts/lar-floor-sign.sh \
    scripts/lar-supply-chain.sh \
    scripts/lar-digest-bump.sh \
    scripts/weekly-stack-update.sh \
    host/floor/tests/test_s91.sh
do
    if bash -n "$script"; then
        ok "bash -n $script"
    else
        bad "bash -n $script"
    fi
done
if bash -n lifeforge.sh; then ok "bash -n lifeforge.sh"; else bad "bash -n lifeforge.sh"; fi

if python3 -m py_compile host/floor/libexec/alert_append.py; then
    ok "py_compile alert_append.py"
else
    bad "py_compile alert_append.py"
fi

if python3 scripts/lar-contract-check.py; then
    ok "lar-contract-check"
else
    bad "lar-contract-check"
fi

if grep -q '# lar-stage-flow: v1' scripts/weekly-stack-update.sh; then
    ok "stage-flow marker"
else
    bad "stage-flow marker"
fi

if grep -RInE '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' host/floor/systemd; then
    bad "unit depends on docker.service"
else
    ok "no unit depends on docker.service"
fi
for unit in \
    host/floor/systemd/lar-floor-digest.service \
    host/floor/systemd/lar-floor-freeze.service \
    host/floor/systemd/lar-floor-lar0.service \
    host/floor/systemd/qdrant.service \
    host/floor/systemd/lar-qdrant.service \
    host/floor/systemd/auditd.service.d/50-lar-floor.conf
do
    if grep -q 'Before=docker.service' "$unit"; then
        ok "Before=docker $unit"
    else
        bad "missing Before=docker $unit"
    fi
done

if grep -RInE 'ghcr\.io|docker\.io|quay\.io|gcr\.io|public\.ecr\.aws|registry-1\.docker\.io' \
    host/floor scripts/lar-digests-lock.sh scripts/lar-floor-sign.sh \
    scripts/lar-supply-chain.sh scripts/lar-digest-bump.sh scripts/weekly-stack-update.sh \
    compose/lar/s9.yml docs/playbooks/lar-floor.md
then
    bad "registry host reference"
else
    ok "no registry host in S9.1 files"
fi

if grep -RInE '(^|[^[:alnum:]_])systemctl([^[:alnum:]_]|$)' host/floor/libexec scripts/weekly-stack-update.sh \
    scripts/lar-digests-lock.sh scripts/lar-floor-sign.sh scripts/lar-supply-chain.sh scripts/lar-digest-bump.sh
then
    bad "systemctl in floor programs"
else
    ok "floor programs do not call systemctl"
fi

if grep -q 'Nothing in this change installed' docs/playbooks/lar-floor.md \
    && grep -q 'systemctl enable' docs/playbooks/lar-floor.md \
    && grep -q 'legacy-qdrant' compose/lar/s9.yml \
    && grep -q 'http://lar-qdrant-host:6333' compose/lar/s9.yml
then
    ok "playbook lists human install and s9 override is flagged"
else
    bad "playbook or s9.yml"
fi

python3 - <<'PY'
import yaml
from pathlib import Path
doc = yaml.safe_load(Path("compose/lar/s9.yml").read_text(encoding="utf-8"))
assert doc["services"]["qdrant"]["profiles"] == ["legacy-qdrant"]
text = Path("compose/lar/s9.yml").read_text(encoding="utf-8")
assert "lar-qdrant-host:10.255.0.1" in text
print("ok  s9.yml parses")
PY

if command -v systemd-analyze >/dev/null 2>&1; then
    set +e
    systemd-analyze verify \
        host/floor/systemd/lar-floor-digest.service \
        host/floor/systemd/lar-floor-digest.timer \
        host/floor/systemd/lar-floor-freeze.service \
        host/floor/systemd/lar-floor-lar0.service \
        host/floor/systemd/qdrant.service \
        host/floor/systemd/lar-qdrant.service \
        > /tmp/s91-systemd.out 2>&1
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
        ok "systemd-analyze verify"
    else
        bad "systemd-analyze verify"
        cat /tmp/s91-systemd.out >&2
    fi
else
    echo "LIVE systemd-analyze is not installed"
fi

# --- digest lock formatter ---
SPEC="$(mktemp)"
PULL_ID="sha256:$(hex a)"
LOCAL_ID="sha256:$(hex b)"
BAD_ID="sha256:$(hex c)"
REPO_NEW="postgres@sha256:$(hex d)"
BUILT_ID="sha256:$(hex e)"
cat >"$SPEC" <<EOF
postgres pulled $REPO_NEW $PULL_ID
mcp_gateway local $LOCAL_ID
EOF
LOCK_OUT="$(mktemp)"
scripts/lar-digests-lock.sh --from-spec "$SPEC" --out "$LOCK_OUT"
header="$(head -n 1 "$LOCK_OUT")"
if [[ "$header" =~ ^#\ lar\ digests\.lock\ v2\ —\ generated\ [0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\ from\ docker-compose\.yml\ @\ [0-9a-f]+$ ]]; then
    ok "lock header"
else
    bad "lock header ($header)"
fi
if grep -q "postgres" "$LOCK_OUT" && grep -q "id=$PULL_ID" "$LOCK_OUT" && grep -q "local   $LOCAL_ID" "$LOCK_OUT"; then
    ok "lock body"
else
    bad "lock body"
fi

# --- shims for digest-check ---
WORK="$(mktemp -d)"
mkdir -p "$WORK/bin" "$WORK/state" "$WORK/log"
cat >"$WORK/bin/minisign" <<'EOF'
#!/bin/bash
if [[ "$1" == "-Vm" ]]; then
    [[ -f "$2.minisig" ]] && exit 0
    exit 1
fi
if [[ "$1" == "-Sm" ]]; then
    touch "$2.minisig"
    exit 0
fi
exit 97
EOF
cat >"$WORK/bin/docker" <<EOF
#!/bin/bash
printf '%s\n' "docker \$*" >> "$WORK/docker.log"
if [[ "\$1" == "info" ]]; then
    exit "\${DOCKER_INFO_RC:-0}"
fi
if [[ "\$1" == "ps" ]]; then
    if [[ "\$*" == *".Names"* ]]; then
        printf '%s\n' "\${PS_NAMES:-lar_core}"
    else
        printf '%s\n' "\${PS_IDS:-c_ok}"
    fi
    exit 0
fi
if [[ "\$1" == "inspect" ]]; then
    id="\${@: -1}"
    if [[ "\$*" == *".Image"* ]]; then
        case "\$id" in
            c_ok) echo "$PULL_ID" ;;
            c_local) echo "$LOCAL_ID" ;;
            c_bad) echo "$BAD_ID" ;;
            *) echo "$BAD_ID" ;;
        esac
        exit 0
    fi
    if [[ "\$*" == *".Name"* ]]; then
        echo "/\$id"
        exit 0
    fi
    if [[ "\$*" == *Health* || "\$*" == *".State.Status"* ]]; then
        echo healthy
        exit 0
    fi
    exit 0
fi
if [[ "\$1" == "image" ]]; then
    echo '[]'
    exit 0
fi
if [[ "\$1" == "kill" || "\$1" == "stop" || "\$1" == "tag" || "\$1" == "pull" ]]; then
    exit 0
fi
exit 0
EOF
cat >"$WORK/bin/ufw" <<EOF
#!/bin/bash
printf '%s\n' "ufw \$*" >> "$WORK/docker.log"
exit 0
EOF
cat >"$WORK/bin/iptables" <<EOF
#!/bin/bash
printf '%s\n' "iptables \$*" >> "$WORK/docker.log"
exit 0
EOF
cat >"$WORK/bin/tty" <<'EOF'
#!/bin/bash
echo /dev/tty1
EOF
chmod +x "$WORK/bin/"*

unset SSH_CONNECTION SSH_CLIENT SSH_TTY || true
export PATH="$WORK/bin:$PATH"
export LAR_FLOOR_LOCK="$LOCK_OUT"
export LAR_FLOOR_PUBKEY="$WORK/pub"
export LAR_FLOOR_ALERT_LOG="$WORK/log/alerts.jsonl"
export LAR_FLOOR_STATE_DIR="$WORK/state"
export LAR_FLOOR_LOG_DIR="$WORK/log"
printf 'pub\n' >"$WORK/pub"
touch "$LOCK_OUT.minisig"

run_check() {
    local rc
    set +e
    env PS_IDS="$1" DOCKER_INFO_RC="${2:-0}" \
        host/floor/libexec/digest-check.sh "${@:3}" >"$WORK/out" 2>"$WORK/err"
    rc=$?
    set -e
    printf '%s' "$rc"
}

# Match, empty RepoDigests (shim returns [] for image inspect).
rc="$(run_check c_ok 0)"
if [[ "$rc" == "0" ]] && grep -q 'RepoDigests' "$WORK/docker.log"; then
    ok "pulled image id match with empty RepoDigests"
else
    bad "pulled image id match (rc $rc)"
fi
: >"$WORK/docker.log"
rm -f "$WORK/log/alerts.jsonl"

rc="$(run_check c_local 0)"
assert_eq "$rc" "0" "local image id match"

rc="$(run_check c_bad 0 --dry-run)"
if [[ "$rc" == "0" ]] && grep -q digest_mismatch "$WORK/log/alerts.jsonl" && [[ ! -f "$WORK/state/state" ]]; then
    ok "mismatch dry-run does not freeze"
else
    bad "mismatch dry-run (rc $rc)"
fi
rm -f "$WORK/log/alerts.jsonl"

rc="$(run_check c_bad 0)"
state="$(grep '^state=' "$WORK/state/state" || true)"
if [[ "$rc" == "3" && "$state" == "state=FROZEN" ]] && grep -q digest_mismatch "$WORK/log/alerts.jsonl" \
    && grep -q 'docker kill' "$WORK/docker.log" && grep -q 'DOCKER-USER' "$WORK/docker.log"
then
    ok "mismatch freezes on image id"
else
    bad "mismatch freeze (rc $rc state $state)"
fi

rm -f "$LOCK_OUT.minisig" "$WORK/log/alerts.jsonl" "$WORK/state/state"
rc="$(run_check c_ok 0 --dry-run)"
if [[ "$rc" == "0" ]] && grep -q bad_signature "$WORK/log/alerts.jsonl"; then
    ok "bad signature dry-run"
else
    bad "bad signature dry-run (rc $rc)"
fi

rc="$(run_check c_ok 1)"
if [[ "$rc" == "0" ]] && grep -q docker_unavailable "$WORK/log/alerts.jsonl" && ! grep -q '^state=FROZEN' "$WORK/state/state" 2>/dev/null; then
    ok "docker down alerts and does not freeze"
else
    bad "docker down (rc $rc)"
fi

touch "$LOCK_OUT.minisig"
rm -f "$WORK/log/alerts.jsonl"
rc="$(run_check c_ok 0 --preflight "$BAD_ID")"
if [[ "$rc" == "1" ]] && grep -q 'not in the signed lock' "$WORK/err"; then
    ok "preflight refuses an id that is not in the lock"
else
    bad "preflight refuse (rc $rc)"
fi
rc="$(run_check c_ok 0 --preflight "$PULL_ID")"
assert_eq "$rc" "0" "preflight accepts a signed image id"
rc="$(run_check c_ok 0 --preflight "$LOCAL_ID")"
assert_eq "$rc" "0" "preflight accepts a local image id"

python3 - <<PY
import json, jsonschema
from pathlib import Path
schema = json.loads(Path("personal-assistant/lar/schemas/alert_record.json").read_text(encoding="utf-8"))
log = Path("$WORK/log/alerts.jsonl")
lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
assert lines, "no alerts to validate"
for record in lines:
    jsonschema.validate(record, schema)
    assert record["source"] == "digest"
print("ok  alert records match the frozen schema")
PY

# freeze dry-run and unfreeze refusal
rm -f "$WORK/state/state"
out="$(host/floor/libexec/freeze.sh --dry-run --trigger console)"
if grep -q 'ufw default deny incoming' <<<"$out" && grep -q 'iptables -I DOCKER-USER 1 -j DROP' <<<"$out" \
    && grep -q 'docker kill lar_core' <<<"$out" && [[ ! -f "$WORK/state/state" ]]
then
    ok "freeze dry-run prints the action and does not set FROZEN"
else
    bad "freeze dry-run"
fi
set +e
host/floor/libexec/freeze.sh unfreeze >/tmp/s91-unfreeze 2>&1
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q 'human-triggered' /tmp/s91-unfreeze; then
    ok "unfreeze is refused"
else
    bad "unfreeze refusal"
fi

# --- stage and promote ---
STAGE="$(mktemp -d)"
PIN="$(mktemp)"
SBOM="$(mktemp -d)"
ARCHIVE="$(mktemp -d)"
RECOVERY="$(mktemp -d)"
COMPOSE_BEFORE="$(cksum docker-compose.yml)"
cat >"$PIN" <<EOF
services:
  postgres:
    image: postgres@sha256:$(hex 0)
EOF
cat >"$WORK/compose.json" <<EOF
{"services":{"mcp_gateway":{"build":{"context":"./mcp-gateway"},"container_name":"mcp_gateway"},"postgres":{"image":"postgres@sha256:$(hex 0)","container_name":"postgres"}}}
EOF
cat >"$WORK/bin/docker" <<EOF
#!/bin/bash
printf '%s\n' "docker \$*" >> "$WORK/docker.log"
if [[ "\$1" == "compose" ]]; then
    printf 'COMPOSE_FILE=%s\n' "\${COMPOSE_FILE-}" >> "$WORK/docker.log"
    case "\$2" in
        config) cat "$WORK/compose.json"; exit 0 ;;
        build)
            for a in "\$@"; do [[ "\$a" == "--pull" ]] && exit 3; done
            exit 0 ;;
        images) echo "$BUILT_ID"; exit 0 ;;
        up) exit 0 ;;
        down|stop|kill|rm) echo "forbidden \$2" >> "$WORK/docker.log"; exit 9 ;;
    esac
    echo "unhandled compose \$*" >> "$WORK/docker.log"; exit 97
fi
if [[ "\$1" == "pull" || "\$1" == "tag" ]]; then exit 0; fi
if [[ "\$1" == "image" ]]; then
    if [[ "\$*" == *RepoDigests* || "\$*" == *index* ]]; then
        echo "$REPO_NEW"
        exit 0
    fi
    echo "$PULL_ID"
    exit 0
fi
if [[ "\$1" == "inspect" ]]; then echo healthy; exit 0; fi
if [[ "\$1" == "info" ]]; then exit 0; fi
echo "unhandled docker \$*" >> "$WORK/docker.log"; exit 97
EOF
chmod +x "$WORK/bin/docker"
: >"$WORK/docker.log"
export LAR_STAGED_DIR="$STAGE"
export LAR_PIN_FILE="$PIN"
export LAR_SBOM_DIR="$SBOM"
export LAR_LOCK_ARCHIVE="$ARCHIVE"
export LAR_FLOOR_LOCK="$RECOVERY/digests.lock"
export LAR_FLOOR_PUBKEY="$WORK/pub"
export LAR_STAGE_LOCK="$WORK/stage.lock"

scripts/weekly-stack-update.sh --stage
if [[ -f "$STAGE/digests.lock.candidate" && -f "$STAGE/READY.json" && ! -f "$STAGE/digests.lock.candidate.minisig" ]] \
    && grep -q 'staged update ready' "$STAGE/READY.json" \
    && ! grep -q 'compose up' "$WORK/docker.log" \
    && ! grep -q 'compose down' "$WORK/docker.log" \
    && [[ "$(cksum docker-compose.yml)" == "$COMPOSE_BEFORE" ]] \
    && grep -q "id=$PULL_ID" "$STAGE/digests.lock.candidate" \
    && grep -q "$BUILT_ID" "$STAGE/digests.lock.candidate"
then
    ok "stage leaves compose and running containers untouched"
else
    bad "stage"
    cat "$WORK/docker.log" >&2 || true
fi

: >"$WORK/docker.log"
set +e
scripts/weekly-stack-update.sh promote >"$WORK/promote.out" 2>"$WORK/promote.err"
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'unsigned candidate' "$WORK/promote.err" && ! grep -q 'compose up' "$WORK/docker.log"; then
    ok "promote refuses an unsigned candidate"
else
    bad "unsigned promote (rc $rc)"
    cat "$WORK/promote.err" >&2 || true
fi

printf 'offline-key\n' >"$WORK/key"
: >"$WORK/docker.log"
scripts/weekly-stack-update.sh promote --key "$WORK/key"
if grep -q 'compose up' "$WORK/docker.log" && grep -q 'compose/lar/s9.yml' "$WORK/docker.log" \
    && ! grep -q 'compose down' "$WORK/docker.log" && ! grep -q 'forbidden' "$WORK/docker.log" \
    && grep -q "$REPO_NEW" "$PIN" \
    && [[ "$(cksum docker-compose.yml)" == "$COMPOSE_BEFORE" ]]
then
    ok "promote recreates with COMPOSE_FILE overrides and does not stop the project"
else
    bad "signed promote"
    cat "$WORK/docker.log" >&2 || true
fi

: >"$WORK/docker.log"
set +e
env SSH_CONNECTION='1.0.0.1 1 1.0.0.1 2' scripts/weekly-stack-update.sh promote --key "$WORK/key" >"$WORK/ssh.out" 2>"$WORK/ssh.err"
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'SSH' "$WORK/ssh.err" && ! grep -q 'compose up' "$WORK/docker.log"; then
    ok "promote refuses SSH"
else
    bad "promote SSH (rc $rc)"
fi
set +e
env SSH_CONNECTION='1.0.0.1 1 1.0.0.1 2' scripts/weekly-stack-update.sh --apply-now --key "$WORK/key" >"$WORK/ssh.out" 2>"$WORK/ssh.err"
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'SSH' "$WORK/ssh.err"; then
    ok "apply-now refuses SSH"
else
    bad "apply-now SSH (rc $rc)"
fi

PREV="$(mktemp)"
cp "$LOCK_OUT" "$PREV"
touch "$PREV.minisig"
: >"$WORK/docker.log"
scripts/weekly-stack-update.sh rollback --lock "$PREV"
if grep -q 'compose up' "$WORK/docker.log" && ! grep -q 'compose build' "$WORK/docker.log" \
    && ! grep -q 'docker-compose_' scripts/weekly-stack-update.sh
then
    ok "rollback promotes a signed lock without a rebuild"
else
    bad "rollback"
    cat "$WORK/docker.log" >&2 || true
fi

: >"$WORK/docker.log"
./lifeforge.sh update
if ! grep -q 'compose up' "$WORK/docker.log" && ! grep -q 'compose down' "$WORK/docker.log" \
    && [[ "$(cksum docker-compose.yml)" == "$COMPOSE_BEFORE" ]]
then
    ok "lifeforge.sh update stages only"
else
    bad "lifeforge.sh update"
    cat "$WORK/docker.log" >&2 || true
fi

# supply chain fixtures
SYFT="$(mktemp)"
GRYPE_BAD="$(mktemp)"
GRYPE_OK="$(mktemp)"
WAIVER="$(mktemp)"
printf '%s\n' '{"spdxVersion":"SPDX-2.3","dataLicense":"CC0-1.0","SPDXID":"SPDXRef-DOCUMENT","name":"fixture","packages":[]}' >"$SYFT"
cat >"$GRYPE_BAD" <<'EOF'
{"matches":[
  {"vulnerability":{"id":"CVE-2099-0001","severity":"Critical","fix":{"versions":["1.2.3"]}}},
  {"vulnerability":{"id":"CVE-2099-0002","severity":"Critical","fix":{"versions":["9.9.9"]}}}
]}
EOF
cat >"$GRYPE_OK" <<'EOF'
{"matches":[{"vulnerability":{"id":"CVE-2099-0002","severity":"Critical","fix":{"versions":["9.9.9"]}}}]}
EOF
printf 'CVE-2099-0002 2099-01-01T00:00:00Z\n' >"$WAIVER"
set +e
LAR_WAIVER_FILE="$WAIVER" LAR_SBOM_DIR="$SBOM/a" scripts/lar-supply-chain.sh --lock "$LOCK_OUT" --fixture-syft "$SYFT" --fixture-grype "$GRYPE_BAD" >/tmp/s91-sc 2>&1
rc=$?
set -e
if [[ "$rc" -ne 0 ]]; then ok "supply-chain fails an unwaived critical"; else bad "supply-chain should fail"; fi
set +e
LAR_WAIVER_FILE="$WAIVER" LAR_SBOM_DIR="$SBOM/b" scripts/lar-supply-chain.sh --lock "$LOCK_OUT" --fixture-syft "$SYFT" --fixture-grype "$GRYPE_OK" >/tmp/s91-sc 2>&1
rc=$?
set -e
if [[ "$rc" -eq 0 ]]; then ok "supply-chain allows a current waiver"; else bad "supply-chain waiver"; fi

PINDIR="$(mktemp -d)"
printf 'FROM scratch\nRUN npm install -g tool@1.2.3\n' >"$PINDIR/Dockerfile"
if scripts/lar-supply-chain.sh --check-pins "$PINDIR" >/dev/null; then
    ok "pinned fixture passes"
else
    bad "pinned fixture"
fi
printf 'RUN npm install -g tool@latest\n' >>"$PINDIR/Dockerfile"
set +e
scripts/lar-supply-chain.sh --check-pins "$PINDIR" >/dev/null
rc=$?
set -e
if [[ "$rc" -ne 0 ]]; then ok "unpinned fixture fails"; else bad "unpinned fixture should fail"; fi

BUMP="$(mktemp)"
cp "$LOCK_OUT" "$WORK/lock.copy"
scripts/lar-digest-bump.sh --current "$LOCK_OUT" --candidate "$STAGE/digests.lock.candidate" --out "$BUMP" >/dev/null
if cmp -s "$LOCK_OUT" "$WORK/lock.copy" && grep -q 'does not edit digests.lock' "$BUMP"; then
    ok "digest bump does not edit the lock"
else
    bad "digest bump"
fi

if python3 -m pytest -q tests/contracts/test_compose_invocations.py tests/contracts/test_compose_overrides.py >/tmp/s91-pytest 2>&1; then
    ok "compose contract tests"
else
    bad "compose contract tests"
    cat /tmp/s91-pytest >&2
fi

if [[ "$FAILS" -eq 0 ]]; then
    echo "S9.1 checks passed"
    exit 0
fi
echo "$FAILS check(s) failed" >&2
exit 1
