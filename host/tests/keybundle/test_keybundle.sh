#!/usr/bin/env bash
# S9.4 key bundle. age, tar, id and tty are shims. No real key is read or written.
# bats is not installed; this bash suite covers the same cases.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
FAILS=0
CANARY="TESTONLY-PRIVATE-KEY-MATERIAL"

ok() { printf 'ok  %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1" >&2; FAILS=$((FAILS + 1)); }

if dash -n host/libexec/lar-keybundle; then
    ok "dash -n lar-keybundle"
else
    bad "dash -n lar-keybundle"
fi
if [[ "$(stat -c %a host/libexec/lar-keybundle)" == "755" || -x host/libexec/lar-keybundle ]]; then
    ok "lar-keybundle is executable"
else
    bad "lar-keybundle is not executable"
fi

WORK="$(mktemp -d)"
mkdir -p "$WORK/bin" \
    "$WORK/fix/etc/lar/keys" \
    "$WORK/fix/repo" \
    "$WORK/sys/proc/1"
printf 'python\n' >"$WORK/sys/proc/1/comm"
touch "$WORK/sys/.dockerenv"
printf '%s\n' "$CANARY" >"$WORK/fix/etc/lar/keys/confirm.key"
printf 'age1publicfingerprintdonotuseprivate\n' >"$WORK/fix/etc/lar/keys/confirm.pub"
printf '%s\n' "$CANARY" >"$WORK/fix/etc/lar/secrets.kek"
printf 'age1testpublicrecipientonly\n' >"$WORK/fix/etc/lar/keybundle-recipient.pub"
cat >"$WORK/fix/repo/.env" <<EOF
VAPID_PRIVATE_KEY=$CANARY
QDRANT_API_KEY=$CANARY
UNRELATED_SECRET=$CANARY
# VAPID_IGNORED=no
EOF
DATE="2026-12-05"
OUT="$WORK/out"

cat >"$WORK/bin/id" <<'EOF'
#!/bin/sh
echo 0
EOF
cat >"$WORK/bin/tty" <<'EOF'
#!/bin/sh
printf '%s\n' "${FAKE_TTY:-/dev/tty1}"
EOF
cat >"$WORK/bin/age" <<'EOF'
#!/bin/sh
[ "$1" = "-R" ] || { echo "age shim expected -R" >&2; exit 3; }
[ -f "$2" ] || { echo "age shim missing recipient" >&2; exit 3; }
base64
EOF
cat >"$WORK/bin/tar" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "${TAR_LOG:-/tmp/s94-tar.log}"
exec /usr/bin/tar "$@"
EOF
chmod +x "$WORK/bin/"*

run_bundle() {
    env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY \
        PATH="$WORK/bin:$PATH" \
        TAR_LOG="$WORK/tar.log" \
        FAKE_TTY="${FAKE_TTY:-/dev/tty1}" \
        LAR_KEYBUNDLE_FIXTURE="${LAR_KEYBUNDLE_FIXTURE:-1}" \
        LAR_KEYBUNDLE_KEYS_DIR="$WORK/fix/etc/lar/keys" \
        LAR_KEYBUNDLE_KEK="$WORK/fix/etc/lar/secrets.kek" \
        LAR_KEYBUNDLE_WITNESS_DIR="$WORK/witness-missing" \
        LAR_KEYBUNDLE_SECRETS_DIR="$WORK/secrets-missing" \
        LAR_KEYBUNDLE_ENV_FILE="$WORK/fix/repo/.env" \
        LAR_KEYBUNDLE_OUT="$OUT" \
        LAR_KEYBUNDLE_RECIPIENT="$WORK/fix/etc/lar/keybundle-recipient.pub" \
        LAR_KEYBUNDLE_DATE="$DATE" \
        LAR_KEYBUNDLE_SYSROOT="${LAR_KEYBUNDLE_SYSROOT:-}" \
        host/libexec/lar-keybundle "$@"
}

set +e
env SSH_CONNECTION='203.0.113.5 22 203.0.113.9 40000' PATH="$WORK/bin:$PATH" \
    FAKE_TTY=/dev/tty1 LAR_KEYBUNDLE_FIXTURE=1 \
    host/libexec/lar-keybundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'SSH' /tmp/kb-err && [[ ! -e "$OUT" ]]; then
    ok "refuses SSH"
else
    bad "refuses SSH (rc $rc)"
fi

set +e
FAKE_TTY=/dev/pts/5 LAR_KEYBUNDLE_FIXTURE=1 run_bundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
unset FAKE_TTY
if [[ "$rc" -ne 0 ]] && grep -q 'not a local console' /tmp/kb-err; then
    ok "refuses a non-console tty"
else
    bad "non-console tty (rc $rc)"
fi

set +e
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY PATH="$WORK/bin:$PATH" FAKE_TTY=/dev/tty1 \
    host/libexec/lar-keybundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'EUID must be 0' /tmp/kb-err; then
    ok "refuses non-root"
else
    bad "refuses non-root (rc $rc)"
    sed 's/^/  /' /tmp/kb-err >&2 || true
fi

set +e
LAR_KEYBUNDLE_SYSROOT="$WORK/sys" run_bundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
unset LAR_KEYBUNDLE_SYSROOT
if [[ "$rc" -ne 0 ]] && grep -q 'container' /tmp/kb-err && [[ ! -e "$OUT/bundle-$DATE.age" ]]; then
    ok "refuses a container"
else
    bad "refuses a container (rc $rc)"
fi

rm -f "$WORK/fix/etc/lar/keys/confirm.key"
set +e
run_bundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'confirm.key is required' /tmp/kb-err \
    && [[ ! -e "$OUT/bundle-$DATE.age" ]]
then
    ok "missing confirm.key fails"
else
    bad "missing confirm.key (rc $rc)"
fi
printf '%s\n' "$CANARY" >"$WORK/fix/etc/lar/keys/confirm.key"

mv "$WORK/fix/etc/lar/secrets.kek" "$WORK/fix/etc/lar/secrets.kek.bak"
set +e
run_bundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]] && grep -q 'KEK is required' /tmp/kb-err; then
    ok "missing KEK fails"
