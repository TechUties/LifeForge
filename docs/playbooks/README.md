# LifeForge playbooks

Concise recipes for operators. Full command references remain in `README.md` and `./lifeforge.sh help`.

Quick anchors for links from the landing dashboard:

<a id="playbook-safe-update"></a>

## Safe stack update

1. `./lifeforge.sh backup` (or ensure recent backups exist).
2. `./lifeforge.sh update-check` then `./lifeforge.sh update` for the supported full-stack flow.
3. `./scripts/smoke-test.sh --live` after tier 1 is healthy (HTTPS via nginx).

<a id="playbook-recovery"></a>

## Recovery after a bad change

1. `./lifeforge.sh update-rollback` if an update snapshot exists; otherwise restore from `backups/` per README.
2. `./lifeforge.sh diagnose` for compose and endpoint visibility.
3. `./scripts/check-config.sh --strict` once `.env` and TLS paths are restored.

<a id="playbook-pihole-tailscale"></a>

## Pi-hole on LAN plus Tailscale

1. Set `PIHOLE_DNS_BIND_ADDR=0.0.0.0` in `.env` when DNS must answer on tailnet and LAN (see comments in `env.example`).
2. `./lifeforge.sh sync-dns` after `HOST_IP` / `TAILSCALE_IP` / `DNS_RECORD_IP` are correct.
3. `./lifeforge.sh dns-clients` for client/router hints.

<a id="playbook-mcp-smoke"></a>

## MCP and automation smoke

1. Ensure tier 1 is up and optional Tier-2 MCP images are built if you use them.
2. `./lifeforge.sh chain-smoke` exercises Open WebUI → MCP → n8n where configured.
3. `./scripts/helper-contract-check.sh` when `helper_index` is running validates helper JSON and unauthenticated control **401** behavior.

<a id="playbook-personal-os"></a>

## Personal OS (tasks + notify)

1. See [personal-os.md](./personal-os.md) — start profile `personal-os`, register Vikunja, subscribe ntfy on your phone.
2. Connector catalog: `docs/connectors/catalog.v0.yaml`.
3. Optional ingress: [telegram-or-mail-to-task.md](./telegram-or-mail-to-task.md); Craft notes MCP: [craft-mcp.md](./craft-mcp.md).

<a id="playbook-personal-assistant"></a>

## Personal assistant (SSO + landing shell)

1. See [personal-assistant.md](./personal-assistant.md) — `./lifeforge.sh start-personal-assistant`, Pocket ID at `auth.lf.lan`, wire OWeb (and optional Vikunja) OIDC, landing chat + artifacts.
2. Workshop sandbox: `./lifeforge.sh workshop-up` (HITL builds; no host docker.sock).

<a id="playbook-public-community-documents"></a>

## Public Community Documents

Shareable notes for this house live in [docs/public-community-documents](../public-community-documents/README.md). The house sync copies that shelf to MinIO at `kb-public/general-knowledge/public-community-documents/`.

- [Public Community Documents](https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/README.md)
- [Knowledge bases](https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/knowledge-bases/README.md)
- [Community skills](https://github.com/TechUties/LifeForge/blob/dev/docs/public-community-documents/skills/README.md)

<a id="playbook-exit-node"></a>

## Tailscale exit node + provider VPN (VPN + DNS)

1. See [lifeforge-exit-node.md](./lifeforge-exit-node.md) — Gluetun/Proton credentials in `.env`, `./lifeforge.sh start-provider-vpn`, advertise exit node, approve in admin console, Pi-hole DNS.
2. Path: Device → Tailscale → LifeForge → provider VPN → Internet (host-wide Gluetun). Encrypted + provider egress IP + filtered DNS — not Tor anonymity.

<a id="playbook-exit-node"></a>

## Tailscale exit node + provider VPN

1. [lifeforge-exit-node.md](./lifeforge-exit-node.md) — Gluetun/Proton + Tailscale exit node + Pi-hole DNS + kill-switch.
2. `.env`: `VPN_*` / `WIREGUARD_*` (never commit). Then `./lifeforge.sh start-provider-vpn` and `./lifeforge.sh enable-exit-node`.

<!-- >>> lar:S0 -->
- Lar bus: `lar_core` is 172.20.0.40 and `lar_bus` is 172.20.0.41. `personal-assistant/lar/services.yaml` is deny-all until the owner adds bindings (L-GATE).
<!-- <<< lar:S0 -->
<!-- >>> lar:S1 -->
- [Lar tailnet bridge](./lar-tailnet-bridge.md) — tagged Serve nodes for Open WebUI and LiteLLM `/v1/` (profile `tailnet`). Auth keys, the tailnet policy, and the Taildrive shares are an owner step.
- Provider API keys and per-surface LiteLLM virtual keys are an owner step. `./lifeforge.sh keys-rotate` prints the allowlists and does not mint keys.
- Coding agents (profile `agent-runners`) are owner-initiated. An edit run is a proposal and does not start the CLI.
- Edge hardening: `./lifeforge.sh firewall-docker` prints DOCKER-USER rules and does not apply them. The bare LiteLLM `*` route is gone.
<!-- <<< lar:S1 -->
<!-- >>> lar:S2 -->
<!-- <<< lar:S2 -->
<!-- >>> lar:S3 -->
<!-- <<< lar:S3 -->
<!-- >>> lar:S4 -->
- S4.3: edits teach through a confirmed proposal. Identity links, the voice profile, and per-relationship personas do not commit on their own. `personal-assistant/lar/character.yaml` is owner-edited.
<!-- <<< lar:S4 -->
<!-- >>> lar:S5 -->
- S5.1: the scheduler ticks inside lar_core. Confirm a trigger with an edge token before its commits leave proposal state. Quiet hours default to 22:00–07:00 Europe/Zurich. The cloud envelope is EUR 30; subscription pools stay count-only until the owner enters a limit. Set `LAR_NTFY_TOPIC` for push.
<!-- <<< lar:S5 -->
<!-- >>> lar:S6 -->
<!-- <<< lar:S6 -->
<!-- >>> lar:S7 -->
<!-- <<< lar:S7 -->
<!-- >>> lar:S8 -->
<!-- <<< lar:S8 -->
<!-- >>> lar:S9 -->
- [Lar floor](./lar-floor.md) — digest lock, air-gapped recovery, the Pi-hole DNS watch, and sessionwatch. Installing units, enabling Pi-hole query logging, and shipping the lar_ident log are owner steps.
<!-- <<< lar:S9 -->
<!-- >>> lar:S10 -->
<!-- <<< lar:S10 -->
<!-- >>> lar:S11 -->
<!-- <<< lar:S11 -->
<!-- >>> lar:S12 -->
<!-- <<< lar:S12 -->
<!-- >>> lar:S13 -->
- S13.3 accountable witness. The lar-witness user and witness key generation stay a parked owner step.
<!-- <<< lar:S13 -->
