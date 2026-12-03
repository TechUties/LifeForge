# Provider VPN configs (local only)

**Preferred:** upload WireGuard `.conf` files via the landing page **VPN & DNS** (stored under `vpn/configs/pool/`). Private keys never appear in the browser or logs.

Legacy fallback: paste values into `.env` (`WIREGUARD_PRIVATE_KEY`, …). **Uploaded conf supersedes** inline `.env` keys when present.

**Do not commit secrets.** This tree is gitignored except README / `.gitkeep` / `configs/README.md`.

## ProtonVPN WireGuard (upload)

1. Sign in at [account.proton.me](https://account.proton.me) → **VPN** → **Downloads** → **WireGuard**.
2. Create 2–3 configs (different regions) and download the `.conf` files.
3. On the dashboard: paste `CONTROL_TOKEN` → **Upload** each file → **Set active** on the primary.
4. `./lifeforge.sh start-provider-vpn` (uses `vpn/configs/gluetun.env` derived from the active conf).
5. Optional: keep the `vpn-rotator` profile service running for automatic failover.

## Manual drop-in

```bash
cp ~/Downloads/proton-ch.conf vpn/configs/pool/
python3 scripts/vpn_conf_lib.py activate proton-ch.conf
./lifeforge.sh start-provider-vpn
```

## OpenVPN

Set `VPN_TYPE=openvpn`, `VPN_USER` / `VPN_PASSWORD` to Proton **OpenVPN/IKEv2** credentials (not your account email). Conf-file upload is WireGuard-only.

## Rotation

See `vpn/configs/README.md` and `docs/playbooks/lifeforge-exit-node.md` — failover to next pool entry; retry primary after cooldown.
