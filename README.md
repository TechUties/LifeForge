<p align="center">
  <img src="assets/lifeforge-mark.png" width="128" height="128" alt="LifeForge" />
</p>

# LifeForge

LifeForge, by TechUties, is a personal system you run yourself. Lar, its assistant, can hold a conversation, keep a memory, and reach you.

Built by TechUties and its contributors, LifeForge turns a single machine into a professional-grade AI automation stack: private LLM chat, autonomous n8n workflow engineering, document intelligence, and secure service orchestration - all under your control.

The power of LifeForge is in how the parts work together: Open WebUI for operator-facing AI, MCP Gateway for controlled tool access, LangGraph Supervisor for guarded workflow writes, and n8n for production automation. You get fast iteration, strong guardrails, and a reproducible system that can be updated safely without losing your operational context.

### Key Features
- Local AI Operations   - Run chat, workflows, and documents on your own machine. LiteLLM is a core service and needs a provider key for cloud models.
- Complete Privacy      - All data stays on your machine with configurable access controls
- Document Intelligence - Process thousands of document formats with advanced OCR
- Workflow Automation   - Create and run complex AI pipelines with visual tools
- LLM-Driven Workflow Engineering - AI models build, debug, and maintain n8n workflows autonomously
- One-Command Control   - Manage your entire AI stack through a simple interface

### Data Protection
- Automated Backups
  - Pre-update safety backups
  - Compressed archives encrypted with OpenSSL AES-256-CBC (PBKDF2)
  - Key file at `.secrets/backup.key` (mode 600), not stored inside the archive
  - Retention follows `BACKUP_RETENTION_DAYS` (default 30)
- Recovery Options
  - Restore from an encrypted `.tar.gz.enc` archive (plain `.tar.gz` still restores)
  - Configuration and PostgreSQL dump from that archive
  - This is not point-in-time database recovery

### System Requirements
- Minimum: 4GB RAM, 20GB storage, Ubuntu Server 22.04+
- Recommended: 8GB+ RAM, 50GB+ SSD storage
- Supported OS: Ubuntu Server (LTS versions)
- Docker: Version 20.10 or higher
- Network: Local network access for secure operations

Perfect for developers and researchers who need a reliable, private environment for AI development without the complexity of manual setup or the risks of cloud services.

### Contributing & suggestions

