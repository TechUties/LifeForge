#!/usr/bin/env bash
# Fix Gluetun host-mode kill-switch vs Tailscale exit-node / CGNAT.
#
# Problems this repairs:
# 1) FIREWALL_OUTBOUND_SUBNETS with 100.64.0.0/10 installs
#      ip rule: to 100.64.0.0/10 lookup 199 → via LAN gateway
#    which blackholes Tailscale peers / exit-node return path.
# 2) After removing (1), Gluetun rule 101 (lookup 51820 / tun0) still wins
#    over Tailscale table 52 — CGNAT then hairpins into Proton. Fix: pin
#      to 100.64.0.0/10 lookup 52  (priority before VPN / LAN steal rules)
# 3) Gluetun INPUT/OUTPUT DROP omit -i/-o tailscale0.
# 4) Gluetun kill-switch drops Tailscale STUN/DERP that policy-routes via LAN
#      (from <LAN-IP> lookup 200). Proton path breaks STUN; allow UDP + HTTP(S)
#      on the LAN iface so mesh/exit-node control plane works. Exit *payload*
#      still NATs out tun0 (mark 0x40000).
# 5) FORWARD policy DROP: ensure exit traffic tailscale0↔tun0 is accepted
#      (DOCKER-USER + explicit FORWARD) and ts-forward stays hooked.
# 6) IPv6 forwarding must be on when advertising ::/0 or Tailscale reports
#      "IP forwarding is disabled" and exit-node forwarding is unhealthy.
#
# Safe / idempotent. Never prints secrets. Prefer docker exec gluetun.
set -euo pipefail

TS_TABLE="${TS_TABLE:-52}"
# Priority must be < Gluetun outbound-subnet (99) and < VPN table 51820 (101)
TS_CGNAT_PRIO="${TS_CGNAT_PRIO:-90}"
# Tailscale packet mark for its own (non-forwarded) traffic
TS_OWN_MARK="${TS_OWN_MARK:-0x80000/0xff0000}"

run_net() {
  if docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
    docker exec gluetun sh -c "$1"
    return $?
  fi
  if command -v iptables >/dev/null 2>&1 && [[ "$(id -u)" -eq 0 ]]; then
    sh -c "$1"
    return $?
  fi
  docker run --rm --privileged --network=host --entrypoint /bin/sh \
    "${GLUETUN_IMAGE:-qmcgaw/gluetun:v3.40.0}" -c "$1"
}

# Host sysctls (gluetun mount is often read-only for /proc/sys)
ensure_forwarding() {
  docker run --rm --privileged --network=host --pid=host --entrypoint /bin/sh \
    "${GLUETUN_SYSCTL_IMAGE:-alpine:3.20}" -c '
      echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
      echo 1 > /proc/sys/net/ipv6/conf/all/forwarding 2>/dev/null || true
      echo 1 > /proc/sys/net/ipv6/conf/default/forwarding 2>/dev/null || true
    ' 2>/dev/null || true
}

ensure_forwarding

# Flush only when Proton is fully down. A half-started Gluetun still owns
# these chains; wiping them mid-boot races the kill-switch. SIGKILL during
# ip6tables cleanup previously left policies at DROP and stacked 10k–100k
# duplicate INPUT/OUTPUT rules, which stalls exit-node clients.
FLUSH_STALE=0
if ! ip link show tun0 >/dev/null 2>&1; then
  if ! docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
    FLUSH_STALE=1
  fi
fi

