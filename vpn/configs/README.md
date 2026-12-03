# WireGuard config pool (gitignored secrets)

Upload Proton/generic WireGuard `.conf` files here (or via landing **VPN & DNS**).

| Path | Purpose |
|------|---------|
| `pool/*.conf` | Stored configs (PrivateKey never shown in UI/logs) |
| `active/` | Symlink/copy of the currently selected conf |
| `state.json` | Active/primary, failover times, cooldown (no keys) |
| `gluetun.env` | Derived Gluetun env (secrets; chmod 600; never commit) |

**Preferred:** upload via dashboard (CONTROL_TOKEN). Inline `WIREGUARD_*` in `.env` is fallback only — uploaded conf supersedes.

Rotation policy: on sustained tunnel failure, failover to the next pool entry; after cooldown, retry the primary. See `docs/playbooks/lifeforge-exit-node.md`.
