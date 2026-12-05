#!/usr/bin/env bash
# S9.4 static checks. ufw, iptables, docker, age, minisign, findmnt and tty are shims.
# bats is not installed; this is the same style of bash suite as test_s91.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

hex() { python3 -c 'import sys; print("sha256:" + sys.argv[1] * 64)' "$1"; }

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
    "$@" >/tmp/s94-out 2>/tmp/s94-err
    local rc=$?
    set -e
    if [[ "$rc" -eq "$want" ]]; then
        ok "$name"
    else
        bad "$name (rc $rc, want $want)"
        sed 's/^/  /' /tmp/s94-err >&2 || true
    fi
}

lines="$(wc -l < host/floor/recovery/lar-recover.sh | tr -d ' ')"
if [[ "$lines" -le 200 ]]; then
    ok "lar-recover.sh is $lines lines"
else
    bad "lar-recover.sh is $lines lines"
fi

for script in \
    host/floor/recovery/lar-recover.sh \
    scripts/lar-recovery-volume-build.sh \
    host/libexec/lar-keybundle \
    host/floor/tests/test_s94.sh
do
    if bash -n "$script" 2>/dev/null || dash -n "$script" 2>/dev/null; then
        if [[ "$script" == host/libexec/lar-keybundle ]]; then
            if dash -n "$script"; then ok "dash -n $script"; else bad "dash -n $script"; fi
        elif bash -n "$script"; then
            ok "bash -n $script"
        else
            bad "bash -n $script"
        fi
    else
        bad "syntax $script"
    fi
done

if grep -E '^(After|Requires|Wants|BindsTo|PartOf|Requisite)=.*docker\.service' \
    host/floor/systemd/lar-recover-freeze.service
then
    bad "recover unit depends on docker.service"
else
    ok "recover unit does not depend on docker.service"
fi
if grep -q 'Before=docker.service' host/floor/systemd/lar-recover-freeze.service \
    && grep -q 'freeze.sh --trigger button' host/floor/systemd/lar-recover-freeze.service \
    && ! grep -E 'rotate|restore-images|unfreeze' host/floor/systemd/lar-recover-freeze.service
then
    ok "button unit is freeze only"
else
    bad "button unit is freeze only"
fi
if grep -q 'lar-recover-freeze.service' host/floor/udev/99-lar-recovery-button.rules \
    && grep -q 'LAR_RECOVERY_BUTTON' host/floor/udev/99-lar-recovery-button.rules \
    && ! grep -E 'rotate|restore-images' host/floor/udev/99-lar-recovery-button.rules
then
    ok "udev rule starts freeze only"
else
    bad "udev rule"
fi

if grep -RInE 'docker[[:space:]]+compose|docker-compose|COMPOSE_PROJECT_NAME|confirm\.key|secrets\.kek|restic\.pass|AGE-SECRET|lar\.(events|secrets|proposals|memory)' \
    host/floor/recovery host/floor/udev host/floor/systemd/lar-recover-freeze.service
then
    bad "recovery files reference compose projects, Lar keys, or lar tables"
else
    ok "recovery files stay off compose projects, Lar keys, and lar tables"
fi
if grep -q 'docker load' host/floor/recovery/lar-recover.sh \
    && grep -q 'docker tag' host/floor/recovery/lar-recover.sh \
    && ! grep -E 'docker (start|run|compose)' host/floor/recovery/lar-recover.sh
then
    ok "restore-images is load and tag only"
else
    bad "restore-images commands"
fi
if ! grep -RIn 'lar-keybundle' host/floor/recovery host/floor/libexec host/floor/systemd host/floor/udev >/dev/null; then
    ok "floor programs do not name lar-keybundle"
else
    bad "lar-keybundle leaked into floor programs"
