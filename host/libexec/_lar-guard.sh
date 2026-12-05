# Shared argument guard for Lar wrappers. Sourced, never a sudo command.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  printf '%s\n' '{"ok":false,"failure_class":"PRIVILEGE_FORBIDDEN","reason":"not_a_command"}'
  exit 2
fi

LAR_DATA_ROOT="${LAR_DATA_ROOT:-/srv/lar}"
LAR_CONFIRM_PUB="${LAR_CONFIRM_PUB:-/etc/lar/confirm.pub}"
LAR_JTI_STORE="${LAR_JTI_STORE:-/var/lib/lar/approval-jti}"

lar_reject() {
  printf '{"ok":false,"failure_class":"PRIVILEGE_FORBIDDEN","reason":"%s"}\n' "$1"
  exit 2
}

lar_denied() {
  local path="$1"
  case "$path" in
    /home|/home/*|/root|/root/*) return 0 ;;
    /etc/shadow|/etc/shadow/*) return 0 ;;
    /etc/sudoers|/etc/sudoers.*|/etc/sudoers.d|/etc/sudoers.d/*) return 0 ;;
    /etc/pam.d|/etc/pam.d/*) return 0 ;;
    /etc/ssh|/etc/ssh/*) return 0 ;;
    /boot|/boot/*) return 0 ;;
    /sys/firmware/efi|/sys/firmware/efi/*) return 0 ;;
    *"/efi/"*|*"/EFI/"*|*"/efi"|*"/EFI") return 0 ;;
  esac
  return 1
}

lar_allow_path() {
  local raw="$1"
  local root resolved
  [[ -n "$raw" && "$raw" != *$'\n'* ]] || lar_reject "bad_path"
  if lar_denied "$raw"; then
    lar_reject "tier3_path"
  fi
  [[ "$raw" != *'<'* && "$raw" != *'>'* && "$raw" != *'|'* && "$raw" != *';'* && "$raw" != *'`'* && "$raw" != *'$'* && "$raw" != *'"'* && "$raw" != *"'"* ]] || lar_reject "bad_path"
  root="$(realpath -m "$LAR_DATA_ROOT")"
  if [[ -e "$raw" ]]; then
    resolved="$(realpath -e "$raw")"
  else
    resolved="$(realpath -m "$raw")"
  fi
  if lar_denied "$resolved"; then
    lar_reject "tier3_path"
  fi
  case "$resolved" in
    "$root"|"$root"/*) ;;
    *) lar_reject "outside_root" ;;
  esac
  LAR_RESOLVED="$resolved"
}

lar_volume() {
  [[ "$1" =~ ^[a-z0-9-]{1,32}$ ]] || lar_reject "bad_volume"
}

lar_service() {
  case "$1" in
    lar_core|lar_bus|agent_runner|ts_lar|lar_egress) ;;
    *) lar_reject "bad_service" ;;
  esac
}

lar_package() {
  [[ "$1" =~ ^[a-z0-9][a-z0-9.+-]{0,63}$ ]] || lar_reject "bad_package"
  if lar_denied "/$1"; then
    lar_reject "tier3_path"
  fi
  return 0
}

lar_args_hash() {
  printf '%s' "$1" | sha256sum | awk '{print $1}'
}

lar_require_approval() {
  local canon="$1"
  local approval="${LAR_APPROVAL:-}"
  local proposal="${LAR_PROPOSAL:-}"
  local exp="${LAR_EXP:-}"
  local sub="${LAR_SUB:-}"
  local ns="${LAR_NS:-}"
  local jti="${LAR_JTI:-}"
  local given="${LAR_ARGUMENTS_HASH:-}"
  local now digest pub tmp
  [[ -n "$approval" && -n "$proposal" && -n "$exp" ]] || lar_reject "approval_required"
  [[ "$proposal" =~ ^[A-Za-z0-9_.:-]{1,128}$ ]] || lar_reject "bad_proposal"
  [[ "$sub" =~ ^[A-Za-z0-9_.:@+/-]{1,128}$ ]] || lar_reject "bad_sub"
  [[ "$ns" =~ ^[A-Za-z0-9_.:@+/-]{1,128}$ ]] || lar_reject "bad_ns"
  [[ "$jti" =~ ^[A-Za-z0-9._-]{8,128}$ ]] || lar_reject "bad_jti"
  [[ "$exp" =~ ^[0-9]{1,10}$ ]] || lar_reject "bad_exp"
  [[ "$given" =~ ^[a-f0-9]{64}$ ]] || lar_reject "bad_hash"
  digest="$(lar_args_hash "$canon")"
  [[ "$digest" == "$given" ]] || lar_reject "arguments_hash"
  now="$(date +%s)"
  if (( exp < now )); then
    lar_reject "expired"
  fi
  [[ -f "$LAR_CONFIRM_PUB" ]] || lar_reject "confirm_pub_missing"
  pub="$LAR_CONFIRM_PUB"
  mkdir -p "$LAR_JTI_STORE"
  if [[ -e "$LAR_JTI_STORE/$jti" ]]; then
    lar_reject "reused_jti"
  fi
  tmp="$(mktemp -d)"
  printf '%s' "$approval" | base64 -d >"$tmp/sig" 2>/dev/null || lar_reject "bad_signature"
  printf '{"arguments_hash":"%s","exp":%s,"jti":"%s","ns":"%s","proposal_id":"%s","sub":"%s"}' \
    "$given" "$exp" "$jti" "$ns" "$proposal" "$sub" >"$tmp/msg"
  if ! openssl pkeyutl -verify -pubin -inkey "$pub" -rawin -in "$tmp/msg" -sigfile "$tmp/sig" >/dev/null 2>&1; then
    rm -rf "$tmp"
    lar_reject "bad_signature"
  fi
  rm -rf "$tmp"
  if ! (set -o noclobber; printf 'used\n' >"$LAR_JTI_STORE/$jti"); then
    lar_reject "reused_jti"
  fi
}

lar_take_approval_flag() {
  case "$1" in
    --approval) LAR_APPROVAL="$2" ;;
    --proposal) LAR_PROPOSAL="$2" ;;
    --exp) LAR_EXP="$2" ;;
    --sub) LAR_SUB="$2" ;;
    --ns) LAR_NS="$2" ;;
    --jti) LAR_JTI="$2" ;;
    --arguments-hash) LAR_ARGUMENTS_HASH="$2" ;;
    *) return 1 ;;
  esac
}

lar_execute() {
  [[ "${LAR_WRAPPER_EXECUTE:-0}" == "1" ]]
}
