# Lar tailnet bridge

Tagged Tailscale Serve nodes for Open WebUI and the Lar edge. The host `tailscaled` exit node, Pi-hole, Gluetun and UFW stay as they are. Nothing in this playbook installs an auth key, changes host `tailscaled`, applies a tailnet ACL, or shares a Taildrive directory. Those are owner steps.

Human gates:

- Item 1: the owner applies `tailscale/policy.example.hujson` in the admin console. The exposure guard is the CI check. Funnel stays off.
- Item 3: `lar-local` and `lar-default` change only by a reviewed config edit. `lar-local` has no cloud fallback.

## Prerequisites

- MagicDNS and HTTPS certificates enabled on the tailnet.
- Tag `tag:lf-edge` owned by `group:lar-owner` (see the example policy).
- Two tagged, single-use, pre-approved auth keys in `.env` (mode 600), never committed:
  - `TS_LAR_AUTHKEY` for node `lar`
  - `TS_LAR_APP_AUTHKEY` for node `lar-app`
- `LAR_OWUI_LITELLM_KEY`: a LiteLLM virtual key with `key_alias` `owui` and models `lar-*` only.
- `LAR_IDENTITY_LITELLM_KEY`: the `svc:litellm` Ed25519 seed. `LAR_LITELLM_NS`: the namespace bound to that service. There is no default namespace.
- Before reloading nginx, create `nginx/dynamic/lar_edge_key.conf` (gitignored) so `$lar_edge_key` exists:

```nginx
map $remote_addr $lar_edge_key {
    default "";
}
```

Put the real edge credential in that file on the host. Do not commit it.

## Bring-up

`./lifeforge.sh` already sources `scripts/lar-compose-env.sh`, so the `lar_edge` network in `compose/lar/s1.yml` is included. A bare `docker compose` in the checkout needs that same source until `COMPOSE_FILE` is written into `.env`.

```bash
# from the LifeForge checkout, after the keys are in .env
./lifeforge.sh start-service ts_lar
./lifeforge.sh start-service ts_lar_app
```

Both services are on Compose profile `tailnet`. They use userspace networking, publish no host ports, and do not enable Funnel. `ts_lar` proxies `/` to Open WebUI, `/v1/` is not on that port; LiteLLM `/v1/` is on Serve port 8443. `/lar/` and `/d/` go to nginx on the internal `lar_edge` network (`172.29.0.2:8088`). `ts_lar_app` proxies only `/` to that same listener.

Open WebUI talks to LiteLLM (`http://litellm:4000/v1`) with `ENABLE_OLLAMA_API=false`. It has no direct Ollama URL.

## Smoke key

Mint a short-lived key that can call only `lar-local` and `lar-default`. This needs the running LiteLLM container and the master key already in its environment. Do not commit the printed key.

```bash
# shellcheck disable=SC1091
source scripts/lar-compose-env.sh
docker compose exec -T litellm python3 - <<'PY'
import json, os, urllib.request
req = urllib.request.Request("http://127.0.0.1:4000/key/generate", method="POST",
    headers={"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"], "Content-Type": "application/json"},
    data=json.dumps({"key_alias": "lar-tailnet-smoke", "models": ["lar-local", "lar-default"], "duration": "7d"}).encode())
print(json.load(urllib.request.urlopen(req))["key"])
PY
```

The `owui` key uses the same call with `"key_alias": "owui"` and `"models": ["lar-*"]` (or the explicit `lar-local`, `lar-default`, `lar-fast` list the proxy accepts).

## Verification

Static (no tailnet):

```bash
./scripts/check-tailnet-exposure.sh
./scripts/lar-nginx-test.sh
```

Live, after the nodes are up (post-run, L-S1.1 / L-TS):

```bash
BASE_URL=https://lar.<tailnet>.ts.net:8443 KEY=sk-... ./scripts/lar-route-check.sh
```

On a tailnet device, `https://lar.<tailnet>.ts.net/` should show the Open WebUI login. `tailscale serve status` on the node should list 443 and 8443 and no Funnel. The node should carry `tag:lf-edge`.

`scripts/check-tailnet-exposure.sh` also checks Taildrive. The committed share file must be exactly `lar-inbox` (`/srv/lar/inbox`, rw) and `lar-outbox` (`/srv/lar/outbox`, ro), with `apply` set to `never`. The repo checkout, `.env`, `ssl/`, `vpn/`, and `volumes` stay on the deny list.

