# LifeForge: Tailscale exit node + provider VPN (Proton) + Pi-hole DNS

`<tailscale-ip>`, `<lan-ip>`, and `<lan-nic>` stand in for this host's Tailscale address, LAN address, and LAN NIC. The `pihole/01-custom.conf` in git uses those placeholders. `lifeforge.sh` rewrites that file with real addresses when it syncs DNS; leave the generated copy uncommitted.

## Architecture

```
Phone/laptop
  └─ Tailscale (Use exit node → LifeForge / "services")
       └─ Encrypted to LifeForge host (tailscale0)
            ├─ DNS → Pi-hole (<tailscale-ip>:53) → lf.lan + ad-block → DNS4EU
            ├─ Internet → Kernel forward/NAT → Gluetun tun0 (Proton) → Internet
            └─ Local services → lf.lan / *.lf.lan / 100.x (NOT sent to Proton)
```

**Egress mode (default: host-wide):** Gluetun runs with `network_mode: host`, so the host default route and Tailscale exit-node NAT both leave via the provider tunnel + kill-switch.

**Canonical domain:** `lf.lan` / `*.lf.lan` (Pi-hole A records + Nginx primary `server_name`).  
**Alias CNAMEs → lf.lan:** `life.lan`, `lifeforge.lan`, `forge.lan`, `tu.lan` (and matching `*.` service hosts → `*.lf.lan`).  
Nginx apex aliases redirect Host → `https://lf.lan…`; service alias Hosts remain accepted on the same vhosts.

Kill-switch: Gluetun firewall drops general internet egress if the tunnel is down (LAN / Docker stay allowed via `FIREWALL_OUTBOUND_SUBNETS`). Tailscale CGNAT is **not** in that list — it is pinned to `tailscale0` by `scripts/fix-gluetun-tailscale.sh`.

## What you get (honest)

| Yes | No |
|-----|-----|
| Encrypted Tailscale to LifeForge | Tor-grade anonymity |
| Provider egress IP (e.g. Proton) | Hiding from the VPN provider |
| Pi-hole filtered DNS + `lf.lan` discovery | “Invisible” browsing |
| Kill-switch against ISP leak when Gluetun is up | Magic if credentials are wrong |
| Auto failover across uploaded WireGuard configs | Instant zero-downtime handoff |

## Credentials (preferred: upload `.conf`)

| Method | How |
|--------|-----|
| **Upload (preferred)** | Landing → VPN & DNS → Upload `.conf` → Set active → `./lifeforge.sh start-provider-vpn` |
| **CLI drop-in** | `cp foo.conf vpn/configs/pool/` then `python3 scripts/vpn_conf_lib.py activate foo.conf` |
| **`.env` fallback** | `WIREGUARD_PRIVATE_KEY=…` — used only when no uploaded conf / `gluetun.env` exists |

Uploaded conf **supersedes** inline `WIREGUARD_*` in `.env`. Derived secrets live in `vpn/configs/gluetun.env` (chmod 600, never commit).

### Env vars (firewall — critical)

| Variable | Purpose |
|----------|---------|
| `VPN_FIREWALL_ENABLED` | keep `on` for kill-switch |
| `VPN_FIREWALL_OUTBOUND_SUBNETS` | **LAN + Docker only**: `192.168.0.0/16,172.16.0.0/12,10.0.0.0/8` |
| | **Never add `100.64.0.0/10`** — Gluetun would steal Tailscale CGNAT via the LAN gateway and exit-node clients go offline |

## Commands

```bash
./lifeforge.sh start-provider-vpn   # Gluetun + vpn_rotator (+ auto CGNAT fix)
./lifeforge.sh enable-exit-node     # advertise 0.0.0.0/0 + ::/0 + IP forwarding
./lifeforge.sh provider-vpn-status
./lifeforge.sh verify-vpn-egress
./lifeforge.sh sync-dns             # lf.lan A + alias CNAMEs → Pi-hole
./lifeforge.sh stop-provider-vpn    # tear down + reset iptables (anti-brick)
bash scripts/fix-gluetun-tailscale.sh   # re-pin CGNAT if clients go offline
```

## Manual steps (cannot fully automate)

### 1) Tailscale admin — exit node