fi
if grep -q 'Nothing in this change created the recovery volume' docs/playbooks/lar-floor.md \
    && grep -q 'did not install `age`' docs/playbooks/lar-floor.md \
    && grep -q 'host/libexec/lar-restore' docs/playbooks/lar-floor.md \
    && grep -q 'signatures are not created' docs/playbooks/lar-floor.md \
    && grep -q 'serial console' docs/playbooks/lar-floor.md
then
    ok "playbook defers volume, keys, age, and data restore"
else
    bad "playbook recovery section"
fi

if command -v systemd-analyze >/dev/null 2>&1; then
    set +e
    systemd-analyze verify host/floor/systemd/lar-recover-freeze.service >/tmp/s94-systemd.out 2>&1
    rc=$?
    set -e
    if [[ "$rc" -eq 0 ]]; then
        ok "systemd-analyze verify lar-recover-freeze.service"
    else
        bad "systemd-analyze verify lar-recover-freeze.service"
        cat /tmp/s94-systemd.out >&2
    fi
else
    echo "LIVE systemd-analyze is not installed"
fi

# --- shims and a fake read-only volume ---
WORK="$(mktemp -d)"
mkdir -p "$WORK/bin" "$WORK/log" "$WORK/state" "$WORK/pubdir"
PULL_ID="$(hex a)"
QDRANT_ID="$(hex b)"
LOCAL_ID="$(hex c)"
BAD_ID="$(hex d)"
PUB="$WORK/pubdir/recovery.pub"
printf 'untrusted comment: minisign public key: TESTONLY\n' >"$PUB"

cat >"$WORK/bin/minisign" <<'EOF'
#!/bin/bash
pub=""
prev=""
for a in "$@"; do
    if [[ "$prev" == "-p" || "$prev" == "-s" ]]; then
        pub="$a"
    fi
    prev="$a"
done
if [[ "$1" == "-Vm" ]]; then
    [[ -n "$pub" && -f "$pub" && -f "$2.minisig" ]] && exit 0
    exit 1
fi
if [[ "$1" == "-Sm" ]]; then
    [[ -n "$pub" && -f "$pub" ]] || exit 1
    touch "$2.minisig"
    exit 0
fi
exit 97
EOF
cat >"$WORK/bin/findmnt" <<'EOF'
#!/bin/bash
printf '%s\n' "${FAKE_MOUNT_OPTS:-ro,nodev,nosuid}"
EOF
cat >"$WORK/bin/tty" <<'EOF'
#!/bin/bash
printf '%s\n' "${FAKE_TTY:-/dev/tty1}"
EOF
cat >"$WORK/bin/age" <<'EOF'
#!/bin/bash
if [[ "$1" == "-d" ]]; then
    out=""
    prev=""
    for a in "$@"; do
        if [[ "$prev" == "-o" ]]; then out="$a"; fi
        prev="$a"
    done
    [[ -n "$out" ]] || exit 2
    printf 'WHOLE_FILE=1\nNOT_PARSED=keep me\n' >"$out"
    exit 0
fi
exit 97
EOF
cat >"$WORK/bin/docker" <<EOF
#!/bin/bash
printf '%s\n' "docker \$*" >> "$WORK/docker.log"
if [[ "\$1" == "info" ]]; then
    exit 0
fi
if [[ "\$1" == "ps" ]]; then
    printf '%s\n' "lar_core"
    exit 0
fi
if [[ "\$1" == "load" ]]; then
    if [[ -n "\${LOAD_FORCE:-}" ]]; then
        printf 'Loaded image ID: %s\n' "\$LOAD_FORCE"
        exit 0
    fi
    file="\${@: -1}"
    case "\$file" in
        *postgres*) printf 'Loaded image ID: %s\n' "$PULL_ID" ;;
        *qdrant*) printf 'Loaded image ID: %s\n' "$QDRANT_ID" ;;
        *) printf 'Loaded image ID: %s\n' "$BAD_ID" ;;
    esac
    exit 0
fi
if [[ "\$1" == "tag" || "\$1" == "kill" || "\$1" == "stop" ]]; then
    exit 0