## Taildrive (S1.4)

The shares live on the host `tailscaled` (node `lf-host`), not on `ts_lar` or `ts_lar_app`. `tailscale/drive/shares.json` records them and does not mount them. `tailscale/policy.example.hujson` grants `lar-inbox` as rw and `lar-outbox` as ro to `group:lar-owner` on `lf-host` only.

A writable share without `human_gate: required`, or any share with `apply` other than `never`, fails the exposure guard. Do not add a compose volume, a `DRIVE` env var, or a `tailscale drive share` command. Creating the directories, sharing them, and applying the ACL are owner steps (L-S1.4).

## Edge hardening (S1.5)

`./lifeforge.sh firewall-docker` prints the `DOCKER-USER` / `LF-EDGE` rules and classifies two packets. It does not call iptables. Applying the rules is an owner step (U-EDGE-1).

The rules jump to `LF-EDGE` only for TCP that conntrack marks `DNAT` on original destination ports 80, 443, and 8443. Loopback and the LAN CIDR return. `tailscale0` returns unless `LF_TAILNET_POLICY=DROP`. Anything else in that chain is dropped. A container's path to the internet is SNAT, so it does not enter `LF-EDGE`. The lines do not insert `-i tailscale0 -j ACCEPT` on `DOCKER-USER` and do not remove the `tun0` to `tailscale0` accepts that `scripts/fix-gluetun-tailscale.sh` keeps.

Nginx stays published on `0.0.0.0` for ports 80, 443, and 8443. The exit-node playbook's DNS-free fallback is `https://<tailscale-ip>/` and `https://<tailscale-ip>:8443/`. Binding only `${HOST_IP}` and `127.0.0.1` would drop that path. `LF-EDGE` is the gate while those listeners stay up.

`helper_index` chat uses `lar-fast`. The LiteLLM config has no bare `*` route. Callers that want an OpenAI model name it as `openai/...`, which is the last entry. A typo does not match. The helper virtual key is still an owner mint (`LAR_HELPER_LITELLM_KEY`, allowlist `lar-fast` only). The master key stays until that mint.

## Rollback

```bash
# shellcheck disable=SC1091
source scripts/lar-compose-env.sh
docker compose --profile tailnet rm -sf ts_lar ts_lar_app
```

Then remove the `lar` and `lar-app` nodes in the admin console and revert the Serve config if you changed it. The host exit node is a different Tailscale node and is not removed by this.

## Live checks deferred

These need a real tailnet, real keys, or the running stack. They are not part of the static slice:

- Node `lar` shows `tag:lf-edge`; Serve status lists 443 and 8443 and no Funnel.
- A tailnet laptop loads the Open WebUI login at `https://lar.<tailnet>.ts.net/`.
- `lar-route-check.sh` against the live node: `lar-local` and `lar-default` answer from Ollama; with Ollama stopped, `lar-local` fails and `lar-default` answers via `lar-fast`.
- The smoke key cannot call `gpt-4o`. `/key/list` and `/ui` are not 200 on the tailnet listener.
- `ollama.lf.lan` from a client that is not on the control allowlist gets the denied page.
- Exit node, the lf.lan dashboard and Pi-hole DNS are unchanged.
- Open WebUI's admin connections show LiteLLM and no direct Ollama base URL.
- L-S1.4. After the owner applies `tailscale/policy.example.hujson` in the admin console, on the host (not in CI, and not from `ts_lar`):

  ```bash
  sudo install -d -m 0750 /srv/lar/inbox /srv/lar/outbox
  sudo tailscale drive share lar-inbox /srv/lar/inbox
  sudo tailscale drive share lar-outbox /srv/lar/outbox
  tailscale drive list
  ```

  Expected: the list is only `lar-inbox` and `lar-outbox`. From an owner device, a write to `lar-inbox` succeeds and a write to `lar-outbox` is refused. `/home/srv/tu-vm`, `.env`, `ssl/`, `vpn/`, and Docker volume paths are absent. Undo with `sudo tailscale drive unshare lar-inbox` and `sudo tailscale drive unshare lar-outbox`, then remove the drive grant from the tailnet policy.