run_net "
if [ \"${FLUSH_STALE}\" = 1 ]; then
  iptables -P INPUT ACCEPT
  iptables -P OUTPUT ACCEPT
  iptables -P FORWARD ACCEPT
  ip6tables -P INPUT ACCEPT 2>/dev/null || true
  ip6tables -P OUTPUT ACCEPT 2>/dev/null || true
  ip6tables -P FORWARD ACCEPT 2>/dev/null || true
  # INPUT/OUTPUT only. Do not flush FORWARD, nat, or ts-* chain contents.
  iptables -F INPUT
  iptables -F OUTPUT
  ip6tables -F INPUT 2>/dev/null || true
  ip6tables -F OUTPUT 2>/dev/null || true
  # Stale pref 101 (lookup 51820) makes the next Gluetun start abort with
  # file-exists on the IPv6 rule and never create tun0. SIGKILL skips
  # Gluetun rule cleanup, so drop those leftovers only while it is down.
  while ip rule show priority 101 2>/dev/null | grep -q 51820; do
    ip rule del priority 101 || break
  done
  while ip -6 rule show priority 101 2>/dev/null | grep -q 51820; do
    ip -6 rule del priority 101 || break
  done
fi

# IPv6 exit path: ts-forward must stay first even if a later kill-switch sets DROP.
if ip6tables -L ts-forward -n >/dev/null 2>&1; then
  while ip6tables -D FORWARD -j ts-forward 2>/dev/null; do :; done
  ip6tables -I FORWARD 1 -j ts-forward
fi
if ip6tables -L ts-input -n >/dev/null 2>&1; then
  if ! ip6tables -C INPUT -j ts-input 2>/dev/null; then
    ip6tables -I INPUT 1 -j ts-input
  fi
fi
if ip6tables -t nat -L ts-postrouting -n >/dev/null 2>&1; then
  if ! ip6tables -t nat -C POSTROUTING -j ts-postrouting 2>/dev/null; then
    ip6tables -t nat -I POSTROUTING 1 -j ts-postrouting
  fi
fi

# --- policy routing ---
# Remove Gluetun 'outbound subnet' steal of Tailscale CGNAT via LAN gw
while ip rule del to 100.64.0.0/10 lookup 199 2>/dev/null; do :; done
ip route del 100.64.0.0/10 table 199 2>/dev/null || true

# Ensure Tailscale table has a CGNAT catch-all (peers are /32; this covers the rest)
ip route replace 100.64.0.0/10 dev tailscale0 table ${TS_TABLE} 2>/dev/null || true

# Pin CGNAT to Tailscale BEFORE VPN (101) and LAN-outbound (99) rules
while ip rule del to 100.64.0.0/10 lookup ${TS_TABLE} 2>/dev/null; do :; done
ip rule add to 100.64.0.0/10 lookup ${TS_TABLE} priority ${TS_CGNAT_PRIO}

# Drop stale CGNAT-via-LAN OUTPUT accepts on any iface except tailscale0.
iptables -S OUTPUT 2>/dev/null | while read -r _ chain rest; do
  case \"\$rest\" in
    *100.64.0.0/10*-o*)
      case \"\$rest\" in
        *tailscale0*) ;;
        *) iptables -D \"\$chain\" \$rest 2>/dev/null || true ;;
      esac
      ;;
  esac
done

# --- firewall: allow Tailscale iface through kill-switch ---
if ! iptables -C INPUT -i tailscale0 -j ACCEPT 2>/dev/null; then
  iptables -I INPUT 1 -i tailscale0 -j ACCEPT
fi
if ! iptables -C OUTPUT -o tailscale0 -j ACCEPT 2>/dev/null; then
  iptables -I OUTPUT 1 -o tailscale0 -j ACCEPT
fi

# Tailscale own-mark (disco/WG) must pass kill-switch when routed via main/LAN
if ! iptables -C OUTPUT -m mark --mark ${TS_OWN_MARK} -j ACCEPT 2>/dev/null; then
  iptables -I OUTPUT 1 -m mark --mark ${TS_OWN_MARK} -j ACCEPT
fi
if ! iptables -C INPUT -m mark --mark ${TS_OWN_MARK} -j ACCEPT 2>/dev/null; then
  iptables -I INPUT 1 -m mark --mark ${TS_OWN_MARK} -j ACCEPT
fi

