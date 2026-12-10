# AGENTS.md

## Cursor Cloud specific instructions

### Overview

LifeForge is a Docker Compose-based private AI platform. There is no application source code to compile; all services run as pre-built Docker containers orchestrated by `docker-compose.yml`. The two custom Python components are:

- `helper/uploader.py` — Flask helper API for the landing page dashboard (runs inside `python:3-alpine` container)
- `tika-minio-processor/` — Python document processing service (built from its own `Dockerfile`)

### Starting services

- **Tier 1 (always-on core):** `sudo docker compose up -d postgres redis qdrant tika minio tika_minio_processor open-webui pihole nginx helper_index langgraph_supervisor mcp_gateway litellm`
- **Tier 2 (on-demand):** start individually, e.g. `sudo docker compose up -d ollama` (Ollama uses Compose profile `ollama` + CPU-only; bare `compose up -d` does not start it)
- **Provider VPN (on-demand profile `provider-vpn`):** Gluetun host-network egress for Tailscale exit-node traffic (`./lifeforge.sh start-provider-vpn`). Needs Proton/WireGuard placeholders in `.env` — see `docs/playbooks/lifeforge-exit-node.md`. Do not break Pi-hole DNS4EU.
- The main control script `./lifeforge.sh start` automates Tier 1 startup plus SSL cert generation and `.env` creation, but requires Docker socket access and may invoke host-level operations (cron, rclone) that are unnecessary in a cloud agent context.

### Prerequisites for services to start

1. `.env` must exist (copy from `env.example`, then generate secrets with `./lifeforge.sh generate-secrets` or manually).
2. SSL certificates must exist at `ssl/nginx.crt` and `ssl/nginx.key` (generate with `openssl` — see `generate_ssl_certificates()` in `lifeforge.sh`).
3. `nginx/dynamic/control_allowlist.conf` must exist (Nginx will fail to start without it). A minimal valid file: `allow 127.0.0.1;\ndeny all;`. Landing `/`, `/status/*`, `/control/*`, and the service UIs (including port 8443) are gated by this file; non-allowlisted clients get `denied.html`. `/whitelist*` is not IP-gated. `/whitelist/auto` still requires `X-Control-Token` to match `CONTROL_TOKEN`; an empty allowlist does not enroll the caller. First IP: `./lifeforge.sh whitelist-add <ip>`.

### Docker-in-Docker gotchas (cloud agent environment)

- Docker daemon needs `fuse-overlayfs` storage driver and `iptables-legacy`.
- Use `sudo docker compose ...` (the ubuntu user may not be in the docker group by default).
- Port 53 must be free for Pi-hole; port 80/443 for Nginx.
- Open WebUI takes ~60-120s to become healthy on first boot (pip installs, DB migrations).

### Container DNS

- Compose `dns:` lists **only** Pi-hole (`172.20.0.16`) for stack services. Docker always injects `127.0.0.11` for service discovery — do **not** put `127.0.0.11` in `dns:` or Pi-hole `server=` lines (self-forward / `Temporary failure in name resolution`).
- Pi-hole FTL upstream is DNS4EU only: `86.54.11.13` (Protective + Ad Blocking). Do not add Google / Cloudflare / Quad9.

### Linting

- **Bash scripts:** `bash -n <script>` for syntax; no shellcheck config in repo.
- **Python:** `python3 -m py_compile <file>` for syntax validation.
- **Docker Compose:** `sudo docker compose config --quiet` to validate `docker-compose.yml`.

### Testing

No automated test suite exists. Validation is done by:
1. Checking container health: `sudo docker compose ps`
2. Hitting API endpoints: `curl -sk https://127.0.0.1/status/full -H "Host: lf.lan"`
3. Individual status endpoints: `/status/oweb`, `/status/pihole`, `/status/dns`, `/status/ollama`, `/status/minio`, etc.
4. Static checks in CI / locally: `./scripts/smoke-test.sh`, `python3 scripts/validate_status_full_contract.py` (canonical `/status/full` shape), `./scripts/helper-contract-check.sh` when helper is up.

### Key files

- `docker-compose.yml` — service definitions
- `env.example` — environment variable template
- `lifeforge.sh` — main control script (see `README.md` for all commands)
- `nginx/conf.d/default.conf` — Nginx virtual host config
- `nginx/html/index.html` — landing page dashboard
- `helper/uploader.py` — Flask helper API
- `tu-vm.sh` — compatibility wrapper that forwards to `lifeforge.sh`

Legacy internal names stay so existing installs keep their data: Docker volumes `tu-vm_*`, `TU_VM_*` environment variables, `tu-vm.log`, `/tmp/tu-vm-*` status files, and the DNS suffix `tu.lan` (alias of `lf.lan`). The checkout path on this host is `/home/srv/tu-vm`.

### Shared general knowledge

Canonical store: MinIO bucket **`kb-public`**, prefix **`general-knowledge/`** (private twin: `kb-private`).

| Consumer | How |
|----------|-----|
| Open WebUI chats (tools) | MCP Gateway `kb_*` tools (`kb_list_objects`, `kb_search`, …) against `kb-public` |
| Open WebUI chats (RAG) | Attach Knowledge collection in UI; sync also mirrors `general-knowledge/` into the uploads volume |
| n8n flows | S3/MinIO node → `http://minio:9000` bucket `kb-public`, or HTTP to MCP/`kb_search`, or files under MCP FS `/shared/general-knowledge/` |
| Tika processor | Watches `kb-public` (plus `tika-pipe`, `n8n-workflows`) and writes sibling `.txt` extracts |

Upload docs to `kb-public/general-knowledge/` (console `https://minio.lf.lan`, mc, or `kb_put_object`). Run `./scripts/sync-openwebui-minio.sh` (or cron) to refresh oweb + `mcp_shared`. Index with `kb_index_document` for tool search. Embeddings use Open WebUI’s local sentence-transformers model into Qdrant — Ollama is not required for RAG ingest.

Canonical product domain is **`lf.lan`** (aliases `life.lan` / `lifeforge.lan` / `forge.lan` / `tu.lan` are CNAMEs). Tailscale / exit-node clients must use Pi-hole at this host's Tailscale IP for DNS.

Use Compose **service** DNS (`minio`, `tika`, `qdrant`) from containers — not `ai_*` container names (boto3 rejects underscores; Pi-hole can NXDOMAIN missing aliases).
