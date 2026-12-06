# Lar egress rules

The proxy and the policy ship with the stack. Installing the host firewall rules does not. That install is a console step for the owner. An agent does not apply it, and this slice does not change Gluetun, Pi-hole, or the host firewall.

Pi-hole's upstream stays `86.54.11.13`. Do not add another resolver.

Live check with Gluetun stopped (L-S8.5) stays parked until the owner runs it on the host. A down probe in fixtures holds scheduled cloud work and raises a card. It is not a completion failure when the live tunnel is down.

## What the owner installs

`scripts/lar-egress-rules.sh --print` prints `DOCKER-USER` rules from the compose IP map. Forwarded traffic from each egress-subject address to anything outside `172.20.0.0/16` is dropped. Only `lar_egress` (`172.20.0.42`) may leave. The fetcher rules also keep established replies and the proxy port, then drop other bridge destinations.

Review the printed rules, then install them at the console. Do not run them from an agent session.

```bash
AFFINE_DB_PASSWORD=dummy ./scripts/lar-egress-rules.sh --print
# Owner, at the console, after reading the lines:
# iptables-restore or iptables -C / -A into DOCKER-USER
```

`lar_core` (172.20.0.40) and `mcp_gateway` (172.20.0.26) stay off `lar_egress_net`. The egress gap stays open: those two are not joined to the proxy network by this step.

## Owner gate

`personal-assistant/lar/network_policy.yaml`, including the `push_service` hosts, changes only by pull request. A provider that answers 403, 451, or a captcha, or that fails to connect, and only when that happens on the VPN path, raises `lar.net.provider.unprotected` and a card. The card offers three choices and applies none of them:

- a config pull-request draft to switch the alias (`litellm/config.yaml` is not edited in place)
- a logged, revocable allow-direct exception
- `lar-local`

Scheduled cloud work is queued with a card while the Gluetun probe is down. An owner turn still runs. Load-shed `never_shed` is unchanged.