Approve exit routes `0.0.0.0/0` and `::/0` once: [Machines](https://login.tailscale.com/admin/machines) → this host → approve.

### 2) Tailscale admin — DNS = Pi-hole (required for lf.lan)

1. [DNS settings](https://login.tailscale.com/admin/dns)
2. **Nameservers** → Global nameserver = **`<tailscale-ip>`** (LifeForge Tailscale IP / Pi-hole)
3. Enable **Override local DNS** (so exit-node clients do not keep public DNS)
4. Optional split DNS: `lf.lan`, `life.lan`, `lifeforge.lan`, `forge.lan`, `tu.lan` → `<tailscale-ip>`

**Critical:** Public DNS has no `*.lan` records. Searching for `lf.lan` on Google DNS / ISP DNS **will go nowhere**. Clients must use Pi-hole (`<tailscale-ip>`) — via Tailscale Nameservers + Override DNS, or device DNS Manual.

### iPad individual test (Custom DNS)

If Tailscale Override DNS is not set yet, on the iPad:

1. Connect Tailscale → Use exit node → LifeForge
2. **Settings → Wi-Fi / Cellular → DNS → Manual** → **`<tailscale-ip>` only** (remove public resolvers for the test)
   - Or rely on Tailscale DNS once admin Nameservers = `<tailscale-ip>` + Override DNS
3. Open **`https://lf.lan/`** (not http) and **`https://oweb.lf.lan/`** — accept the self-signed warning once
4. Expect landing dashboard (not “Access restricted”). Confirm resolve is **only** `<tailscale-ip>` (no `192.168.1.x`)
5. On the dashboard → **VPN & DNS**: look for **DNS: lf.lan OK**, **oweb.lf.lan OK**, **aliases OK**

DNS-free fallback: `https://<tailscale-ip>/` (dashboard) or `https://<tailscale-ip>:8443/` (Open WebUI).

**Classic iPad+exit failure:** Pi-hole used to answer both LAN + Tailscale A records; Safari preferred unreachable `<lan-ip>` on cellular. Fixed by publishing Tailscale A only for `lf.lan`.

## Client toggle (after server is fixed)

1. If the iPad was offline: turn exit node **off**, wait ~10s for normal internet, then continue
2. Tailscale app → **Use exit node** → LifeForge / `services`
3. Confirm DNS uses Tailscale / Pi-hole (admin **Override local DNS**, or Wi‑Fi/Cellular DNS Manual = `<tailscale-ip>` only)
4. Open `https://lf.lan` and `https://oweb.lf.lan` (accept self-signed warning once)
5. Check “what is my IP” → should be **Proton** (e.g. Zurich / Datacamp), **not** home ISP
6. DNS-free fallback if needed: `https://<tailscale-ip>/`

**iPad verify checklist:** Safari loads a normal site (e.g. example.com) **and** `https://lf.lan` (dashboard, not NXDOMAIN / timeout).

## If offline / recovery

**Symptom:** enabling exit node kills internet on the client (or host). DNS to `lf.lan` may also fail (feels like “no internet”).

### Root causes seen in production

| # | Failure | What breaks |
|---|---------|-------------|
| A | `FIREWALL_OUTBOUND_SUBNETS` includes `100.64.0.0/10` | `ip rule … lookup 199` steals CGNAT via LAN gw → exit-node blackhole |
| B | CGNAT not pinned to Tailscale table 52 | Gluetun `lookup 51820` hairpins CGNAT into Proton |
| C | Kill-switch DROP on LAN iface | Tailscale STUN/DERP uses `from <LAN-IP> lookup 200` → <lan-nic>; probes drop → `UDP: false`, relay-only, flaky exit |
| D | `net.ipv6.conf.all.forwarding=0` while advertising `::/0` | Tailscale health: “IP forwarding is disabled” → exit forwarding unhealthy |
| E | `FORWARD -i tailscale0 ACCEPT` before `ts-forward` | Skips MARK `0x40000` → no MASQUERADE → 100.x source on `tun0` → blackhole |
| F | Pi-hole / DNS not `<tailscale-ip>` on client | `.lan` never resolves; Safari looks “offline” |

**Never put `100.64.0.0/10` in `VPN_FIREWALL_OUTBOUND_SUBNETS`.** Mesh/exit control plane needs a **narrow LAN OUTPUT exception** (UDP + TCP 80/443 on the LAN NIC) — Proton’s tunnel breaks STUN. Exit *payload* still MASQUERADEs out `tun0`.

**Tradeoff (honest):** Those LAN UDP/HTTP(S) accepts weaken kill-switch for processes that bind the LAN IP (table 200). General host traffic still defaults via `tun0`. If mesh + Proton still fight after `fix-gluetun-tailscale.sh`, prioritize exit-node internet: `./lifeforge.sh stop-provider-vpn`, keep Pi-hole DNS, re-add Proton later.

**Current ops default when nested VPN is unreliable:** leave **Proton/Gluetun OFF**. Exit-node clients then egress via ISP (`213.55.241.x` class). Re-enable later only after exit works:

```bash
./lifeforge.sh start-provider-vpn
bash scripts/fix-gluetun-tailscale.sh
./lifeforge.sh verify-vpn-egress
# Expect host curl IP == Gluetun public IP; tailscale netcheck → UDP: true
# If clients go dark again: ./lifeforge.sh stop-provider-vpn  and stay on ISP egress
```

**Recover host kill-switch brick (prefer the script):**

```bash
./lifeforge.sh stop-provider-vpn
# Sets filter policies ACCEPT and re-hooks ts-input/ts-forward/ts-postrouting.
# Do NOT iptables -F INPUT/OUTPUT — that wipes Tailscale hooks → node shows "offline".
```

If `tailscale status` still shows this host **offline** / “hasn't received a network map”:

```bash
sudo systemctl restart tailscaled
# wait ~5s; expect: offers exit node (not offline); UDP: true
```

**Recover exit-node path while keeping VPN up:**

```bash
bash scripts/fix-gluetun-tailscale.sh
# Expect: CGNAT→tailscale0; internet→tun0; TS mesh via LAN UDP/443; fwd4=1 fwd6=1
ip route get 100.64.0.1    # must show tailscale0
ip route get 1.1.1.1       # must show tun0
tailscale netcheck         # UDP: true (not false)
sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding   # both 1
dig +short @<tailscale-ip> lf.lan life.lan forge.lan        # only <tailscale-ip>
```

`start-provider-vpn` and `vpn_rotator` (after Gluetun restart) run this fix automatically. Sysctl drop-in: `/etc/sysctl.d/99-lifeforge-tailscale-forward.conf`.

## Pi-hole DNS

- Upstream: DNS4EU only (`86.54.11.13`) — do not add Google / Cloudflare / Quad9
- Canonical A records: `lf.lan` + `*.lf.lan` → **Tailscale IP only** (`<tailscale-ip>`)
  - Do **not** dual-publish LAN `192.168.x` for `lf.lan`: Pi-hole is Docker-bridged, so dnsmasq `localise-queries` cannot split answers; exit-node / cellular clients then prefer unreachable LAN and fail.
  - On-LAN without Tailscale: use `https://<lan-ip>/` or `https://oweb.<lan-ip>/` (IP-literal hosts still published).
- Alias CNAMEs: `life.lan` / `lifeforge.lan` / `forge.lan` / `tu.lan` → `lf.lan`; `oweb.life.lan` → `oweb.lf.lan`, etc.
- `./lifeforge.sh sync-dns` after IP / alias changes (`DOMAIN=lf.lan` / `DOMAIN_ALIASES` in `.env`)
- Listening mode `ALL` so Tailscale CGNAT clients can query; `misc.etc_dnsmasq_d=true` loads `pihole/01-custom.conf`
- Nginx landing allowlist should include `allow 100.64.0.0/10;` so any Tailscale / exit-node client can open `https://lf.lan` (not only previously enrolled peers)

## Verify

```bash
docker compose --profile provider-vpn ps gluetun vpn_rotator
./lifeforge.sh verify-vpn-egress
curl -sS http://127.0.0.1:8000/v1/publicip/ip
curl -sS https://ifconfig.me; echo
dig +short @<tailscale-ip> lf.lan          # expect ONLY <tailscale-ip>
dig +short @<tailscale-ip> life.lan
dig +short @<tailscale-ip> forge.lan
dig +short @<tailscale-ip> oweb.lf.lan     # expect ONLY <tailscale-ip>
dig +short @<tailscale-ip> oweb.life.lan
curl -sk -o /dev/null -w '%{http_code}\n' -H 'Host: lf.lan' https://127.0.0.1/
curl -sk -o /dev/null -w '%{http_code}\n' -H 'Host: lf.lan' https://<tailscale-ip>/   # expect 200 (CGNAT allowlisted)
curl -sk -o /dev/null -w '%{http_code}\n' -H 'Host: oweb.lf.lan' https://127.0.0.1/
curl -sk https://127.0.0.1/status/dns -H 'Host: lf.lan'
bash scripts/fix-gluetun-tailscale.sh
tailscale status   # offers exit node; ip_forward=1
```

## Ops notes

- Self-signed cert SANs include `lf.lan` / `*.lf.lan` + aliases — browsers warn until trusted.
- Leave `WIREGUARD_ENDPOINT_PORT` empty unless you also set `WIREGUARD_ENDPOINT_IP`.
- Dashboard **VPN & DNS** shows Pi-hole up plus **DNS: lf.lan / oweb.lf.lan / aliases** probes (also in `/status/full` → `dns` and `/status/dns`).