# LAN iface: Tailscale STUN/DERP (Gluetun 'from LAN-IP lookup 200'). Proton breaks STUN,
# so these must leave via ISP. Exit-node *client payload* still uses tun0 + ts-postrouting.
LAN_IF=\"\$(ip -4 route show default table 200 2>/dev/null | awk '{for(i=1;i<=NF;i++) if(\$i==\"dev\"){print \$(i+1); exit}}')\"
if [ -z \"\$LAN_IF\" ]; then
  LAN_IF=\"\$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if(\$i==\"dev\"){print \$(i+1); exit}}')\"
fi
if [ -n \"\$LAN_IF\" ]; then
  if ! iptables -C OUTPUT -o \"\$LAN_IF\" -p udp -j ACCEPT 2>/dev/null; then
    iptables -I OUTPUT 1 -o \"\$LAN_IF\" -p udp -j ACCEPT
  fi
  if ! iptables -C OUTPUT -o \"\$LAN_IF\" -p tcp --dport 443 -j ACCEPT 2>/dev/null; then
    iptables -I OUTPUT 1 -o \"\$LAN_IF\" -p tcp --dport 443 -j ACCEPT
  fi
  if ! iptables -C OUTPUT -o \"\$LAN_IF\" -p tcp --dport 80 -j ACCEPT 2>/dev/null; then
    iptables -I OUTPUT 1 -o \"\$LAN_IF\" -p tcp --dport 80 -j ACCEPT
  fi
  if ! iptables -C INPUT -i \"\$LAN_IF\" -p udp -j ACCEPT 2>/dev/null; then
    iptables -I INPUT 1 -i \"\$LAN_IF\" -p udp -j ACCEPT
  fi
fi

# Exit-node forward path (FORWARD policy is DROP under Gluetun).
# CRITICAL: never ACCEPT -i tailscale0 before ts-forward — that skips MARK 0x40000
# and exit traffic egresses tun0 with unroutable 100.x source (full blackhole).
if iptables -L ts-forward -n >/dev/null 2>&1; then
  while iptables -D FORWARD -j ts-forward 2>/dev/null; do :; done
  iptables -I FORWARD 1 -j ts-forward
fi
# Return path belt-and-suspenders (ts-forward also ACCEPTs -o tailscale0)
if ! iptables -C FORWARD -i tun0 -o tailscale0 -j ACCEPT 2>/dev/null; then
  iptables -I FORWARD 2 -i tun0 -o tailscale0 -j ACCEPT
fi
if iptables -L DOCKER-USER -n >/dev/null 2>&1; then
  # Do not ACCEPT -i tailscale0 here (would run before ts-forward when jumped early)
  while iptables -D DOCKER-USER -i tailscale0 -j ACCEPT 2>/dev/null; do :; done
  while iptables -D DOCKER-USER -i tailscale0 -o tun0 -j ACCEPT 2>/dev/null; do :; done
  if ! iptables -C DOCKER-USER -i tun0 -o tailscale0 -j ACCEPT 2>/dev/null; then
    iptables -I DOCKER-USER 1 -i tun0 -o tailscale0 -j ACCEPT
  fi
  if ! iptables -C DOCKER-USER -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null; then
    iptables -I DOCKER-USER 1 -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  fi
fi

if iptables -L ts-input -n >/dev/null 2>&1; then
  if ! iptables -C INPUT -j ts-input 2>/dev/null; then
    iptables -I INPUT 2 -j ts-input
  fi
fi
"

# Sanity (prefer route get — ip rule text varies by iproute2)
ok=1
rules="$(ip rule 2>/dev/null || true)"
if echo "$rules" | grep -qE 'to 100\.64\.0\.0/10 lookup 199'; then
  echo "fix-gluetun-tailscale: FAIL — LAN steal rule still present" >&2
  ok=0
fi
route_line="$(ip route get 100.64.0.1 2>/dev/null || true)"
if ! echo "$route_line" | grep -q tailscale0; then
  echo "fix-gluetun-tailscale: FAIL — 100.64.0.1 not via tailscale0: $route_line" >&2
  ok=0
fi
if ! echo "$rules" | grep -qE "100\.64\.0\.0/10.*lookup ${TS_TABLE}"; then
  echo "fix-gluetun-tailscale: WARN — expected CGNAT pin to table ${TS_TABLE}" >&2
fi
inet_line="$(ip route get 1.1.1.1 2>/dev/null || true)"
if ! echo "$inet_line" | grep -qE 'tun0|table 51820'; then
  echo "fix-gluetun-tailscale: WARN — internet not via tun0: $inet_line" >&2
fi
fwd4="$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null || echo 0)"
fwd6="$(cat /proc/sys/net/ipv6/conf/all/forwarding 2>/dev/null || echo 0)"
if [[ "$fwd4" != "1" ]]; then
  echo "fix-gluetun-tailscale: FAIL — net.ipv4.ip_forward=$fwd4" >&2
  ok=0
fi
if [[ "$fwd6" != "1" ]]; then
  echo "fix-gluetun-tailscale: WARN — net.ipv6.conf.all.forwarding=$fwd6 (exit ::/0 unhealthy)" >&2
fi
if ! ip link show tun0 >/dev/null 2>&1; then
  p6="$(ip6tables -S FORWARD 2>/dev/null | awk '/^-P /{print $3; exit}' || true)"
  if [[ -n "$p6" && "$p6" != "ACCEPT" ]]; then
    echo "fix-gluetun-tailscale: WARN — tun0 down but ip6tables FORWARD policy=$p6" >&2
  fi
fi
in_n="$(iptables -S INPUT 2>/dev/null | wc -l | tr -d ' ' || true)"
out_n="$(iptables -S OUTPUT 2>/dev/null | wc -l | tr -d ' ' || true)"
# A successful iptables -S always prints the policy line, so 0 means this
# user cannot read the filter table (the repair itself runs via docker).
if [[ -n "${in_n}" && -n "${out_n}" && "${in_n}" != "0" && "${out_n}" != "0" ]]; then
  if [[ "${in_n}" -gt 400 || "${out_n}" -gt 400 ]]; then
    echo "fix-gluetun-tailscale: WARN — filter chains still bloated (INPUT=$in_n OUTPUT=$out_n)" >&2
  fi
else
  in_n=""
  out_n=""
fi

if [[ "$ok" -eq 1 ]]; then
  extra=""
  if [[ -n "${in_n}" && -n "${out_n}" ]]; then
    extra=" INPUT=${in_n} OUTPUT=${out_n}"
  fi
  echo "fix-gluetun-tailscale: OK (CGNAT→tailscale0; internet→VPN; TS mesh via LAN UDP/443; exit FORWARD allowed; fwd4=$fwd4 fwd6=$fwd6; flush_stale=${FLUSH_STALE}${extra})"
  exit 0
fi
exit 1