fi
if [[ "\$1" == "start" || "\$1" == "run" || "\$1" == "compose" ]]; then
    echo "forbidden \$1" >> "$WORK/docker.log"
    exit 9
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
chmod +x "$WORK/bin/"*

stage_volume() {
    local root="$1"
    mkdir -p "$root/secrets" "$root/images"
    cp host/floor/recovery/lar-recover.sh "$root/lar-recover.sh"
    chmod 755 "$root/lar-recover.sh"
    cat >"$root/digests.lock" <<EOF
# lar digests.lock v2 — generated 2026-12-05T00:00:00Z from docker-compose.yml @ abcdef0
postgres     pulled  postgres@sha256:$(python3 -c 'print("d"*64)')  id=$PULL_ID
qdrant       pulled  qdrant/qdrant@sha256:$(python3 -c 'print("e"*64)')  id=$QDRANT_ID
mcp_gateway  local   $LOCAL_ID
EOF
    printf 'age-ciphertext-fixture\n' >"$root/secrets/next.env.age"
    printf '4\n' >"$root/secrets/SET"
    printf 'not-an-image\n' >"$root/images/postgres.tar"
    printf 'not-an-image\n' >"$root/images/qdrant.tar"
    (
        cd "$root"
        sha256sum lar-recover.sh digests.lock secrets/SET secrets/next.env.age \
            images/postgres.tar images/qdrant.tar >SHA256SUMS
    )
    touch "$root/lar-recover.sh.minisig" "$root/digests.lock.minisig" "$root/SHA256SUMS.minisig"
}

run_recover() {
    local root="$1"
    shift
    env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY \
        PATH="$WORK/bin:$PATH" \
        LAR_RECOVERY_FIXTURE=1 \
        LAR_RECOVERY_ROOT="$root" \
        LAR_RECOVERY_PUB="$PUB" \
        LAR_FLOOR_LOG_DIR="$WORK/log" \
        LAR_FLOOR_STATE_DIR="$WORK/state" \
        LAR_FLOOR_ALERT_LOG="$WORK/log/alerts.jsonl" \
        LAR_ENV_FILE="${LAR_ENV_FILE:-$WORK/env.out}" \
        LAR_FREEZE_SH="$ROOT/host/floor/libexec/freeze.sh" \
        FAKE_TTY="${FAKE_TTY:-/dev/tty1}" \
        FAKE_MOUNT_OPTS="${FAKE_MOUNT_OPTS:-ro,nodev,nosuid}" \
        LOAD_FORCE="${LOAD_FORCE:-}" \
        "$root/lar-recover.sh" "$@"
}

VOL="$(mktemp -d)"
stage_volume "$VOL"

set +e
run_recover "$VOL" nosuch >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'unknown action' /tmp/s94-err; then
    ok "unknown action refused"
else
    bad "unknown action refused (rc $rc)"
fi
set +e
run_recover "$VOL" unfreeze >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'unknown action' /tmp/s94-err; then
    ok "unfreeze is not an action"
else
    bad "unfreeze is not an action (rc $rc)"
fi
set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY PATH="$WORK/bin:$PATH" FAKE_TTY=/dev/tty1 \
    host/floor/recovery/lar-recover.sh >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'usage:' /tmp/s94-err; then
    ok "missing action refused"
else
    bad "missing action refused (rc $rc)"
fi

set +e
env SSH_CONNECTION='203.0.113.5 22 203.0.113.6 22' PATH="$WORK/bin:$PATH" FAKE_TTY=/dev/tty1 \
    LAR_RECOVERY_FIXTURE=1 LAR_RECOVERY_ROOT="$VOL" LAR_RECOVERY_PUB="$PUB" \
    LAR_FLOOR_LOG_DIR="$WORK/log" LAR_FREEZE_SH="$ROOT/host/floor/libexec/freeze.sh" \
    "$VOL/lar-recover.sh" freeze --dry-run >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'SSH' /tmp/s94-err; then
    ok "SSH refused"
