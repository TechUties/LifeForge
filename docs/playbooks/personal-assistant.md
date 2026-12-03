# LifeForge Personal Assistant (v1)

Landing (`https://lf.lan`) becomes the default personal assistance shell: conversational agent window (Open WebUI), Today strip, VPN status, service tiles, and a live artifacts panel (tables/charts).

## 15-minute plug-and-play

```bash
# Prefer docker without sudo when your user is in the docker group
./lifeforge.sh generate-secrets   # once; fills POCKET_ID_ENCRYPTION_KEY
./lifeforge.sh start-personal-assistant
./lifeforge.sh whitelist-add <your-ip>   # if landing is locked
```

1. Open **https://auth.lf.lan/setup** — register once (passkey). That is your SSO identity (Pocket ID).
2. In Pocket ID → **OIDC Clients** → create **Open WebUI**  
   Callback: `https://oweb.lf.lan/oauth/oidc/callback`  
   Discovery: `https://auth.lf.lan/.well-known/openid-configuration`
3. Put values in `.env` (do not commit):

```bash
ENABLE_OAUTH_SIGNUP=true
OAUTH_CLIENT_ID=...
OAUTH_CLIENT_SECRET=...
OPENID_PROVIDER_URL=https://auth.lf.lan/.well-known/openid-configuration
OAUTH_PROVIDER_NAME=Pocket ID
WEBUI_URL=https://oweb.lf.lan
OPENID_REDIRECT_URI=https://oweb.lf.lan/oauth/oidc/callback
# Keep ENABLE_LOGIN_FORM=true until you confirm SSO works
```

4. Recreate chat: `docker compose up -d --force-recreate open-webui`
5. Open **https://lf.lan** — Assistant iframe + Artifacts; or full chat at **https://oweb.lf.lan**

### Optional: Vikunja under the same identity

1. Pocket ID client for Vikunja — callback `https://tasks.lf.lan/auth/openid/pocketid`
2. Set `VIKUNJA_OIDC_CLIENT_ID` / `VIKUNJA_OIDC_CLIENT_SECRET` in the environment (or export) and run:

```bash
./scripts/render-vikunja-openid.sh
# then in .env:
VIKUNJA_OIDC_ENABLED=true
docker compose --profile personal-os up -d --force-recreate vikunja
```

3. Keep a Vikunja API user/token in `.env` (`VIKUNJA_USERNAME`/`PASSWORD` or `VIKUNJA_TOKEN`) so MCP `tasks_*` tools and the Today strip keep working.

### ntfy

Already started with Personal OS. Phone: server `https://ntfy.lf.lan`, topic `tu-personal` (see `personal-os.md`).

## What is wired in v1

| Piece | Status |
|-------|--------|
| Landing assistant shell + artifacts | Yes |
| Pocket ID SSO IdP | Yes (`profile: personal-assistant`) |
| Open WebUI OIDC | Yes (env-gated) |
| Vikunja OIDC | Optional (config render) |
| MCP tools (tasks/notify/n8n/kb) | Existing mesh |
| n8n automations | Started; **Community has no OIDC** — local login |
| AFFiNE / MinIO OIDC | Documented only (Authentik-style claims later) |
| Workshop sandbox | `./lifeforge.sh workshop-up` — isolated, no host `docker.sock`; builds are HITL |

## Workshop (safe space)

```bash
./lifeforge.sh workshop-up
docker exec -it workshop_sandbox sh   # optional
./lifeforge.sh workshop-down
```

- Internal Docker network, no published ports, no privileged, no host socket.
- Agent may **propose** Dockerfiles under `/workspace/proposals`; **do not** auto-build from the LLM in v1.
- v2: gated apply + stronger runtime (gVisor) + egress allow-list.

## Honest gaps (not v1)

- n8n OIDC requires Enterprise — keep `N8N_USER`/`N8N_PASSWORD`.
- AFFiNE / MinIO SSO not automated here.
- Autonomous container build/run from the agent is **out of v1**.
- Hermes Agents runtime is not used; we extend Open WebUI + MCP + LangGraph.

## Logging

Helper `/assistant/artifacts` and MCP keep structured JSON logs (`ts`, `level`, `service`, `msg`, …). Secrets are never logged.

## Publish an app under lf.lan

`*.lf.lan` already points at this house. Publishing a name does not edit Pi-hole, and it does not use the Pi-hole admin account.

House → Connections → save the control token under Access, then **Publish an app**. One label, a high port, and an upstream on the docker network:

- Name: `myapp` (lowercase, `[a-z0-9-]`, 1–32 characters, no dots). Reserved labels such as `oweb`, `auth`, `n8n`, `pihole`, `api`, and `lf` are refused.
- Result: `https://myapp.lf.lan`. Nginx also accepts `myapp.<ip>` when the browser is already on an IP-style host. The name that resolves without a DNS edit is `myapp.lf.lan`.
- Port: 1024–65535. Ports below 1024 (including 22, 53, and 443) are refused.
- Upstream: a private address such as `172.20.0.1` (the host, as seen from Docker), `host.docker.internal` (published as `172.20.0.1`), or a container DNS name such as `minio`. Public addresses, `127.0.0.1`, and metadata hosts are refused. `127.0.0.1` inside nginx is nginx itself, not the app.

```bash
curl -sk -H "X-Control-Token: $CONTROL_TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"myapp","port":8080,"upstream":"172.20.0.1"}' \
  https://lf.lan/personal/publish

curl -sk -H "X-Control-Token: $CONTROL_TOKEN" https://lf.lan/personal/publish

curl -sk -H "X-Control-Token: $CONTROL_TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"myapp"}' \
  https://lf.lan/personal/publish/remove
```

The same control token as the other House actions is required, and `/personal/` stays on the existing allowlist. Helper writes `nginx/dynamic/published-apps.conf` and reloads nginx. A closed upstream comes back as a bad gateway, which still means the name is published.
