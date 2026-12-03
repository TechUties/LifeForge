# LifeForge Personal OS MVP

Tasks (Vikunja) + phone notifications (ntfy), wired into MCP and the landing **Today** strip.

## Start

```bash
# Prefer docker without sudo when your user is in the docker group
# Vikunja uses the shared Postgres DB name VIKUNJA_DB_NAME (default: vikunja)
./lifeforge.sh start-service vikunja   # creates DB if needed, enables personal-os profile
./lifeforge.sh start-service ntfy
# or
docker exec postgres psql -U ai_admin -d postgres -c "CREATE DATABASE vikunja;"  # once
docker compose --profile personal-os up -d vikunja ntfy
```

Reload nginx after first pull of conf changes: `docker compose exec nginx nginx -s reload` (or restart nginx).

## First-time setup

1. Open **https://tasks.tu.lan/** and register the first user.
2. Put that username/password in `.env` as `VIKUNJA_USERNAME` / `VIKUNJA_PASSWORD` (or a Vikunja API token as `VIKUNJA_TOKEN`).
3. Ensure `NTFY_PASSWORD` is set (`./lifeforge.sh generate-secrets` fills placeholders). MCP/helper publish with Basic auth (`NTFY_USER`/`NTFY_PASSWORD`). Optional: copy a generated token from `docker exec ntfy cat /var/lib/ntfy/tu-os.token` into `NTFY_TOKEN` for the phone app.
4. Recreate helper + mcp so they pick up env:  
   `docker compose up -d --force-recreate helper_index mcp_gateway`
5. Phone: install the [ntfy](https://ntfy.sh/) app → add server `https://ntfy.tu.lan` → login as `NTFY_USER` / `NTFY_PASSWORD` (or paste access token) → subscribe to `tu-personal`.

## Use the simple UI

On the landing page (**Today**):

- See due/overdue count (when Vikunja credentials are configured).
- **Open tasks** / **Open chat**.
- **Send test notification** (needs saved `CONTROL_TOKEN` on the landing page).

Ops cards stay below; Today stays minimal.

## MCP tools (Open WebUI)

With `MCP_ALLOWED_SERVERS` including `tasks,notify`:

| Tool | Purpose |
|------|---------|
| `tasks_list` / `tasks_due` | List / due tasks |
| `tasks_create` / `tasks_complete` | Create / complete (`confirm=true`) |
| `tasks_delete` | Delete (`confirm=true`, LangGraph when enabled) |
| `notify_publish` | Push to default topic; non-default needs `confirm=true` + supervisor |
| `notify_status` | Health + default topic |

## Logging

Structured JSON on stdout for helper + mcp-gateway (`LOG_LEVEL`). Fields: `ts`, `level`, `service`, `msg`, `request_id`, `tool`, `outcome`, `latency_ms`. Secrets (tokens, passwords, Authorization) are never logged.