else
    bad "SSH refused (rc $rc)"
fi

set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY PATH="$WORK/bin:$PATH" FAKE_TTY=/dev/tty1 \
    host/floor/recovery/lar-recover.sh freeze --dry-run >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'must run from /srv/lar-recovery' /tmp/s94-err; then
    ok "refuses a script that is not on the recovery volume"
else
    bad "off-volume refusal (rc $rc)"
fi

FAKE_TTY=/dev/pts/3
set +e
FAKE_TTY=/dev/pts/3 run_recover "$VOL" freeze --dry-run >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
unset FAKE_TTY
if [[ "$rc" -ne 0 ]] && grep -q 'not a local console' /tmp/s94-err; then
    ok "non-console tty refused"
else
    bad "non-console tty refused (rc $rc)"
fi

FAKE_MOUNT_OPTS=rw,relatime
set +e
FAKE_MOUNT_OPTS=rw,relatime run_recover "$VOL" freeze --dry-run >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
unset FAKE_MOUNT_OPTS
if [[ "$rc" -ne 0 ]] && grep -q 'not mounted read-only' /tmp/s94-err; then
    ok "read-write mount refused"
else
    bad "read-write mount refused (rc $rc)"
fi

rm -f "$VOL/lar-recover.sh.minisig"
set +e
run_recover "$VOL" freeze --dry-run >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'signature failed' /tmp/s94-err; then
    ok "bad signature refused"
else
    bad "bad signature refused (rc $rc)"
fi
touch "$VOL/lar-recover.sh.minisig"

: >"$WORK/docker.log"
rm -f "$WORK/state/state" "$WORK/log/recovery.log"
out="$(run_recover "$VOL" --dry-run freeze)"
if grep -q 'dry-run: ufw default deny incoming' <<<"$out" \
    && grep -q 'iptables -I DOCKER-USER 1 -j DROP' <<<"$out" \
    && grep -q 'docker kill lar_core' <<<"$out" \
    && grep -q '^[^ ]* freeze$' "$WORK/log/recovery.log" \
    && [[ ! -f "$WORK/state/state" ]]
then
    ok "freeze dry-run"
else
    bad "freeze dry-run"
fi

FAKE_TTY=/dev/ttyS0
out="$(FAKE_TTY=/dev/ttyS0 run_recover "$VOL" --dry-run freeze)"
unset FAKE_TTY
if grep -q 'docker kill lar_core' <<<"$out"; then
    ok "serial console tty accepted"
else
    bad "serial console tty accepted"
fi

printf 'OLD=1\n' >"$WORK/env.out"
out="$(LAR_ENV_FILE="$WORK/env.out" run_recover "$VOL" --dry-run rotate)"
if grep -q 'dry-run: age -d' <<<"$out" \
    && grep -q 'secret-set=4' "$WORK/log/recovery.log" \
    && grep -q 'OLD=1' "$WORK/env.out"
then
    ok "rotate dry-run logs the set and does not replace .env"
else
    bad "rotate dry-run"
fi

out="$(run_recover "$VOL" --dry-run restore-images)"
if grep -q "dry-run: docker load -i images/postgres.tar" <<<"$out" \
    && grep -q "dry-run: docker tag $PULL_ID postgres:lar-recovery" <<<"$out" \
    && grep -q "dry-run: docker tag $QDRANT_ID qdrant:lar-recovery" <<<"$out" \
    && ! grep -q 'docker start' <<<"$out"
then
    ok "restore-images dry-run"
else
    bad "restore-images dry-run"
fi

: >"$WORK/docker.log"
rm -f "$WORK/state/state"
set +e
run_recover "$VOL" freeze >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -eq 0 ]] && grep -q 'ufw default deny incoming' "$WORK/docker.log" \
    && grep -q 'iptables -I DOCKER-USER 1 -j DROP' "$WORK/docker.log" \
    && grep -q 'docker kill lar_core' "$WORK/docker.log" \
    && ! grep -q 'forbidden' "$WORK/docker.log" \
    && grep -q '^state=FROZEN' "$WORK/state/state"