Ideas and improvements are tracked on [GitHub Issues](https://github.com/TechUties/LifeForge/issues); see [CONTRIBUTING.md](CONTRIBUTING.md) for labels, releases, and a **post-push GitHub checklist** (Actions, templates, `SECURITY.md`, Dependabot). Historical suggestion drafts are no longer on the default branch; see [suggestions/README.md](suggestions/README.md). Report vulnerabilities per [SECURITY.md](SECURITY.md). Operator-focused recipes are under [docs/playbooks/](docs/playbooks/).

<img width="754" height="735" alt="LifeForge dashboard" src="https://github.com/user-attachments/assets/8129c82c-748b-40be-95f2-d719b597d993" />

The Dashboard

Model available through Open WebUI
nebulity.techuties.com/b2r8zn6/

## Architecture

```
                          ┌─────────────────────────────┐
                          │       Nginx (443/80)        │
                          │    Reverse Proxy + TLS      │
                          └──────┬──────┬──────┬───────┘
                                 │      │      │
              ┌──────────────────┘      │      └──────────────────┐
              ▼                         ▼                         ▼
     ┌────────────────┐      ┌────────────────┐      ┌────────────────┐
     │   Open WebUI   │      │      n8n       │      │    AFFiNE      │
     │  (Chat + RAG)  │      │  (Workflows)   │      │ (Collaboration)│
     └──────┬─────────┘      └──────┬─────────┘      └────────────────┘
            │                       │
            │   ┌───────────────────┘
            ▼   ▼
     ┌────────────────┐     ┌─────────────────────────┐
     │  MCP Gateway   │────▶│  LangGraph Supervisor   │
     │ (Tool Router)  │◀────│ (Write Verification)    │
     └──────┬─────────┘     └─────────────────────────┘
            │
     ┌──────┼──────┬──────────────┐
     ▼      ▼      ▼              ▼
  ┌──────┐┌─────┐┌──────┐ ┌───────────┐
  │ n8n  ││ KB  ││AFFiNE│ │  Qdrant   │
  │ API  ││MinIO││ API  │ │(Vectors)  │
  └──────┘└─────┘└──────┘ └───────────┘
                               ▲
     ┌─────────────┐           │
     │ PostgreSQL   │───────────┘
     │ (Primary DB) │
     └──────┬──────┘
            │
     ┌──────┴──────┐
     │    Redis     │
     │   (Cache)    │
     └─────────────┘
```

## Services

### Tier 1: Always Running (Core)

| Service | Container | Port (internal) | Purpose |
|---------|-----------|-----------------|---------|
| [PostgreSQL](https://www.postgresql.org/) | `postgres` | 5432 | Primary database for Open WebUI, n8n, and platform data |
| [Redis](https://redis.io/) | `redis` | 6379 | Cache layer for Open WebUI sessions and config |
| [Qdrant](https://qdrant.tech/documentation/) | `qdrant` | 6333 | Vector database for RAG embeddings |
| [Open WebUI](https://docs.openwebui.com/) | `openwebui` | 8080 | AI chat interface with RAG, model profiles, tool integration |
| [Apache Tika](https://tika.apache.org/) | `tika` | 9998 | Document processing with OCR support (Open WebUI content extraction) |
| [MinIO](https://min.io/docs/minio/linux/index.html) | `minio` | 9000, 9001 | S3-compatible object storage (uploads + document pipeline) |
| Tika-MinIO Processor | `tika_minio_processor` | — | Automated document extraction pipeline |
| [Nginx](https://nginx.org/) | `nginx` | 80, 443 | Reverse proxy, TLS termination, rate limiting |
| [Pi-hole](https://pi-hole.net/) | `pihole` | 53, 80 | DNS ad-blocking and network security |
| Helper API | `helper_index` | 9001 | Landing page, dashboard status, service controls (Flask; proxied only via Nginx) |
| [LiteLLM](https://docs.litellm.ai/) | `litellm` | 4000 | Central OpenAI-compatible LLM gateway: one provider key, per-consumer virtual keys, spend tracking |
| [MCP Gateway](#mcp-gateway) | `mcp_gateway` | 9002 | Tool layer (`kb_*`, n8n, AFFiNE) for Open WebUI, n8n and agents |
| [LangGraph Supervisor](#langgraph-supervisor) | `langgraph_supervisor` | 9010 | Execution verification required by the MCP gateway |

### Tier 2: On-Demand (Start via Dashboard)

| Service | Container | Port (internal) | Purpose |
|---------|-----------|-----------------|---------|
| [Ollama](https://ollama.com/) | `ollama` | 11434 | Local LLM inference engine |
| [Open Terminal](https://github.com/open-webui/open-terminal) | `open_terminal` | 8000 | Sandboxed shell / code execution for Open WebUI (API-key protected) |
| [n8n](https://docs.n8n.io/) | `n8n` | 5678 | Workflow automation with PostgreSQL backend |
| [AFFiNE](https://affine.pro/) | `affine` | 3010 | Collaborative knowledge workspace |
| [n8n-mcp](https://github.com/czlonkowski/n8n-mcp) | `n8n_mcp` | 3000 | Enriched n8n node/template intelligence sidecar (internal only) |
| [Browserless Chromium](https://github.com/browserless/browserless) | `browserless` | 3000 | Optional headless browser for Open WebUI web search when using Playwright |
| MCP tool images (`mcp-tools/*`) | `mcp_playwright`, `mcp_filesystem`, `mcp_fetch`, `mcp_memory` | (varies) | Optional [Model Context Protocol](https://modelcontextprotocol.io/) stdio servers for local tooling; start from the dashboard when needed |

### Service Dependencies

```
Open WebUI ──▶ PostgreSQL (users, chats, settings)
           ──▶ Redis (session cache, config)
           ──▶ Qdrant (RAG embeddings)
           ──▶ Ollama (local LLM inference)
           ──▶ Browserless (optional; Playwright web search when enabled)
           ──▶ MCP Gateway (tool calls via OpenAPI)

n8n ──▶ PostgreSQL (workflows, credentials, schema: n8n)

MCP Gateway ──▶ n8n API (workflow CRUD, executions)
            ──▶ n8n-mcp (extended node docs/templates/validation)
            ──▶ MinIO (knowledge base storage)
            ──▶ Tika (document extraction)
            ──▶ LangGraph Supervisor (write verification)

AFFiNE ──▶ affine_postgres (separate PG instance, pgvector)
       ──▶ affine_redis (dedicated Redis)
```

## MCP Gateway

The MCP Gateway (`mcp-gateway/`) is a FastAPI application that acts as a secure tool router between Open WebUI's LLMs and backend services (n8n, n8n-mcp, MinIO knowledge base, AFFiNE). It exposes an OpenAPI spec that Open WebUI consumes as tool definitions.

### Capabilities

- **Tool suite** exposed via OpenAPI (n8n workflow CRUD, executions, diagnostics, knowledge base, references)
- **n8n-mcp bridge tools** for template/node intelligence under the same gateway endpoint (`n8n_mcp_*`)
- **Auto-generated n8n node type definitions** (hundreds) with parameter schemas, credential requirements, and version info
- **Pre-flight validation** of workflow payloads before sending to n8n
- **Smart parameter filtering** by operation/mode to reduce context window usage
- **Built-in reference docs** for expressions, common pitfalls, workflow templates, and credential wiring
- **Webhook test execution** within the diagnose tool for end-to-end verification
- **Proof-of-execution** signing with HMAC for audit trails
- **Dead letter queue** for failed operations
- **Rate limiting** per tenant (requests/min, concurrency, daily writes)

### Key Tools

| Tool | Type | Purpose |
|------|------|---------|
| `n8n_list_workflows` | Read | List active (non-archived) workflows |
| `n8n_create_workflow` | Write | Create a new workflow |
| `n8n_update_workflow` | Write | Update an existing workflow (PUT) |
| `n8n_diagnose_workflow` | Read | Validate structure + check executions + optional webhook test |
| `n8n_get_node_types` | Read | Look up node parameter schemas with operation filtering |
| `n8n_reference` | Read | Expression syntax, pitfalls, templates, credential docs |
| `n8n_list_credentials` | Read | Available credentials (names/types only) |
| `kb_search` | Read | Search indexed knowledge base entries |

### Configuration

| Variable | Required | Purpose |
|----------|----------|---------|
| `MCP_GATEWAY_TOKEN` | Yes | Bearer token for all API requests |
| `N8N_API_KEY` | Yes | n8n API authentication |
| `N8N_INTERNAL_URL` | Yes | n8n container URL (default: `http://n8n:5678`) |
| `N8N_MCP_SERVER_URL` | No | Internal n8n-mcp endpoint (default: `http://n8n_mcp:3000/mcp`) |
| `N8N_MCP_SERVER_TOKEN` | No | Bearer token for n8n-mcp HTTP mode |
| `MCP_PROOF_SIGNING_KEY` | Yes | HMAC key for proof-of-execution signatures |
| `KB_MINIO_ACCESS_KEY` | If KB enabled | MinIO access for knowledge base |
| `KB_MINIO_SECRET_KEY` | If KB enabled | MinIO secret for knowledge base |

## LangGraph Supervisor

The LangGraph Supervisor (`langgraph-supervisor/`) provides a verification layer for all write operations (create, update, delete, activate) going through the MCP Gateway. It ensures deterministic execution with audit trails.

### Features

- **Write verification** — all n8n write operations pass through the supervisor before execution
- **Audit logging** — every operation is logged with timestamps, actor, and result
- **Deduplication** — prevents duplicate operations within a configurable window
- **Checkpoint state** — tracks operation history for rollback awareness

### Configuration

| Variable | Required | Purpose |
|----------|----------|---------|
| `MCP_GATEWAY_URL` | Yes | URL of the MCP Gateway |
| `MCP_GATEWAY_TOKEN` | Yes | Shared token with MCP Gateway |
| `LANGGRAPH_SUPERVISOR_TOKEN` | No | Dedicated Bearer token for `/execute`; if unset or empty, the supervisor accepts the same token as `MCP_GATEWAY_TOKEN` |
| `LANGGRAPH_STRICT_VERIFY` | No | Require verification for all writes (default: true) |

## Cross-function gates

These are the checks that span **Open WebUI → Nginx → MCP Gateway → LangGraph Supervisor → n8n/MinIO/AFFiNE** (and the proof trail), so autonomous tool use stays aligned with what actually ran.

### Runtime (supervisor delegation)

- **n8n write-class tools** (create/update/activate/deactivate/delete workflows, webhook test runs, etc.) are **not** executed on the first hop from the gateway alone when `LANGGRAPH_SUPERVISOR_ENABLED` is true. The gateway **delegates** to the LangGraph Supervisor, which validates, dedupes, and audits, then calls the gateway again with `X-LangGraph-Supervised: 1` so the real n8n call runs without looping.
- If the supervisor is unavailable and `LANGGRAPH_SUPERVISOR_REQUIRED` is true, those writes **fail closed** (no silent bypass).
- Optional **write approval tokens**, **tenant rate limits**, **daily write caps**, and the n8n **circuit breaker** add further policy on the gateway.

### Proof quality (rollout gate)

- `scripts/rollout-gates.sh` reads the MCP Gateway **proof store** and checks that, over a time window, **claimed** operations stay consistent with **supervisor verification** (default thresholds: 99.9% verified, ≤0.1% mismatch). Use this before or after a release if you rely on supervised writes. The default proof path assumes the Docker volume name prefix `tu-vm_`; pass an explicit path if your Compose project name differs.

**Legacy internal names.** LifeForge is the product name. These identifiers stay so an existing install does not lose data:

- Docker volume and network prefix `tu-vm_*` when the Compose project name is `tu-vm`
- Environment variables `TU_VM_*`
- Log and status files `tu-vm.log` and `/tmp/tu-vm-*`
- DNS suffix `tu.lan` stays as an alias of `lf.lan` (`DOMAIN` / `DOMAIN_ALIASES` in `env.example`)
- `./tu-vm.sh` forwards to `./lifeforge.sh`

### Smoke test (edge path)

- `scripts/langgraph-e2e-smoke.sh` exercises **`/api/langgraph/health`**, **`/api/mcp/health`**, and a deterministic **read-only** `n8n_list_workflows` call through `https://oweb.tu.lan` (or `BASE_URL`), then verifies the **write confirm guard** by expecting a denied write without `confirm=true`.
- The smoke script also supports DNS-resilient local runs by auto-using `curl --resolve` when `oweb.tu.lan` is not resolvable on the host.

## Workflow Operator

The **Workflow Operator** is an Open WebUI model profile that enables LLMs to autonomously build, debug, and maintain n8n workflows. It connects an Anthropic LLM (via a custom pipe function) to the MCP Gateway's tool suite.

### How It Works

1. User asks the Workflow Operator to create a workflow (e.g., "Build an SEO audit workflow")
2. The LLM calls `n8n_list_workflows` to check for existing matches
3. Looks up node type schemas via `n8n_get_node_types` with operation filtering
4. Consults `n8n_reference` for expression syntax and templates
5. Creates/updates the workflow via `n8n_create_workflow` or `n8n_update_workflow`
6. Runs `n8n_diagnose_workflow` (with optional webhook test) to verify correctness
7. If errors are found, fixes them automatically and re-diagnoses

### Enforced Behaviors (via System Prompt)

- Never asks for confirmation on create/update — executes immediately
- Never defers to the n8n UI — retries with corrected parameters on failure
- Always looks up node types before building — never guesses parameters
- Always reuses existing workflows — never creates duplicates
- Prefers native n8n nodes over Code nodes
- Runs post-creation diagnosis on every workflow

## Project Structure

```
.
├── docker-compose.yml          # Service orchestration (all services)
├── env.example                 # Environment template (copy to .env)
├── lifeforge.sh                 # Main control script (+ tu-vm.sh compat wrapper)
├── README.md                   # This documentation
│
├── mcp-gateway/                # MCP Gateway service
│   ├── Dockerfile
│   ├── app.py                  # FastAPI application (tool router + validation)
│   └── requirements.txt
│
├── langgraph-supervisor/       # Write verification service
│   ├── Dockerfile
│   ├── app.py
│   └── requirements.txt
│
├── qm-llm-bridge/              # Optional Queue Manager bridge (source-only, not enabled by default)
│   ├── Dockerfile
│   ├── app.py
│   └── requirements.txt
│
├── tika-minio-processor/       # Document extraction pipeline
│   ├── Dockerfile
│   ├── universal_auto_processor.py
│   ├── universal_processor.py
│   ├── tika_processor.py
│   └── requirements.txt
│
├── helper/                     # Landing page + dashboard API
│   ├── uploader.py
│   └── chat-context/           # Seed context for AI assistants
├── mcp-tools/                  # Optional MCP stdio servers (compose services mcp-playwright, etc.)
│
├── nginx/                      # Reverse proxy configuration
│   ├── nginx.conf
│   ├── conf.d/default.conf     # Vhost routing + rate limiting
│   ├── html/                   # Landing page + error pages
│   └── dynamic/                # Runtime-generated allowlists
│
├── monitoring/                 # Prometheus + Grafana configs
├── pihole/                     # Pi-hole dnsmasq config
├── tika-config/                # Apache Tika XML config
│
├── scripts/
│   ├── safe-update.sh          # Compatibility wrapper (use ./lifeforge.sh update)
│   ├── daily-checkup.sh        # Daily health + pipeline integrity
│   ├── pre-push-check.sh       # Local smoke gate before push
│   ├── changelog-refresh.sh    # Refresh Unreleased from git log
│   ├── extract-n8n-node-types.sh  # Extract node schemas from n8n
│   ├── langgraph-e2e-smoke.sh  # End-to-end smoke test
│   ├── rollout-gates.sh        # Deployment gate checks
│   ├── init-openwebui.sh       # Open WebUI init hook
│   ├── sync-openwebui-minio.sh # Open WebUI <-> MinIO file sync
│   ├── switch-pdf-loader.sh    # Tika / PyMuPDF toggle
│   ├── seed-chat-context.sh    # Seed assistant context
│   └── extend-disk.sh          # Disk expansion helper
│
├── ssl/                        # Self-signed TLS certs (gitignored)
└── backups/                    # Timestamped backups (gitignored)
```

`qm-llm-bridge/` is intentionally shipped as source-only in this repo. It is not wired into `docker-compose.yml` or Nginx by default.

## Energy Optimization (Tiered Architecture)

```
┌─────────────────────────────────────────────┐
│ TIER 1: Always Running (Core - ~2-3% CPU)  │
├─────────────────────────────────────────────┤
│ • PostgreSQL, Redis (databases)            │
│ • Open WebUI (UI only, no AI backend)       │
│ • Nginx, Pi-hole, Helper API              │
└─────────────────────────────────────────────┘

┌─────────────────────────────────────────────┐
│ TIER 2: Dashboard Controlled (On-Demand)   │
├─────────────────────────────────────────────┤
│ • Ollama (AI backend) [Start/Stop Button]   │
│ • n8n (workflow automation) [Start/Stop]     │
│ • MCP Gateway + LangGraph [Start/Stop]      │
│ • MinIO (object storage) [Start/Stop]       │
│ • Qdrant (vector database) [Start/Stop]      │
│ • Tika (document processing) [Start/Stop]    │
│ • AFFiNE (collaboration) [Start/Stop]       │
│ • Browserless (Playwright / web search) [Start/Stop] │
│ • MCP tool containers (playwright, filesystem, fetch, memory) [Start/Stop] │
└─────────────────────────────────────────────┘
```

### Performance

| Metric | Before | After | Improvement |
|--------|--------|-------|-------------|
| CPU Usage | 30% | 2-3% | 90% reduction |
| Load Average | 4.20 | 0.8-1.0 | 75% reduction |
| Memory Usage | 2.8GB | 1.5-2.0GB | 30-45% reduction |
| Battery Life | 3-4 hours | 8-10 hours | 150% improvement |

## Installation

### Prerequisites
- **Host OS**: Ubuntu Server 22.04+ (LTS recommended)
- **RAM**: Minimum 4GB, recommended 8GB+
- **Storage**: 20GB+ free space
- **Docker**: Version 20.10+ with Docker Compose v2
- **Ports**: 80, 443 (web), 53 (DNS, optional)

### Steps

#### 1. Install Docker
```bash
sudo apt-get update -y && sudo apt-get upgrade -y
sudo apt-get install -y ca-certificates curl gnupg lsb-release
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update -y
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
sudo reboot
```

#### 2. Clone and Setup
```bash
git clone https://github.com/TechUties/LifeForge.git
cd LifeForge
./lifeforge.sh quickstart
```

A fresh clone directory is named `LifeForge`, so Docker Compose uses that directory as the project name. This host's checkout stays `/home/srv/tu-vm`, and existing volumes stay `tu-vm_*`. Do not rename those volumes.

This one command automatically:
- Creates `.env` from `env.example` (if missing)
- Generates secure passwords and keys
- Auto-detects `HOST_IP` and syncs Pi-hole DNS records
- Generates SSL certificates
- Starts the platform in beginner-safe portable mode
- Runs post-start safety checks and prints next steps

Optional variants:
```bash
./lifeforge.sh quickstart --server      # full stack mode
./lifeforge.sh quickstart --no-secure   # skip firewall step
```

**Or manually:**
```bash
cp env.example .env
./lifeforge.sh generate-secrets   # Replace all CHANGE_ME placeholders
```

#### 3. Configure External API Keys (if needed)

These are **not** auto-generated and must be set manually in `.env` if you use the corresponding features:

| Variable | When Needed |
|----------|-------------|
| `N8N_API_KEY` | Always (create in n8n UI: Settings > API) |
| `AFFINE_API_TOKEN` | If using AFFiNE MCP integration |

#### 4. Start Services (manual path)
```bash
./lifeforge.sh start
```

#### 5. Enable Secure Access (manual path)
```bash
sudo ./lifeforge.sh secure
```

### Post-Setup: Workflow Operator

To enable the LLM-to-n8n pipeline after initial setup:

1. Start n8n and create an API key (Settings > API)
2. Set `N8N_API_KEY` in `.env`
3. Start the MCP Gateway and LangGraph Supervisor
4. Extract n8n node types: `./scripts/extract-n8n-node-types.sh`
5. The Workflow Operator model profile should already exist in Open WebUI (created during setup)

## Access Points

| Service | URL | Notes |
|---------|-----|-------|
| Landing Page | `https://<vm-IP>` | Dashboard with service controls |
| Open WebUI | `https://oweb.lf.lan` | AI chat interface |
| n8n | `https://n8n.lf.lan` | Workflow editor |
| AFFiNE | `https://affine.lf.lan` | Collaborative workspace |
| MinIO Console | `https://minio.lf.lan` | Object storage GUI |
| MinIO API | `https://api.minio.lf.lan` | S3-compatible API |
| Pi-hole | `https://pihole.lf.lan` | DNS admin |

`tu.lan` is a compatibility alias of `lf.lan`.

All services are accessed through Nginx. Direct container ports are bound to `127.0.0.1` only.

## DNS Routing for Client Devices

To access `*.lf.lan` from client devices (iPad, phones, laptops) without editing hosts files (`*.tu.lan` still resolves as an alias):

1. Set client DNS (or router LAN DHCP DNS) to your LifeForge Pi-hole IP.
2. Run `./lifeforge.sh sync-dns` after IP/domain changes.
3. Verify with `./lifeforge.sh dns-clients` for step-by-step setup instructions.

Pi-hole is configured with wildcard routing so `*.lf.lan` and the `tu.lan` alias resolve to the LifeForge host IP.

## Control Commands

### Basic Operations
```bash
./lifeforge.sh quickstart         # Beginner one-command setup (recommended)
./lifeforge.sh start              # Start all services
./lifeforge.sh stop               # Stop all services
./lifeforge.sh restart            # Restart all services
./lifeforge.sh status             # Show service status
./lifeforge.sh logs [service]     # Show service logs
```

### Energy-Efficient Mode
```bash
./lifeforge.sh start --tier1              # Start core services only
./lifeforge.sh start-service ollama       # Start a specific service
./lifeforge.sh stop-service ollama        # Stop a specific service
```

### Access Control
```bash
sudo ./lifeforge.sh secure        # Local network only (recommended)
sudo ./lifeforge.sh public        # Allow internet access
sudo ./lifeforge.sh lock          # Block all external access
```

### Maintenance
```bash
./lifeforge.sh update-check               # Unified check for updates
sudo ./lifeforge.sh update                # Self-contained full-stack update (recommended)
sudo ./lifeforge.sh update-rollback       # Roll back to previous snapshot
./lifeforge.sh backup                     # Create manual backup
sudo ./lifeforge.sh restore file.tar.gz   # Restore from backup
```

### Diagnostics
```bash
./lifeforge.sh health             # Check service health
./lifeforge.sh diagnose           # Run comprehensive diagnostics
./lifeforge.sh check-openwebui-websearch  # Validate web-search loader safety
./lifeforge.sh chain-smoke        # Strict oweb -> mcp -> n8n smoke gate
./scripts/daily-checkup.sh    # Run daily health + pipeline integrity check
./scripts/pre-push-check.sh   # Local smoke checks before push
./scripts/rollout-gates.sh    # Proof-store quality gate (supervised writes vs verification)
./scripts/langgraph-e2e-smoke.sh  # End-to-end LangGraph + MCP through Nginx
./scripts/changelog-refresh.sh --write  # Refresh CHANGELOG Unreleased
```

## Update System

`./lifeforge.sh update` is the single source of truth for updates. The flow is fully self-contained in `lifeforge.sh`:

1. Creates a backup (`docker-compose.yml`, DB/config snapshots)
2. Pulls image-based services and refreshes pinned digest refs
3. Rebuilds all `build:` services with fresh base layers
4. Restores runtime state (services that were running stay running; stopped services stay stopped)
5. Re-validates pipeline health (`check_openwebui_websearch_config` + strict chain smoke when chain services were running) and writes update status notifications

Docker images for critical services are pinned to SHA256 digests in `docker-compose.yml` to prevent unexpected breakage from `:latest` tag changes.

## Document Processing

### Shared general knowledge (canonical)

Put shared docs in MinIO **`kb-public/general-knowledge/`** (private: `kb-private/general-knowledge/`).

- **Tika processor** watches `kb-public` (also `tika-pipe`, `n8n-workflows`) and writes sibling `.txt` extracts.
- **MCP Gateway** `kb_*` tools read/search `kb-public` (and authenticated `kb-private`).
- **`scripts/sync-openwebui-minio.sh`** mirrors `general-knowledge/` into Open WebUI uploads and `mcp_shared` for RAG attach / MCP filesystem (`/shared/general-knowledge/`).
- **Open WebUI RAG** still uses Qdrant + local sentence-transformers embeddings (Ollama not required for ingest). Attach a Knowledge collection in the UI (existing example: “Workflow Operator Context”) or enable MCP tools for live MinIO search.

### Apache Tika Pipeline (chat uploads)

Upload files to MinIO bucket `tika-pipe` and they are automatically processed:

- **Supported**: PDF, DOC(X), XLS(X), PPT(X), images (with OCR), archives (ZIP/TAR)
- **Output**: `.txt` file alongside original with extracted text
- **OCR**: Automatic for scanned documents and images

### Open WebUI Integration

Files uploaded to Open WebUI are synced to MinIO via `scripts/sync-openwebui-minio.sh`, processed by Tika, and the `.txt` output is synced back. The same script keeps `kb-public/general-knowledge/` mirrored for chats and agents.

**Web search and Playwright:** The stock Open WebUI image does not ship Playwright browser binaries. Default stack uses `WEB_LOADER_ENGINE=safe_web` (HTTP fetch). For JavaScript-heavy pages, start the optional Tier 2 service **`browserless`** (`./lifeforge.sh start-service browserless`), set `BROWSERLESS_TOKEN` and `PLAYWRIGHT_WS_URL=ws://browserless:3000/chromium/playwright?token=...` plus `WEB_LOADER_ENGINE=playwright` in `.env`, recreate `open-webui`, and align **Admin → Settings → Web search** (saved settings override env until changed). You can instead use a hosted Browserless URL (`wss://…/chromium/playwright?token=…`) without running the local service.

## Security

### Secrets Management

All secrets are managed through `.env` (gitignored). Running `./lifeforge.sh setup` or `./lifeforge.sh generate-secrets` replaces all placeholder values with cryptographically random strings.

**Important:** Required secrets in `docker-compose.yml` use `${VAR:?message}`. Compose refuses to start when a required variable is unset or empty. Copy `env.example` to `.env` and run `./lifeforge.sh generate-secrets` before the first start. Each service receives its own generated secret.

### What is protected

| Asset | Protection |
|-------|------------|
| `.env` | Gitignored, contains all secrets |
| `ssl/` | Gitignored, auto-generated self-signed certs |
| `backups/` | Gitignored, local only |
| `mcp-gateway/n8n_node_types.json` | Tracked stub (`[]`); replace with `./scripts/extract-n8n-node-types.sh` when n8n is up |
| `nginx/dynamic/` | Gitignored (runtime allowlists) |
| Docker volumes | Not in repo, managed by Docker |

### What requires manual attention

| Item | Action |
|------|--------|
| `N8N_API_KEY` | Create in n8n UI, paste into `.env` |
| `AFFINE_API_TOKEN` | Create in AFFiNE UI, paste into `.env` |
| `CONTROL_TOKEN` | Auto-generated; paste into the dashboard for control, personal routes, and allowlist enrollment. Unauthenticated callers cannot add themselves. First IP: `./lifeforge.sh whitelist-add <ip>` |
| MinIO root password | Auto-generated, but change if exposed to network |
| Pi-hole password | Auto-generated, access via `https://pihole.lf.lan` (`tu.lan` remains an alias) |

### Network Security

| Level | Command | Use Case |
|-------|---------|----------|
| Secure | `sudo ./lifeforge.sh secure` | Local network only (recommended) |
| Public | `sudo ./lifeforge.sh public` | Internet-accessible |
| Locked | `sudo ./lifeforge.sh lock` | No external access |

### Security Features
- Container network isolation (172.20.0.0/16)
- UFW-based firewall with allowlisting
- TLS encryption on all external endpoints
- SCRAM-SHA-256 for PostgreSQL authentication
- Token-based API auth (MCP Gateway, LangGraph, Control API)
- HMAC proof-of-execution signing
- Rate limiting on MCP and LangGraph endpoints
- Constant-time token comparison (prevents timing attacks)
- Webhook path traversal validation
- No secrets in git history

## Monitoring

### Daily Health Checks (9:00 AM cron)

The `scripts/daily-checkup.sh` script runs automatically and checks:

- **Container health** — detects down, unhealthy, and restarting services
- **Log error analysis** — scans 24h of logs for critical/warning errors
- **Update detection** — checks for OS and Docker image updates
- **Resource monitoring** — CPU, memory, disk, battery
- **Pipeline integrity** — verifies MCP Gateway node types, RAG config, model profiles

### Dashboard Alerts

| Priority | Color | Examples |
|----------|-------|---------|
| Critical | Red | Services down, critical errors, low battery |
| High | Orange | Unhealthy services, memory pressure |
| Medium | Blue | Public access enabled, battery warnings |
| Low | Green | System status, power-saving tips |

## Backup & Restore

### Automatic Backups
```bash
./lifeforge.sh backup              # Manual backup
sudo ./lifeforge.sh update         # Update includes automatic pre-update backup
```

### Backup Contents
- Full PostgreSQL dump
- Configuration: `.env`, `docker-compose.yml`, `nginx/`, `ssl/`
- Volume data for the Compose project, including legacy `tu-vm_*` volume names when those exist
- Encrypted archive `backups/backup_YYYYMMDD_HHMMSS.tar.gz.enc`
- Decryption key: `.secrets/backup.key` (mode 600). The key is not inside the archive and is not printed.
- Archives older than `BACKUP_RETENTION_DAYS` are removed

### Restore
```bash
sudo ./lifeforge.sh restore backups/backup_YYYYMMDD_HHMMSS.tar.gz.enc
```

## Troubleshooting

### Services Not Starting
```bash
./lifeforge.sh status
docker compose logs <service-name>
docker compose config   # Validate compose file
```

### MCP Gateway Issues
```bash
docker logs mcp_gateway --tail 50
# Check node types loaded:
docker exec mcp_gateway curl -s http://localhost:9002/health
# Reload node types after n8n update:
./scripts/extract-n8n-node-types.sh
```

### Workflow Operator Not Working
```bash
# Check model exists in Open WebUI database:
docker exec postgres psql -U ai_admin -d ai_platform -c "SELECT id, base_model_id FROM model WHERE id = 'workflow-operator';"

# Check tool connectivity:
docker exec mcp_gateway curl -s http://localhost:9002/openapi-tools.json | python3 -c "import json,sys; print(len(json.loads(sys.stdin.read())['paths']), 'tools')"
```

### Open WebUI STT Error
```bash
./lifeforge.sh check-openwebui-audio
./lifeforge.sh fix-openwebui-audio whisper-1
```

### Open WebUI Web Search / Playwright Issues
```bash
./lifeforge.sh check-openwebui-websearch
./lifeforge.sh start-service browserless
./lifeforge.sh chain-smoke
```

### RAG Embeddings Not Working
```bash
# Verify RAG config hasn't drifted back to Ollama:
docker exec postgres psql -U ai_admin -d ai_platform -c "SELECT key, value FROM config WHERE key = 'rag';" | head -5
```

## Production Notes

This project is designed to be **safe-by-default on a home network (LAN)**.

If exposing to the public internet:
- Run `./lifeforge.sh generate-secrets` to replace all default passwords
- Use real TLS certificates (not self-signed)
- Keep admin ports on localhost; only expose via Nginx
- Rotate `CONTROL_TOKEN` regularly
- Review firewall rules with `sudo ./lifeforge.sh secure`
- Set `N8N_REQUIRE_API_KEY=true` (default)

## Quick References
- **Quick Reference**: [QUICK_REFERENCE.md](QUICK_REFERENCE.md)
- **Changelog**: [CHANGELOG.md](CHANGELOG.md)

### External Documentation
- [Open WebUI Docs](https://docs.openwebui.com/)
- [n8n Documentation](https://docs.n8n.io/)
- [Docker Compose](https://docs.docker.com/compose/)
- [Qdrant Documentation](https://qdrant.tech/documentation/)
- [MinIO Documentation](https://min.io/docs/minio/linux/index.html)
- [Apache Tika](https://tika.apache.org/)
- [AFFiNE](https://docs.affine.pro/)

---

**Security posture**: LAN deployment with token checks, TLS, an IP allowlist, and fail-closed secrets. This is not a completed security certification.
**Complexity**: LOW - One script for everything (`lifeforge.sh`)
**Maintenance**: EASY - Safe updates with backup/rollback, daily health checks
