# AGENTS.md

## Cursor Cloud specific instructions

### Overview

LifeForge is a Docker Compose-based private AI platform. There is no application source code to compile; all services run as pre-built Docker containers orchestrated by `docker-compose.yml`. The two custom Python components are:

- `helper/uploader.py` — Flask helper API for the landing page dashboard (runs inside `python:3-alpine` container)
- `tika-minio-processor/` — Python document processing service (built from its own `Dockerfile`)

### Starting services

- **Tier 1 (always-on core):** `sudo docker compose up -d postgres redis qdrant tika minio tika_minio_processor open-webui pihole nginx helper_index`
- **Tier 2 (on-demand):** start individually, e.g. `sudo docker compose up -d ollama`
- The main control script `./lifeforge.sh start` automates Tier 1 startup plus SSL cert generation and `.env` creation, but requires Docker socket access and may invoke host-level operations (cron, rclone) that are unnecessary in a cloud agent context.

### Prerequisites for services to start

1. `.env` must exist (copy from `env.example`, then generate secrets with `./lifeforge.sh generate-secrets` or manually).
2. SSL certificates must exist at `ssl/nginx.crt` and `ssl/nginx.key` (generate with `openssl` — see `generate_ssl_certificates()` in `lifeforge.sh`).
3. `nginx/dynamic/control_allowlist.conf` must exist (Nginx will fail to start without it). A minimal valid file: `allow 127.0.0.1;\ndeny all;`.

### Docker-in-Docker gotchas (cloud agent environment)

- Docker daemon needs `fuse-overlayfs` storage driver and `iptables-legacy`.
- Use `sudo docker compose ...` (the ubuntu user may not be in the docker group by default).
- Port 53 must be free for Pi-hole; port 80/443 for Nginx.
- Open WebUI takes ~60-120s to become healthy on first boot (pip installs, DB migrations).

### Linting

- **Bash scripts:** `bash -n <script>` for syntax; no shellcheck config in repo.
- **Python:** `python3 -m py_compile <file>` for syntax validation.
- **Docker Compose:** `sudo docker compose config --quiet` to validate `docker-compose.yml`.

### Testing

No automated test suite exists. Validation is done by:
1. Checking container health: `sudo docker compose ps`
2. Hitting API endpoints: `curl -sk https://127.0.0.1/status/full -H "Host: tu.local"`
3. Individual status endpoints: `/status/oweb`, `/status/pihole`, `/status/ollama`, `/status/minio`, etc.
4. Static checks in CI / locally: `./scripts/smoke-test.sh`, `python3 scripts/validate_status_full_contract.py` (canonical `/status/full` shape), `./scripts/helper-contract-check.sh` when helper is up.

### Key files

- `docker-compose.yml` — service definitions
- `env.example` — environment variable template
- `lifeforge.sh` — main control script (see `README.md` for all commands)
- `tu-vm.sh` — compatibility wrapper that forwards to `lifeforge.sh`

Legacy internal names stay so existing installs keep their data: Docker volumes `tu-vm_*`, `TU_VM_*` environment variables, `tu-vm.log`, `/tmp/tu-vm-*` status files, and the default DNS suffix `tu.lan`. The checkout path on this host is `/home/srv/tu-vm`.
- `nginx/conf.d/default.conf` — Nginx virtual host config
- `nginx/html/index.html` — landing page dashboard
- `helper/uploader.py` — Flask helper API