then
    ok "freeze runs through shims"
else
    bad "freeze runs through shims (rc $rc)"
    sed 's/^/  /' /tmp/s94-err >&2 || true
fi

: >"$WORK/docker.log"
set +e
run_recover "$VOL" restore-images >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -eq 0 ]] && grep -q 'docker load' "$WORK/docker.log" \
    && grep -q "docker tag $PULL_ID postgres:lar-recovery" "$WORK/docker.log" \
    && grep -q "docker tag $QDRANT_ID qdrant:lar-recovery" "$WORK/docker.log" \
    && grep -q "docker tag $QDRANT_ID qdrant/qdrant:lar-recovery" "$WORK/docker.log" \
    && ! grep -Eq 'docker (start|run|compose)' "$WORK/docker.log" \
    && grep -q 'nothing started' /tmp/s94-out
then
    ok "restore-images checks ids and does not start"
else
    bad "restore-images match (rc $rc)"
    cat "$WORK/docker.log" >&2 || true
fi

: >"$WORK/docker.log"
set +e
LOAD_FORCE="$BAD_ID" run_recover "$VOL" restore-images >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
unset LOAD_FORCE
if [[ "$rc" -ne 0 ]] && grep -q 'does not match' /tmp/s94-err \
    && ! grep -q 'docker tag' "$WORK/docker.log"
then
    ok "restore-images refuses an image id mismatch"
else
    bad "restore-images mismatch (rc $rc)"
fi

python3 - <<PY
import os, pty, select, time
from pathlib import Path
root = "$VOL"
work = "$WORK"
script = f"{root}/lar-recover.sh"
env = os.environ.copy()
for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
    env.pop(key, None)
env.update({
    "PATH": f"{work}/bin:" + env.get("PATH", ""),
    "LAR_RECOVERY_FIXTURE": "1",
    "LAR_RECOVERY_ROOT": root,
    "LAR_RECOVERY_PUB": "$PUB",
    "LAR_FLOOR_LOG_DIR": f"{work}/log",
    "LAR_FLOOR_STATE_DIR": f"{work}/state",
    "LAR_FLOOR_ALERT_LOG": f"{work}/log/alerts.jsonl",
    "LAR_ENV_FILE": f"{work}/env.live",
    "LAR_FREEZE_SH": "$ROOT/host/floor/libexec/freeze.sh",
    "FAKE_TTY": "/dev/tty1",
    "FAKE_MOUNT_OPTS": "ro,nodev,nosuid",
})
Path(f"{work}/env.live").write_text("OLD=1\n", encoding="utf-8")
secret = b"AGE-SECRET-KEY-1TESTONLYNOTAREALKEY\n"
pid, fd = pty.fork()
if pid == 0:
    os.execvpe(script, [script, "rotate"], env)
buf = b""
sent = False
deadline = time.time() + 10
rc = None
while time.time() < deadline:
    ready, _, _ = select.select([fd], [], [], 0.2)
    if ready:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            chunk = b""
        if not chunk and sent:
            break
        buf += chunk
        if not sent and b"Press enter" in buf:
            os.write(fd, secret)
            sent = True
    wpid, status = os.waitpid(pid, os.WNOHANG)
    if wpid:
        rc = os.waitstatus_to_exitcode(status)
        break
else:
    os.kill(pid, 9)
    raise SystemExit("rotate timed out: " + buf.decode("utf-8", "replace"))
if rc is None:
    _, status = os.waitpid(pid, 0)
    rc = os.waitstatus_to_exitcode(status)