else
    bad "missing KEK (rc $rc)"
fi
mv "$WORK/fix/etc/lar/secrets.kek.bak" "$WORK/fix/etc/lar/secrets.kek"

: >"$WORK/tar.log"
set +e
run_bundle >/tmp/kb-out 2>/tmp/kb-err
rc=$?
set -e
if [[ "$rc" -ne 0 ]]; then
    bad "bundle pipeline (rc $rc)"
    sed 's/^/  /' /tmp/kb-err >&2 || true
else
    ok "bundle pipeline exits 0"
fi

if [[ -f "$OUT/bundle-$DATE.age" && -f "$OUT/bundle-$DATE.json" \
    && "$(readlink "$OUT/latest")" == "bundle-$DATE.age" \
    && "$(readlink "$OUT/latest.json")" == "bundle-$DATE.json" \
    && "$(stat -c %a "$OUT/bundle-$DATE.age")" == "644" \
    && "$(stat -c %a "$OUT/bundle-$DATE.json")" == "644" ]]
then
    ok "writes the age file, json, and latest symlink"
else
    bad "bundle outputs"
fi

if grep -R -F "$CANARY" "$OUT" >/dev/null; then
    bad "key material leaked into the output directory"
else
    ok "output directory has no key material"
fi
if find /dev/shm -name 'lar-kb-excerpt.*' -print | grep -q .; then
    bad "excerpt fifo left behind"
else
    ok "excerpt fifo removed"
fi

KB_WORK="$WORK" KB_OUT="$OUT" KB_DATE="$DATE" KB_CANARY="$CANARY" python3 - <<'PY'
import base64, hashlib, io, json, os, tarfile
from pathlib import Path
work = Path(os.environ["KB_WORK"])
out = Path(os.environ["KB_OUT"])
date = os.environ["KB_DATE"]
canary = os.environ["KB_CANARY"]
age = (out / f"bundle-{date}.age").read_bytes()
if canary.encode() in age:
    raise SystemExit("key material stored outside the ciphertext encoding")
raw = base64.b64decode(age)
names = []
env_text = ""
offset = 0
while offset + 512 <= len(raw):
    if raw[offset:offset + 512] == b"\0" * 512:
        offset += 512
        continue
    bio = io.BytesIO(raw[offset:])
    part = tarfile.open(fileobj=bio, mode="r:*")
    for member in part.getmembers():
        names.append(member.name)
        if member.isfile() and member.name.endswith("vapid-qdrant.env"):
            env_text += part.extractfile(member).read().decode()
    consumed = bio.tell()
    if consumed <= 0:
        break
    offset += consumed
pub = (work / "fix/etc/lar/keys/confirm.pub").read_bytes()
fp = "sha256:" + hashlib.sha256(pub).hexdigest()
text = (out / f"bundle-{date}.json").read_text(encoding="utf-8")
doc = json.loads(text)
assert canary not in text, text
assert "AGE-SECRET" not in text
assert doc["date"] == date
assert doc["recipient"] == "age1testpublicrecipientonly"
assert doc["sha256"] == hashlib.sha256(age).hexdigest()
assert doc["env_entries"] == 2, doc["env_entries"]
by_path = {item["path"]: item for item in doc["inputs"]}
assert by_path["/etc/lar/keys/confirm.key"]["present"] is True
assert by_path["/etc/lar/keys/confirm.key"]["fingerprint"] == fp
assert by_path["/etc/lar/secrets.kek"]["present"] is True
assert by_path["/etc/lar/keys/restic.pass"]["present"] is False
assert by_path["/var/lib/lar-witness/keys"]["present"] is False
assert by_path["secrets/lar_supervisor_key"]["present"] is False
assert by_path["secrets/egress"]["present"] is False
assert by_path["secrets/identity"]["present"] is False
assert by_path[".env"]["present"] is True
assert "VAPID_PRIVATE_KEY=" in env_text, (env_text, names)
assert "QDRANT_API_KEY=" in env_text
assert "UNRELATED_SECRET" not in env_text
assert any(name.endswith("etc/lar/keys/confirm.key") for name in names), names
print("ok  json has fingerprints only and the tar has the fixed inputs")
PY

if [[ "$FAILS" -eq 0 ]]; then
    echo "keybundle ok"
else
    echo "keybundle failed: $FAILS" >&2
    exit 1
fi