text = buf.decode("utf-8", "replace")
env_text = Path(f"{work}/env.live").read_text(encoding="utf-8")
log = Path(f"{work}/log/recovery.log").read_text(encoding="utf-8")
assert sent, text
assert rc == 0, (rc, text)
assert env_text == "WHOLE_FILE=1\nNOT_PARSED=keep me\n", env_text
assert "OLD=1" not in env_text
assert "secret-set=4" in log
assert secret.decode().strip() not in log
assert secret.decode().strip() not in env_text
print("ok  rotate types the offline key and replaces .env whole")
PY

if find /dev/shm -name 'lar-recover-*' -print | grep -q .; then
    bad "age identity leftover in /dev/shm"
    find /dev/shm -name 'lar-recover-*' -print >&2
else
    ok "no age identity left in /dev/shm"
fi

# offline volume builder
BUILD="$(mktemp -d)"
KEY="$WORK/offline.key"
printf 'TEST-SIGNING-KEY-NOT-REAL\n' >"$KEY"
LOCK_SRC="$WORK/lock.src"
cp "$VOL/digests.lock" "$LOCK_SRC"
AGE_SRC="$WORK/next.env.age"
printf 'age-ciphertext-fixture\n' >"$AGE_SRC"
IMG="$WORK/images-src"
mkdir -p "$IMG"
printf 'tar-bytes\n' >"$IMG/postgres.tar"
set +e
env PATH="$WORK/bin:$PATH" scripts/lar-recovery-volume-build.sh \
    --dest /srv/lar-recovery --lock "$LOCK_SRC" --age "$AGE_SRC" --set 2 \
    --key "$KEY" >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && [[ ! -f /srv/lar-recovery/lar-recover.sh ]]; then
    ok "volume build refuses the live mount"
else
    bad "volume build live-mount guard (rc $rc)"
fi
set +e
env PATH="$WORK/bin:$PATH" scripts/lar-recovery-volume-build.sh \
    --dest "$BUILD/unsigned" --lock "$LOCK_SRC" --age "$AGE_SRC" --set 2 \
    --images "$IMG" >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -eq 2 ]] && grep -q 'signatures were NOT created' /tmp/s94-err \
    && [[ -f "$BUILD/unsigned/SHA256SUMS" && ! -f "$BUILD/unsigned/lar-recover.sh.minisig" ]]
then
    ok "volume build without a key does not sign"
else
    bad "unsigned volume build (rc $rc)"
fi
set +e
env PATH="$WORK/bin:$PATH" scripts/lar-recovery-volume-build.sh \
    --dest "$BUILD/signed" --lock "$LOCK_SRC" --age "$AGE_SRC" --set 7 \
    --images "$IMG" --key "$KEY" >/tmp/s94-out 2>/tmp/s94-err
rc=$?
set -e
if [[ "$rc" -eq 0 ]] \
    && [[ -f "$BUILD/signed/lar-recover.sh.minisig" ]] \
    && [[ -f "$BUILD/signed/SHA256SUMS.minisig" ]] \
    && [[ -f "$BUILD/signed/digests.lock.minisig" ]] \
    && [[ "$(tr -d '[:space:]' <"$BUILD/signed/secrets/SET")" == "7" ]] \
    && (cd "$BUILD/signed" && sha256sum -c SHA256SUMS) >/tmp/s94-out 2>/tmp/s94-err \
    && ! grep -q 'TEST-SIGNING-KEY-NOT-REAL' "$BUILD/signed/lar-recover.sh" \
    && ! grep -R -F 'TEST-SIGNING-KEY-NOT-REAL' "$BUILD/signed" >/dev/null
then
    ok "volume build writes checksums and signatures"
else
    bad "signed volume build (rc $rc)"
    sed 's/^/  /' /tmp/s94-err >&2 || true
fi

if python3 scripts/lar-contract-check.py; then
    ok "lar-contract-check"
else
    bad "lar-contract-check"
fi

if [[ "$FAILS" -eq 0 ]]; then
    echo "s94 ok"
else
    echo "s94 failed: $FAILS" >&2
    exit 1
fi
