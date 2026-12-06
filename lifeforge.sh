#!/bin/bash

# =============================================================================
# LifeForge - Professional Control Script
# =============================================================================
# Version: 2.0.0
# Author: LifeForge maintainers
# Description: Comprehensive management script for LifeForge
# License: MIT
# =============================================================================

set -euo pipefail

# =============================================================================
# CONFIGURATION
# =============================================================================

readonly SCRIPT_NAME="lifeforge.sh"
readonly SCRIPT_VERSION="2.0.0"
readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# >>> lar:coordinator
# shellcheck disable=SC1091
source "$SCRIPT_DIR/scripts/lar-compose-env.sh"
# <<< lar:coordinator
# >>> lar:S0
lar_migrate_cmd() {
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    "$compose_cmd" --profile lar-ops run --rm lar_migrate "$@"
}

lar_s0_compose_file_line() {
    local root="$SCRIPT_DIR"
    local files="$root/compose/lar/FILES"
    local compose=""
    local line
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            ''|\#*) continue ;;
        esac
        if [[ -z "$compose" ]]; then
            compose="$root/$line"
        else
            compose="${compose}:$root/$line"
        fi
    done < "$files"
    printf '%s' "$compose"
}

lar_s0_write_compose_env() {
    local envf="${ENV_FILE:-$SCRIPT_DIR/.env}"
    [[ -f "$envf" ]] || return 0
    local compose
    compose="$(lar_s0_compose_file_line)"
    local tmp
    tmp="$(mktemp)"
    grep -v -E '^(COMPOSE_FILE|COMPOSE_PATH_SEPARATOR)=' "$envf" > "$tmp" || true
    printf 'COMPOSE_FILE=%s\nCOMPOSE_PATH_SEPARATOR=:\n' "$compose" >> "$tmp"
    cat "$tmp" > "$envf"
    rm -f "$tmp"
    chmod 600 "$envf"
}

lar_s0_identity_keys() {
    local root="$SCRIPT_DIR"
    local dir="$root/secrets/identity"
    mkdir -p "$dir/pub"
    chmod 700 "$dir"
    python3 - "$dir" <<'PY'
import base64
import sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

dest = Path(sys.argv[1])
names = (
    "lar_core",
    "mcp_gateway",
    "langgraph_supervisor",
    "litellm",
    "n8n",
    "lar_egress",
)
for name in names:
    key_path = dest / f"{name}.key"
    pub_path = dest / "pub" / f"{name}.pub"
    if not key_path.is_file():
        key = Ed25519PrivateKey.generate()
        key_path.write_bytes(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        pub_path.write_bytes(
            key.public_key().public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
    key_path.chmod(0o400)
    if pub_path.is_file():
        pub_path.chmod(0o444)
kek = dest / "lar_secrets.key"
if not kek.is_file():
    kek.write_bytes(__import__("os").urandom(32))
kek.chmod(0o400)
n8n_env = dest / "n8n.env"
if not n8n_env.is_file():
    pem = (dest / "n8n.key").read_bytes()
    n8n_env.write_text("LAR_N8N_IDENTITY_KEY=" + base64.b64encode(pem).decode("ascii") + "\n", encoding="utf-8")
n8n_env.chmod(0o400)
PY
    local envf="${ENV_FILE:-$root/.env}"
    if [[ -f "$envf" ]]; then
        python3 - "$envf" "$dir/lar_core.key" "$dir/lar_secrets.key" <<'PY'
import sys
from pathlib import Path
env_path, key_path, kek_path = sys.argv[1:]
text = Path(env_path).read_text(encoding="utf-8")
lines = [line for line in text.splitlines() if not line.startswith(("LAR_IDENTITY_LAR_CORE_FILE=", "LAR_SECRETS_KEK_FILE="))]
lines.append(f"LAR_IDENTITY_LAR_CORE_FILE={key_path}")
lines.append(f"LAR_SECRETS_KEK_FILE={kek_path}")
Path(env_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
        chmod 600 "$envf"
    fi
    lar_s0_write_compose_env
}

_lar_s0_maybe_wrap_secrets() {
    if [[ -n "${LAR_S0_SECRETS_WRAPPED:-}" ]]; then
        return 0
    fi
    if ! declare -F generate_secrets >/dev/null 2>&1; then
        return 0
    fi
    LAR_S0_SECRETS_WRAPPED=1
    local src
    src="$(declare -f generate_secrets)"
    eval "${src/generate_secrets/generate_secrets_lar_s0_orig}"
    generate_secrets() {
        generate_secrets_lar_s0_orig "$@"
        lar_s0_identity_keys
    }
}

_lar_s0_debug() {
    if declare -F _lar_s1_try_install >/dev/null 2>&1 && [[ -z "${LAR_S0_CHAINED:-}" ]]; then
        LAR_S0_CHAINED=1
        local src
        src="$(declare -f _lar_s1_try_install)"
        eval "${src/_lar_s1_try_install/_lar_s1_try_install_s0orig}"
        _lar_s1_try_install() {
            _lar_s0_maybe_wrap_secrets
            _lar_s1_try_install_s0orig "$@"
        }
    fi
    return 0
}
trap _lar_s0_debug DEBUG
# <<< lar:S0
# >>> lar:S1
# Shared-file region is at load time. show_help and validate_security are defined
# later, so install the S1 help line and the exposure guard once both exist.
_lar_s1_try_install() {
    if declare -F show_help >/dev/null 2>&1 && declare -F validate_security >/dev/null 2>&1 && declare -F main >/dev/null 2>&1; then
        trap - DEBUG
        _lar_s1_install
    fi
    return 0
}

_lar_s1_install() {
    local src
    src="$(declare -f show_help)"
    eval "${src/show_help/show_help_lar_s1_orig}"
    show_help() {
        show_help_lar_s1_orig "$@"
        echo "  start-service ts_lar       Start the tailnet edge node (profile tailnet; needs TS_LAR_AUTHKEY)"
        echo "  start-service ts_lar_app   Start the Lar app tailnet node (profile tailnet; needs TS_LAR_APP_AUTHKEY)"
        echo "  keys-rotate                Print provider-key and virtual-key steps (does not mint keys)"
        echo "  firewall-docker            Print DOCKER-USER LF-EDGE rules (does not apply iptables)"
        echo "  start-service agent_runner Start coding-agent runners (profile agent-runners; edit is a proposal)"
    }
    src="$(declare -f validate_security)"
    eval "${src/validate_security/validate_security_lar_s1_orig}"
    validate_security() {
        local rc=0
        validate_security_lar_s1_orig "$@" || rc=$?
        if [[ -f "$SCRIPT_DIR/scripts/check-tailnet-exposure.sh" ]]; then
            if ! "$SCRIPT_DIR/scripts/check-tailnet-exposure.sh"; then
                warn "  - tailnet exposure guard failed (scripts/check-tailnet-exposure.sh)"
                rc=1
            fi
        fi
        if [[ -f "$SCRIPT_DIR/litellm/provider_auth.py" ]]; then
            if ! python3 "$SCRIPT_DIR/litellm/provider_auth.py" check; then
                warn "  - provider auth check failed (litellm/provider_auth.py check)"
                rc=1
            fi
        fi
        return "$rc"
    }
    if declare -F main >/dev/null 2>&1; then
        src="$(declare -f main)"
        eval "${src/main/main_lar_s1_orig}"
        main() {
            if [[ "${1:-}" == "keys-rotate" ]]; then
                python3 "$SCRIPT_DIR/litellm/provider_auth.py" keys-rotate
                return
            fi
            if [[ "${1:-}" == "firewall-docker" ]]; then
                if [[ "${2:-}" == "--apply" || "${2:-}" == "apply" ]]; then
                    echo "firewall-docker refuses to apply iptables. Review the dry-run, then apply on the host (U-EDGE-1)." >&2
                    return 2
                fi
                if [[ -z "${LAN_CIDR:-}" ]] && declare -F get_network_prefix >/dev/null 2>&1; then
                    local prefix
                    prefix="$(get_network_prefix 2>/dev/null || true)"
                    if [[ "$prefix" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
                        export LAN_CIDR="${prefix}.0/24"
                    fi
                fi
                python3 "$SCRIPT_DIR/tailscale/edge_firewall.py" "${@:2}"
                return
            fi
            main_lar_s1_orig "$@"
        }
    fi
}

trap _lar_s1_try_install DEBUG
# <<< lar:S1
# >>> lar:S2
_lar_s2_env_set() {
    local key="$1" value="$2" envf="${ENV_FILE:-$SCRIPT_DIR/.env}"
    [[ -f "$envf" ]] || return 1
    if grep -qE "^${key}=" "$envf"; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$envf"
    else
        printf '%s=%s\n' "$key" "$value" >> "$envf"
    fi
}

_lar_s2_keys() {
    local root="${SCRIPT_DIR:-.}" dir="$root/secrets/lar"
    mkdir -p "$dir"
    python3 - "$dir" <<'PY'
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
dest = Path(sys.argv[1])
names = (
    "identity_edge.key",
    "identity_owui.key",
    "identity_mcp_gateway.key",
    "identity_langgraph.key",
    "confirm.key",
)
for name in names:
    path = dest / name
    if path.is_file():
        continue
    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    path.chmod(0o400)
    if name == "identity_mcp_gateway.key":
        pub = dest / "identity_mcp_gateway.pub"
        pub.write_bytes(key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ))
        pub.chmod(0o444)
for name in ("supervisor.key", "edge.key"):
    path = dest / name
    if path.is_file():
        continue
    path.write_bytes(__import__("os").urandom(32))
    path.chmod(0o400)
PY
    local envf="${ENV_FILE:-$root/.env}"
    [[ -f "$envf" ]] || return 0
    python3 - "$envf" "$dir" <<'PY'
import sys
from pathlib import Path
env_path, dest = sys.argv[1:]
keys = {
    "LAR_SUPERVISOR_KEY_PATH": f"{dest}/supervisor.key",
    "LAR_CONFIRM_KEY_PATH": f"{dest}/confirm.key",
    "LAR_IDENTITY_EDGE_KEY_PATH": f"{dest}/identity_edge.key",
    "LAR_IDENTITY_OWUI_KEY_PATH": f"{dest}/identity_owui.key",
    "LAR_IDENTITY_MCP_GATEWAY_KEY_PATH": f"{dest}/identity_mcp_gateway.key",
    "LAR_IDENTITY_LANGGRAPH_KEY_PATH": f"{dest}/identity_langgraph.key",
    "LAR_IDENTITY_MCP_GATEWAY_PUB_PATH": f"{dest}/identity_mcp_gateway.pub",
    "LAR_EDGE_KEY_PATH": f"{dest}/edge.key",
}
text = Path(env_path).read_text(encoding="utf-8")
lines = [line for line in text.splitlines() if not any(line.startswith(key + "=") for key in keys)]
lines.extend(f"{key}={value}" for key, value in keys.items())
Path(env_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
    chmod 600 "$envf"
}

ensure_lar_database() {
    local db_name user
    db_name="$(resolve_env_value LAR_DB_NAME lar)"
    user="$(resolve_env_value POSTGRES_USER ai_admin)"
    if [[ ! "$db_name" =~ ^[A-Za-z0-9_]+$ ]]; then
        warn "LAR_DB_NAME is not a safe identifier"
        return 1
    fi
    if ! docker ps --format '{{.Names}}' | grep -qx postgres; then
        warn "postgres not running; skip Lar DB ensure"
        return 1
    fi
    if docker exec postgres psql -U "$user" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='${db_name}'" 2>/dev/null | grep -q 1; then
        return 0
    fi
    docker exec postgres psql -U "$user" -d postgres -c "CREATE DATABASE ${db_name};" >/dev/null 2>&1 || true
    docker exec postgres psql -U "$user" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='${db_name}'" 2>/dev/null | grep -q 1
}

lar_s2_gate() {
    local mode="${3:-}" until="${5:-}"
    if [[ "$mode" == "enforce" ]]; then
        _lar_s2_env_set LAR_GATE_MODE enforce
        _lar_s2_env_set LAR_GATE_SHADOW_UNTIL ""
        return 0
    fi
    if [[ "$mode" == "shadow" && "${4:-}" == "--until" && -n "$until" ]]; then
        python3 - "$until" <<'PY'
import sys
from datetime import date, datetime, timedelta
day = datetime.strptime(sys.argv[1], "%Y-%m-%d").date()
if day < date.today() or day > date.today() + timedelta(days=14):
    raise SystemExit(3)
PY
        _lar_s2_env_set LAR_GATE_MODE shadow
        _lar_s2_env_set LAR_GATE_SHADOW_UNTIL "$until"
        return 0
    fi
    echo "usage: lar gate enforce | lar gate shadow --until YYYY-MM-DD" >&2
    return 1
}

_lar_s2_install() {
    [[ -n "${LAR_S2_WRAPPED:-}" ]] && return 0
    declare -F generate_secrets >/dev/null || return 0
    declare -F main >/dev/null || return 0
    declare -F ensure_vikunja_database >/dev/null || return 0
    LAR_S2_WRAPPED=1
    local src
    src="$(declare -f generate_secrets)"
    eval "${src/generate_secrets/generate_secrets_lar_s2_orig}"
    generate_secrets() {
        generate_secrets_lar_s2_orig "$@"
        _lar_s2_keys
    }
    src="$(declare -f ensure_vikunja_database)"
    eval "${src/ensure_vikunja_database/ensure_vikunja_database_lar_s2_orig}"
    ensure_vikunja_database() {
        ensure_vikunja_database_lar_s2_orig "$@"
        ensure_lar_database || true
    }
    src="$(declare -f main)"
    eval "${src/main/main_lar_s2_orig}"
    main() {
        if [[ "${1:-}" == "lar" && "${2:-}" == "gate" ]]; then
            lar_s2_gate "$@"
            return
        fi
        main_lar_s2_orig "$@"
    }
}

_lar_s2_debug() {
    _lar_s2_install
    declare -F _lar_s1_try_install >/dev/null && _lar_s1_try_install "$@"
}
trap _lar_s2_debug DEBUG
# <<< lar:S2
# >>> lar:S3
# <<< lar:S3
# >>> lar:S4
# <<< lar:S4
# >>> lar:S5
# <<< lar:S5
# >>> lar:S6
# <<< lar:S6
# >>> lar:S7
# S7.1 ten-minute onboarding (item 26). Every step is a human gate.
# Host firewall and Tailscale commands are printed for the owner, never applied.
# Item 72 cold-start bootstrap is wave 12 and is not a step here.
# One hook calls the bootstrap route after character. It is not a ninth step.
# The connect-a-source step calls item 51's HTTP API. It does not encode that machine.

lar_onboard_dry() {
    [[ "${LAR_ONBOARD_DRY_RUN:-0}" == "1" ]]
}

lar_onboard_tool() {
    python3 - "$SCRIPT_DIR" "$@" <<'PY'
import json, os, re, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

root = Path(sys.argv[1])
cmd = sys.argv[2] if len(sys.argv) > 2 else ""
args = sys.argv[3:]
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
NS_RE = re.compile(r"^[a-z][a-z0-9_:-]{0,63}$")
STEPS = ("preflight", "identity", "models", "tailnet", "connectors", "budgets", "character", "first_value")
EVENT_STATUS = {"completed", "reached"}


def fixture_path():
    env = os.environ.get("LAR_ONBOARD_FIXTURE", "").strip()
    if env:
        return Path(env)
    return root / "scripts/fixtures/lar-onboard.json"


def load_fixture():
    return json.loads(fixture_path().read_text(encoding="utf-8"))


def state_path():
    env = os.environ.get("LAR_ONBOARD_STATE", "").strip()
    if env:
        return Path(env)
    return root / "personal-assistant/lar/onboard.state.json"


def dry():
    return os.environ.get("LAR_ONBOARD_DRY_RUN", "") == "1"


def resolve_namespace(doc):
    if isinstance(doc, dict) and doc.get("namespace"):
        ns = str(doc["namespace"])
    else:
        ns = os.environ.get("LAR_ONBOARD_NS", "").strip()
        if not ns:
            ns = str(load_fixture().get("namespace") or "fixture")
    if not NS_RE.fullmatch(ns):
        sys.stderr.write("namespace must be a lowercase id\n")
        sys.exit(1)
    return ns


def empty(ns):
    return {
        "version": 1,
        "namespace": ns,
        "steps": {},
        "events": [],
        "routing": None,
        "budgets": None,
        "character": None,
    }


def load_state():
    path = state_path()
    if not path.is_file():
        return empty(resolve_namespace(None))
    return json.loads(path.read_text(encoding="utf-8"))


def save(doc):
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(doc, indent=2) + "\n"
    tmp = path.parent / (path.name + ".tmp")
    tmp.write_text(blob, encoding="utf-8")
    os.replace(tmp, path)


def ulid():
    # The event body is scanned for the substring "gpt". The random id must
    # not trip that scan, or a dry-run dies with no other error.
    while True:
        ms = int(datetime.now(timezone.utc).timestamp() * 1000) & ((1 << 48) - 1)
        rand = int.from_bytes(os.urandom(10), "big")
        value = (ms << 80) | rand
        chars = []
        for _ in range(26):
            chars.append(ALPHABET[value & 31])
            value >>= 5
        token = "".join(reversed(chars))
        if "gpt" not in token.lower():
            return token


def emit(obj):
    print(json.dumps(obj, separators=(",", ":")))


def cmd_ensure():
    path = state_path()
    if path.is_file():
        doc = load_state()
        resolve_namespace(doc)
        return
    save(empty(resolve_namespace(None)))


def cmd_namespace():
    print(resolve_namespace(load_state()))


def cmd_status():
    step = args[0]
    doc = load_state()
    print(doc.get("steps", {}).get(step, {}).get("status", "missing"))


def cmd_mark():
    step, status = args
    if step not in STEPS or status not in {"completed", "parked"}:
        sys.exit(1)
    doc = load_state()
    doc.setdefault("steps", {})[step] = {"status": status}
    save(doc)


def cmd_fixture():
    step, field = args
    value = load_fixture()[step][field]
    if isinstance(value, (dict, list)):
        emit(value)
    else:
        print(value)


def cmd_provider():
    if not dry():
        sys.stderr.write("fixture provider is dry-run only\n")
        sys.exit(1)
    method, path = args
    found = load_fixture().get("provider", {}).get(f"{method} {path}")
    if found is None:
        sys.stderr.write(f"fixture miss {method} {path}\n")
        sys.exit(1)
    emit(found)


def cmd_json_get():
    doc = json.loads(args[0])
    key = args[1]
    if key not in doc or doc[key] in (None, ""):
        sys.exit(1)
    value = doc[key]
    if isinstance(value, (dict, list)):
        emit(value)
    else:
        print(value)


def cmd_hardware():
    doc = json.loads((root / "personal-assistant/lar/hardware.json").read_text(encoding="utf-8"))
    cap = int(doc.get("ollama_mem_mb") or 0)
    fit = "fit" if 0 < cap <= 2048 else "exceeds"
    for item in doc.get("models") or []:
        size = item.get("size_mb") if isinstance(item, dict) else None
        if isinstance(size, (int, float)) and size > 0.8 * cap:
            fit = "exceeds"
    emit({"cap_mb": cap, "ollama": fit})


def cmd_env_flag():
    if dry():
        sys.stderr.write("dry-run refuses env read\n")
        sys.exit(1)
    key = args[0]
    if not re.fullmatch(r"[A-Z][A-Z0-9_]+", key):
        sys.exit(1)
    path = Path(os.environ.get("LAR_ONBOARD_ENV_FILE", "").strip() or (root / ".env"))
    value = ""
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(key + "="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not value or value.startswith("CHANGE_ME") or value.startswith("PLACEHOLDER"):
        print("not_set")
    else:
        print("set")


def cmd_presence():
    if dry():
        sys.stderr.write("dry-run refuses env read\n")
        sys.exit(1)
    name = args[0]
    if name not in {"LAR_ONBOARD_TAILNET_LOGIN", "LAR_ONBOARD_POCKET_SUB"}:
        sys.exit(1)
    print("set" if os.environ.get(name, "").strip() else "not_set")


def cmd_put_routing():
    cap, fit, openai, anthropic, gemini = args
    if not re.fullmatch(r"[0-9]+", cap) or fit not in {"fit", "exceeds"}:
        sys.exit(1)
    for flag in (openai, anthropic, gemini):
        if flag not in {"set", "not_set"}:
            sys.exit(1)
    doc = load_state()
    doc["routing"] = {
        "cap_mb": int(cap),
        "ollama": fit,
        "default_route": "lar-local",
        "providers": {"openai": openai, "anthropic": anthropic, "gemini": gemini},
    }
    save(doc)


def cmd_put_budget():
    cap, pools = args
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", cap) or pools != "unset":
        sys.exit(1)
    doc = load_state()
    doc["budgets"] = {"month_cap_eur": float(cap), "subscription_limits": "unset"}
    save(doc)


def cmd_write_budget():
    if dry():
        sys.stderr.write("dry-run refuses budget write\n")
        sys.exit(1)
    cap = args[0]
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", cap):
        sys.exit(1)
    path = root / "personal-assistant/lar/budgets.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    found = False
    for index, line in enumerate(lines):
        if line.startswith("    month_cap:"):
            lines[index] = f"    month_cap: {float(cap):.2f}"
            found = True
    if not found:
        sys.exit(1)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_put_character():
    verbosity, directness, language = args
    if verbosity not in {"short", "normal", "long"}:
        sys.exit(1)
    if directness not in {"direct", "gentle"}:
        sys.exit(1)
    if language not in {"en", "de"}:
        sys.exit(1)
    doc = load_state()
    doc["character"] = {"verbosity": verbosity, "directness": directness, "language": language}
    save(doc)


def cmd_memory_body():
    axis, choice = args
    if axis not in {"verbosity", "directness", "language"}:
        sys.exit(1)
    emit({
        "statement": f"standing_decision.{axis}",
        "kind": "standing_decision",
        "authority": "owner_stated",
        "structured": {"axis": axis, "choice": choice},
    })


def cmd_identity_body():
    if dry():
        emit({"principal_id": "fixture"})
        return
    emit({
        "principal_id": "owner",
        "tailnet_login": os.environ.get("LAR_ONBOARD_TAILNET_LOGIN", ""),
        "pocket_id_sub": os.environ.get("LAR_ONBOARD_POCKET_SUB", ""),
    })


def cmd_proposal_body():
    due = args[0]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        sys.exit(1)
    emit({
        "tool": "tasks_create",
        "arguments": {"title": "Try Lar", "dueDate": due},
        "requestId": "onboard-first-value",
    })


def cmd_due():
    print((datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat())


def cmd_catalog():
    rows = {}
    current = None
    text = (root / "docs/connectors/catalog.v1.yaml").read_text(encoding="utf-8").splitlines()
    for line in text:
        if line.startswith("  - id: "):
            current = line.split(":", 1)[1].strip()
            rows[current] = {}
        elif current and line.startswith("    status:"):
            rows[current]["status"] = line.split(":", 1)[1].strip()
        elif current and line.startswith("    intent:"):
            rows[current]["intent"] = line.split(":", 1)[1].strip()
    for name in ("vikunja", "ntfy"):
        row = rows.get(name) or {}
        status = row.get("status") or "missing"
        intent = row.get("intent") or "missing"
        if not re.fullmatch(r"[a-z0-9_]+", status) or not re.fullmatch(r"[a-z0-9_]+", intent):
            sys.exit(1)
        print(f"{name} status={status} intent={intent}")


def build_envelope(step, event_type, status):
    if step not in STEPS or status not in EVENT_STATUS:
        sys.exit(1)
    if event_type not in {"lar.onboard.step.completed", "lar.onboard.first_value.reached"}:
        sys.exit(1)
    if event_type.endswith("step.completed") and status != "completed":
        sys.exit(1)
    if event_type.endswith("first_value.reached") and status != "reached":
        sys.exit(1)
    doc = load_state()
    ns = resolve_namespace(doc)
    envelope = {
        "specversion": "lar.1",
        "id": ulid(),
        "type": event_type,
        "source": "lifeforge://vm/lar-onboard",
        "subject": step,
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "namespace": ns,
        "actor": {"kind": "system", "principal": "svc:lar_core"},
        "idempotency_key": f"onboard.{step}.{status}",
        "privacy": {"class": "local_only", "sensitivity": "personal"},
        "data_schema": f"lar://schemas/events/{event_type}/1",
        "data": {},
    }
    blob = json.dumps(envelope)
    for banned in ("Try Lar", " ", "\n"):
        if banned in envelope["subject"] or banned in envelope["namespace"] or banned in envelope["idempotency_key"]:
            sys.exit(1)
    if "Try Lar" in blob or "gpt" in blob.lower() or "claude" in blob.lower():
        sys.exit(1)
    return envelope


def cmd_build_event():
    emit(build_envelope(args[0], args[1], args[2]))


def cmd_record_event():
    envelope = json.loads(args[0])
    if envelope.get("data") != {}:
        sys.exit(1)
    doc = load_state()
    key = envelope.get("idempotency_key")
    for existing in doc.get("events", []):
        if existing.get("idempotency_key") == key:
            return
    doc.setdefault("events", []).append(envelope)
    save(doc)


COMMANDS = {
    "ensure": cmd_ensure,
    "namespace": cmd_namespace,
    "status": cmd_status,
    "mark": cmd_mark,
    "fixture": cmd_fixture,
    "provider": cmd_provider,
    "json-get": cmd_json_get,
    "hardware": cmd_hardware,
    "env-flag": cmd_env_flag,
    "presence": cmd_presence,
    "put-routing": cmd_put_routing,
    "put-budget": cmd_put_budget,
    "write-budget": cmd_write_budget,
    "put-character": cmd_put_character,
    "memory-body": cmd_memory_body,
    "identity-body": cmd_identity_body,
    "proposal-body": cmd_proposal_body,
    "due": cmd_due,
    "catalog": cmd_catalog,
    "build-event": cmd_build_event,
    "record-event": cmd_record_event,
}
if cmd not in COMMANDS:
    sys.stderr.write("unknown onboard tool\n")
    sys.exit(1)
COMMANDS[cmd]()
PY
}

lar_onboard_enter() {
    local step="$1"
    local st=""
    st="$(lar_onboard_tool status "$step")" || return $?
    if [[ "$st" == "completed" ]]; then
        printf 'lar-onboard: skip %s status=completed\n' "$step"
        LAR_ONBOARD_ENTER=skip
        return 0
    fi
    LAR_ONBOARD_ENTER=run
}

lar_onboard_gate() {
    local step="$1"
    local answer=""
    if lar_onboard_dry; then
        answer="$(lar_onboard_tool fixture "$step" confirm)" || return $?
    elif [[ -t 0 ]]; then
        printf 'lar-onboard: gate %s. Continue? [y/N] ' "$step"
        read -r answer || answer=""
    else
        printf 'lar-onboard: gate %s parked status=needs_owner\n' "$step"
        lar_onboard_tool mark "$step" parked || return $?
        return 20
    fi
    case "$answer" in
        yes|y|Y)
            printf 'lar-onboard: gate %s status=assent\n' "$step"
            return 0
            ;;
    esac
    printf 'lar-onboard: gate %s parked status=declined\n' "$step"
    lar_onboard_tool mark "$step" parked || return $?
    return 20
}

lar_onboard_request() {
    local method="$1"
    local path="$2"
    local body="${3-}"
    local base="" cfg="" data="" token=""
    if lar_onboard_dry; then
        lar_onboard_tool provider "$method" "$path" || return $?
        return 0
    fi
    if [[ -z "${LAR_ONBOARD_CORE_URL:-}" ]]; then
        printf 'lar-onboard: parked L-S7.1\n'
        return 20
    fi
    base="${LAR_ONBOARD_CORE_URL%/}"
    cfg="$(mktemp)"
    chmod 600 "$cfg"
    {
        printf 'silent\n'
        printf 'show-error\n'
        printf 'fail\n'
        printf 'request = "%s"\n' "$method"
        printf 'url = "%s%s"\n' "$base" "$path"
        printf 'header = "Content-Type: application/json"\n'
        printf 'header = "Accept: application/json"\n'
        if [[ -n "${LAR_ONBOARD_NS:-}" ]]; then
            printf 'header = "X-Lar-NS: %s"\n' "$LAR_ONBOARD_NS"
        fi
    } > "$cfg"
    if [[ -n "${LAR_ONBOARD_IDENTITY_FILE:-}" && -f "${LAR_ONBOARD_IDENTITY_FILE}" ]]; then
        token="$(tr -d '\r\n' < "$LAR_ONBOARD_IDENTITY_FILE")"
        printf 'header = "X-Lar-Identity: %s"\n' "$token" >> "$cfg"
    fi
    if [[ -n "$body" ]]; then
        data="$(mktemp)"
        chmod 600 "$data"
        printf '%s' "$body" > "$data"
        curl --config "$cfg" --data-binary @"$data"
        local curl_rc=$?
        rm -f "$cfg" "$data"
        return "$curl_rc"
    fi
    curl --config "$cfg"
    local curl_rc=$?
    rm -f "$cfg"
    return "$curl_rc"
}

lar_onboard_emit() {
    local step="$1"
    local event_type="$2"
    local status="$3"
    local env="" ns=""
    env="$(lar_onboard_tool build-event "$step" "$event_type" "$status")" || return $?
    lar_onboard_request POST /bus/v1/events "$env" >/dev/null || return $?
    lar_onboard_tool record-event "$env" || return $?
    ns="$(lar_onboard_tool namespace)" || return $?
    printf 'lar-onboard: event %s subject=%s status=%s namespace=%s\n' "$event_type" "$step" "$status" "$ns"
}

lar_onboard_complete() {
    local step="$1"
    lar_onboard_emit "$step" "lar.onboard.step.completed" "completed" || return $?
    if [[ "$step" == "first_value" ]]; then
        lar_onboard_emit "$step" "lar.onboard.first_value.reached" "reached" || return $?
    fi
    lar_onboard_tool mark "$step" completed || return $?
    printf 'lar-onboard: step %s status=completed\n' "$step"
}

lar_onboard_owner_firewall() {
    printf 'lar-onboard: owner-command ./lifeforge.sh firewall-docker\n'
    printf 'lar-onboard: owner-command firewall-docker prints DOCKER-USER LF-EDGE rules and does not apply iptables\n'
}

lar_onboard_owner_tailnet() {
    printf 'lar-onboard: owner-command mint TS_LAR_AUTHKEY and TS_LAR_APP_AUTHKEY in the Tailscale admin console\n'
    printf 'lar-onboard: owner-command write those keys into .env yourself; this wizard does not write .env and does not run tailscale\n'
    printf 'lar-onboard: owner-command ./lifeforge.sh start-service ts_lar\n'
    printf 'lar-onboard: owner-command ./lifeforge.sh start-service ts_lar_app\n'
}

lar_onboard_preflight() {
    local ready=0
    local check_config="" validate_security_state="" hardware_profile=""
    lar_onboard_enter preflight || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    if lar_onboard_dry; then
        check_config="$(lar_onboard_tool fixture preflight check_config)" || return $?
        validate_security_state="$(lar_onboard_tool fixture preflight validate_security)" || return $?
        hardware_profile="$(lar_onboard_tool fixture preflight hardware_profile)" || return $?
    else
        if bash "$SCRIPT_DIR/scripts/check-config.sh" --ci; then
            check_config="ok"
        else
            check_config="failed"
        fi
        if validate_security; then
            validate_security_state="ok"
        else
            validate_security_state="failed"
        fi
        if bash "$SCRIPT_DIR/scripts/lar-hw-profile.sh" --check; then
            hardware_profile="ok"
        else
            hardware_profile="failed"
        fi
    fi
    printf 'lar-onboard: check preflight check_config=%s validate_security=%s hardware_profile=%s docker_user=print_only\n' \
        "$check_config" "$validate_security_state" "$hardware_profile"
    printf 'lar-onboard: explain preflight checks config, security, and the hardware profile. Host firewall changes are printed, not applied.\n'
    lar_onboard_owner_firewall
    if [[ "$check_config" != "ok" || "$validate_security_state" != "ok" || "$hardware_profile" != "ok" ]]; then
        lar_onboard_tool mark preflight parked || return $?
        return 20
    fi
    ready=0
    lar_onboard_gate preflight || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    lar_onboard_complete preflight
}

lar_onboard_identity() {
    local ready=0
    local tailnet_login="" pocket=""
    local body="" response="" status=""
    lar_onboard_enter identity || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    if lar_onboard_dry; then
        tailnet_login="$(lar_onboard_tool fixture identity tailnet_login)" || return $?
        pocket="$(lar_onboard_tool fixture identity pocket_id_subject)" || return $?
    else
        tailnet_login="$(lar_onboard_tool presence LAR_ONBOARD_TAILNET_LOGIN)" || return $?
        pocket="$(lar_onboard_tool presence LAR_ONBOARD_POCKET_SUB)" || return $?
    fi
    printf 'lar-onboard: check identity tailnet_login=%s pocket_id_subject=%s\n' "$tailnet_login" "$pocket"
    printf 'lar-onboard: explain identity links the owner tailnet login and Pocket ID subject. Values are set or not set, never printed.\n'
    if [[ "$tailnet_login" != "set" || "$pocket" != "set" ]]; then
        printf 'lar-onboard: owner-command sign in on the tailnet and Pocket ID, then re-run ./lifeforge.sh lar-onboard identity\n'
        lar_onboard_tool mark identity parked || return $?
        return 20
    fi
    ready=0
    lar_onboard_gate identity || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    body="$(lar_onboard_tool identity-body)" || return $?
    response="$(lar_onboard_request POST /lar/v1/identity/link "$body")" || return $?
    status="$(lar_onboard_tool json-get "$response" status)" || return $?
    if [[ "$status" != "proposed" ]]; then
        return 1
    fi
    printf 'lar-onboard: identity link status=%s\n' "$status"
    lar_onboard_complete identity
}

lar_onboard_models() {
    local ready=0
    local hw="" cap="" fit="" cap_file="" fit_file=""
    local openai="" anthropic="" gemini=""
    lar_onboard_enter models || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    hw="$(lar_onboard_tool hardware)" || return $?
    cap_file="$(lar_onboard_tool json-get "$hw" cap_mb)" || return $?
    fit_file="$(lar_onboard_tool json-get "$hw" ollama)" || return $?
    if lar_onboard_dry; then
        cap="$(lar_onboard_tool fixture models cap_mb)" || return $?
        fit="$(lar_onboard_tool fixture models ollama_fit)" || return $?
        openai="$(lar_onboard_tool fixture models openai)" || return $?
        anthropic="$(lar_onboard_tool fixture models anthropic)" || return $?
        gemini="$(lar_onboard_tool fixture models gemini)" || return $?
        if [[ "$cap" != "$cap_file" || "$fit" != "$fit_file" ]]; then
            printf 'lar-onboard: models parked status=fixture_mismatch\n'
            return 20
        fi
    else
        cap="$cap_file"
        fit="$fit_file"
        openai="$(lar_onboard_tool env-flag OPENAI_API_KEY)" || return $?
        anthropic="$(lar_onboard_tool env-flag ANTHROPIC_API_KEY)" || return $?
        gemini="$(lar_onboard_tool env-flag GEMINI_API_KEY)" || return $?
    fi
    printf 'lar-onboard: check models openai=%s anthropic=%s gemini=%s ollama=%s cap_mb=%s\n' \
        "$openai" "$anthropic" "$gemini" "$fit" "$cap"
    printf 'lar-onboard: explain models records provider key presence and the Ollama fit against the 2 GB cap. The routing table stays on lar-local. litellm config is not edited.\n'
    if [[ "$fit" != "fit" ]]; then
        printf 'lar-onboard: explain models the local profile exceeds the 2 GB cap. No cloud model is selected.\n'
        lar_onboard_tool mark models parked || return $?
        return 20
    fi
    ready=0
    lar_onboard_gate models || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    lar_onboard_tool put-routing "$cap" "$fit" "$openai" "$anthropic" "$gemini" || return $?
    printf 'lar-onboard: routing default_route=lar-local\n'
    lar_onboard_complete models
}

lar_onboard_tailnet() {
    local ready=0
    local authkey="" appkey=""
    lar_onboard_enter tailnet || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    if lar_onboard_dry; then
        authkey="$(lar_onboard_tool fixture tailnet ts_lar_authkey)" || return $?
        appkey="$(lar_onboard_tool fixture tailnet ts_lar_app_authkey)" || return $?
    else
        authkey="$(lar_onboard_tool env-flag TS_LAR_AUTHKEY)" || return $?
        appkey="$(lar_onboard_tool env-flag TS_LAR_APP_AUTHKEY)" || return $?
    fi
    printf 'lar-onboard: check tailnet ts_lar_authkey=%s ts_lar_app_authkey=%s\n' "$authkey" "$appkey"
    printf 'lar-onboard: explain tailnet stops when an auth key is not set. The wizard never creates a key and never runs tailscale.\n'
    lar_onboard_owner_tailnet
    if [[ "$authkey" != "set" || "$appkey" != "set" ]]; then
        lar_onboard_tool mark tailnet parked || return $?
        return 20
    fi
    ready=0
    lar_onboard_gate tailnet || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    lar_onboard_complete tailnet
}

lar_onboard_connectors() {
    local ready=0
    local created="" oid="" proposed="" view="" state="" tier=""
    lar_onboard_enter connectors || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    printf 'lar-onboard: check connectors catalog=v1\n'
    lar_onboard_tool catalog || return $?
    printf 'lar-onboard: explain connectors Vikunja and ntfy are already bundled. Connect-a-source calls the item 51 API and does not store credentials.\n'
    printf 'lar-onboard: owner-command ./lifeforge.sh start-service vikunja\n'
    printf 'lar-onboard: owner-command ./lifeforge.sh start-service ntfy\n'
    ready=0
    lar_onboard_gate connectors || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    created="$(lar_onboard_request POST /lar/v1/onboard/source '{"utterance":"fixture-source","template":"rss"}')" || return $?
    oid="$(lar_onboard_tool json-get "$created" onboarding_id)" || return $?
    if [[ ! "$oid" =~ ^[A-Za-z0-9_-]+$ ]]; then
        return 1
    fi
    proposed="$(lar_onboard_request POST "/lar/v1/onboard/source/${oid}/propose" '{"tier":"read","default_class":"personal","schedule_poll":"PT6H"}')" || return $?
    view="$(lar_onboard_request GET "/lar/v1/onboard/source/${oid}")" || return $?
    state="$(lar_onboard_tool json-get "$view" state)" || return $?
    tier="$(lar_onboard_tool json-get "$view" tier)" || return $?
    if [[ ! "$state" =~ ^[A-Z_]+$ || ! "$tier" =~ ^[a-z]+$ ]]; then
        return 1
    fi
    printf 'lar-onboard: source onboarding_id=%s state=%s tier=%s\n' "$oid" "$state" "$tier"
    if [[ "$state" != "PROPOSED" && "$state" != "CONFIRMED" ]]; then
        lar_onboard_tool mark connectors parked || return $?
        return 20
    fi
    if [[ "$tier" != "read" && "$tier" != "propose" ]]; then
        lar_onboard_tool mark connectors parked || return $?
        return 20
    fi
    lar_onboard_complete connectors
}

lar_onboard_budgets() {
    local ready=0
    local cap="" pools=""
    lar_onboard_enter budgets || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    if lar_onboard_dry; then
        cap="$(lar_onboard_tool fixture budgets month_cap_eur)" || return $?
        pools="$(lar_onboard_tool fixture budgets subscription_limits)" || return $?
    elif [[ -t 0 ]]; then
        printf 'lar-onboard: budgets month_cap_eur: '
        read -r cap || cap=""
        pools="unset"
    else
        printf 'lar-onboard: budgets parked status=needs_owner\n'
        lar_onboard_tool mark budgets parked || return $?
        return 20
    fi
    printf 'lar-onboard: check budgets month_cap_eur=%s subscription_limits=%s\n' "$cap" "$pools"
    printf 'lar-onboard: explain budgets asks for the monthly API cap. Subscription limits stay unset until the owner enters them. Dry-run does not rewrite budgets.yaml.\n'
    ready=0
    lar_onboard_gate budgets || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    lar_onboard_tool put-budget "$cap" "$pools" || return $?
    if ! lar_onboard_dry; then
        lar_onboard_tool write-budget "$cap" || return $?
    fi
    lar_onboard_complete budgets
}

lar_onboard_character_axis() {
    local axis="$1"
    if lar_onboard_dry; then
        lar_onboard_tool fixture character "$axis" || return $?
        return 0
    fi
    if [[ ! -t 0 ]]; then
        return 20
    fi
    local value=""
    printf 'lar-onboard: character %s: ' "$axis"
    read -r value || return 20
    printf '%s\n' "$value"
}

lar_onboard_character_propose() {
    local axis="$1"
    local choice="$2"
    local body="" response="" status=""
    body="$(lar_onboard_tool memory-body "$axis" "$choice")" || return $?
    response="$(lar_onboard_request POST /lar/v1/memory/propose "$body")" || return $?
    status="$(lar_onboard_tool json-get "$response" status)" || return $?
    if [[ "$status" != "proposed" ]]; then
        return 1
    fi
    printf 'lar-onboard: character axis=%s choice=%s status=%s\n' "$axis" "$choice" "$status"
}

lar_onboard_character() {
    local ready=0
    local verbosity="" directness="" language=""
    lar_onboard_enter character || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    verbosity="$(lar_onboard_character_axis verbosity)" || return $?
    directness="$(lar_onboard_character_axis directness)" || return $?
    language="$(lar_onboard_character_axis language)" || return $?
    printf 'lar-onboard: check character verbosity=%s directness=%s language=%s\n' "$verbosity" "$directness" "$language"
    printf 'lar-onboard: explain character asks three calibration choices and proposes standing_decision records. The owner confirms those proposals.\n'
    ready=0
    lar_onboard_gate character || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    lar_onboard_tool put-character "$verbosity" "$directness" "$language" || return $?
    lar_onboard_character_propose verbosity "$verbosity" || return $?
    lar_onboard_character_propose directness "$directness" || return $?
    lar_onboard_character_propose language "$language" || return $?
    lar_onboard_complete character
}

lar_onboard_first_value() {
    local ready=0
    local card="" card_id="" kind="" due="" body="" proposed="" proposal_id=""
    local view="" status="" start=0 now=0 limit=0
    lar_onboard_enter first_value || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    if [[ "$LAR_ONBOARD_ENTER" != "run" ]]; then
        return 0
    fi
    printf 'lar-onboard: check first_value morning_brief=requested proposal=tasks_create\n'
    printf 'lar-onboard: explain first_value asks lar_core for a morning-brief card and a proposal to create Vikunja task '"'"'Try Lar'"'"' due tomorrow. The wizard polls for the owner confirmation and does not confirm the proposal.\n'
    ready=0
    lar_onboard_gate first_value || ready=$?
    if [[ "$ready" -ne 0 ]]; then
        return "$ready"
    fi
    card="$(lar_onboard_request POST /lar/v1/turns '{"text":"","surface":"dashboard","side_effect":"read"}')" || return $?
    card_id="$(lar_onboard_tool json-get "$card" card_id)" || return $?
    kind="$(lar_onboard_tool json-get "$card" kind)" || return $?
    if [[ ! "$card_id" =~ ^[0-9A-HJKMNP-TV-Z]{26}$ || "$kind" != "morning_brief" ]]; then
        return 1
    fi
    printf 'lar-onboard: card id=%s kind=%s\n' "$card_id" "$kind"
    due="$(lar_onboard_tool due)" || return $?
    body="$(lar_onboard_tool proposal-body "$due")" || return $?
    proposed="$(lar_onboard_request POST /invoke "$body")" || return $?
    proposal_id="$(lar_onboard_tool json-get "$proposed" proposal_id)" || return $?
    if [[ ! "$proposal_id" =~ ^[0-9A-HJKMNP-TV-Z]{26}$ ]]; then
        return 1
    fi
    limit="${LAR_ONBOARD_CONFIRM_TIMEOUT_S:-600}"
    if [[ ! "$limit" =~ ^[0-9]+$ ]]; then
        return 1
    fi
    start="$(date +%s)"
    while true; do
        view="$(lar_onboard_request GET "/proposals/${proposal_id}")" || return $?
        status="$(lar_onboard_tool json-get "$view" status)" || return $?
        if [[ "$status" == "confirmed" || "$status" == "executed" ]]; then
            break
        fi
        if [[ "$status" == "rejected" ]]; then
            printf 'lar-onboard: proposal id=%s status=rejected\n' "$proposal_id"
            lar_onboard_tool mark first_value parked || return $?
            return 20
        fi
        now="$(date +%s)"
        if (( now - start >= limit )); then
            printf 'lar-onboard: proposal id=%s status=timeout\n' "$proposal_id"
            lar_onboard_tool mark first_value parked || return $?
            return 20
        fi
        sleep "${LAR_ONBOARD_POLL_S:-5}"
    done
    printf 'lar-onboard: proposal id=%s status=%s\n' "$proposal_id" "$status"
    lar_onboard_complete first_value
}

lar_onboard_model_hook() {
    if lar_onboard_dry; then
        return 0
    fi
    lar_onboard_request POST /lar/v1/bootstrap/wizard '{}' >/dev/null || return $?
    printf 'lar-onboard: model hook status=called\n'
}

lar_onboard() {
    local only="${1:-}"
    local step="" rc=0
    case "$only" in
        ""|preflight|identity|models|tailnet|connectors|budgets|character|first_value) ;;
        *)
            printf 'lar-onboard: unknown step %s\n' "$only" >&2
            return 1
            ;;
    esac
    lar_onboard_tool ensure || return $?
    if lar_onboard_dry; then
        printf 'lar-onboard: provider=fixture\n'
    else
        printf 'lar-onboard: provider=core\n'
    fi
    for step in preflight identity models tailnet connectors budgets character first_value; do
        if [[ -n "$only" && "$only" != "$step" ]]; then
            continue
        fi
        rc=0
        case "$step" in
            preflight) lar_onboard_preflight || rc=$? ;;
            identity) lar_onboard_identity || rc=$? ;;
            models) lar_onboard_models || rc=$? ;;
            tailnet) lar_onboard_tailnet || rc=$? ;;
            connectors) lar_onboard_connectors || rc=$? ;;
            budgets) lar_onboard_budgets || rc=$? ;;
            character)
                lar_onboard_character || rc=$?
                if [[ "$rc" -eq 0 && "${LAR_ONBOARD_ENTER:-}" == "run" ]]; then
                    lar_onboard_model_hook || rc=$?
                fi
                ;;
            first_value) lar_onboard_first_value || rc=$? ;;
        esac
        if [[ "$rc" -eq 20 ]]; then
            printf 'lar-onboard: paused at %s\n' "$step"
            return 0
        fi
        if [[ "$rc" -ne 0 ]]; then
            printf 'lar-onboard: failed at %s\n' "$step" >&2
            return "$rc"
        fi
    done
    printf 'lar-onboard: done\n'
}
# <<< lar:S7
# >>> lar:S8
# Egress credentials stay in gitignored secrets/egress/. generate-secrets is
# defined later, so wrap it once the function exists.
lar_s8_egress_secrets() {
    local root="${SCRIPT_DIR:-}"
    local dir="$root/secrets/egress"
    mkdir -p "$dir"
    chmod 700 "$dir"
    local svc file key path envf
    for svc in litellm lar_core mcp_fetch mcp_playwright agent_runner lar_sandbox; do
        file="$dir/$svc"
        if [[ ! -s "$file" ]]; then
            openssl rand -hex 32 > "$file"
            chmod 400 "$file"
        fi
    done
    envf="${ENV_FILE:-$root/.env}"
    if [[ -f "$envf" ]]; then
        for svc in litellm lar_core mcp_fetch mcp_playwright agent_runner lar_sandbox; do
            key="LAR_EGRESS_SECRET_$(printf '%s' "$svc" | tr '[:lower:]' '[:upper:]')"
            path="$dir/$svc"
            if grep -q "^${key}=" "$envf"; then
                sed -i "s|^${key}=.*|${key}=${path}|" "$envf"
            else
                printf '%s=%s\n' "$key" "$path" >> "$envf"
            fi
        done
        chmod 600 "$envf"
    fi
}

_lar_s8_wrap_secrets() {
    if [[ -n "${LAR_S8_SECRETS_WRAPPED:-}" ]]; then
        return 0
    fi
    if ! declare -F generate_secrets >/dev/null 2>&1; then
        return 0
    fi
    LAR_S8_SECRETS_WRAPPED=1
    local src
    src="$(declare -f generate_secrets)"
    eval "${src/generate_secrets/generate_secrets_lar_s8_orig}"
    generate_secrets() {
        generate_secrets_lar_s8_orig "$@"
        lar_s8_egress_secrets
    }
}

_lar_s8_debug() {
    _lar_s8_wrap_secrets || true
    if declare -F _lar_s1_try_install >/dev/null 2>&1; then
        _lar_s1_try_install || true
    fi
    return 0
}
trap _lar_s8_debug DEBUG
# <<< lar:S8
# >>> lar:S9
# S9.1: stage updates, preflight image ids, hold Qdrant outside compose until LAR_QDRANT_OUTSIDE=1.
if [[ "${LAR_QDRANT_OUTSIDE:-0}" != "1" ]]; then
    case ":${COMPOSE_PROFILES:-}:" in
        *:legacy-qdrant:*) ;;
        *) COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}legacy-qdrant" ;;
    esac
    export COMPOSE_PROFILES
    if [[ -z "${LAR_QDRANT_URI:-}" ]]; then
        export LAR_QDRANT_URI="http://qdrant:6333"
    fi
    # Compose treats a CLI --profile as the whole set and drops COMPOSE_PROFILES.
    # The locked compose helper cannot append this. Clearing the profile keeps
    # qdrant in the project until LAR_QDRANT_OUTSIDE=1.
    case ":${COMPOSE_FILE:-}:" in
        *"/compose/lar/s9-holdback.yml:"*) ;;
        *) COMPOSE_FILE="${COMPOSE_FILE}:${SCRIPT_DIR}/compose/lar/s9-holdback.yml" ;;
    esac
    export COMPOSE_FILE
fi
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    case "${1:-}" in
        update)
            shift
            if [[ "${1:-}" == "promote" ]]; then
                shift
                exec "$SCRIPT_DIR/scripts/weekly-stack-update.sh" promote "$@"
            fi
            if [[ "${1:-}" == "--apply-now" ]]; then
                shift
                exec "$SCRIPT_DIR/scripts/weekly-stack-update.sh" --apply-now "$@"
            fi
            exec "$SCRIPT_DIR/scripts/weekly-stack-update.sh" --stage "$@"
            ;;
        update-rollback)
            shift
            exec "$SCRIPT_DIR/scripts/weekly-stack-update.sh" rollback "$@"
            ;;
        start|portable|server|restart)
            "$SCRIPT_DIR/host/floor/libexec/digest-check.sh" --preflight-compose || exit $?
            ;;
        start-service)
            if [[ "${LAR_QDRANT_OUTSIDE:-0}" == "1" && "${2:-}" == "qdrant" ]]; then
                echo "qdrant is outside compose; start qdrant.service at the console (docs/playbooks/lar-floor.md)" >&2
                exit 1
            fi
            "$SCRIPT_DIR/host/floor/libexec/digest-check.sh" --preflight-service "${2:-}" || exit $?
            ;;
    esac
fi
# <<< lar:S9
# >>> lar:S10
# <<< lar:S10
# >>> lar:S11
# <<< lar:S11
# >>> lar:S12
# <<< lar:S12
# >>> lar:S13
# <<< lar:S13
readonly PROJECT_NAME="LifeForge"
# Legacy internal names (do not rename on an existing install):
#   TU_VM_* environment variables, Compose project/volume prefix tu-vm_*,
#   tu-vm.log, and /tmp/tu-vm-* status files.
# tu-vm.sh is a wrapper that execs this script.
readonly DOCKER_COMPOSE_FILE="docker-compose.yml"
readonly ENV_FILE=".env"
readonly BACKUP_DIR="backups"
readonly LOG_FILE="lifeforge.log"
readonly UPDATE_STATUS_FILE="/tmp/tu-vm-update-status.json"

#
# Service configuration
#
# Tier 1: expected to run for "core" platform usage (energy-friendly defaults)
# Tier 2: on-demand services (do NOT auto-start; controlled via dashboard or lifeforge.sh)
#
readonly TIER1_SERVICES=(
    "postgres"
    "redis"
    "qdrant"
    "tika"
    "minio"
    "tika_minio_processor"
    "open-webui"
    "pihole"
    "nginx"
    "helper_index"
    "langgraph_supervisor"
    "mcp_gateway"
    "litellm"
)

readonly TIER2_SERVICES=(
    "ollama"
    "open_terminal"
    "n8n"
    "n8n_mcp"
    "affine"
    "browserless"
    "mcp-playwright"
    "mcp-filesystem"
    "mcp-fetch"
    "mcp-memory"
    "vikunja"
    "ntfy"
)

# Services that require local image builds (and therefore reliable external DNS)
readonly BUILD_REQUIRED_SERVICES=(
    "mcp_gateway"
    "langgraph_supervisor"
    "tika_minio_processor"
    "mcp-playwright"
    "mcp-filesystem"
    "mcp-fetch"
    "mcp-memory"
)

# Official upstream services that are safe to auto-update from registries.
# Custom/self-managed services are intentionally excluded.
readonly OFFICIAL_UPDATE_SERVICES=(
    "postgres"
    "redis"
    "qdrant"
    "ollama"
    "open-webui"
    "n8n"
    "n8n_mcp"
    "tika"
    "minio"
    "affine"
    "affine_migration"
    "affine_postgres"
    "affine_redis"
    "browserless"
    "pihole"
    "nginx"
    "vikunja"
    "ntfy"
)

# Service -> upstream tag + compose image base used to refresh pinned digests during update.
readonly OFFICIAL_UPDATE_IMAGE_PAIRS=(
    "postgres|postgres:15-alpine|postgres"
    "redis|redis:alpine|redis"
    "qdrant|qdrant/qdrant:latest|qdrant/qdrant"
    "ollama|ollama/ollama:latest|ollama/ollama"
    "open_terminal|ghcr.io/open-webui/open-terminal:latest|ghcr.io/open-webui/open-terminal"
    "litellm|ghcr.io/berriai/litellm:main-stable|ghcr.io/berriai/litellm"
    "open-webui|ghcr.io/open-webui/open-webui:latest|ghcr.io/open-webui/open-webui"
    "n8n|n8nio/n8n:latest|n8nio/n8n"
    "n8n_mcp|ghcr.io/czlonkowski/n8n-mcp:latest|ghcr.io/czlonkowski/n8n-mcp"
    "tika|apache/tika:latest|apache/tika"
    "minio|minio/minio:latest|minio/minio"
    "affine|ghcr.io/toeverything/affine:stable|ghcr.io/toeverything/affine"
    "affine_migration|ghcr.io/toeverything/affine:stable|ghcr.io/toeverything/affine"
    "affine_postgres|pgvector/pgvector:pg16|pgvector/pgvector"
    "affine_redis|redis:alpine|redis"
    "browserless|ghcr.io/browserless/chromium:v2.46.0|ghcr.io/browserless/chromium"
    "pihole|pihole/pihole:latest|pihole/pihole"
    "nginx|nginx:alpine|nginx"
    "vikunja|vikunja/vikunja:0.24.6|vikunja/vikunja"
    "ntfy|binwiederhier/ntfy:v2.11.0|binwiederhier/ntfy"
)

# Map compose service name -> container_name (when it doesn't follow ai_<service>)
declare -A SERVICE_CONTAINER=(
    ["postgres"]="postgres"
    ["redis"]="redis"
    ["qdrant"]="qdrant"
    ["ollama"]="ollama"
    ["open-webui"]="openwebui"
    ["n8n"]="n8n"
    ["n8n_mcp"]="n8n_mcp"
    ["pihole"]="pihole"
    ["nginx"]="nginx"
    ["helper_index"]="helper_index"
    ["tika"]="tika"
    ["minio"]="minio"
    ["tika_minio_processor"]="tika_minio_processor"
    ["affine"]="affine"
    ["mcp_gateway"]="mcp_gateway"
    ["langgraph_supervisor"]="langgraph_supervisor"
    ["browserless"]="browserless"
    ["mcp-playwright"]="mcp_playwright"
    ["mcp-filesystem"]="mcp_filesystem"
    ["mcp-fetch"]="mcp_fetch"
    ["mcp-memory"]="mcp_memory"
    ["vikunja"]="vikunja"
    ["ntfy"]="ntfy"
)

# =============================================================================
# ACCESS CONTROL (IP ALLOWLIST)
# =============================================================================

readonly NGINX_ALLOWLIST_FILE="nginx/dynamic/control_allowlist.conf"

reload_nginx() {
    # Reload nginx config/includes without full restart
    docker kill -s HUP nginx >/dev/null 2>&1 || true
}

whitelist_list() {
    if [[ ! -f "$NGINX_ALLOWLIST_FILE" ]]; then
        echo "Allowlist file not found: $NGINX_ALLOWLIST_FILE"
        return 1
    fi
    echo "Allowed IPs/CIDRs:"
    python3 - <<'PY' "$NGINX_ALLOWLIST_FILE"
import sys
from pathlib import Path
import ipaddress

p = Path(sys.argv[1])
for line in p.read_text().splitlines():
    line = line.strip()
    if not line.startswith("allow "):
        continue
    raw = line[len("allow "):].strip().rstrip(";").strip()
    try:
        if "/" in raw:
            print(str(ipaddress.ip_network(raw, strict=False)))
        else:
            print(str(ipaddress.ip_address(raw)))
    except Exception:
        continue
PY
}

# Validate an allowlist IP/CIDR (passed as argv, never interpolated into code).
# Rejects overly broad prefixes (< /8 IPv4, < /32 IPv6, incl. /0).
validate_allowlist_entry() {
    local ip="$1"
    if ! python3 - "$ip" <<'PY' >/dev/null 2>&1
import ipaddress, sys
raw = sys.argv[1]
if "/" in raw:
    net = ipaddress.ip_network(raw, strict=False)
    if net.prefixlen < (8 if net.version == 4 else 32):
        sys.exit(1)
else:
    ipaddress.ip_address(raw)
PY
    then
        error "Invalid IP/CIDR (or prefix too broad; min /8 IPv4, /32 IPv6): $ip"
    fi
}

whitelist_add() {
    local ip="${1:-}"
    if [[ -z "$ip" ]]; then
        # Auto-detect the local IP of the machine running this script (best effort).
        # This is useful when running lifeforge.sh from a local terminal (non-SSH workflows).
        ip=$(get_vm_ip 2>/dev/null || true)
        if [[ -z "$ip" ]]; then
            # Fallback to public IP if local detection fails
            ip=$(curl -fsS --max-time 3 https://api.ipify.org 2>/dev/null || true)
        fi
        if [[ -z "$ip" ]]; then
            error "No IP provided and could not auto-detect IP. Usage: ./$SCRIPT_NAME whitelist-add <ip>"
        fi
        info "Auto-detected IP: $ip"
    fi

    validate_allowlist_entry "$ip"

    # Prefer writing via helper container when the host file is root-owned.
    if docker exec helper_index test -w /nginx-dynamic 2>/dev/null; then
        docker exec -i helper_index python3 - "$ip" <<'PY'
import sys
from pathlib import Path
import ipaddress

path = Path("/nginx-dynamic/control_allowlist.conf")
raw = sys.argv[1]
entry = str(ipaddress.ip_network(raw, strict=False)) if "/" in raw else str(ipaddress.ip_address(raw))

def normalize(v):
    v = v.strip()
    try:
        if "/" in v:
            return str(ipaddress.ip_network(v, strict=False))
        return str(ipaddress.ip_address(v))
    except Exception:
        return None

existing = []
if path.exists():
    for ln in path.read_text().splitlines():
        ln = ln.strip()
        if ln.startswith("allow "):
            n = normalize(ln[len("allow "):].strip().rstrip(";"))
            if n:
                existing.append(n)

if entry not in existing:
    existing.append(entry)

header = [
    "# Dynamic allowlist for landing, /status/*, /control/* (/whitelist* is token-gated, not IP-gated)",
    "# Managed by helper_index and/or lifeforge.sh.",
    "#",
    "# Format:",
    "#   allow 192.0.2.10;",
    "#   allow 2001:db8::1;",
    "#   deny all;",
    "",
]
tmp = path.with_suffix(path.suffix + ".tmp")
tmp.write_text(chr(10).join(header + [f"allow {x};" for x in existing] + ["deny all;", ""]))
tmp.replace(path)
print("ok", entry)
PY
    else
        mkdir -p "$(dirname "$NGINX_ALLOWLIST_FILE")"
        python3 - <<'PY' "$NGINX_ALLOWLIST_FILE" "$ip"
import sys
from pathlib import Path
import ipaddress

path = Path(sys.argv[1])
raw = sys.argv[2]
entry = str(ipaddress.ip_network(raw, strict=False)) if "/" in raw else str(ipaddress.ip_address(raw))

def normalize(v):
    v = v.strip()
    try:
        if "/" in v:
            return str(ipaddress.ip_network(v, strict=False))
        return str(ipaddress.ip_address(v))
    except Exception:
        return None

existing = []
if path.exists():
    for ln in path.read_text().splitlines():
        ln = ln.strip()
        if ln.startswith("allow "):
            n = normalize(ln[len("allow "):].strip().rstrip(";"))
            if n:
                existing.append(n)

if entry not in existing:
    existing.append(entry)

header = [
    "# Dynamic allowlist for landing, /status/*, /control/* (/whitelist* is token-gated, not IP-gated)",
    "# Managed by helper_index and/or lifeforge.sh.",
    "#",
    "# Format:",
    "#   allow 192.0.2.10;",
    "#   allow 2001:db8::1;",
    "#   deny all;",
    "",
]
tmp = path.with_suffix(path.suffix + ".tmp")
tmp.write_text("\n".join(header + [f"allow {x};" for x in existing] + ["deny all;", ""]))
tmp.replace(path)
PY
    fi

    reload_nginx
    info "Added to allowlist: $ip (nginx reloaded)"
}

whitelist_remove() {
    local ip="${1:-}"
    if [[ -z "$ip" ]]; then
        error "Usage: ./$SCRIPT_NAME whitelist-remove <ip>"
    fi
    validate_allowlist_entry "$ip"
    if [[ ! -f "$NGINX_ALLOWLIST_FILE" ]]; then
        error "Allowlist file not found: $NGINX_ALLOWLIST_FILE"
    fi

    if docker exec helper_index test -w /nginx-dynamic 2>/dev/null; then
        docker exec -i helper_index python3 - "$ip" <<'PY'
import sys
from pathlib import Path
import ipaddress

path = Path("/nginx-dynamic/control_allowlist.conf")
raw = sys.argv[1]
target = str(ipaddress.ip_network(raw, strict=False)) if "/" in raw else str(ipaddress.ip_address(raw))

def normalize(v):
    v = v.strip()
    try:
        if "/" in v:
            return str(ipaddress.ip_network(v, strict=False))
        return str(ipaddress.ip_address(v))
    except Exception:
        return None

existing = []
if path.exists():
    for ln in path.read_text().splitlines():
        ln = ln.strip()
        if ln.startswith("allow "):
            n = normalize(ln[len("allow "):].strip().rstrip(";"))
            if n and n != target:
                existing.append(n)

header = [
    "# Dynamic allowlist for landing, /status/*, /control/* (/whitelist* is token-gated, not IP-gated)",
    "# Managed by helper_index and/or lifeforge.sh.",
    "#",
    "# Format:",
    "#   allow 192.0.2.10;",
    "#   allow 2001:db8::1;",
    "#   deny all;",
    "",
]
tmp = path.with_suffix(path.suffix + ".tmp")
tmp.write_text(chr(10).join(header + [f"allow {x};" for x in existing] + ["deny all;", ""]))
tmp.replace(path)
PY
    else
        python3 - <<'PY' "$NGINX_ALLOWLIST_FILE" "$ip"
import sys
from pathlib import Path
import ipaddress

path = Path(sys.argv[1])
raw = sys.argv[2]
target = str(ipaddress.ip_network(raw, strict=False)) if "/" in raw else str(ipaddress.ip_address(raw))

def normalize(v):
    v = v.strip()
    try:
        if "/" in v:
            return str(ipaddress.ip_network(v, strict=False))
        return str(ipaddress.ip_address(v))
    except Exception:
        return None

existing = []
if path.exists():
    for ln in path.read_text().splitlines():
        ln = ln.strip()
        if ln.startswith("allow "):
            n = normalize(ln[len("allow "):].strip().rstrip(";"))
            if n and n != target:
                existing.append(n)

header = [
    "# Dynamic allowlist for landing, /status/*, /control/* (/whitelist* is token-gated, not IP-gated)",
    "# Managed by helper_index and/or lifeforge.sh.",
    "#",
    "# Format:",
    "#   allow 192.0.2.10;",
    "#   allow 2001:db8::1;",
    "#   deny all;",
    "",
]
tmp = path.with_suffix(path.suffix + ".tmp")
tmp.write_text("\n".join(header + [f"allow {x};" for x in existing] + ["deny all;", ""]))
tmp.replace(path)
PY
    fi
    reload_nginx
    info "Removed from allowlist: $ip (nginx reloaded)"
}

# =============================================================================
# LOGGING SYSTEM
# =============================================================================

# Log levels
readonly LOG_LEVEL_DEBUG=0
readonly LOG_LEVEL_INFO=1
readonly LOG_LEVEL_WARN=2
readonly LOG_LEVEL_ERROR=3

# Default log level (accepts either numeric or named values, e.g. "INFO")
LOG_LEVEL=${LOG_LEVEL:-$LOG_LEVEL_INFO}
case "${LOG_LEVEL^^}" in
    DEBUG) LOG_LEVEL=$LOG_LEVEL_DEBUG ;;
    INFO)  LOG_LEVEL=$LOG_LEVEL_INFO ;;
    WARN|WARNING) LOG_LEVEL=$LOG_LEVEL_WARN ;;
    ERROR) LOG_LEVEL=$LOG_LEVEL_ERROR ;;
esac

# Fallback to INFO if LOG_LEVEL is not numeric after normalization
if ! [[ "$LOG_LEVEL" =~ ^[0-9]+$ ]]; then
    LOG_LEVEL=$LOG_LEVEL_INFO
fi

# Docker `.env` may redefine LOG_LEVEL as a name (e.g. INFO) when sourced later; keep numeric threshold for lifeforge.sh logging.
SCRIPT_LOG_LEVEL=$LOG_LEVEL

# Colors for output
readonly RED='\033[0;31m'
readonly GREEN='\033[0;32m'
readonly YELLOW='\033[1;33m'
readonly BLUE='\033[0;34m'
readonly PURPLE='\033[0;35m'
readonly CYAN='\033[0;36m'
readonly WHITE='\033[1;37m'
readonly NC='\033[0m' # No Color

# Icons
readonly ICON_SUCCESS="✓"
readonly ICON_WARNING="⚠️"
readonly ICON_ERROR="❌"
readonly ICON_INFO="ℹ️"
readonly ICON_DEBUG="🔍"
readonly ICON_SECURE="🔒"
readonly ICON_PUBLIC="🔓"
readonly ICON_LOCKED="🚫"

# Logging functions
log() {
    local level="$1"
    shift
    local message="$*"
    local timestamp=$(date '+%Y-%m-%d %H:%M:%S')
    local level_name=""
    local color=""
    local icon=""
    
    case $level in
        $LOG_LEVEL_DEBUG)
            level_name="DEBUG"
            color="$CYAN"
            icon="$ICON_DEBUG"
            ;;
        $LOG_LEVEL_INFO)
            level_name="INFO"
            color="$GREEN"
            icon="$ICON_SUCCESS"
            ;;
        $LOG_LEVEL_WARN)
            level_name="WARN"
            color="$YELLOW"
            icon="$ICON_WARNING"
            ;;
        $LOG_LEVEL_ERROR)
            level_name="ERROR"
            color="$RED"
            icon="$ICON_ERROR"
            ;;
    esac
    
    # Only show if log level is appropriate
    if [[ $level -ge $SCRIPT_LOG_LEVEL ]]; then
        echo -e "${color}${icon} [${timestamp}] ${level_name}: ${message}${NC}"
    fi
    
    # Always log to file
    echo "[${timestamp}] ${level_name}: ${message}" >> "$LOG_FILE"
}

debug() { log $LOG_LEVEL_DEBUG "$@"; }
info() { log $LOG_LEVEL_INFO "$@"; }
warn() { log $LOG_LEVEL_WARN "$@"; }
error() { log $LOG_LEVEL_ERROR "$@"; exit 1; }

# Success-level helper (alias to info with success styling)
success() { info "$@"; }

# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

# Check if running as root
check_root() {
    if [[ $EUID -ne 0 ]]; then
        error "This command requires root privileges. Run: sudo ./$SCRIPT_NAME $1"
    fi
}

# Check if Docker is running
check_docker() {
    if ! docker info >/dev/null 2>&1; then
        error "Docker is not running or not accessible. Please start Docker first."
    fi
}

# Check if docker-compose is available
check_docker_compose() {
    if ! command -v docker-compose >/dev/null 2>&1 && ! docker compose version >/dev/null 2>&1; then
        error "Docker Compose is not installed or not accessible."
    fi
}

is_build_required_service() {
    local svc="${1:-}"
    for s in "${BUILD_REQUIRED_SERVICES[@]}"; do
        if [[ "$s" == "$svc" ]]; then
            return 0
        fi
    done
    return 1
}

print_dns_recovery_hint() {
    cat <<EOF
Run this host-level DNS fix:
  sudo rm -f /etc/resolv.conf && printf "nameserver ${HOST_IP:-127.0.0.1}\nnameserver 86.54.11.13\n" | sudo tee /etc/resolv.conf >/dev/null && sudo systemctl restart docker
EOF
}

check_dns_resolver_guard() {
    local strict="${1:-false}" # true|false

    if [[ "${TU_VM_SKIP_DNS_GUARD:-0}" == "1" ]]; then
        warn "DNS guard skipped (TU_VM_SKIP_DNS_GUARD=1)"
        return 0
    fi

    local issue=0
    local resolv="/etc/resolv.conf"
    local nameserver_count=0
    local linked_target=""
    local resolved_target=""

    if [[ -L "$resolv" ]]; then
        linked_target="$(readlink "$resolv" 2>/dev/null || true)"
        resolved_target="$(readlink -f "$resolv" 2>/dev/null || true)"
        if [[ -z "$resolved_target" ]] || [[ ! -e "$resolved_target" ]]; then
            issue=1
            warn "DNS resolver appears broken: $resolv -> ${linked_target:-<unknown>} (missing target)"
        fi
    elif [[ ! -f "$resolv" ]]; then
        issue=1
        warn "DNS resolver file not found: $resolv"
    fi

    if [[ -f "$resolv" ]]; then
        nameserver_count="$(awk '/^nameserver[[:space:]]+/ {c++} END {print c+0}' "$resolv" 2>/dev/null || echo 0)"
        if [[ "$nameserver_count" -eq 0 ]]; then
            issue=1
            warn "No nameserver entries found in $resolv"
        fi
    fi

    # Probe public DNS resolution used during image pulls/builds.
    if ! getent hosts registry-1.docker.io >/dev/null 2>&1; then
        issue=1
        warn "Cannot resolve registry-1.docker.io from host resolver"
    fi

    if [[ "$issue" -eq 1 ]]; then
        warn "Image pulls/builds may fail due to DNS resolver issues."
        print_dns_recovery_hint
        if [[ "$strict" == "true" ]]; then
            error "Aborting due to DNS resolver guard (set TU_VM_SKIP_DNS_GUARD=1 to bypass)."
        fi
    fi

    return 0
}

# Get Docker Compose command
get_docker_compose_cmd() {
    if command -v docker-compose >/dev/null 2>&1; then
        echo "docker-compose"
    else
        echo "docker compose"
    fi
}

# Check if .env file exists
env_has_insecure_values() {
    if [[ ! -f "$ENV_FILE" ]]; then
        return 1
    fi

    awk -F= '
    /^[[:space:]]*#/ { next }
    /^[[:space:]]*$/ { next }
    index($0, "=") == 0 { next }
    {
        value = $0
        sub(/^[^=]*=/, "", value)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
        gsub(/^"|"$/, "", value)
        gsub(/^'\''|'\''$/, "", value)

        if (value ~ /^CHANGE_ME/ ||
            value == "ai_password_2024" ||
            value == "redis_password_2024" ||
            value == "minio123456" ||
            value == "admin123" ||
            value == "affine_change_me") {
            found = 1
        }
    }
    END { exit(found ? 0 : 1) }
    ' "$ENV_FILE"
}

check_env_file() {
    if [[ ! -f "$ENV_FILE" ]]; then
        warn ".env file not found. Creating from env.example..."
        if [[ -f "env.example" ]]; then
            cp env.example "$ENV_FILE"
            info "Created .env file from env.example."
            
            # Check for default passwords and generate secrets automatically
            if env_has_insecure_values; then
                warn "Default passwords detected! Generating secure secrets automatically..."
                generate_secrets
            else
                info "Please review and configure your .env file as needed."
            fi
        else
            error ".env file not found and no env.example available."
        fi
    else
        # Check existing .env file for default passwords
        if env_has_insecure_values; then
            warn "Default passwords detected in existing .env file!"
            warn "Run './lifeforge.sh generate-secrets' to generate secure passwords."
        fi
    fi

    # Ensure AFFiNE DB password exists because compose requires it explicitly.
    # This keeps credentials out of git while still enabling one-command startup.
    if ! grep -qE "^AFFINE_DB_PASSWORD=" "$ENV_FILE"; then
        # Clean malformed inline leftovers (e.g. appended without a preceding newline)
        # before writing a proper standalone key.
        sed -i 's/AFFINE_DB_PASSWORD=[^[:space:]]*//g' "$ENV_FILE"

        local affine_pass
        affine_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
        printf "\nAFFINE_DB_PASSWORD=%s\n" "$affine_pass" >> "$ENV_FILE"
        chmod 600 "$ENV_FILE" 2>/dev/null || true
        info "Added missing AFFINE_DB_PASSWORD to .env"
    fi
}

# Ensure HOST_IP is configured in .env (auto-detect if missing or placeholder)
ensure_host_ip_configured() {
    if [[ ! -f "$ENV_FILE" ]]; then
        return 0  # Will be created by check_env_file
    fi
    
    # Check if HOST_IP is missing, empty, or looks like a placeholder
    local current_ip=""
    if grep -qE "^HOST_IP=" "$ENV_FILE"; then
        current_ip=$(grep -E "^HOST_IP=" "$ENV_FILE" | sed -E 's/^HOST_IP=//' | tr -d '"' | tr -d "'")
    fi
    
    # If missing, empty, or looks like placeholder (10.211.55.x is likely a VM default)
    if [[ -z "$current_ip" ]] || [[ "$current_ip" == "10.211.55.12" ]] || [[ "$current_ip" == "CHANGE_ME"* ]]; then
        local detected_ip
        detected_ip=$(get_vm_ip 2>/dev/null || echo "")
        
        if [[ -n "$detected_ip" ]]; then
            info "Auto-detecting HOST_IP: $detected_ip"
            if grep -qE "^HOST_IP=" "$ENV_FILE"; then
                # Update existing HOST_IP
                sed -i "s|^HOST_IP=.*|HOST_IP=$detected_ip|" "$ENV_FILE"
            else
                # Add HOST_IP if missing
                echo "HOST_IP=$detected_ip" >> "$ENV_FILE"
            fi
            info "✅ HOST_IP configured in .env"
        else
            warn "Could not auto-detect HOST_IP. Please set HOST_IP in .env manually."
        fi
    fi
}

# Ensure nginx dynamic allowlist file exists for startup
ensure_nginx_allowlist_file() {
    mkdir -p "$(dirname "$NGINX_ALLOWLIST_FILE")" 2>/dev/null || true
    if [[ ! -w "$(dirname "$NGINX_ALLOWLIST_FILE")" ]]; then
        warn "Nginx dynamic dir is not writable: $(dirname "$NGINX_ALLOWLIST_FILE")"
        warn "Skipping allowlist bootstrap from script (container may manage this file)."
        return 0
    fi
    if [[ ! -f "$NGINX_ALLOWLIST_FILE" ]]; then
        cat > "$NGINX_ALLOWLIST_FILE" <<'EOF'
# Dynamic allowlist for landing, /status/*, /control/* (/whitelist* is token-gated, not IP-gated)
# Managed by helper_index and/or lifeforge.sh.
#
# Format:
#   allow 192.0.2.10;
#   allow 2001:db8::1;
#   deny all;

deny all;
EOF
        info "Created nginx allowlist file: $NGINX_ALLOWLIST_FILE"
    fi
    local published_apps_file="nginx/dynamic/published-apps.conf"
    if [[ ! -f "$published_apps_file" ]]; then
        cat > "$published_apps_file" <<'EOF'
# Published apps under lf.lan. Managed by helper_index.
# One label each. DNS wildcard already points at this host; do not edit Pi-hole.
#
# No apps published.
EOF
        info "Created nginx published apps file: $published_apps_file"
    fi
}

# Resolve MinIO root password for scripts that run outside compose env substitution.
# Precedence:
# 1) exported MINIO_ROOT_PASSWORD
# 2) .env MINIO_ROOT_PASSWORD
# 3) default fallback (minio123456)
resolve_minio_password() {
    local pass="${MINIO_ROOT_PASSWORD:-}"
    if [[ -z "$pass" && -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        pass="${MINIO_ROOT_PASSWORD:-}"
    fi
    echo "${pass:-minio123456}"
}

# Get VM IP address
get_vm_ip() {
    ip route get 86.54.11.13 | grep -oP 'src \K\S+' | head -1
}

# Get Tailscale IPv4 address (if tailscale is installed and connected)
get_tailscale_ip() {
    if command -v tailscale >/dev/null 2>&1; then
        tailscale ip -4 2>/dev/null | head -1
    else
        echo ""
    fi
}

# Ensure TAILSCALE_IP is configured in .env when available
ensure_tailscale_ip_configured() {
    if [[ ! -f "$ENV_FILE" ]]; then
        return 0
    fi

    local ts_detected
    ts_detected="$(get_tailscale_ip)"
    if [[ -z "$ts_detected" ]]; then
        return 0
    fi

    local current_ts=""
    if grep -qE "^TAILSCALE_IP=" "$ENV_FILE"; then
        current_ts=$(grep -E "^TAILSCALE_IP=" "$ENV_FILE" | sed -E 's/^TAILSCALE_IP=//' | tr -d '"' | tr -d "'")
    fi

    if [[ -z "$current_ts" ]] || [[ "$current_ts" == "CHANGE_ME"* ]]; then
        if grep -qE "^TAILSCALE_IP=" "$ENV_FILE"; then
            sed -i "s|^TAILSCALE_IP=.*|TAILSCALE_IP=$ts_detected|" "$ENV_FILE"
        else
            echo "TAILSCALE_IP=$ts_detected" >> "$ENV_FILE"
        fi
        info "✅ TAILSCALE_IP configured in .env: $ts_detected"
    fi
}

# Resolve which IP should be published for *.tu.lan records in Pi-hole.
# Priority:
# 1) DNS_RECORD_IP in .env (manual override)
# 2) HOST_IP in .env (keeps LAN clients working by default)
# 3) TAILSCALE_IP in .env
# 4) detected VM IP
resolve_dns_record_ip() {
    local dns_record_ip="${DNS_RECORD_IP:-}"
    local tailscale_ip="${TAILSCALE_IP:-}"
    local host_ip="${HOST_IP:-}"

    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        dns_record_ip="${DNS_RECORD_IP:-$dns_record_ip}"
        tailscale_ip="${TAILSCALE_IP:-$tailscale_ip}"
        host_ip="${HOST_IP:-$host_ip}"
    fi

    if [[ -n "$dns_record_ip" ]]; then
        echo "$dns_record_ip"
    elif [[ -n "$host_ip" ]]; then
        echo "$host_ip"
    elif [[ -n "$tailscale_ip" ]]; then
        echo "$tailscale_ip"
    else
        get_vm_ip
    fi
}

# LAN-facing IP for *.tu.lan dual-stack records (prefer HOST_IP, else routed VM IP).
resolve_lan_dns_ip() {
    local host_ip="${HOST_IP:-}"
    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        host_ip="${HOST_IP:-$host_ip}"
    fi
    if [[ -n "$host_ip" ]]; then
        echo "$host_ip"
        return 0
    fi
    get_vm_ip
}

# Tailscale IPv4 for *.tu.lan dual-stack records (.env or live tailscale CLI).
resolve_tailscale_dns_ip() {
    local ts="${TAILSCALE_IP:-}"
    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        ts="${TAILSCALE_IP:-$ts}"
    fi
    if [[ -n "$ts" ]]; then
        echo "$ts"
        return 0
    fi
    get_tailscale_ip
}

# A-record hostnames for the canonical product domain only (aliases are CNAMEs).
lifeforge_dns_hostnames() {
    local d svc
    d="${DOMAIN:-lf.lan}"
    local names=("$d")
    for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
        names+=("${svc}.${d}")
    done
    names+=("api.minio.${d}")
    printf '%s' "${names[*]}"
}

# Append cname=alias,target lines for apex + service aliases → canonical *.lf.lan.
_lifeforge_append_alias_cnames() {
    local dns_file="$1"
    local product_domain="$2"
    local alias_domains="$3"
    local ad svc
    {
        echo ""
        echo "# Alias CNAMEs → canonical ${product_domain} (Host header still uses typed name)."
    } >> "$dns_file"
    for ad in ${alias_domains//,/ }; do
        [[ -n "$ad" && "$ad" != "$product_domain" ]] || continue
        echo "cname=${ad},${product_domain}" >> "$dns_file"
        for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
            echo "cname=${svc}.${ad},${svc}.${product_domain}" >> "$dns_file"
        done
        echo "cname=api.minio.${ad},api.minio.${product_domain}" >> "$dns_file"
    done
}

# Sync Pi-hole local DNS: A for lf.lan / *.lf.lan; CNAME aliases → lf.lan.
sync_pihole_dns_records() {
    local dns_file="pihole/01-custom.conf"
    local names
    local dns_override=""
    local lan_ip=""
    local ts_ip=""
    local target_ip=""
    local host_line=""
    local product_domain alias_domains
    local cname_json=""
    local ad svc

    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        dns_override="${DNS_RECORD_IP:-}"
    fi
    product_domain="${DOMAIN:-lf.lan}"
    alias_domains="${DOMAIN_ALIASES:-life.lan,lifeforge.lan,forge.lan,tu.lan}"
    names="$(lifeforge_dns_hostnames)"

    # Explicit single IP wins (legacy / VPN-only / manual).
    if [[ -n "$dns_override" ]]; then
        target_ip="$dns_override"
    else
        lan_ip="$(resolve_lan_dns_ip)"
        ts_ip="$(resolve_tailscale_dns_ip)"
    fi

    # Tailscale-primary A records for lf.lan / *.lf.lan.
    # dnsmasq localise-queries is ineffective here: Pi-hole runs in Docker, so queries
    # arrive on the bridge iface and BOTH LAN+TS A records were always returned.
    # Exit-node / cellular clients then prefer unreachable 192.168.x and fail.
    # Publish Tailscale IP only for product names; keep LAN IP for IP-literal hosts
    # (oweb.192.168.x.x) so on-LAN clients can still bookmark the LAN form.
    if [[ -z "$dns_override" && -n "$lan_ip" && -n "$ts_ip" && "$lan_ip" != "$ts_ip" ]]; then
        info "Syncing Pi-hole DNS (*.${product_domain} A -> $ts_ip Tailscale; LAN IP-literals -> $lan_ip)..."
        local lan_extras="" ts_extras=""
        for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
            lan_extras+=" ${svc}.${lan_ip}"
            ts_extras+=" ${svc}.${ts_ip}"
        done
        lan_extras+=" lf.${lan_ip} life.${lan_ip} lifeforge.${lan_ip} forge.${lan_ip} tu.${lan_ip} api.minio.${lan_ip}"
        ts_extras+=" lf.${ts_ip} life.${ts_ip} lifeforge.${ts_ip} forge.${ts_ip} tu.${ts_ip} api.minio.${ts_ip}"
        cat > "$dns_file" <<EOF
# Pi-hole Custom DNS Configuration
# Managed by lifeforge.sh sync_pihole_dns_records()
#
# Canonical domain: ${product_domain} (A records → Tailscale IP only)
# Aliases (CNAME → ${product_domain}): ${alias_domains}
# Exit-node safe: do NOT dual-publish LAN+TS for lf.lan (Docker breaks localise-queries).
# LAN IP-literal hosts (oweb.${lan_ip}, …) remain in the hosts file for on-LAN bookmarks.
# Requires misc.etc_dnsmasq_d=true so this file is loaded (Pi-hole v6).

# Upstream resolver: DNS4EU Protective + Ad Blocking (EU). Never Docker 127.0.0.11 (loops).
# No Google / Cloudflare / Quad9.
server=86.54.11.13

# Canonical wildcards → Tailscale IP (reachable via exit node / tailnet).
address=/.${product_domain}/$ts_ip
address=/${product_domain}/$ts_ip
EOF
        _lifeforge_append_alias_cnames "$dns_file" "$product_domain" "$alias_domains"
        if docker ps --format "{{.Names}}" | grep -q "^pihole$"; then
            # Product names on Tailscale line only; LAN line is IP-literal aliases only.
            docker exec pihole sh -lc "mkdir -p /etc/pihole/hosts && printf '%s\n' \"$ts_ip $names$ts_extras\" \"$lan_ip$lan_extras\" > /etc/pihole/hosts/custom.hosts" >/dev/null 2>&1 || true
            docker exec pihole sh -lc "cp -f /etc/pihole/hosts/custom.hosts /etc/pihole/hosts/tu-lan.hosts 2>/dev/null || true" >/dev/null 2>&1 || true
            docker exec pihole pihole-FTL --config dns.listeningMode ALL >/dev/null 2>&1 || true
            docker exec pihole pihole-FTL --config misc.etc_dnsmasq_d true >/dev/null 2>&1 || true
            # Mirror CNAMEs into FTL config (survives even if dnsmasq.d briefly disabled).
            cname_json="["
            local first=1
            for ad in ${alias_domains//,/ }; do
                [[ -n "$ad" && "$ad" != "$product_domain" ]] || continue
                [[ $first -eq 1 ]] || cname_json+=","
                first=0
                cname_json+="\"${ad},${product_domain}\""
                for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
                    cname_json+=",\"${svc}.${ad},${svc}.${product_domain}\""
                done
                cname_json+=",\"api.minio.${ad},api.minio.${product_domain}\""
            done
            cname_json+="]"
            docker exec pihole pihole-FTL --config dns.cnameRecords "$cname_json" >/dev/null 2>&1 || true
            docker exec pihole pihole reloaddns >/dev/null 2>&1 || true
        fi
        info "✅ Pi-hole DNS records synced (${product_domain} A → $ts_ip + alias CNAMEs)"
        return 0
    fi

    target_ip="${target_ip:-$(resolve_dns_record_ip)}"
    host_line="$target_ip $names"

    if [[ -z "$target_ip" ]]; then
        warn "Could not determine DNS target IP. Skipping Pi-hole DNS record sync."
        return 0
    fi

    info "Syncing Pi-hole DNS records (*.${product_domain} -> $target_ip)..."
    cat > "$dns_file" <<EOF
# Pi-hole Custom DNS Configuration
# Managed by lifeforge.sh sync_pihole_dns_records()
#
# Canonical domain: ${product_domain} (A records)
# Aliases (CNAME → ${product_domain}): ${alias_domains}

# Upstream resolver: DNS4EU Protective + Ad Blocking (EU). Never Docker 127.0.0.11 (loops).
# No Google / Cloudflare / Quad9.
server=86.54.11.13

# Canonical product domain (Nginx reverse proxy)
address=/.${product_domain}/$target_ip
address=/${product_domain}/$target_ip
EOF
    for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
        cat >> "$dns_file" <<EOF
address=/${svc}.${product_domain}/$target_ip
EOF
    done
    cat >> "$dns_file" <<EOF
address=/api.minio.${product_domain}/$target_ip

# IP-style hosts (oweb.<ip>, …)
address=/oweb.${target_ip}/$target_ip
address=/n8n.${target_ip}/$target_ip
address=/affine.${target_ip}/$target_ip
address=/pihole.${target_ip}/$target_ip
address=/ollama.${target_ip}/$target_ip
address=/minio.${target_ip}/$target_ip
address=/api.minio.${target_ip}/$target_ip
address=/tasks.${target_ip}/$target_ip
address=/ntfy.${target_ip}/$target_ip
address=/lf.${target_ip}/$target_ip
address=/life.${target_ip}/$target_ip
address=/forge.${target_ip}/$target_ip
address=/tu.${target_ip}/$target_ip
EOF
    _lifeforge_append_alias_cnames "$dns_file" "$product_domain" "$alias_domains"

    if docker ps --format "{{.Names}}" | grep -q "^pihole$"; then
        docker exec pihole sh -lc "mkdir -p /etc/pihole/hosts && printf '%s\n' \"$host_line\" > /etc/pihole/hosts/custom.hosts && cp -f /etc/pihole/hosts/custom.hosts /etc/pihole/hosts/tu-lan.hosts" >/dev/null 2>&1 || true
        docker exec pihole pihole-FTL --config misc.etc_dnsmasq_d true >/dev/null 2>&1 || true
        cname_json="["
        local first=1
        for ad in ${alias_domains//,/ }; do
            [[ -n "$ad" && "$ad" != "$product_domain" ]] || continue
            [[ $first -eq 1 ]] || cname_json+=","
            first=0
            cname_json+="\"${ad},${product_domain}\""
            for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
                cname_json+=",\"${svc}.${ad},${svc}.${product_domain}\""
            done
            cname_json+=",\"api.minio.${ad},api.minio.${product_domain}\""
        done
        cname_json+="]"
        docker exec pihole pihole-FTL --config dns.cnameRecords "$cname_json" >/dev/null 2>&1 || true
        docker exec pihole pihole reloaddns >/dev/null 2>&1 || true
    fi

    info "✅ Pi-hole DNS records synced"
}

show_dns_client_setup() {
    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
    fi
    local dns_ip
    dns_ip="$(resolve_dns_record_ip)"
    local tailscale_ip
    tailscale_ip="$(get_tailscale_ip)"
    local lan_guess
    lan_guess="$(resolve_lan_dns_ip)"
    local ts_guess
    ts_guess="$(resolve_tailscale_dns_ip)"

    echo -e "${WHITE}DNS Client Setup (No hosts-file needed)${NC}"
    echo "========================================="
    echo ""
    if [[ -n "${DNS_RECORD_IP:-}" ]]; then
        echo "Pi-hole DNS: set per client to this host's LAN or Tailscale IP (port 53)."
        echo "Wildcard local domain: *.lf.lan -> $dns_ip (DNS_RECORD_IP override)"
    elif [[ -n "$lan_guess" && -n "$ts_guess" && "$lan_guess" != "$ts_guess" ]]; then
        echo "Pi-hole DNS (Tailscale-primary A records):"
        echo "  - Nameserver: $ts_guess (Tailscale) or $lan_guess (LAN reach to Pi-hole :53)"
        echo "  - Wildcard *.lf.lan → $ts_guess only (exit-node safe; no dual LAN A)"
        echo "  - On-LAN without Tailscale: use https://$lan_guess/ or oweb.$lan_guess"
        echo "Aliases (life.lan / forge.lan / …) are CNAMEs → lf.lan."
        echo "Set PIHOLE_DNS_BIND_ADDR=0.0.0.0 in .env so UDP/TCP 53 listens on both interfaces."
    else
        echo "Pi-hole DNS server for clients: $dns_ip"
        echo "Wildcard local domain: *.lf.lan -> $dns_ip"
    fi
    echo ""
    echo "What this gives you:"
    echo "  - oweb.lf.lan, tasks.lf.lan, minio.lf.lan, etc. (canonical domain)"
    echo "  - Alias CNAMEs: life.lan / lifeforge.lan / forge.lan / tu.lan → lf.lan"
    echo "  - IP-style hosts: oweb.<lan-or-tailscale-ip> (e.g. oweb.${ts_guess:-100.x.x.x})"
    echo "  - Works on iPad/iPhone/laptops without editing /etc/hosts"
    echo ""
    echo "Option A (recommended): set your ROUTER LAN DNS to:"
    echo "  Primary DNS:   $dns_ip"
    echo "  Secondary DNS: <leave empty, or 86.54.11.13 (DNS4EU) if required>"
    echo ""
    echo "Option B: set DNS per device"
    echo "  - iPad/iPhone: Wi-Fi -> (i) -> Configure DNS -> Manual -> ${ts_guess:-$dns_ip}"
    echo "  - macOS: System Settings -> Network -> DNS -> add $dns_ip"
    echo "  - Windows: Adapter DNS settings -> Preferred DNS = $dns_ip"
    echo ""
    if [[ -n "$ts_guess" ]]; then
        echo "Option C (Tailscale / exit-node clients — required for lf.lan):"
        echo "  Tailscale admin → DNS → Nameservers = $ts_guess (this Pi-hole)"
        echo "  Enable Override local DNS. Without that, exit-node clients keep public DNS"
        echo "  and lf.lan / oweb.lf.lan will not resolve."
        echo "  Per-device test (iPad): Tailscale or Wi-Fi DNS Manual → $ts_guess"
        echo "  DNS-free fallback: https://${ts_guess}:8443/ (Open WebUI) or https://${ts_guess}/ (dashboard)."
        echo ""
    fi
    echo "After changing DNS on clients:"
    echo "  1) Reconnect Wi-Fi / toggle Tailscale DNS"
    echo "  2) Open https://lf.lan and https://oweb.lf.lan"
    echo ""
    echo "Maintenance commands:"
    echo "  - Sync records: ./$SCRIPT_NAME sync-dns"
    echo "  - Pi-hole UI:   https://pihole.lf.lan/admin"
    if [[ -n "$tailscale_ip" ]]; then
        echo ""
        echo "Tailscale note:"
        echo "  - Current Tailscale IP detected: $tailscale_ip"
        echo "  - sync-dns publishes lf.lan A records + alias CNAMEs on LAN and Tailscale IPs."
        echo "  - Exit-node clients must use this Pi-hole as nameserver (admin Override DNS)."
    fi
}

# Generate self-signed SSL certificates for Nginx.
# Pass --force (or FORCE_SSL_REGEN=1) to replace existing certs (e.g. add lf.lan SANs).
generate_ssl_certificates() {
    local ssl_dir="ssl"
    local cert_file="$ssl_dir/nginx.crt"
    local key_file="$ssl_dir/nginx.key"
    local force=0
    if [[ "${1:-}" == "--force" || "${FORCE_SSL_REGEN:-}" == "1" ]]; then
        force=1
    fi

    # Check if certificates already exist
    if [[ -f "$cert_file" && -f "$key_file" && "$force" -eq 0 ]]; then
        debug "SSL certificates already exist"
        return 0
    fi

    info "Generating self-signed SSL certificates for HTTPS..."

    # Create ssl directory if it doesn't exist
    mkdir -p "$ssl_dir"

    local domain="${DOMAIN:-lf.lan}"
    local aliases="${DOMAIN_ALIASES:-life.lan,lifeforge.lan,forge.lan,tu.lan}"
    if [[ -f "$ENV_FILE" ]]; then
        # shellcheck disable=SC1090
        . "$ENV_FILE" 2>/dev/null || true
        domain="${DOMAIN:-lf.lan}"
        aliases="${DOMAIN_ALIASES:-life.lan,lifeforge.lan,forge.lan,tu.lan}"
    fi

    # SAN: product + aliases + wildcards; HOST_IP / TAILSCALE_IP as IP SANs;
    # plus explicit DNS:svc.<ip> for IP-style hosts (browsers ignore DNS:*.<ip>).
    local san="DNS:$domain,DNS:*.$domain,DNS:localhost,IP:127.0.0.1"
    local ad
    for ad in ${aliases//,/ }; do
        [[ -n "$ad" && "$ad" != "$domain" ]] || continue
        san+=",DNS:$ad,DNS:*.$ad"
    done
    local host_ip="${HOST_IP:-}"
    local ts_ip="${TAILSCALE_IP:-}"
    local svc
    local ip
    [[ -z "$host_ip" ]] && host_ip="$(get_vm_ip 2>/dev/null || true)"
    [[ -z "$ts_ip" ]] && ts_ip="$(get_tailscale_ip 2>/dev/null || true)"
    if [[ "$host_ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        san+=",IP:$host_ip"
    fi
    if [[ "$ts_ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && "$ts_ip" != "$host_ip" ]]; then
        san+=",IP:$ts_ip"
    fi
    for ip in "$host_ip" "$ts_ip"; do
        [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        san+=",DNS:lf.$ip,DNS:life.$ip,DNS:forge.$ip,DNS:tu.$ip"
        for svc in oweb auth n8n affine pihole ollama minio tasks ntfy; do
            san+=",DNS:${svc}.${ip}"
        done
        san+=",DNS:api.minio.$ip"
    done

    local tmp_key tmp_cert
    tmp_key="$(mktemp)"
    tmp_cert="$(mktemp)"
    openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
        -keyout "$tmp_key" \
        -out "$tmp_cert" \
        -subj "/C=CH/ST=Zurich/L=Zurich/O=LifeForge/CN=$domain" \
        -addext "subjectAltName=$san" \
        2>/dev/null || {
        rm -f "$tmp_key" "$tmp_cert"
        error "Failed to generate SSL certificates. Please ensure openssl is installed: sudo apt-get install openssl"
        return 1
    }

    mv -f "$tmp_key" "$key_file"
    mv -f "$tmp_cert" "$cert_file"
    chmod 600 "$key_file"
    chmod 644 "$cert_file"

    info "✅ SSL certificates generated successfully (SANs include lf.lan + aliases)"
    warn "⚠️  Using self-signed certificates. Browsers will show security warnings."
    info "   For production, consider using Let's Encrypt or other CA-signed certificates."
}

# Get network prefix
get_network_prefix() {
    local vm_ip=$(get_vm_ip)
    echo "$vm_ip" | cut -d. -f1-3
}

# Get container name for a compose service
get_container_name() {
    local service="$1"
    local c="${SERVICE_CONTAINER[$service]:-}"
    if [[ -n "$c" ]]; then
        echo "$c"
    else
        # Fallback: best effort
        echo "ai_${service}"
    fi
}

# Docker Compose bridge network (project-prefixed, e.g. tu-vm_ai_network)
get_compose_network_name() {
    local container="${1:-minio}"
    local net
    net="$(docker inspect "$container" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' 2>/dev/null | awk '{print $1; exit}')"
    if [[ -n "$net" ]]; then
        echo "$net"
    else
        echo "${COMPOSE_PROJECT_NAME:-tu-vm}_ai_network"
    fi
}

# minio/mc is no longer pullable from Docker Hub; the pinned MinIO server image ships mc.
minio_mc_image() {
    docker inspect minio --format '{{.Config.Image}}' 2>/dev/null || echo "minio/minio:latest"
}

# Run mc against the host-published MinIO API (compose binds 127.0.0.1:9000).
run_minio_mc() {
    local minio_pass="$1"
    shift
    docker run --rm --network host \
        -e "MC_HOST_local=http://admin:${minio_pass}@127.0.0.1:9000" \
        --entrypoint mc "$(minio_mc_image)" "$@"
}

# Check if a service container is healthy (or at least running when no healthcheck exists)
check_service_health() {
    local service="$1"
    local container
    container="$(get_container_name "$service")"

    debug "Checking health of $service ($container)..."

    # Does the container exist?
    if ! docker inspect "$container" >/dev/null 2>&1; then
        debug "$service container not found: $container"
        return 1
    fi

    local running
    running="$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null || echo "false")"
    if [[ "$running" != "true" ]]; then
        return 1
    fi

    local health
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container" 2>/dev/null || echo "none")"
    case "$health" in
        healthy|none)
            return 0
            ;;
        starting)
            return 1
            ;;
        unhealthy)
            return 1
            ;;
        *)
            # Unknown health state; treat running as "ok" to avoid false negatives.
            return 0
            ;;
    esac
}

# Wait for a list of services to be ready
wait_for_services() {
    info "Waiting for services to be ready..."
    local -a services=("$@")
    local -a failed_services=()

    for service in "${services[@]}"; do
        local max_attempts=10
        local attempt=1
        while [[ $attempt -le $max_attempts ]]; do
            if check_service_health "$service"; then
                break
            fi
            debug "Attempt $attempt/$max_attempts: $service not ready yet..."
            sleep 2
            ((attempt++))
        done
        if [[ $attempt -gt $max_attempts ]]; then
            failed_services+=("$service")
        fi
    done

    if [[ ${#failed_services[@]} -gt 0 ]]; then
        warn "Some services failed health checks: ${failed_services[*]}"
        return 1
    fi

    info "All required services are ready!"
    return 0
}

# =============================================================================
# CORE FUNCTIONS
# =============================================================================

# Show script information
show_info() {
    echo -e "${WHITE}${PROJECT_NAME} Control Script${NC}"
    echo -e "${CYAN}Version: ${SCRIPT_VERSION}${NC}"
    echo -e "${CYAN}Script: ${SCRIPT_NAME}${NC}"
    echo -e "${CYAN}Directory: ${SCRIPT_DIR}${NC}"
    echo ""
}

# Show help

# =============================================================================
# LifeForge Tailscale exit node + provider VPN (Gluetun / Proton)
# Host-wide egress: Gluetun network_mode=host so exit-node NAT follows the tunnel.
# =============================================================================

provider_vpn_sync_gluetun_env() {
    # Prefer uploaded vpn/configs/pool/*.conf → gluetun.env; else copy WIREGUARD_* from .env
    python3 "${SCRIPT_DIR}/scripts/vpn_conf_lib.py" --root "${SCRIPT_DIR}/vpn/configs" sync-env --dotenv "${ENV_FILE}" 2>/dev/null || true
}

provider_vpn_credentials_ok() {
    local vpn_type wg_key ovpn_user ovpn_pass
    vpn_type="$(resolve_env_value VPN_TYPE wireguard)"
    vpn_type="${vpn_type,,}"
    wg_key="$(resolve_env_value WIREGUARD_PRIVATE_KEY "")"
    ovpn_user="$(resolve_env_value VPN_USER "")"
    ovpn_pass="$(resolve_env_value VPN_PASSWORD "")"
    if [[ "$vpn_type" == "openvpn" ]]; then
        [[ -n "$ovpn_user" && -n "$ovpn_pass" ]]
        return $?
    fi
    # Uploaded WireGuard conf or derived gluetun.env supersedes empty .env key
    if python3 - <<PY 2>/dev/null
import sys
sys.path.insert(0, "${SCRIPT_DIR}/scripts")
import vpn_conf_lib as v
from pathlib import Path
root = v.configs_root("${SCRIPT_DIR}/vpn/configs")
ok = v.has_wireguard_credentials(root, Path("${ENV_FILE}"))
sys.exit(0 if ok else 1)
PY
    then
        return 0
    fi
    [[ -n "$wg_key" ]]
}

write_provider_vpn_needs_credentials() {
    python3 - <<'PY' || true
import json, datetime
payload = {
  "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
  "provider_up": False,
  "gluetun_running": False,
  "status": "needs_credentials",
  "public_ip": None,
  "interface": None,
  "control_url": "http://127.0.0.1:8000",
  "error": "Upload a WireGuard .conf via VPN & DNS (or set WIREGUARD_PRIVATE_KEY / VPN_USER in .env)",
  "note": "Provider VPN egress (e.g. Proton via Gluetun). Not Tor anonymity.",
  "egress_mode": "host",
}
open("/tmp/lifeforge-provider-vpn.json", "w", encoding="utf-8").write(json.dumps(payload))
print(json.dumps(payload))
PY
}

provider_vpn_status() {
    if ! provider_vpn_credentials_ok && ! docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
        write_provider_vpn_needs_credentials
        return 0
    fi
    bash "${SCRIPT_DIR}/scripts/provider-vpn-status.sh"
}

start_provider_vpn() {
    info "Starting provider VPN (Gluetun profile: provider-vpn)"
    info "Egress mode: host-wide (network_mode: host) — Tailscale exit-node NAT + host default follow the tunnel."
    info "Path: Device → Tailscale → LifeForge → provider VPN → Internet (not Tor anonymity)."

    provider_vpn_sync_gluetun_env

    if ! provider_vpn_credentials_ok; then
        warn "Provider VPN credentials missing"
        warn "Preferred: upload WireGuard .conf on landing VPN & DNS (stored under vpn/configs/pool/)."
        warn "Fallback: set WIREGUARD_PRIVATE_KEY in .env (+ optional VPN_SERVER_COUNTRIES)."
        warn "OpenVPN: set VPN_TYPE=openvpn and VPN_USER / VPN_PASSWORD (Proton OpenVPN/IKEv2)."
        warn "See env.example and vpn/README.md"
        write_provider_vpn_needs_credentials
        return 1
    fi

    local compose_cmd
    compose_cmd="$(get_docker_compose_cmd)"
    # Clear a stopped Gluetun's stacked kill-switch before boot. Doing this
    # after `up` races firewall setup; the post-start fix below only re-pins.
    if ! docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
        if [[ -x "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" ]]; then
            bash "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" || warn "pre-start Tailscale fix reported issues"
        fi
    fi
    # gluetun + vpn_rotator (health failover). Rotator is light; same profile.
    $compose_cmd --profile provider-vpn up -d gluetun vpn_rotator || {
        error "Failed to start gluetun"
        provider_vpn_status || true
        return 1
    }

    info "Waiting for Gluetun control API..."
    local _i
    for _i in 1 2 3 4 5 6 7 8 9 10; do
        if curl -fsS --max-time 2 http://127.0.0.1:8000/v1/publicip/ip >/dev/null 2>&1; then
            break
        fi
        sleep 2
    done
    provider_vpn_status || true

    if curl -fsS --max-time 3 http://127.0.0.1:8000/v1/publicip/ip >/dev/null 2>&1; then
        success "Provider VPN connected (Gluetun). Host/exit-node egress uses the tunnel + kill-switch."
    else
        warn "Gluetun started but not connected yet — check: docker logs gluetun"
        warn "Dashboard shows starting_or_auth_failed until the tunnel is up."
    fi
    # Critical: Gluetun host-mode otherwise blackholes Tailscale CGNAT / exit-node return path.
    if [[ -x "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" ]]; then
        bash "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" || warn "fix-gluetun-tailscale reported issues — exit-node clients may be offline"
    fi
    info "Next: ./$SCRIPT_NAME enable-exit-node  (approve once in Tailscale admin)"
    info "Tailscale DNS: admin Nameservers → this host Tailscale IP (Pi-hole), Override local DNS"
    info "Verify: ./$SCRIPT_NAME verify-vpn-egress"
    info "Playbook: docs/playbooks/lifeforge-exit-node.md"
}

stop_provider_vpn() {
    info "Stopping provider VPN (gluetun + vpn_rotator)"
    local compose_cmd
    compose_cmd="$(get_docker_compose_cmd)"
    $compose_cmd --profile provider-vpn stop vpn_rotator gluetun 2>/dev/null || true
    docker stop vpn_rotator gluetun 2>/dev/null || true
    $compose_cmd --profile provider-vpn rm -f vpn_rotator gluetun 2>/dev/null || true
    docker rm -f vpn_rotator gluetun 2>/dev/null || true
    # Host-mode kill-switch can leave INPUT/OUTPUT policy DROP. Clear policies, but do NOT
    # iptables -F INPUT/OUTPUT — that wipes Tailscale ts-input hooks and drops the control-plane map
    # (node shows "offline"; exit clients see a dead peer). Re-hook Tailscale chains after.
    docker run --rm --privileged --network=host --entrypoint /bin/sh qmcgaw/gluetun:v3.40.0 -c '
      iptables -P OUTPUT ACCEPT
      iptables -P INPUT ACCEPT
      iptables -P FORWARD ACCEPT
      ip6tables -P OUTPUT ACCEPT 2>/dev/null || true
      ip6tables -P INPUT ACCEPT 2>/dev/null || true
      ip6tables -P FORWARD ACCEPT 2>/dev/null || true
      # Drop Gluetun LAN/VPN accept duplicates; leave Docker/Tailscale rules intact
      true
    ' >/dev/null 2>&1 || warn "Could not reset iptables policies after Gluetun stop (check host egress)."
    # Ensure Tailscale filter hooks exist (idempotent). Do not flush ts-* chains.
    docker run --rm --privileged --network=host --entrypoint /bin/sh qmcgaw/gluetun:v3.40.0 -c '
      if iptables -L ts-input -n >/dev/null 2>&1; then
        iptables -C INPUT -j ts-input 2>/dev/null || iptables -I INPUT 1 -j ts-input
      fi
      if iptables -L ts-forward -n >/dev/null 2>&1; then
        iptables -C FORWARD -j ts-forward 2>/dev/null || iptables -I FORWARD 1 -j ts-forward
      fi
      if iptables -t nat -L ts-postrouting -n >/dev/null 2>&1; then
        iptables -t nat -C POSTROUTING -j ts-postrouting 2>/dev/null || iptables -t nat -I POSTROUTING 1 -j ts-postrouting
      fi
      if ip6tables -L ts-input -n >/dev/null 2>&1; then
        ip6tables -C INPUT -j ts-input 2>/dev/null || ip6tables -I INPUT 1 -j ts-input
      fi
      if ip6tables -L ts-forward -n >/dev/null 2>&1; then
        while ip6tables -D FORWARD -j ts-forward 2>/dev/null; do :; done
        ip6tables -I FORWARD 1 -j ts-forward
      fi
      if ip6tables -t nat -L ts-postrouting -n >/dev/null 2>&1; then
        ip6tables -t nat -C POSTROUTING -j ts-postrouting 2>/dev/null || ip6tables -t nat -I POSTROUTING 1 -j ts-postrouting
      fi
    ' >/dev/null 2>&1 || true
    if [[ -x "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" ]]; then
        bash "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" || warn "fix-gluetun-tailscale after VPN stop reported issues"
    fi
    provider_vpn_status || true
    success "Provider VPN stopped. Host egress returns to ISP route (no Gluetun kill-switch)."
}

verify_vpn_egress() {
    info "Verifying provider VPN / egress IP"
    provider_vpn_status || true
    local gluetun_ip host_ip
    gluetun_ip="$(curl -fsS --max-time 5 http://127.0.0.1:8000/v1/publicip/ip 2>/dev/null \
        | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("public_ip") or d.get("ip") or "")' 2>/dev/null || true)"
    host_ip="$(curl -fsS --max-time 8 https://ifconfig.me 2>/dev/null || curl -fsS --max-time 8 https://api.ipify.org 2>/dev/null || true)"
    echo "  Gluetun public IP: ${gluetun_ip:-unavailable}"
    echo "  Host curl egress:  ${host_ip:-unavailable}"
    if [[ -n "$gluetun_ip" && -n "$host_ip" && "$gluetun_ip" == "$host_ip" ]]; then
        success "Host egress matches provider VPN IP (exit-node clients share this egress)."
        return 0
    fi
    if [[ -z "$gluetun_ip" ]]; then
        warn "Provider VPN not connected. Add credentials and run: ./$SCRIPT_NAME start-provider-vpn"
        return 1
    fi
    warn "Host egress IP differs from Gluetun — see playbook (host-network / firewall)."
    return 1
}

enable_exit_node() {
    info "Enabling LifeForge as Tailscale exit node (advertise 0.0.0.0/0 and ::/0)"
    info "Pair with provider VPN: Device → Tailscale → LifeForge → Gluetun → Internet (not Tor)."

    if [[ "$(id -u)" -eq 0 ]]; then
        mkdir -p /etc/sysctl.d
        echo 'net.ipv4.ip_forward = 1' > /etc/sysctl.d/99-lifeforge-forward.conf
        sysctl -w net.ipv4.ip_forward=1 >/dev/null || true
        if command -v tailscale >/dev/null 2>&1; then
            tailscale set --advertise-exit-node
        else
            error "tailscale CLI not found on host"
            return 1
        fi
    else
        warn "No root shell — using privileged Docker to configure host Tailscale/sysctl"
        if ! command -v docker >/dev/null 2>&1; then
            error "Need root or docker to enable exit node. Run: sudo ./$SCRIPT_NAME enable-exit-node"
            return 1
        fi
        docker run --rm --privileged --network=host \
            -v /usr/bin/tailscale:/usr/bin/tailscale:ro \
            -v /var/run/tailscale:/var/run/tailscale \
            -v /etc/sysctl.d:/host-sysctl.d \
            alpine:3.20 sh -c '
                echo "net.ipv4.ip_forward = 1" > /host-sysctl.d/99-lifeforge-forward.conf
                sysctl -w net.ipv4.ip_forward=1 >/dev/null || true
                tailscale set --advertise-exit-node
            ' || {
                error "Failed to advertise exit node"
                return 1
            }
    fi

    if command -v tailscale >/dev/null 2>&1; then
        tailscale status --json > /tmp/lifeforge-tailscale-status.json 2>/dev/null || true
        tailscale debug prefs > /tmp/lifeforge-tailscale-prefs.json 2>/dev/null || true
        local ts_ip
        ts_ip="$(get_tailscale_ip || true)"
        success "Exit node advertised. Tailscale IP: ${ts_ip:-unknown}"
    fi
    warn "Manual step: approve exit node / routes in Tailscale admin console (Machines → approve 0.0.0.0/0)."
    if ! provider_vpn_credentials_ok; then
        warn "Provider VPN not configured — exit traffic uses ISP IP until ./$SCRIPT_NAME start-provider-vpn."
    else
        info "Ensure Gluetun is up: ./$SCRIPT_NAME start-provider-vpn && ./$SCRIPT_NAME verify-vpn-egress"
    fi
    if [[ -x "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" ]] && docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null | grep -qi true; then
        bash "${SCRIPT_DIR}/scripts/fix-gluetun-tailscale.sh" || true
    fi
    local ts_dns
    ts_dns="$(get_tailscale_ip || true)"
    info "Clients: Tailscale → Use exit node → this host."
    info "DNS (required for lf.lan): Tailscale admin → DNS → Nameservers = ${ts_dns:-100.x} (Pi-hole), enable Override DNS."
    info "Playbook: docs/playbooks/lifeforge-exit-node.md"
}

show_help() {
    show_info
    echo "LifeForge control script. ./tu-vm.sh is a compatibility wrapper that forwards here."
    echo "Legacy internal names (do not rename on an existing install): TU_VM_* variables, Docker volumes tu-vm_*, tu-vm.log, /tmp/tu-vm-* status files, DNS suffix tu.lan."
    echo -e "${WHITE}Usage:${NC} ./$SCRIPT_NAME [COMMAND] [OPTIONS]"
    echo ""
    echo -e "${WHITE}Beginner (Recommended):${NC}"
    echo "  quickstart               One-command beginner setup (portable mode)"
    echo "  quickstart --server      One-command full-stack setup"
    echo "  quickstart --no-secure   Skip firewall step (not recommended)"
    echo ""
    echo -e "${WHITE}Setup & Initialization:${NC}"
    echo "  setup                    Complete first-time setup (env, SSL, secrets)"
    echo ""
    echo -e "${WHITE}Basic Commands:${NC}"
    echo "  start                    Start in portable mode (default, low resource)"
    echo "  start --portable         Start portable mode (Tier 1 only, low resource)"
    echo "  start --server           Start server mode (Ollama profile-gated/CPU-only; see TU_VM_SERVER_START_OLLAMA)"
    echo "  start --tier1            Alias for --portable"
    echo "  start --all              Alias for --server"
    echo -e "${WHITE}Runtime Modes:${NC}"
    echo "  portable                 Shortcut for: start --portable"
    echo "  server                   Shortcut for: start --server"
    echo ""

    echo "  stop                     Stop all services"
    echo "  restart                  Restart all services"
    echo "  status                   Show service status"
    echo "  logs [service]           Show service logs"
    echo "  access                   Show access URLs and information"
    echo ""
    echo -e "${WHITE}On-demand Service Control:${NC}"
    echo "  start-service <service>  Start a single service (Tier 2 recommended)"
    echo "  stop-service <service>   Stop a single service (Tier 2 recommended)"
    echo "  start-personal-assistant Start Pocket ID SSO + Personal OS + n8n + landing shell"
    echo "  workshop-up              Start isolated workshop sandbox (no host docker.sock)"
    echo "  workshop-down            Stop workshop sandbox"
    echo ""
    echo -e "${WHITE}Access Control:${NC}"
    echo "  secure                   Enable secure access (recommended)"
    echo "  public                   Enable public access (less secure)"
    echo "  lock                     Block all external access"
    echo ""
    echo -e "${WHITE}Maintenance:${NC}"
    echo "  update                   Self-contained full-stack update (recommended)"
    echo "  update-check             Check available updates (no changes)"
    echo "  update-rollback          Roll back to latest compose backup snapshot"
    echo "  test-update              Test update process (dry run)"
    echo "  install-cron             Install MinIO sync, daily checkup, weekly update crons"
    echo "  backup [name]            Create backup with optional name"
    echo "  restore <file>           Restore from backup file"
    echo "  cleanup                  Clean up old backups and logs"
    echo "  enable-exit-node         Advertise this host as Tailscale exit node"
    echo "  start-provider-vpn       Start Gluetun provider VPN (Proton/WireGuard; profile provider-vpn)"
    echo "  stop-provider-vpn        Stop Gluetun provider VPN"
    echo "  provider-vpn-status      Refresh provider VPN status JSON for dashboard"
    echo "  verify-vpn-egress        Compare Gluetun public IP vs host curl egress"
    echo "  sync-dns                 Sync Pi-hole DNS for *.lf.lan (+ alias CNAMEs)"
    echo "  setup-minio             Setup MinIO buckets for existing installation"
    echo "  dns-clients             Show client/router DNS setup instructions"
    echo ""
    echo -e "${WHITE}Security:${NC}"
    echo "  generate-secrets         Generate secure passwords and keys"
    echo "  validate-security        Validate security configuration"
    echo ""
    echo -e "${WHITE}IP Allowlist:${NC}"
    echo "  whitelist-list           List allowed IPs for control endpoints"
    echo "  whitelist-add [ip]       Add an IP (auto-detect public IP if omitted)"
    echo "  whitelist-remove <ip>    Remove an IP"
    echo ""
    echo -e "${WHITE}Diagnostics:${NC}"
    echo "  health                   Check service health"
    echo "  test                     Test all service endpoints"
    echo "  diagnose                 Run comprehensive diagnostics"
    echo "  doctor [--json]          Quick machine/stack snapshot (does not create .env)"
    echo "  check-config [--strict|--ci]  Static checks (compose, scripts, TLS; optional .env keys)"
    echo "  smoke-test [--live]      Offline compose/shell checks; --live curls HTTPS via nginx"
    echo "  lar-onboard [step]       Resumable ten-minute onboarding (prints host commands; does not apply them)"
    echo "  helper-contract-check    Validate helper JSON + unauthenticated POST returns 401"
    echo "  release-notes [tag]      Print changelog-ready bullets since tag (git-only)"
    echo "  check-openwebui-audio    Validate Open WebUI STT config consistency"
    echo "  fix-openwebui-audio      Repair Open WebUI STT config (DB + Redis)"
    echo "  check-openwebui-websearch Validate Open WebUI web-search loader config"
    echo "  chain-smoke              Run Open WebUI -> MCP -> n8n chain smoke test"
    echo "  info                     Show system information"
    echo ""
    echo -e "${WHITE}PDF Processing:${NC}"
    echo "  pdf-status               Check PDF processing pipeline status"
    echo "  pdf-test                 Test PDF processing with sample file"
    echo "  pdf-logs [service]        Show PDF processing logs (tika/minio/processor)"
    echo "  pdf-reset                Reset PDF processing pipeline"
    echo ""
    echo -e "${WHITE}System:${NC}"
    echo "  version                  Show script version and information"
    echo "  help                     Show this help message"
    echo ""
    echo -e "${WHITE}Security Levels:${NC}"
    echo "  ${ICON_SECURE} SECURE:    Secure access (recommended)"
    echo "  ${ICON_PUBLIC} PUBLIC:    Access from internet"
    echo "  ${ICON_LOCKED} LOCKED:    No external access"
    echo ""
    echo -e "${WHITE}Examples:${NC}"
    echo "  ./$SCRIPT_NAME quickstart               # Beginner one-command setup"
    echo "  ./$SCRIPT_NAME quickstart --server      # Beginner setup with full stack"
    echo "  ./$SCRIPT_NAME start                    # Start in portable mode (default)"
    echo "  ./$SCRIPT_NAME start --portable         # Start in portable mode"
    echo "  ./$SCRIPT_NAME start --server           # Start server mode (Ollama off unless policy says on)"
    echo "  ./$SCRIPT_NAME start --all              # Alias for server mode"
    echo "  ./$SCRIPT_NAME start-service ollama     # Start Tier 2 Ollama (CPU-only, tiny tasks)"
    echo "  ./$SCRIPT_NAME stop-service ollama      # Stop Tier 2 Ollama"
    echo "  ./$SCRIPT_NAME start-service vikunja    # Personal OS tasks (profile personal-os)"
    echo "  ./$SCRIPT_NAME start-service ntfy       # Personal OS notifications (profile personal-os)"
    echo "  # or: docker compose --profile personal-os up -d vikunja ntfy"
    echo "  ./$SCRIPT_NAME start-personal-assistant # SSO + tasks + n8n + assistant landing"
    echo "  ./$SCRIPT_NAME workshop-up              # Safe-space coding sandbox (HITL builds)"
    echo "  ./$SCRIPT_NAME status                   # Check service status"
    echo "  ./$SCRIPT_NAME access                   # Show access URLs"
    echo "  ./$SCRIPT_NAME secure                   # Enable secure access"
    echo "  ./$SCRIPT_NAME backup my-backup         # Create named backup"
    echo "  ./$SCRIPT_NAME restore backup.tar.gz    # Restore from backup"
    echo "  ./$SCRIPT_NAME logs nginx               # Show nginx logs"
    echo "  ./$SCRIPT_NAME pdf-status               # Check PDF processing"
    echo "  ./$SCRIPT_NAME health                   # Check service health"
    echo "  ./$SCRIPT_NAME doctor --json             # Machine-readable snapshot"
    echo "  ./$SCRIPT_NAME check-config --strict    # Fail on warnings"
    echo "  ./$SCRIPT_NAME smoke-test --live        # Curl nginx if stack running"
    echo "  LAR_ONBOARD_DRY_RUN=1 ./$SCRIPT_NAME lar-onboard   # Every step, no host changes"
    echo "  ./$SCRIPT_NAME release-notes v2.0.0      # Commit bullets since tag"
    echo "  ./$SCRIPT_NAME update-check             # Check what can be updated"
    echo "  ./$SCRIPT_NAME update                   # Apply full-stack update flow"
    echo "  ./$SCRIPT_NAME update-rollback          # Roll back latest update"
    echo "  ./$SCRIPT_NAME dns-clients              # Print DNS setup for clients/router"
    echo "  ./$SCRIPT_NAME check-openwebui-audio    # Validate Open WebUI audio STT config"
    echo "  ./$SCRIPT_NAME check-openwebui-websearch # Validate Open WebUI web-search config"
    echo "  ./$SCRIPT_NAME chain-smoke              # Verify oweb->mcp->n8n execution path"
    echo "  ./$SCRIPT_NAME fix-openwebui-audio      # Repair Open WebUI audio STT config"
    echo "  ./$SCRIPT_NAME version                  # Show version info"
}

# Complete first-time setup
setup_platform() {
    info "Running first-time setup for $PROJECT_NAME..."
    
    check_docker
    check_docker_compose
    
    # Step 1: Create .env if missing
    check_env_file
    
    # Step 2: Auto-detect HOST_IP
    ensure_host_ip_configured

    # Step 3: Auto-detect Tailscale IP when available
    ensure_tailscale_ip_configured
    
    # Step 4: Generate secrets if using defaults
    if env_has_insecure_values; then
        info "Generating secure passwords and keys..."
        generate_secrets
    else
        info "Using existing secure credentials"
    fi
    
    # Step 5: Ensure nginx dynamic allowlist exists
    ensure_nginx_allowlist_file

    # Step 6: Sync Pi-hole DNS records for *.tu.lan
    sync_pihole_dns_records

    # Step 7: Generate SSL certificates
    generate_ssl_certificates
    
    info "✅ Setup complete! You can now run: ./$SCRIPT_NAME start"
    echo ""
    show_access_info
}

run_beginner_post_checks() {
    local checks_ok=true
    info "Running beginner safety checks..."

    if ! check_health; then
        checks_ok=false
    fi
    echo ""

    if ! test_endpoints; then
        checks_ok=false
    fi
    echo ""

    if ! check_openwebui_websearch_config; then
        checks_ok=false
    fi
    echo ""

    if [[ "$checks_ok" == true ]]; then
        success "✅ Beginner setup checks passed."
        return 0
    fi

    warn "Some checks reported warnings."
    warn "Run: ./$SCRIPT_NAME diagnose"
    return 1
}

quickstart_beginner() {
    local mode="portable"
    local apply_secure="auto"

    case "${1:-}" in
        --server|server|--all) mode="server" ;;
        --portable|portable|"") mode="portable" ;;
        --no-secure) apply_secure="never" ;;
        --server-no-secure)
            mode="server"
            apply_secure="never"
            ;;
        *)
            error "Unknown quickstart option: ${1:-}. Use --portable, --server, or --no-secure."
            ;;
    esac

    info "Starting beginner quickstart (${mode} mode)..."
    info "This flow prepares secrets, DNS, SSL, starts services, and runs safety checks."

    setup_platform

    if [[ "$mode" == "server" ]]; then
        start_services --server
    else
        start_services --portable
    fi

    if [[ "$apply_secure" == "never" ]]; then
        warn "Skipping secure firewall step (--no-secure selected)."
    else
        if [[ $EUID -eq 0 ]]; then
            enable_secure
        else
            warn "Firewall secure mode requires sudo."
            warn "Run now: sudo ./$SCRIPT_NAME secure"
        fi
    fi

    run_beginner_post_checks || true

    echo ""
    echo -e "${WHITE}Beginner Next Steps:${NC}"
    echo "  1) Open dashboard: https://tu.lan"
    echo "  2) Open AI chat:   https://oweb.tu.lan"
    echo "  3) For iPad/phones: ./$SCRIPT_NAME dns-clients"
    echo "  4) If anything fails: ./$SCRIPT_NAME diagnose"
}

start_single_service() {
    local svc="${1:-}"
    if [[ -z "$svc" ]]; then
        error "Usage: ./$SCRIPT_NAME start-service <service>"
    fi
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    if is_build_required_service "$svc"; then
        check_dns_resolver_guard true
    else
        check_dns_resolver_guard false
    fi
    if [[ "$svc" == "ollama" ]]; then
        info "Starting service: ollama (CPU-only, profile-gated; tiny local fallback)"
    elif [[ "$svc" == "vikunja" || "$svc" == "ntfy" ]]; then
        info "Starting service: $svc (personal-os profile)"
        if [[ "$svc" == "vikunja" ]]; then
            ensure_vikunja_database || warn "Could not ensure Vikunja Postgres DB (create manually if needed)"
        fi
    elif [[ "$svc" == "pocket_id" ]]; then
        info "Starting service: pocket_id (personal-assistant profile)"
        ensure_pocket_id_encryption_key
    else
        info "Starting service: $svc"
    fi
    # Naming the service enables its Compose profile (e.g. ollama -> profiles: [ollama],
    # vikunja/ntfy -> profiles: [personal-os], pocket_id -> personal-assistant)
    $compose_cmd up -d "$svc"
}

# Create shared-Postgres database for Vikunja (idempotent).
ensure_vikunja_database() {
    local db_name user
    db_name="$(resolve_env_value VIKUNJA_DB_NAME vikunja)"
    user="$(resolve_env_value POSTGRES_USER ai_admin)"
    if ! docker ps --format '{{.Names}}' | grep -qx postgres; then
        warn "postgres not running; skip Vikunja DB ensure"
        return 1
    fi
    if docker exec postgres psql -U "$user" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='${db_name}'" 2>/dev/null | grep -q 1; then
        return 0
    fi
    docker exec postgres psql -U "$user" -d postgres -c "CREATE DATABASE ${db_name};" >/dev/null 2>&1 || true
    docker exec postgres psql -U "$user" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='${db_name}'" 2>/dev/null | grep -q 1
}

stop_single_service() {
    local svc="${1:-}"
    if [[ -z "$svc" ]]; then
        error "Usage: ./$SCRIPT_NAME stop-service <service>"
    fi
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    info "Stopping service: $svc"
    $compose_cmd stop "$svc"
}

# Ensure Pocket ID encryption key exists in .env (does not print the value).
ensure_pocket_id_encryption_key() {
    local key
    if [[ ! -f "$ENV_FILE" ]]; then
        error ".env missing. Copy env.example and run ./$SCRIPT_NAME generate-secrets"
    fi
    key="$(resolve_env_value POCKET_ID_ENCRYPTION_KEY "")"
    if [[ -z "$key" || "$key" == "CHANGE_ME_POCKET_ID_ENCRYPTION_KEY" ]]; then
        key="$(openssl rand -base64 32 | tr -d '\n')"
        if grep -qE '^POCKET_ID_ENCRYPTION_KEY=' "$ENV_FILE"; then
            sed -i "s|^POCKET_ID_ENCRYPTION_KEY=.*|POCKET_ID_ENCRYPTION_KEY=${key}|" "$ENV_FILE"
        else
            printf '\nPOCKET_ID_ENCRYPTION_KEY=%s\n' "$key" >> "$ENV_FILE"
        fi
        info "Generated POCKET_ID_ENCRYPTION_KEY in .env"
    fi
    if ! grep -qE '^POCKET_ID_APP_URL=' "$ENV_FILE"; then
        echo "POCKET_ID_APP_URL=https://auth.lf.lan" >> "$ENV_FILE"
    fi
    if ! grep -qE '^WEBUI_URL=' "$ENV_FILE"; then
        echo "WEBUI_URL=https://oweb.lf.lan" >> "$ENV_FILE"
    fi
}

# Personal assistant v1: Pocket ID + Personal OS + n8n (+ nginx reload). SSO client wiring is manual once.
start_personal_assistant() {
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    ensure_pocket_id_encryption_key
    ensure_vikunja_database || warn "Could not ensure Vikunja Postgres DB"
    sync_pihole_dns_records || warn "Pi-hole DNS sync skipped/failed"
    info "Starting personal-assistant (Pocket ID) + personal-os + n8n…"
    $compose_cmd --profile personal-assistant --profile personal-os up -d pocket_id vikunja ntfy n8n n8n_mcp helper_index
    # Recreate open-webui so WEBUI_URL / optional OIDC env are visible (keeps ENABLE_OAUTH_SIGNUP=false until client exists)
    $compose_cmd up -d --force-recreate open-webui nginx helper_index >/dev/null 2>&1 || \
      $compose_cmd up -d open-webui nginx helper_index
    docker exec nginx nginx -t >/dev/null 2>&1 && docker exec nginx nginx -s reload >/dev/null 2>&1 || true
    echo ""
    echo -e "${WHITE}Personal assistant — next steps (≈15 min):${NC}"
    echo "  1) Open https://auth.lf.lan/setup  → create your account + passkey"
    echo "  2) Pocket ID → OIDC Clients → Open WebUI"
    echo "       callback: https://oweb.lf.lan/oauth/oidc/callback"
    echo "  3) Put client id/secret into .env (OAUTH_* / OPENID_PROVIDER_URL), set ENABLE_OAUTH_SIGNUP=true"
    echo "  4) docker compose up -d --force-recreate open-webui"
    echo "  5) Optional Vikunja SSO: create client → ./scripts/render-vikunja-openid.sh → VIKUNJA_OIDC_ENABLED=true"
    echo "  6) Landing shell: https://lf.lan  (chat iframe + artifacts)"
    echo "  7) Workshop (HITL): ./$SCRIPT_NAME workshop-up"
    echo "  Docs: docs/playbooks/personal-assistant.md"
}

workshop_up() {
    info "Starting workshop sandbox (isolated network, no docker.sock)…"
    (cd "$SCRIPT_DIR/workshop" && docker compose up -d --build)
    info "Workshop up. Workspace volume: workshop_data. Propose Dockerfiles under /workspace/proposals; apply is HITL (no auto-build)."
}

workshop_down() {
    info "Stopping workshop sandbox…"
    (cd "$SCRIPT_DIR/workshop" && docker compose down)
}

# Decide whether Ollama should start automatically in server mode.
# Ollama is Compose profile-gated (profiles: [ollama]) and CPU-only (no GPU/NVIDIA devices).
# TU_VM_SERVER_START_OLLAMA values:
# - true/1/yes/on: always start Ollama
# - false/0/no/off: never start Ollama automatically (recommended)
# - auto (default): start only when a GPU is detected (still CPU-only; no device bind)
should_start_ollama_in_server() {
    local pref
    pref="$(resolve_env_value TU_VM_SERVER_START_OLLAMA auto)"
    pref="${pref,,}"
    case "$pref" in
        true|1|yes|on) return 0 ;;
        false|0|no|off) return 1 ;;
        auto|"")
            if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
                return 0
            fi
            return 1
            ;;
        *)
            warn "Invalid TU_VM_SERVER_START_OLLAMA='$pref' in $ENV_FILE; using auto detection"
            if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
                return 0
            fi
            return 1
            ;;
    esac
}

# Start services
start_services() {
    local default_mode
    default_mode="$(resolve_env_value TU_VM_DEFAULT_MODE portable)"
    default_mode="${default_mode,,}"

    local mode="portable"
    case "$default_mode" in
        server|all) mode="server" ;;
        portable|tier1|"") mode="portable" ;;
        *)
            warn "Invalid TU_VM_DEFAULT_MODE='$default_mode' in $ENV_FILE; falling back to portable"
            mode="portable"
            ;;
    esac

    case "${1:-}" in
        --server|server|--all) mode="server"; shift ;;
        --portable|portable|--tier1) mode="portable"; shift ;;
        "") ;;
        *)
            error "Unknown start mode: ${1:-}"
            echo "Usage: ./$SCRIPT_NAME start [--portable|--server]"
            ;;
    esac

    if [[ "$mode" == "server" ]]; then
        info "Starting $PROJECT_NAME services in SERVER mode (full stack)..."
    else
        info "Starting $PROJECT_NAME services in PORTABLE mode (low-resource core)..."
    fi

    check_docker
    check_docker_compose
    check_dns_resolver_guard false
    check_env_file
    ensure_nginx_allowlist_file
    
    # Auto-detect and update HOST_IP in .env if needed
    ensure_host_ip_configured
    # Auto-detect Tailscale IP when available
    ensure_tailscale_ip_configured
    # Keep Pi-hole records aligned with current IP strategy
    sync_pihole_dns_records
    
    # Generate SSL certificates if missing (required for nginx)
    generate_ssl_certificates
    
    local compose_cmd=$(get_docker_compose_cmd)

    if [[ "$mode" == "server" ]]; then
        # Start full stack. Ollama is profile-gated and omitted from default config --services.
        local -a server_services
        mapfile -t server_services < <($compose_cmd config --services)
        if should_start_ollama_in_server; then
            # Explicit name enables the ollama Compose profile (still CPU-only).
            server_services+=("ollama")
            info "Server mode: including Ollama (CPU-only; TU_VM_SERVER_START_OLLAMA enables auto-start)."
        else
            info "Server mode without Ollama (profile-gated; TU_VM_SERVER_START_OLLAMA=false or auto/no-GPU)."
            info "You can still start it manually (CPU-only): ./$SCRIPT_NAME start-service ollama"
        fi
        $compose_cmd up -d "${server_services[@]}"
        # Keep container created for dashboard start/stop when not auto-started.
        if ! should_start_ollama_in_server; then
            $compose_cmd up -d --no-start ollama >/dev/null 2>&1 || true
        fi
    else
        # Start only Tier 1 services, and ensure Tier 2 containers exist but remain stopped
        $compose_cmd up -d "${TIER1_SERVICES[@]}"
        # Naming ollama enables its profile for --no-start create without running it
        $compose_cmd up -d --no-start "${TIER2_SERVICES[@]}" >/dev/null 2>&1 || true
    fi

    # Wait for required services to be ready
    if wait_for_services "${TIER1_SERVICES[@]}"; then
        info "Tier 1 services are ready!"
        # Re-sync now that Pi-hole is running so local hosts entries are applied live.
        sync_pihole_dns_records
        
        # Note: Tier 2 services (n8n, Ollama, AFFiNE, MCP, etc.) can be started on-demand via dashboard
        
        # Setup MinIO buckets for first-time installation
        setup_minio_buckets
        
        # Mount MinIO buckets to host via rclone (transparent S3 filesystem)
        mount_minio_storage

        # Ensure cron-based MinIO sync is installed (idempotent)
        ensure_sync_cron_job
        
        # Ensure daily checkup + weekly stack update cron jobs (idempotent)
        ensure_daily_checkup_cron_job
        ensure_weekly_update_cron_job
        
        show_access_info
    else
        warn "Some services may not be fully ready yet."
        info "Check status with: ./$SCRIPT_NAME status"
    fi
}

# Setup MinIO buckets for first-time installation
setup_minio_buckets() {
    info "Setting up MinIO buckets for first-time installation..."
    
    # Check if MinIO is running
    if ! docker ps --format "{{.Names}}" | grep -q "^minio$"; then
        warn "MinIO container is not running, skipping bucket setup"
        return 0
    fi

    local minio_pass
    minio_pass="$(resolve_minio_password)"
    
    # Wait for MinIO to be ready (probe via mc container; MinIO server image often lacks mc)
    info "Waiting for MinIO to be ready..."
    local max_attempts=30
    local attempt=0
    
    while [ $attempt -lt $max_attempts ]; do
        if run_minio_mc "$minio_pass" ls local >/dev/null 2>&1; then
            break
        fi
        sleep 2
        attempt=$((attempt + 1))
    done
    
    if [ $attempt -eq $max_attempts ]; then
        warn "MinIO is not ready, skipping bucket setup"
        return 0
    fi
    
    # Required buckets
    local buckets=(
        "tika-pipe"
        "n8n-workflows"
        "shared-documents"
        "thumbnails"
        "metadata"
        "processed-documents"
        "kb-public"
        "kb-private"
    )
    
    # Create buckets
    info "Creating required MinIO buckets..."
    for bucket in "${buckets[@]}"; do
        if run_minio_mc "$minio_pass" ls "local/${bucket}" >/dev/null 2>&1; then
            info "Bucket $bucket already exists"
        else
            info "Creating bucket: $bucket"
            run_minio_mc "$minio_pass" mb --ignore-existing "local/${bucket}" >/dev/null 2>&1 || {
                warn "Failed to create bucket $bucket"
            }
        fi
    done
    
    # Create folder structure
    info "Creating folder structure..."
    run_minio_mc "$minio_pass" cp /dev/null "local/tika-pipe/.gitkeep" >/dev/null 2>&1 || true
    run_minio_mc "$minio_pass" cp /dev/null "local/n8n-workflows/inputs/.gitkeep" >/dev/null 2>&1 || true
    run_minio_mc "$minio_pass" cp /dev/null "local/n8n-workflows/outputs/.gitkeep" >/dev/null 2>&1 || true
    run_minio_mc "$minio_pass" cp /dev/null "local/shared-documents/company/.gitkeep" >/dev/null 2>&1 || true
    # Shared general-knowledge corpus (MCP Gateway kb_* tools + Tika watch + oweb/n8n sync)
    run_minio_mc "$minio_pass" cp /dev/null "local/kb-public/general-knowledge/.gitkeep" >/dev/null 2>&1 || true
    run_minio_mc "$minio_pass" cp /dev/null "local/kb-public/.index/.gitkeep" >/dev/null 2>&1 || true
    run_minio_mc "$minio_pass" cp /dev/null "local/kb-private/general-knowledge/.gitkeep" >/dev/null 2>&1 || true
    
    info "✅ MinIO buckets setup complete"
}

# Ensure rclone is installed and mount MinIO buckets to host for transparent S3 storage
mount_minio_storage() {
    # Only meaningful when MinIO is running (Tier 1)
    if ! docker ps --format "{{.Names}}" | grep -q "^minio$"; then
        info "MinIO is not running; skipping rclone mount setup."
        return 0
    fi

    # rclone mount requires root privileges (fuse config, /etc/rclone, /mnt)
    if [[ $EUID -ne 0 ]]; then
        warn "MinIO mount setup requires root. Run: sudo ./$SCRIPT_NAME start-service minio"
        return 0
    fi

    # Resolve MinIO password from env/.env (used for rclone config)
    local minio_pass
    minio_pass="$(resolve_minio_password)"

    info "Configuring transparent MinIO mount (rclone) for host access..."
    
    # Install rclone if missing
    if ! command -v rclone >/dev/null 2>&1; then
        info "Installing rclone..."
        sudo apt-get update -y >/dev/null 2>&1 || true
        sudo apt-get install -y rclone fuse3 >/dev/null 2>&1 || true
        echo "user_allow_other" | sudo tee -a /etc/fuse.conf >/dev/null 2>&1 || true
    fi
    
    # Prepare rclone config directory
    local rclone_conf_dir="/etc/rclone"
    local rclone_conf="$rclone_conf_dir/rclone.conf"
    sudo mkdir -p "$rclone_conf_dir"
    
    # Create/update non-interactive rclone config for MinIO
    if ! sudo grep -q "^\[minio\]" "$rclone_conf" 2>/dev/null; then
        info "Writing rclone config for MinIO..."
        sudo tee "$rclone_conf" >/dev/null <<EOF
[minio]
type = s3
provider = Minio
env_auth = false
access_key_id = admin
secret_access_key = ${minio_pass}
endpoint = http://127.0.0.1:9000
region = us-east-1
EOF
        sudo chmod 600 "$rclone_conf"
    fi
    
    # Create mount points
    local base_mount="/mnt/minio"
    sudo mkdir -p "$base_mount/tika-pipe" "$base_mount/n8n" "$base_mount/shared" "$base_mount/kb-public" "$base_mount/kb-private"
    
    # Mount helper (idempotent)
    mount_minio_bucket() {
        local bucket="$1"; local target="$2"
        if mountpoint -q "$target"; then
            info "Mount already active: $target"
            return 0
        fi
        info "Mounting minio:$bucket -> $target"
        # Use daemon mode, path-style, write cache for compatibility
        sudo rclone mount "minio:$bucket" "$target" \
            --daemon \
            --vfs-cache-mode writes \
            --allow-other \
            --dir-cache-time 30s \
            --poll-interval 0 \
            --attr-timeout 1s \
            --config "$rclone_conf" \
            >/dev/null 2>&1 || warn "Failed to mount $bucket"
    }
    
    # Attempt mounts (buckets created earlier)
    mount_minio_bucket "tika-pipe" "$base_mount/tika-pipe"
    mount_minio_bucket "n8n-workflows" "$base_mount/n8n"
    mount_minio_bucket "shared-documents" "$base_mount/shared"
    mount_minio_bucket "kb-public" "$base_mount/kb-public"
    mount_minio_bucket "kb-private" "$base_mount/kb-private"
    
    info "MinIO mounts ready under $base_mount (if buckets exist)."
}

# Ensure a cron job exists to run the Open WebUI -> MinIO sync script
ensure_sync_cron_job() {
    info "Ensuring cron job for MinIO sync is installed..."

    # No secret in the crontab: sync-openwebui-minio.sh reads MINIO_ROOT_PASSWORD
    # from $ENV_FILE itself (falls back to the minio container env).
    # Log under the repo (a non-root crontab cannot write /var/log).
    mkdir -p "$SCRIPT_DIR/logs"
    local cron_line="*/2 * * * * mkdir -p $SCRIPT_DIR/logs && $SCRIPT_DIR/scripts/sync-openwebui-minio.sh >> $SCRIPT_DIR/logs/sync-openwebui-minio.log 2>&1"

    # Replace any existing sync lines and install idempotently
    local current_cron
    current_cron=$(crontab -l 2>/dev/null || true)
    # Remove old entries referencing the script
    current_cron=$(echo "$current_cron" | sed '/sync-openwebui-minio\.sh/d')
    # Install new line
    (echo "$current_cron"; echo "$cron_line") | crontab -
    info "Cron job installed/updated: $cron_line"
}

# Ensure daily checkup cron job is installed
ensure_daily_checkup_cron_job() {
    info "Ensuring daily checkup cron job is installed..."
    local cron_line="0 9 * * * $SCRIPT_DIR/scripts/daily-checkup.sh"
    local current_cron
    current_cron=$(crontab -l 2>/dev/null || true)
    current_cron=$(echo "$current_cron" | sed '/daily-checkup\.sh/d')
    (echo "$current_cron"; echo "$cron_line") | crontab -
    info "Daily checkup cron job installed/updated: $cron_line"
}

# Daily Open WebUI chat retention: delete chats unused for CHAT_RETENTION_DAYS (default 30).
ensure_chat_prune_cron_job() {
    info "Ensuring daily Open WebUI chat prune cron job is installed..."
    mkdir -p "$SCRIPT_DIR/logs"
    local cron_line="15 4 * * * $SCRIPT_DIR/scripts/prune-openwebui-chats.sh >> $SCRIPT_DIR/logs/prune-openwebui-chats.log 2>&1"
    local current_cron
    current_cron=$(crontab -l 2>/dev/null || true)
    current_cron=$(echo "$current_cron" | sed '/prune-openwebui-chats\.sh/d')
    (echo "$current_cron"; echo "$cron_line") | crontab -
    info "Chat prune cron job installed/updated: $cron_line"
}

# Weekly full-stack update (Sunday 03:30 Europe/Zurich by default).
ensure_weekly_update_cron_job() {
    info "Ensuring weekly stack update cron job is installed..."
    local schedule="${TU_VM_WEEKLY_UPDATE_CRON:-30 3 * * 0}"
    local tz="${TU_VM_WEEKLY_UPDATE_TZ:-Europe/Zurich}"
    local log_file="$SCRIPT_DIR/logs/weekly-update.log"
    mkdir -p "$SCRIPT_DIR/logs"
    chmod +x "$SCRIPT_DIR/scripts/weekly-stack-update.sh" 2>/dev/null || true
    # Debian/Ubuntu cron ignores CRON_TZ, so the default schedule fires hourly on
    # :30 and a guard runs the job only when it is Sunday 03:xx in $tz (DST-safe,
    # independent of the host timezone). '%' must be escaped in crontab.
    # A custom TU_VM_WEEKLY_UPDATE_CRON is used verbatim (host time).
    # mkdir before redirect so a missing logs/ dir cannot abort the job.
    local cron_line
    if [[ -n "${TU_VM_WEEKLY_UPDATE_CRON:-}" ]]; then
        cron_line="$schedule mkdir -p $SCRIPT_DIR/logs && $SCRIPT_DIR/scripts/weekly-stack-update.sh >> $log_file 2>&1"
    else
        cron_line="30 * * * * [ \"\$(TZ=$tz date +\\%u\\%H)\" = 703 ] && mkdir -p $SCRIPT_DIR/logs && $SCRIPT_DIR/scripts/weekly-stack-update.sh >> $log_file 2>&1"
    fi
    local current_cron
    current_cron=$(crontab -l 2>/dev/null || true)
    # Drop old weekly lines plus only the CRON_TZ= line lifeforge.sh itself wrote
    # directly above them; other CRON_TZ/TZ lines belong to the user.
    current_cron=$(echo "$current_cron" | awk '
        { l[NR]=$0 }
        END {
            for (i = 1; i <= NR; i++) {
                if (l[i] ~ /weekly-stack-update\.sh/) continue
                if (l[i] ~ /^CRON_TZ=/ && l[i+1] ~ /weekly-stack-update\.sh/) continue
                print l[i]
            }
        }')
    (echo "$current_cron"; echo "$cron_line") | crontab -
    info "Weekly update cron job installed/updated: $cron_line"
}

# Install or refresh all LifeForge cron jobs (MinIO sync, daily checkup, weekly update).
install_cron_jobs() {
    ensure_sync_cron_job
    ensure_daily_checkup_cron_job
    ensure_chat_prune_cron_job
    ensure_weekly_update_cron_job
    # Best-effort: persist log rotation when install-cron is run as root.
    ensure_docker_log_rotation --no-restart || true
    info "Cron jobs installed. Weekly update log: $SCRIPT_DIR/logs/weekly-update.log"
    if [[ $EUID -ne 0 ]] && ! sudo -n true 2>/dev/null; then
        warn "Weekly update needs root. If cron runs as $(whoami), install:"
        warn "  sudo cp $SCRIPT_DIR/scripts/tu-vm-update.sudoers.example /etc/sudoers.d/tu-vm-update"
        warn "  (edit username/path), then: sudo visudo -cf /etc/sudoers.d/tu-vm-update"
        warn "Docker log rotation also needs root to write /etc/docker/daemon.json"
    fi
}

# Stop services
stop_services() {
    info "Stopping $PROJECT_NAME services..."
    
    local compose_cmd=$(get_docker_compose_cmd)
    $compose_cmd down
    
    info "Services stopped successfully!"
}

# Restart services
restart_services() {
    info "Restarting $PROJECT_NAME services..."
    
    stop_services
    sleep 2
    start_services
}

# Show service status
show_status() {
    echo -e "${WHITE}$PROJECT_NAME Status${NC}"
    echo "=================="
    echo ""
    
    # Docker services
    echo -e "${WHITE}Docker Services:${NC}"
    local compose_cmd=$(get_docker_compose_cmd)
    $compose_cmd ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}"
    echo ""
    
    # Service health
    echo -e "${WHITE}Service Health:${NC}"
    echo -e "  ${WHITE}Tier 1 (required):${NC}"
    for service in "${TIER1_SERVICES[@]}"; do
        if check_service_health "$service" 2>/dev/null; then
            echo -e "    ${GREEN}${ICON_SUCCESS}${NC} $service"
        else
            echo -e "    ${RED}${ICON_ERROR}${NC} $service"
        fi
    done
    echo -e "  ${WHITE}Tier 2 (on-demand):${NC}"
    for service in "${TIER2_SERVICES[@]}"; do
        local container running
        container="$(get_container_name "$service")"
        running="$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null || echo "false")"
        if [[ "$running" == "true" ]]; then
            echo -e "    ${GREEN}${ICON_SUCCESS}${NC} $service (running)"
        else
            echo -e "    ${YELLOW}${ICON_WARNING}${NC} $service (stopped)"
        fi
    done
    local ollama_policy
    ollama_policy="$(resolve_env_value TU_VM_SERVER_START_OLLAMA auto)"
    ollama_policy="${ollama_policy,,}"
    local ollama_policy_msg
    local policy_state_icon="$YELLOW${ICON_WARNING}$NC"
    case "$ollama_policy" in
        true|1|yes|on)
            ollama_policy_msg="auto-start enabled (TU_VM_SERVER_START_OLLAMA=$ollama_policy)"
            policy_state_icon="$GREEN${ICON_SUCCESS}$NC"
            ;;
        false|0|no|off)
            ollama_policy_msg="auto-start disabled (TU_VM_SERVER_START_OLLAMA=$ollama_policy)"
            policy_state_icon="$YELLOW${ICON_WARNING}$NC"
            ;;
        auto|"")
            if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
                ollama_policy_msg="auto-start enabled (GPU detected, TU_VM_SERVER_START_OLLAMA=auto)"
                policy_state_icon="$GREEN${ICON_SUCCESS}$NC"
            else
                ollama_policy_msg="auto-start disabled (no GPU detected, TU_VM_SERVER_START_OLLAMA=auto)"
                policy_state_icon="$YELLOW${ICON_WARNING}$NC"
            fi
            ;;
        *)
            ollama_policy_msg="invalid TU_VM_SERVER_START_OLLAMA='$ollama_policy' (treated as auto)"
            policy_state_icon="$YELLOW${ICON_WARNING}$NC"
            ;;
    esac
    echo -e "  ${WHITE}Server Mode Ollama Policy:${NC}"
    echo -e "    ${policy_state_icon} ${ollama_policy_msg}"
    echo ""
    
    # Access information
    show_access_info
    
    # System information
    show_system_info
}

# Show access information
show_access_info() {
    local vm_ip=$(get_vm_ip)
    local tailscale_ip
    tailscale_ip="$(get_tailscale_ip)"
    
    echo -e "${WHITE}Access URLs:${NC}"
    echo "  Landing:       https://tu.lan (IP fallback: https://$vm_ip)"
    echo "  Open WebUI:    https://oweb.tu.lan"
    echo "  MCP Gateway:   https://oweb.tu.lan/api/mcp/"
    echo "  LangGraph API: https://oweb.tu.lan/api/langgraph/"
    echo "  n8n:           https://n8n.tu.lan"
    echo "  AFFiNE:        https://affine.tu.lan"
    echo "  Pi-hole:       https://pihole.tu.lan/admin"
    echo "  Ollama API:    https://ollama.tu.lan"
    echo "  MinIO Console: https://minio.tu.lan"
    echo "  MinIO API:     https://api.minio.tu.lan"
    if [[ -n "$tailscale_ip" ]]; then
        echo "  Tailscale IP:  https://$tailscale_ip"
    fi
    echo ""
    
    # Check if services are accessible
    if curl -k -s -o /dev/null "https://$vm_ip"; then
        echo -e "  ${GREEN}${ICON_SUCCESS}${NC} Services are accessible"
    else
        echo -e "  ${RED}${ICON_ERROR}${NC} Services may not be accessible"
    fi
}

# Show system information
show_system_info() {
    echo -e "${WHITE}System Information:${NC}"
    echo "  VM IP:       $(get_vm_ip)"
    echo "  Network:     $(get_network_prefix).0/24"
    echo "  Docker:      $(docker --version 2>/dev/null | cut -d' ' -f3 | cut -d',' -f1 || echo 'Not available')"
    echo "  Compose:     $($(get_docker_compose_cmd) version --short 2>/dev/null || echo 'Not available')"
    echo "  Uptime:      $(uptime -p 2>/dev/null || echo 'Not available')"
    echo "  Load:        $(uptime | awk -F'load average:' '{print $2}' || echo 'Not available')"
    echo ""
}

# Show service logs
show_logs() {
    local service="$1"
    
    if [[ -z "$service" ]]; then
        info "Available services:"
        local compose_cmd=$(get_docker_compose_cmd)
        $compose_cmd ps --format "table {{.Name}}\t{{.Status}}"
        echo ""
        echo "Usage: ./$SCRIPT_NAME logs <service_name>"
        return 0
    fi
    
    info "Showing logs for: $service"
    local compose_cmd=$(get_docker_compose_cmd)
    $compose_cmd logs -f --tail=100 "$service"
}

# =============================================================================
# SECURITY FUNCTIONS
# =============================================================================

# Enable secure access
enable_secure() {
    check_root "secure"
    
    info "Enabling secure access..."
    
    # Enable UFW if not already enabled
    ufw --force enable 2>/dev/null || true
    
    # Block public access
    ufw deny 80/tcp 2>/dev/null || true
    ufw deny 443/tcp 2>/dev/null || true
    ufw deny 53/tcp 2>/dev/null || true
    ufw deny 53/udp 2>/dev/null || true
    
    # Allow local network access
    local network_prefix=$(get_network_prefix)
    
    ufw allow from "$network_prefix.0/24" to any port 80 2>/dev/null || true
    ufw allow from "$network_prefix.0/24" to any port 443 2>/dev/null || true
    ufw allow from "$network_prefix.0/24" to any port 53 2>/dev/null || true
    
    # Allow localhost for management
    ufw allow from 127.0.0.1 to any port 8081 2>/dev/null || true
    ufw allow from 127.0.0.1 to any port 6333 2>/dev/null || true
    ufw allow from 127.0.0.1 to any port 11434 2>/dev/null || true
    
    info "Secure access enabled!"
    info "Services are now accessible only from local network"
}

# Enable public access
enable_public() {
    check_root "public"
    
    warn "Enabling public access (less secure)..."
    
    # Enable UFW if not already enabled
    ufw --force enable 2>/dev/null || true
    
    # Allow public access
    ufw allow 80/tcp 2>/dev/null || true
    ufw allow 443/tcp 2>/dev/null || true
    ufw allow 53/tcp 2>/dev/null || true
    ufw allow 53/udp 2>/dev/null || true
    
    info "Public access enabled!"
    warn "⚠️  Services are now accessible from the internet"
}

# Lock all access
lock_access() {
    check_root "lock"
    
    info "Locking all external access..."
    
    # Enable UFW if not already enabled
    ufw --force enable 2>/dev/null || true
    
    # Block all external access
    ufw deny 80/tcp 2>/dev/null || true
    ufw deny 443/tcp 2>/dev/null || true
    ufw deny 53/tcp 2>/dev/null || true
    ufw deny 53/udp 2>/dev/null || true
    
    info "All external access blocked!"
    warn "🚫 Services are only accessible via direct VM access"
}


# =============================================================================
# MAINTENANCE FUNCTIONS
# =============================================================================

# Update system
update_system() {
    check_root "update"
    
    info "Updating $PROJECT_NAME..."
    
    # ============================================================================
    # PHASE 1: Preparation
    # ============================================================================
    
    # Create backup before update
    info "Creating backup before update..."
    local backup_name="pre_update_$(date +%Y%m%d_%H%M%S)"
    create_backup "$backup_name"

    # Persist log rotation before DNS daemon.json merges/restarts below.
    ensure_docker_log_rotation --no-restart || true
    
    # Update OS packages
    info "Updating system packages..."
    apt-get update
    apt-get upgrade -y
    
    # Clean up old packages
    info "Cleaning up old packages..."
    apt-get autoremove -y
    apt-get autoclean
    
    # ============================================================================
    # PHASE 2: DNS Setup (before pulling images)
    # ============================================================================
    
    # Switch to system DNS before pulling images (Pi-hole might be down)
    info "🌐 Switching to system DNS for image pulls..."
    handle_pihole_dns_replacement "stop"
    
    # Verify internet connectivity
    info "Verifying internet connectivity..."
    if ! verify_dns_connectivity; then
        error "Internet connectivity verification failed. Cannot proceed with update."
        error "Please check your network connection and try again."
        exit 1
    fi
    success "Internet connectivity verified"
    
    # ============================================================================
    # PHASE 3: Pull Images and Detect Updates
    # ============================================================================
    
    local compose_cmd=$(get_docker_compose_cmd)
    
    # Capture current runtime state and full service catalog.
    local -a all_services=() running_services=() stopped_services=() build_services=()
    while IFS= read -r svc; do
        [[ -n "$svc" ]] && all_services+=("$svc")
    done < <($compose_cmd config --services 2>/dev/null || true)
    while IFS= read -r svc; do
        [[ -n "$svc" ]] && running_services+=("$svc")
    done < <($compose_cmd ps --services --status running 2>/dev/null || true)
    local running_set
    running_set="$(printf "%s\n" "${running_services[@]}")"
    local chain_gate_required=false
    if printf "%s\n" "$running_set" | grep -qx "n8n" && \
       printf "%s\n" "$running_set" | grep -qx "mcp_gateway" && \
       printf "%s\n" "$running_set" | grep -qx "langgraph_supervisor"; then
        chain_gate_required=true
    fi
    for svc in "${all_services[@]}"; do
        [[ -z "$svc" ]] && continue
        if printf "%s\n" "$running_set" | grep -qx "$svc"; then
            continue
        fi
        stopped_services+=("$svc")
    done

    info "Pulling latest service images and refreshing pinned digests..."
    local spec_file="/tmp/tu-compose-service-specs.txt"
    $compose_cmd config --format json | python3 -c '
import json,sys
cfg=json.load(sys.stdin)
for name, svc in sorted(cfg.get("services", {}).items()):
    image = svc.get("image", "")
    has_build = "yes" if "build" in svc else "no"
    print(f"{name}|{image}|{has_build}")
' > "$spec_file"

    while IFS='|' read -r svc image_ref has_build; do
        if [[ "$has_build" == "yes" ]]; then
            build_services+=("$svc")
            continue
        fi
        if [[ -z "$image_ref" ]]; then
            continue
        fi

        if [[ "$image_ref" == *"@sha256:"* ]]; then
            local source_tag=""
            for pair in "${OFFICIAL_UPDATE_IMAGE_PAIRS[@]}"; do
                local pair_svc="${pair%%|*}"
                if [[ "$pair_svc" == "$svc" ]]; then
                    local rest="${pair#*|}"
                    source_tag="${rest%%|*}"
                    break
                fi
            done
            if [[ -n "$source_tag" ]]; then
                if docker pull "$source_tag" >/dev/null 2>&1; then
                    local new_ref
                    new_ref=$(docker image inspect "$source_tag" --format '{{index .RepoDigests 0}}' 2>/dev/null || true)
                    if [[ -n "$new_ref" ]] && [[ "$new_ref" != "$image_ref" ]]; then
                        python3 - <<PY
import re
path = "$DOCKER_COMPOSE_FILE"
service = "$svc"
new_ref = "$new_ref"
text = open(path, "r", encoding="utf-8").read()
pattern = re.compile(r"(^\\s{2}" + re.escape(service) + r":\\n(?:\\s{4}.*\\n)*?\\s{4}image:\\s*)([^\\n]+)", re.MULTILINE)
m = pattern.search(text)
if m:
    text = text[:m.start(2)] + new_ref + text[m.end(2):]
    open(path, "w", encoding="utf-8").write(text)
PY
                        info "Pinned $svc -> $new_ref"
                    fi
                else
                    warn "Failed to pull source image for pinned service $svc ($source_tag)"
                fi
            else
                warn "Pinned service $svc has no upstream mapping; keeping current digest."
            fi
        else
            if ! docker pull "$image_ref" >/dev/null 2>&1; then
                warn "Failed to pull image for $svc ($image_ref)"
            fi
        fi
    done < "$spec_file"

    if [[ ${#build_services[@]} -gt 0 ]]; then
        info "Rebuilding build-based services..."
        for svc in "${build_services[@]}"; do
            info "Building $svc..."
            if ! $compose_cmd build --pull "$svc" >/dev/null 2>&1; then
                warn "Build failed for $svc"
            fi
        done
    fi

    # ============================================================================
    # PHASE 4: Stop Services
    # ============================================================================
    
    info "Stopping services for update..."
    $compose_cmd down
    
    # ============================================================================
    # PHASE 5: Restore Pi-hole DNS and Start Services
    # ============================================================================
    
    # Restore Pi-hole DNS before starting services
    info "🌐 Restoring Pi-hole DNS configuration..."
    handle_pihole_dns_replacement "start"
    
    info "Starting Tier 1 core services..."
    $compose_cmd up -d "${TIER1_SERVICES[@]}"

    if [[ ${#running_services[@]} -gt 0 ]]; then
        info "Restoring previously running services..."
        $compose_cmd up -d "${running_services[@]}"
    else
        info "No additional services were running before update."
    fi

    info "Refreshing stopped services without starting them..."
    if [[ ${#stopped_services[@]} -gt 0 ]]; then
        for svc in "${stopped_services[@]}"; do
            [[ -z "$svc" ]] && continue
            $compose_cmd up -d --no-start "$svc" 2>/dev/null || warn "Failed to refresh stopped service $svc"
        done
    fi

    if printf "%s\n" "${running_services[@]}" | grep -qx "n8n" && docker inspect n8n --format '{{.State.Running}}' 2>/dev/null | grep -q "true"; then
        info "Refreshing n8n node type definitions after update..."
        if [[ -x "$SCRIPT_DIR/scripts/extract-n8n-node-types.sh" ]]; then
            "$SCRIPT_DIR/scripts/extract-n8n-node-types.sh" >/dev/null 2>&1 || warn "Node type extraction failed; continuing."
        fi
    fi
    
    # ============================================================================
    # PHASE 7: Wait for Services and Verify
    # ============================================================================
    
    local update_healthy=true
    info "Waiting for core services to be ready..."
    if wait_for_services "${TIER1_SERVICES[@]}"; then
        info "All services started successfully after update!"

        # Verify data retention
        info "Verifying data retention..."
        if ! verify_data_retention; then
            update_healthy=false
        fi

        # Validate web-search loader safety rails after update.
        if ! check_openwebui_websearch_config; then
            update_healthy=false
        fi

        # Run strict chain smoke gate only when workflow chain services were running before update.
        if ! run_langgraph_chain_smoke "$chain_gate_required"; then
            update_healthy=false
        fi

        if [[ "$update_healthy" == true ]]; then
            write_update_notification_entry \
                false \
                "Update completed successfully" \
                "Core services, data-retention checks, and chain smoke validation passed."
        else
            write_update_notification_entry \
                false \
                "Update completed with warnings" \
                "One or more post-update checks failed (data retention, web-search config, or chain smoke). Review tu-vm.log."
        fi
        
        # Show update summary
        show_update_summary
        
        show_access_info
    else
        update_healthy=false
        warn "Some services may not be fully ready yet."
        info "Check status with: ./$SCRIPT_NAME status"
        write_update_notification_entry \
            true \
            "Update may be incomplete" \
            "Some services were not ready after update. Run './$SCRIPT_NAME status' and inspect logs."
    fi
    
    # ============================================================================
    # PHASE 8: Cleanup (always reclaim image/builder space after updates)
    # Health warnings must not skip prune — that previously let /var fill with
    # superseded image generations.
    # ============================================================================
    
    info "Performing post-update Docker cleanup..."
    if [[ "$update_healthy" != true ]]; then
        warn "Service health checks reported warnings; still running Docker cleanup to reclaim disk."
    fi
    perform_docker_cleanup
    
    # ============================================================================
    # PHASE 9: Summary
    # ============================================================================
    
    if [[ "$update_healthy" == true ]]; then
        info "Update completed successfully!"
    else
        warn "Update completed with warnings."
    fi
    info "Backup created: $backup_name"
}

update_check() {
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    info "Checking for available service updates..."

    local updates_found=0
    local spec_file="/tmp/tu-compose-service-specs-check.txt"
    $compose_cmd config --format json | python3 -c '
import json,sys
cfg=json.load(sys.stdin)
for name, svc in sorted(cfg.get("services", {}).items()):
    image = svc.get("image", "")
    has_build = "yes" if "build" in svc else "no"
    print(f"{name}|{image}|{has_build}")
' > "$spec_file"

    while IFS='|' read -r svc image_ref has_build; do
        if [[ "$has_build" == "yes" ]]; then
            info "  $svc: build-based service (will rebuild during update)"
            continue
        fi
        if [[ -z "$image_ref" ]]; then
            continue
        fi

        if [[ "$image_ref" == *"@sha256:"* ]]; then
            local source_tag=""
            for pair in "${OFFICIAL_UPDATE_IMAGE_PAIRS[@]}"; do
                local pair_svc="${pair%%|*}"
                if [[ "$pair_svc" == "$svc" ]]; then
                    local rest="${pair#*|}"
                    source_tag="${rest%%|*}"
                    break
                fi
            done
            if [[ -z "$source_tag" ]]; then
                info "  $svc: pinned image (no upstream mapping configured)"
                continue
            fi
            docker pull "$source_tag" >/dev/null 2>&1 || true
            local new_ref
            new_ref=$(docker image inspect "$source_tag" --format '{{index .RepoDigests 0}}' 2>/dev/null || true)
            if [[ -n "$new_ref" ]] && [[ "$new_ref" != "$image_ref" ]]; then
                info "  UPDATE AVAILABLE: $svc -> $new_ref"
                updates_found=$((updates_found + 1))
            else
                info "  Up to date: $svc"
            fi
            continue
        fi

        local old_id new_id
        old_id=$(docker image inspect "$image_ref" --format '{{.Id}}' 2>/dev/null || echo "none")
        docker pull "$image_ref" >/dev/null 2>&1 || true
        new_id=$(docker image inspect "$image_ref" --format '{{.Id}}' 2>/dev/null || echo "none")
        if [[ "$old_id" != "$new_id" ]]; then
            info "  UPDATE AVAILABLE: $svc ($image_ref)"
            updates_found=$((updates_found + 1))
        else
            info "  Up to date: $svc"
        fi
    done < "$spec_file"

    if [[ "$updates_found" -eq 0 ]]; then
        success "All services are up to date."
    else
        warn "$updates_found service update(s) available."
    fi
}

update_rollback() {
    check_root "update-rollback"
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    local latest_compose
    latest_compose=$(ls -t "$BACKUP_DIR"/docker-compose_*.yml 2>/dev/null | head -1 || true)

    if [[ -z "$latest_compose" ]]; then
        error "No docker-compose backup found in $BACKUP_DIR"
        return 1
    fi

    info "Restoring compose file from backup: $latest_compose"
    cp "$latest_compose" "$DOCKER_COMPOSE_FILE"
    info "Restarting services with restored compose config..."
    $compose_cmd up -d
    success "Rollback completed."
}

# Write status for dashboard/announcement system immediately after update.
write_update_notification_entry() {
    local updates_available="$1"
    local message="$2"
    local details="$3"
    local status_file_target="$UPDATE_STATUS_FILE"

    if { [ -e "$UPDATE_STATUS_FILE" ] && [ ! -w "$UPDATE_STATUS_FILE" ]; } || { [ ! -e "$UPDATE_STATUS_FILE" ] && [ ! -w "$(dirname "$UPDATE_STATUS_FILE")" ]; }; then
        status_file_target="/tmp/tu-vm-update-status-${USER}.json"
        warn "Update status file not writable at $UPDATE_STATUS_FILE, using fallback: $status_file_target"
    fi

    local message_json details_json
    message_json=$(printf "%s" "$message" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')
    details_json=$(printf "%s" "$details" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')

    cat > "$status_file_target" << EOF
{
    "updates_available": $updates_available,
    "last_check": "$(date -Iseconds)",
    "message": $message_json,
    "details": $details_json,
    "os_updates": 0,
    "docker_updates": 0,
    "docker_outdated": []
}
EOF
    info "Update notification entry written: $status_file_target"
}

# Verify data retention after update
verify_data_retention() {
    info "Verifying data retention..."
    
    local issues=()
    local volume_names
    volume_names="$(docker volume ls --format '{{.Name}}' 2>/dev/null || true)"
    has_volume() {
        local suffix="$1"
        if printf "%s\n" "$volume_names" | grep -Eq "(^|_)${suffix}$"; then
            return 0
        fi
        return 1
    }
    
    # Check Docker volumes
    if ! has_volume "postgres_data"; then
        issues+=("PostgreSQL data volume missing")
    fi
    
    if ! has_volume "redis_data"; then
        issues+=("Redis data volume missing")
    fi
    
    if ! has_volume "qdrant_data"; then
        issues+=("Qdrant data volume missing")
    fi
    
    if ! has_volume "ollama_data"; then
        issues+=("Ollama data volume missing")
    fi
    
    if ! has_volume "minio_data"; then
        issues+=("MinIO data volume missing")
    fi
    
    if ! has_volume "n8n_data"; then
        issues+=("n8n data volume missing")
    fi
    
    # Check if services can access their data
    if ! docker exec postgres psql -U ai_admin -d ai_platform -c "SELECT 1;" >/dev/null 2>&1; then
        issues+=("PostgreSQL database not accessible")
    fi
    
    if ! docker exec redis redis-cli ping >/dev/null 2>&1; then
        issues+=("Redis not accessible")
    fi
    
    if [ ${#issues[@]} -eq 0 ]; then
        info "✅ All data volumes and services are accessible"
        return 0
    else
        warn "⚠️  Data retention issues detected:"
        for issue in "${issues[@]}"; do
            warn "  - $issue"
        done
        warn "Consider restoring from backup if issues persist"
        return 1
    fi
}

# Preview what will be updated
update_preview() {
    info "Previewing what will be updated..."
    
    echo -e "${BLUE}📋 Update Preview:${NC}"
    echo "=================="
    echo ""
    
    # Check for OS updates
    echo -e "${YELLOW}🖥️  System Updates:${NC}"
    local updates=$(apt list --upgradable 2>/dev/null | wc -l)
    if [ "$updates" -gt 1 ]; then
        echo "  - $((updates-1)) packages can be updated"
    else
        echo "  - System is up to date"
    fi
    echo ""
    
    # Check for Docker image updates
    echo -e "${YELLOW}🐳 Docker Images:${NC}"
    local compose_cmd=$(get_docker_compose_cmd)
    $compose_cmd config --services | while read service; do
        echo "  - $service: Checking for updates..."
    done
    echo ""
    
    # Show data retention info
    echo -e "${YELLOW}💾 Data Retention:${NC}"
    echo "  - All data volumes will be preserved"
    echo "  - Database data will be retained"
    echo "  - User configurations will be kept"
    echo "  - Backup will be created before update"
    echo ""
    
    # Show DNS handling info
    echo -e "${YELLOW}🌐 DNS Handling:${NC}"
    echo "  - Pi-hole DNS will be temporarily replaced"
    echo "  - Independent DNS servers will be used during update"
    echo "  - Pi-hole DNS will be restored after update"
    echo "  - No DNS resolution interruption"
    echo ""
    
    # Show services that will be updated
    echo -e "${YELLOW}🔄 Services to Update:${NC}"
    echo "  - Open WebUI (AI chat interface)"
    echo "  - n8n (workflow automation)"
    echo "  - Ollama (AI models)"
    echo "  - PostgreSQL (database)"
    echo "  - Redis (caching)"
    echo "  - Qdrant (vector database)"
    echo "  - MinIO (object storage)"
    echo "  - Apache Tika (document processing)"
    echo "  - Pi-hole (DNS)"
    echo "  - Nginx (reverse proxy)"
    echo ""
    
    echo -e "${GREEN}✅ Update process is safe and preserves all data${NC}"
    echo -e "${YELLOW}⚠️  Services will be briefly unavailable during update${NC}"
}

# Handle Pi-hole DNS replacement during updates
handle_pihole_dns_replacement() {
    local action="$1"
    
    case "$action" in
        "stop")
            info "🌐 Temporarily replacing Pi-hole DNS with system DNS..."
            
            # Check if Pi-hole DNS is currently active
            if check_pihole_dns_status; then
                info "Pi-hole DNS is currently active, switching to system DNS..."
            else
                # Check if we have any working DNS configuration
                if [ -f /etc/resolv.conf ] && verify_dns_connectivity; then
                    info "System DNS is already active and working, no change needed"
                    return 0
                else
                    info "No working DNS configuration found, setting up system DNS..."
                fi
            fi
            
            # Backup current resolv.conf (once) if it exists
            if [ -f /etc/resolv.conf ] && [ ! -f /etc/resolv.conf.pihole.backup ]; then
                cp /etc/resolv.conf /etc/resolv.conf.pihole.backup 2>/dev/null || true
                info "Backed up current DNS configuration"
            fi

            # Remove immutable flag if present (only if file exists)
            if [ -f /etc/resolv.conf ]; then
                chattr -i /etc/resolv.conf 2>/dev/null || true
            fi
            
            # Try to enable systemd-resolved first
            if command -v systemctl >/dev/null 2>&1; then
                systemctl enable --now systemd-resolved 2>/dev/null || true
                sleep 2
            fi
            
            # Temporary host DNS via DNS4EU (EU) while Pi-hole may be down for update.
            # No Google / Cloudflare / Quad9.
            info "Creating DNS configuration with DNS4EU (86.54.11.13)..."
            cat > /etc/resolv.conf << EOF
# Temporary DNS configuration during update (DNS4EU Protective + Ad Blocking)
nameserver 86.54.11.13
EOF

            # Ensure Docker daemon uses DNS4EU during pulls (not US public resolvers)
            configure_docker_dns set
            
            # Verify DNS connectivity
            info "Verifying DNS connectivity..."
            if verify_dns_connectivity; then
                success "System DNS is working correctly"
            else
                warn "DNS connectivity verification failed"
                error "DNS connectivity verification failed. Cannot proceed with update."
                error "Please check your network connection and try again."
                exit 1
            fi
            
            info "✅ System DNS active via DNS4EU; Docker DNS overridden for update"
            ;;
        "start")
            info "🌐 Restoring Pi-hole DNS configuration..."
            
            # Stop systemd-resolved to free up port 53
            if command -v systemctl >/dev/null 2>&1; then
                systemctl stop systemd-resolved 2>/dev/null || true
                systemctl disable systemd-resolved 2>/dev/null || true
            fi
            
            # Restore Docker DNS and restart Docker
            configure_docker_dns restore

            # Remove immutable flag
            chattr -i /etc/resolv.conf 2>/dev/null || true
            
            # Wait for port 53 to be free
            info "Waiting for port 53 to be free..."
            local port_attempts=10
            local port_attempt=0
            
            while [ $port_attempt -lt $port_attempts ]; do
                local port_in_use=1
                if command -v ss >/dev/null 2>&1; then
                    ss -tuln 2>/dev/null | grep -Eq "[:.]53[[:space:]]" || port_in_use=0
                elif command -v netstat >/dev/null 2>&1; then
                    netstat -tuln 2>/dev/null | grep -Eq "[:.]53[[:space:]]" || port_in_use=0
                elif command -v lsof >/dev/null 2>&1; then
                    lsof -nP -i :53 >/dev/null 2>&1 || port_in_use=0
                else
                    # If no socket inspection tool exists, do not fail update flow.
                    warn "No port inspection tool found (ss/netstat/lsof); skipping strict port 53 wait."
                    port_in_use=0
                fi

                if [ "$port_in_use" -eq 0 ]; then
                    info "Port 53 is now free"
                    break
                fi
                sleep 2
                port_attempt=$((port_attempt + 1))
            done
            
            # Start Pi-hole now (callers run this before the main compose up),
            # otherwise the wait below just times out on a stopped container.
            info "Starting Pi-hole..."
            (cd "$SCRIPT_DIR" && $(get_docker_compose_cmd) up -d pihole) || warn "Failed to start Pi-hole"

            # Wait for Pi-hole container to be running
            info "Waiting for Pi-hole container to be ready..."
            local max_attempts=30
            local attempt=0
            
            while [ $attempt -lt $max_attempts ]; do
                if docker ps | grep -q "pihole.*Up"; then
                    info "Pi-hole container is running"
                    break
                fi
                sleep 2
                attempt=$((attempt + 1))
            done
            
            # Restore Pi-hole DNS configuration. DNS4EU (same upstream Pi-hole uses)
            # is the fallback so the host keeps resolving if Pi-hole fails to start.
            # No US public fallbacks.
            cat > /etc/resolv.conf << EOF
# Pi-hole DNS configuration (DNS4EU fallback if Pi-hole is down)
nameserver 127.0.0.1
nameserver 86.54.11.13
EOF
            
            # Make resolv.conf immutable again
            chattr +i /etc/resolv.conf 2>/dev/null || true
            
            # Wait for Pi-hole service to be ready
            info "Waiting for Pi-hole DNS service to be ready..."
            attempt=0
            max_attempts=30
            
            while [ $attempt -lt $max_attempts ]; do
                if docker exec pihole pihole status >/dev/null 2>&1; then
                    success "Pi-hole DNS service is ready"
                    
                    # Final DNS connectivity test
                    if verify_dns_connectivity; then
                        success "Pi-hole DNS is working correctly"
                        return 0
                    else
                        warn "Pi-hole DNS may not be fully ready yet"
                    fi
                    return 0
                fi
                sleep 2
                attempt=$((attempt + 1))
            done
            
            warn "Pi-hole may not be fully ready yet, but DNS is configured"
            ;;
        *)
            error "Invalid action for Pi-hole DNS replacement: $action"
            ;;
    esac
}

# Merge keys into /etc/docker/daemon.json without wiping unrelated settings
# (e.g. log rotation). Uses python3 for safe JSON merge.
merge_docker_daemon_json() {
    local python_op="$1"
    local docker_daemon_conf="/etc/docker/daemon.json"
    mkdir -p /etc/docker
    python3 - "$docker_daemon_conf" <<PY
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
try:
    data = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(data, dict):
        data = {}
except Exception:
    data = {}
$python_op
path.write_text(json.dumps(data, indent=2) + "\n")
PY
}

# Ensure container log rotation is configured in the Docker daemon.
# Applies to new containers after a Docker restart; existing containers keep
# their prior log config until recreated.
# Usage: ensure_docker_log_rotation [--no-restart]
ensure_docker_log_rotation() {
    local no_restart=false
    [[ "${1:-}" == "--no-restart" ]] && no_restart=true

    local docker_daemon_conf="/etc/docker/daemon.json"
    local desired_max_size="50m"
    local desired_max_file="3"
    local needs_write=true

    if [[ -f "$docker_daemon_conf" ]]; then
        if python3 - "$docker_daemon_conf" "$desired_max_size" "$desired_max_file" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
try:
    data = json.loads(path.read_text())
except Exception:
    sys.exit(1)
opts = data.get("log-opts") or {}
ok = (
    data.get("log-driver", "json-file") == "json-file"
    and opts.get("max-size") == sys.argv[2]
    and str(opts.get("max-file")) == sys.argv[3]
)
sys.exit(0 if ok else 1)
PY
        then
            needs_write=false
        fi
    fi

    if [[ "$needs_write" != true ]]; then
        info "Docker log rotation already configured (max-size=$desired_max_size, max-file=$desired_max_file)."
        return 0
    fi

    info "Configuring Docker daemon log rotation (max-size=$desired_max_size, max-file=$desired_max_file)..."
    if ! merge_docker_daemon_json "
data['log-driver'] = 'json-file'
opts = data.get('log-opts') if isinstance(data.get('log-opts'), dict) else {}
opts['max-size'] = '$desired_max_size'
opts['max-file'] = '$desired_max_file'
data['log-opts'] = opts
"; then
        warn "Could not write $docker_daemon_conf (need root). Configure log rotation manually."
        return 1
    fi

    if [[ "$no_restart" == true ]]; then
        info "Log rotation written to $docker_daemon_conf (Docker restart deferred)."
        return 0
    fi

    # Restart is required for daemon.json to take effect for new containers.
    if [[ $EUID -ne 0 ]]; then
        warn "Docker log rotation written (or attempted); restart Docker as root for it to take effect:"
        warn "  sudo systemctl restart docker"
        return 0
    fi

    info "Restarting Docker to apply log rotation (containers will be briefly interrupted)..."
    if command -v systemctl >/dev/null 2>&1; then
        systemctl restart docker 2>/dev/null || warn "Docker restart failed; log rotation is on disk but not active yet."
    else
        service docker restart 2>/dev/null || warn "Docker restart failed; log rotation is on disk but not active yet."
    fi
}

# Configure Docker daemon DNS temporarily during updates (merge, do not wipe log-opts).
# Prefer compose-level dns -> Pi-hole for stack services. During updates (Pi-hole may be
# down), use DNS4EU only — never Google / Cloudflare / Quad9.
configure_docker_dns() {
    local action="$1"

    case "$action" in
        set)
            info "Configuring Docker daemon to use DNS4EU (86.54.11.13) during update..."
            merge_docker_daemon_json "
data['dns'] = ['86.54.11.13']
" || warn "Failed to merge Docker DNS settings into daemon.json"
            ;;
        restore)
            info "Restoring Docker daemon DNS configuration (compose dns -> Pi-hole)..."
            merge_docker_daemon_json "
data.pop('dns', None)
" || warn "Failed to restore Docker DNS settings in daemon.json"
            ;;
        *)
            warn "Unknown docker DNS action: $action"
            ;;
    esac

    if command -v systemctl >/dev/null 2>&1; then
        systemctl restart docker 2>/dev/null || true
    else
        service docker restart 2>/dev/null || true
    fi
}

# Check if Pi-hole DNS is currently active
check_pihole_dns_status() {
    if [ -f /etc/resolv.conf ] && grep -q "127.0.0.1" /etc/resolv.conf; then
        return 0  # Pi-hole DNS is active
    else
        return 1  # System DNS is active
    fi
}

# Verify DNS connectivity
verify_dns_connectivity() {
    local test_domains=("google.com" "cloudflare.com" "github.com")
    local success_count=0
    
    # Wait a moment for DNS to be ready
    sleep 2
    
    debug "Testing DNS connectivity with domains: ${test_domains[*]}"
    
    for domain in "${test_domains[@]}"; do
        if nslookup "$domain" >/dev/null 2>&1 || dig +short "$domain" >/dev/null 2>&1 || getent hosts "$domain" >/dev/null 2>&1; then
            debug "✓ DNS resolution successful for $domain"
            success_count=$((success_count + 1))
        else
            debug "✗ DNS resolution failed for $domain"
        fi
    done
    
    debug "DNS test results: $success_count/${#test_domains[@]} successful"
    
    # Consider DNS working if at least 1 out of 3 tests pass
    if [ $success_count -ge 1 ]; then
        return 0
    else
        return 1
    fi
}

# Create backup
create_backup() {
    local backup_name="${1:-backup_$(date +%Y%m%d_%H%M%S)}"
    local backup_path="$BACKUP_DIR/$backup_name"
    
    info "Creating backup: $backup_name"
    info "Note: Ollama models (docker_ollama_data) are excluded to keep backups small; models can be re-downloaded."
    
    # Create backup directory
    mkdir -p "$backup_path"
    
    # Backup configuration files
    info "Backing up configuration files..."
    cp "$ENV_FILE" "$backup_path/" 2>/dev/null || warn ".env file not found"
    cp -r nginx "$backup_path/" 2>/dev/null || warn "nginx directory not found"
    cp -r ssl "$backup_path/" 2>/dev/null || warn "ssl directory not found"
    cp -r helper "$backup_path/" 2>/dev/null || warn "helper directory not found"
    cp -r pihole "$backup_path/" 2>/dev/null || warn "pihole directory not found"
    cp -r tika-minio-processor "$backup_path/" 2>/dev/null || warn "tika-minio-processor directory not found"
    
    # Backup Docker volumes
    if docker compose ps --format json | grep -q '"State":"running"'; then
        info "Backing up data volumes..."
        
        # PostgreSQL (non-interactive): pass password explicitly to avoid hanging on prompt
        local pg_password=""
        if [[ -f "$ENV_FILE" ]]; then
            pg_password="$(grep -E '^POSTGRES_PASSWORD=' "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '"' | tr -d "'")"
        fi
        if docker compose exec -T -e PGPASSWORD="$pg_password" postgres pg_isready -U ai_admin >/dev/null 2>&1; then
            docker compose exec -T -e PGPASSWORD="$pg_password" postgres pg_dump -U ai_admin ai_platform > "$backup_path/database.sql" 2>/dev/null || warn "Database backup failed"
        fi
        
        # Docker volumes
        # Note: compose-managed volumes are usually prefixed with the project name (default: docker_*)
        for volume in docker_postgres_data docker_redis_data docker_qdrant_data docker_n8n_data docker_pihole_data docker_minio_data docker_openwebui_files docker_nginx_logs docker_pihole_dnsmasq; do
            if docker volume inspect "$volume" >/dev/null 2>&1; then
                docker run --rm -v "$volume":/data -v "$(pwd)/$backup_path":/backup \
                    alpine tar czf "/backup/${volume}.tar.gz" -C /data . 2>/dev/null || warn "$volume backup failed"
            fi
        done
        
        # Service-specific data backups
        info "Backing up service-specific configurations..."
        
        # MinIO buckets list (mc from the MinIO server image)
        if docker ps --format "{{.Names}}" | grep -q "^minio$"; then
            info "Backing up MinIO buckets list..."
            docker run --rm --network "$(get_compose_network_name)" --entrypoint sh "$(minio_mc_image)" \
                -c "mc alias set local http://minio:9000 admin '${MINIO_ROOT_PASSWORD:-minio123456}' >/dev/null && mc ls local" \
                > "$backup_path/minio-buckets.txt" 2>/dev/null || warn "MinIO buckets list failed"
        fi
        
        # Pi-hole configuration
        if docker exec pihole pihole -v >/dev/null 2>&1; then
            info "Backing up Pi-hole configuration..."
            docker exec pihole pihole -a -t > "$backup_path/pihole-config.txt" 2>/dev/null || warn "Pi-hole config backup failed"
            docker exec pihole pihole -g > "$backup_path/pihole-gravity.txt" 2>/dev/null || warn "Pi-hole gravity backup failed"
        fi
        
        # Open WebUI configuration (if accessible)
        # Use backend health endpoint (not /api/health which is served by the frontend SPA)
        if docker exec openwebui curl -s -f http://localhost:8080/health/db >/dev/null 2>&1; then
            info "Backing up Open WebUI configuration..."
            docker exec openwebui curl -s http://localhost:8080/api/config > "$backup_path/openwebui-config.json" 2>/dev/null || warn "Open WebUI config backup failed"
        fi
        
        # n8n workflows export (if accessible)
        if docker exec n8n curl -s -f http://localhost:5678/healthz >/dev/null 2>&1; then
            info "Backing up n8n workflows..."
            # Note: n8n workflows are stored in the n8n_data volume, but we can also export them via API if needed
            docker exec n8n find /home/node/.n8n -name "*.json" -exec cat {} \; > "$backup_path/n8n-workflows.json" 2>/dev/null || warn "n8n workflows backup failed"
        fi
    fi
    
    # Create archive
    info "Creating backup archive..."
    tar czf "${backup_path}.tar.gz" -C "$BACKUP_DIR" "$(basename "$backup_path")"
    rm -rf "$backup_path"
    
    # Automatic backup rotation - keep only latest backup
    info "Managing backup rotation (keeping latest backup only)..."
    local backup_count=$(ls -1 "$BACKUP_DIR"/*.tar.gz 2>/dev/null | wc -l)
    
    if [[ $backup_count -gt 1 ]]; then
        local backups_to_remove=$((backup_count - 1))
        info "Removing $backups_to_remove old backup(s)..."
        
        # Sort by modification time (oldest first) and remove excess
        ls -1t "$BACKUP_DIR"/*.tar.gz 2>/dev/null | tail -n +2 | while read -r old_backup; do
            if [[ -f "$old_backup" ]]; then
                info "Removing old backup: $(basename "$old_backup")"
                rm -f "$old_backup"
            fi
        done
        
        info "✅ Backup rotation complete"
    else
        info "✅ No rotation needed (current backups: $backup_count)"
    fi

    # Remove leftover extracted backup directories from interrupted runs
    find "$BACKUP_DIR" -maxdepth 1 -type d \( -name 'backup_*' -o -name 'pre_update_*' -o -name 'restore_*' \) -exec rm -rf {} + 2>/dev/null || true
    
    info "Backup created: ${backup_path}.tar.gz"
}

# Restore from backup
restore_backup() {
    local backup_file="$1"
    
    if [[ -z "$backup_file" ]]; then
        error "Please specify backup file: ./$SCRIPT_NAME restore backup_file.tar.gz"
    fi
    
    check_root "restore"
    
    if [[ ! -f "$backup_file" ]]; then
        error "Backup file not found: $backup_file"
    fi
    
    warn "This will restore from backup. Current data will be replaced."
    read -p "Continue? (y/N): " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        error "Restore cancelled"
    fi
    
    info "Restoring from backup: $backup_file"
    
    # Stop services
    local compose_cmd=$(get_docker_compose_cmd)
    $compose_cmd down
    
    # Extract backup
    local extract_dir="$BACKUP_DIR/restore_$(date +%Y%m%d_%H%M%S)"
    mkdir -p "$extract_dir"
    tar xzf "$backup_file" -C "$extract_dir"
    
    # Restore files
    info "Restoring configuration files..."
    cp "$extract_dir"/*/.env . 2>/dev/null || warn ".env restore failed"
    cp -r "$extract_dir"/*/nginx . 2>/dev/null || warn "nginx restore failed"
    cp -r "$extract_dir"/*/ssl . 2>/dev/null || warn "ssl restore failed"
    
    # Restart services
    info "Restarting services..."
    $compose_cmd up -d
    
    # Restore database if exists
    if [[ -f "$extract_dir"/*/database.sql ]]; then
        info "Restoring database..."
        sleep 10  # Wait for PostgreSQL to start
        docker compose exec -T postgres psql -U ai_admin -d ai_platform < "$extract_dir"/*/database.sql 2>/dev/null || warn "Database restore failed"
    fi
    
    rm -rf "$extract_dir"
    
    info "Restore completed successfully!"
}

# Cleanup old files
cleanup() {
    info "Cleaning up old backups and logs..."
    
    # Clean up old backups (keep latest only)
    if [[ -d "$BACKUP_DIR" ]]; then
        local backup_count=$(ls -1 "$BACKUP_DIR"/*.tar.gz 2>/dev/null | wc -l)
        if [[ $backup_count -gt 1 ]]; then
            local backups_to_remove=$((backup_count - 1))
            info "Removing $backups_to_remove old backup(s) (keeping latest only)..."
            
            # Sort by modification time (oldest first) and remove excess
            ls -1t "$BACKUP_DIR"/*.tar.gz 2>/dev/null | tail -n +2 | while read -r old_backup; do
                if [[ -f "$old_backup" ]]; then
                    info "Removing old backup: $(basename "$old_backup")"
                    rm -f "$old_backup"
                fi
            done
            
            info "✅ Backup cleanup complete"
        else
            info "✅ No backup cleanup needed (current backups: $backup_count)"
        fi

        # Remove leftover extracted backup directories from interrupted runs
        find "$BACKUP_DIR" -maxdepth 1 -type d \( -name 'backup_*' -o -name 'pre_update_*' -o -name 'restore_*' \) -exec rm -rf {} + 2>/dev/null || true
    fi
    
    # Clean up old logs
    if [[ -f "$LOG_FILE" ]]; then
        local log_size=$(stat -f%z "$LOG_FILE" 2>/dev/null || stat -c%s "$LOG_FILE" 2>/dev/null || echo 0)
        if [[ $log_size -gt 10485760 ]]; then  # 10MB
            info "Rotating log file..."
            mv "$LOG_FILE" "${LOG_FILE}.old"
            touch "$LOG_FILE"
        fi
    fi
    
    # Clean up Docker system
    info "Cleaning up Docker system..."
    docker system prune -f >/dev/null 2>&1 || warn "Docker cleanup failed"
    
    info "Cleanup completed!"
}

# Comprehensive Docker cleanup during update.
# Always reclaims dangling images + builder cache. Never prunes volumes
# (named data volumes can look "unused" if containers were removed).
perform_docker_cleanup() {
    info "Performing comprehensive Docker cleanup..."
    
    # Show current disk usage
    info "Current Docker disk usage:"
    docker system df
    
    # Always safe: dangling layers and build cache (no volume deletion).
    info "Removing dangling images..."
    docker image prune -f || warn "Dangling image prune failed"
    
    info "Removing build cache..."
    docker builder prune -f || warn "Builder prune failed"

    # Safety guard: avoid unused-image prune when nothing is running.
    # That prevents deleting the whole image set after a failed update/startup.
    local running_count
    running_count=$(docker ps -q | wc -l | tr -d ' ')
    if [[ "${running_count:-0}" -eq 0 ]]; then
        warn "No running containers detected; skipping unused-image prune."
        info "Docker cleanup completed. New disk usage:"
        docker system df
        return 0
    fi

    # Do NOT prune stopped containers: on-demand Tier-2 services are kept as
    # created-but-stopped containers so the dashboard can start them, and those
    # containers are also what keeps their images from being pruned below.

    # Remove images not referenced by any container (running or stopped).
    info "Removing unused images (keeping images still referenced by containers)..."
    docker image prune -a -f || warn "Unused image prune failed"
    
    # Never volume-prune here — data volumes must survive failed/partial updates.
    info "Skipping volume prune to preserve data volumes."
    
    # Keep networks intact to avoid removing project networks during transient states.
    info "Skipping network prune to preserve project networking."
    
    # Show cleanup results
    info "Docker cleanup completed. New disk usage:"
    docker system df
}


# Show update summary
show_update_summary() {
    info "Update Summary:"
    echo ""
    
    # Show Docker system info
    echo -e "${GREEN}🐳 Docker System Status:${NC}"
    docker system df
    echo ""
    
    # Show running services
    echo -e "${GREEN}🔄 Running Services:${NC}"
    docker compose ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}"
    echo ""
    
    # Show image versions
    echo -e "${GREEN}📦 Current Image Versions:${NC}"
    docker images --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}" | head -20
    echo ""
    
    # Show resource usage
    echo -e "${GREEN}📊 Resource Usage:${NC}"
    docker stats --no-stream --format "table {{.Container}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}" | head -10
    echo ""
}

# Test update process (dry run)
test_update() {
    info "Testing update process (dry run)..."
    echo ""
    
    # Show what would be cleaned up
    echo -e "${YELLOW}🧹 Docker Cleanup Preview:${NC}"
    echo "  - Stopped containers: $(docker ps -a --filter status=exited --format '{{.Names}}' | wc -l)"
    echo "  - Unused images: $(docker images -f dangling=true -q | wc -l)"
    echo "  - Unused volumes: $(docker volume ls -f dangling=true -q | wc -l)"
    echo "  - Unused networks: $(docker network ls -f dangling=true -q | wc -l)"
    echo ""
    
    # Show current disk usage
    echo -e "${YELLOW}💾 Current Disk Usage:${NC}"
    docker system df
    echo ""
    
    # Show all compose services that participate in update flow
    echo -e "${YELLOW}🔄 Services in Update Scope:${NC}"
    local compose_cmd
    compose_cmd=$(get_docker_compose_cmd)
    while IFS= read -r service; do
        [[ -n "$service" ]] && echo "  - $service"
    done < <($compose_cmd config --services)
    echo ""
    
    info "Dry run completed. Use 'sudo ./lifeforge.sh update' to perform actual update."
}

# Show DNS status
show_dns_status() {
    info "DNS Status Information:"
    echo ""
    
    # Show current DNS configuration
    echo -e "${GREEN}🌐 Current DNS Configuration:${NC}"
    if [ -f /etc/resolv.conf ]; then
        cat /etc/resolv.conf
    else
        echo "  No resolv.conf found"
    fi
    echo ""
    
    # Show DNS type
    echo -e "${GREEN}🔍 DNS Type:${NC}"
    if check_pihole_dns_status; then
        echo "  ✅ Pi-hole DNS is active (127.0.0.1)"
    else
        echo "  🌍 System DNS is active (public DNS servers)"
    fi
    echo ""
    
    # Test DNS connectivity
    echo -e "${GREEN}🔗 DNS Connectivity Test:${NC}"
    if verify_dns_connectivity; then
        echo "  ✅ DNS resolution is working correctly"
    else
        echo "  ❌ DNS resolution is not working"
    fi
    echo ""
    
    # Show Pi-hole container status
    echo -e "${GREEN}🐳 Pi-hole Container Status:${NC}"
    if docker ps | grep -q "pihole"; then
        echo "  ✅ Pi-hole container is running"
        if docker exec pihole pihole status >/dev/null 2>&1; then
            echo "  ✅ Pi-hole service is ready"
        else
            echo "  ⚠️  Pi-hole service is not ready yet"
        fi
    else
        echo "  ❌ Pi-hole container is not running"
    fi
    echo ""
    
    # Show backup status
    if [ -f /etc/resolv.conf.pihole.backup ]; then
        echo -e "${GREEN}💾 DNS Backup:${NC}"
        echo "  ✅ DNS configuration backup exists"
        echo "  📁 Backup file: /etc/resolv.conf.pihole.backup"
    else
        echo -e "${GREEN}💾 DNS Backup:${NC}"
        echo "  ℹ️  No DNS backup found (normal if no updates have been performed)"
    fi
    echo ""
}

# =============================================================================
# SECURITY FUNCTIONS
# =============================================================================

# Generate secure secrets
generate_secrets() {
    info "Generating secure secrets for LifeForge..."
    
    if [[ ! -f "$ENV_FILE" ]]; then
        if [[ -f "env.example" ]]; then
            cp env.example "$ENV_FILE"
            info "Created .env file from env.example"
        else
            error "No env.example file found to create .env from"
        fi
    fi
    
    # Generate secure passwords and keys
    local postgres_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local redis_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local n8n_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local pihole_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local minio_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local affine_db_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local webui_secret=$(openssl rand -hex 32)
    local jwt_secret=$(openssl rand -hex 32)
    local auth_secret=$(openssl rand -hex 32)
    local encryption_key=$(openssl rand -hex 32)
    local control_token=$(openssl rand -hex 32)
    local mcp_gateway_token=$(openssl rand -hex 32)
    local open_terminal_key=$(openssl rand -hex 32)
    local litellm_master_key="sk-$(openssl rand -hex 32)"
    local litellm_salt_key="sk-$(openssl rand -hex 32)"
    local vikunja_jwt=$(openssl rand -hex 32)
    local ntfy_pass=$(openssl rand -base64 32 | tr -d "=+/" | cut -c1-25)
    local ntfy_token=$(openssl rand -hex 24)
    local pocket_id_key
    pocket_id_key="$(openssl rand -base64 32 | tr -d '\n')"
    
    # Helper: set or update a key in .env if it is missing or equals an insecure default
    set_env_var_if_default() {
        local key="$1"; local default_val="$2"; local new_val="$3";
        if grep -qE "^${key}=" "$ENV_FILE"; then
            local current_val
            current_val=$(grep -E "^${key}=" "$ENV_FILE" | sed -E "s/^${key}=//")
            if [[ -z "$current_val" || "$current_val" == "$default_val" ]]; then
                sed -i "s|^${key}=.*|${key}=${new_val}|" "$ENV_FILE"
            fi
        else
            echo "${key}=${new_val}" >> "$ENV_FILE"
        fi
    }

    # Backward-compat replacements for explicit CHANGE_ME markers
    sed -i "s/CHANGE_ME_SECURE_PASSWORD/$postgres_pass/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_32_CHAR_ENCRYPTION_KEY/$encryption_key/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_SECRET_KEY/$webui_secret/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_JWT_SECRET_KEY/$jwt_secret/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_AUTH_SECRET/$auth_secret/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_CONTROL_TOKEN/$control_token/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_MCP_TOKEN/$mcp_gateway_token/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_OPEN_TERMINAL_KEY/$open_terminal_key/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_LITELLM_MASTER/$litellm_master_key/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_LITELLM_SALT/$litellm_salt_key/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_VIKUNJA_JWT/$vikunja_jwt/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_NTFY_PASSWORD/$ntfy_pass/g" "$ENV_FILE"
    sed -i "s/CHANGE_ME_NTFY_TOKEN/$ntfy_token/g" "$ENV_FILE"
    sed -i "s|CHANGE_ME_POCKET_ID_ENCRYPTION_KEY|$pocket_id_key|g" "$ENV_FILE"

    # MinIO root password (first occurrence if using template)
    sed -i "0,/CHANGE_ME_SECURE_PASSWORD/s//$minio_pass/" "$ENV_FILE"

    # Ensure presence of keys referenced by docker-compose with secure defaults on first run
    set_env_var_if_default "POSTGRES_PASSWORD" "ai_password_2024" "$postgres_pass"
    set_env_var_if_default "REDIS_PASSWORD" "redis_password_2024" "$redis_pass"
    set_env_var_if_default "MINIO_ROOT_PASSWORD" "minio123456" "$minio_pass"
    set_env_var_if_default "WEBUI_SECRET_KEY" "webui_secret_key_2024" "$webui_secret"
    set_env_var_if_default "WEBUI_JWT_SECRET_KEY" "jwt_secret_key_2024" "$jwt_secret"
    set_env_var_if_default "WEBUI_AUTH_SECRET" "auth_secret_2024" "$auth_secret"
    set_env_var_if_default "N8N_PASSWORD" "admin123" "$n8n_pass"
    set_env_var_if_default "N8N_ENCRYPTION_KEY" "1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b" "$encryption_key"
    set_env_var_if_default "PIHOLE_PASSWORD" "SwissPiHole2024!" "$pihole_pass"
    set_env_var_if_default "CONTROL_TOKEN" "" "$control_token"
    set_env_var_if_default "MCP_GATEWAY_TOKEN" "" "$mcp_gateway_token"
    set_env_var_if_default "OPEN_TERMINAL_API_KEY" "" "$open_terminal_key"
    set_env_var_if_default "LITELLM_MASTER_KEY" "" "$litellm_master_key"
    # Salt encrypts provider creds stored in the LiteLLM DB: never rotate after first use.
    set_env_var_if_default "LITELLM_SALT_KEY" "" "$litellm_salt_key"
    set_env_var_if_default "AFFINE_DB_PASSWORD" "affine_change_me" "$affine_db_pass"
    set_env_var_if_default "VIKUNJA_JWT_SECRET" "" "$vikunja_jwt"
    set_env_var_if_default "NTFY_PASSWORD" "" "$ntfy_pass"
    set_env_var_if_default "NTFY_TOKEN" "" "$ntfy_token"
    set_env_var_if_default "POCKET_ID_ENCRYPTION_KEY" "" "$pocket_id_key"
    set_env_var_if_default "POCKET_ID_ENCRYPTION_KEY" "CHANGE_ME_POCKET_ID_ENCRYPTION_KEY" "$pocket_id_key"
    
    # Set proper permissions
    chmod 600 "$ENV_FILE"
    
    info "Secure secrets generated and saved to .env"
    info "File permissions set to 600 (owner read/write only)"
    
    # Display generated credentials
    echo ""
    echo -e "${BLUE}📋 Generated Credentials:${NC}"
    echo "=================================="
    echo -e "${GREEN}🔑 Service Access Credentials:${NC}"
    echo ""
    echo -e "${YELLOW}Open WebUI:${NC}"
    echo "  URL: https://oweb.tu.lan"
    echo "  Admin: First user to register"
    echo ""
    echo -e "${YELLOW}n8n Workflow Automation:${NC}"
    echo "  URL: https://n8n.tu.lan"
    echo "  Username: admin"
    echo "  Password: $n8n_pass"
    echo ""
    echo -e "${YELLOW}MinIO Object Storage:${NC}"
    echo "  Console: https://minio.tu.lan"
    echo "  API: https://api.minio.tu.lan"
    echo "  Username: admin"
    echo "  Password: $minio_pass"
    echo ""
    echo -e "${YELLOW}Pi-hole DNS:${NC}"
    echo "  URL: https://pihole.tu.lan/admin"
    echo "  Password: $pihole_pass"
    echo ""
    echo -e "${YELLOW}Database Access:${NC}"
    echo "  Host: postgres:5432"
    echo "  Database: ai_platform"
    echo "  Username: ai_admin"
    echo "  Password: $postgres_pass"
    echo ""
    echo -e "${YELLOW}Redis Access:${NC}"
    echo "  Host: redis:6379"
    echo "  Password: $redis_pass"
    echo ""
    echo -e "${RED}⚠️  IMPORTANT SECURITY NOTES:${NC}"
    echo "• Store these credentials securely"
    echo "• Change passwords after first login"
    echo "• Never share these credentials"
    echo "• Consider using a password manager"
    echo ""
    echo -e "${GREEN}🎉 Installation complete! All services are ready.${NC}"
    warn "⚠️  Keep your .env file secure and never commit it to version control!"
}

# Validate security configuration
validate_security() {
    info "Validating security configuration..."
    
    local issues=()
    
    # Check if .env file exists and has proper permissions
    if [[ ! -f "$ENV_FILE" ]]; then
        issues+=("Missing .env file")
    elif [[ $(stat -c %a "$ENV_FILE") != "600" ]]; then
        issues+=("Insecure .env file permissions (should be 600)")
    fi
    
    # Check for default passwords
    if grep -q "CHANGE_ME" "$ENV_FILE" 2>/dev/null; then
        issues+=("Default passwords detected in .env file")
    fi
    
    # Check for weak passwords
    if grep -q "password_2024\|admin123\|test123" "$ENV_FILE" 2>/dev/null; then
        issues+=("Weak passwords detected in .env file")
    fi
    
    # Check SSL certificate
    if [[ ! -f "ssl/nginx.crt" ]] || [[ ! -f "ssl/nginx.key" ]]; then
        issues+=("Missing SSL certificates")
    fi
    
    # Check firewall status
    if ! command -v ufw >/dev/null 2>&1; then
        issues+=("UFW firewall not installed")
    fi
    
    if [[ ${#issues[@]} -eq 0 ]]; then
        info "Security validation passed!"
        return 0
    else
        warn "Security issues found:"
        for issue in "${issues[@]}"; do
            warn "  - $issue"
        done
        return 1
    fi
}


# =============================================================================
# PDF PROCESSING FUNCTIONS
# =============================================================================

# Check PDF processing status
check_pdf_processing_status() {
    info "Checking PDF processing pipeline status..."
    echo ""
    
    # Check Tika service
    echo -e "${GREEN}🔍 Apache Tika Service:${NC}"
    if docker ps | grep -q "tika.*Up"; then
        echo "  ✅ Tika container is running"
        if curl -s -f "http://localhost:9998/tika" >/dev/null 2>&1; then
            echo "  ✅ Tika API is responding"
        else
            echo "  ⚠️  Tika API not responding"
        fi
    else
        echo "  ❌ Tika container is not running"
    fi
    echo ""
    
    # Check MinIO service
    echo -e "${GREEN}🗄️ MinIO Object Storage:${NC}"
    if docker ps | grep -q "minio.*Up"; then
        echo "  ✅ MinIO container is running"
        if curl -s -f "http://localhost:9000/minio/health/live" >/dev/null 2>&1; then
            echo "  ✅ MinIO API is responding"
        else
            echo "  ⚠️  MinIO API not responding"
        fi
    else
        echo "  ❌ MinIO container is not running"
    fi
    echo ""
    
    # Check Tika-MinIO processor
    echo -e "${GREEN}⚙️ Tika-MinIO Processor:${NC}"
    if docker ps | grep -q "tika_minio_processor.*Up"; then
        echo "  ✅ Processor container is running"
        echo "  📊 Recent activity:"
        docker logs tika_minio_processor --tail 5 2>/dev/null | grep -E "(✅|❌|🔄)" || echo "    No recent activity"
    else
        echo "  ❌ Processor container is not running"
    fi
    echo ""
    
    # Check tika-pipe bucket
    echo -e "${GREEN}📁 Tika-Pipe Bucket:${NC}"
    if docker ps --format "{{.Names}}" | grep -q "^minio$"; then
        if docker run --rm --network "$(get_compose_network_name)" --entrypoint sh "$(minio_mc_image)" \
            -c "mc alias set local http://minio:9000 admin '${MINIO_ROOT_PASSWORD:-minio123456}' >/dev/null && mc ls local/tika-pipe/ >/dev/null" \
            >/dev/null 2>&1; then
            local file_count
            file_count=$(docker run --rm --network "$(get_compose_network_name)" --entrypoint sh "$(minio_mc_image)" \
                -c "mc alias set local http://minio:9000 admin '${MINIO_ROOT_PASSWORD:-minio123456}' >/dev/null && mc ls local/tika-pipe/ | wc -l" \
            ) || file_count="0"
            echo "  ✅ Bucket exists with $file_count files"
        else
            echo "  ❌ tika-pipe bucket not found"
        fi
    else
        echo "  ⚠️  MinIO is not running (bucket check skipped)"
    fi
    echo ""
}

# Test PDF processing
test_pdf_processing() {
    info "Testing PDF processing pipeline..."
    
    # Create a test PDF
    local test_pdf="/tmp/test.pdf"
    echo "Creating test PDF..."
    cat > /tmp/test.tex << 'EOF'
\documentclass{article}
\begin{document}
\title{Test Document}
\author{LifeForge}
\date{\today}
\maketitle

This is a test document for PDF processing pipeline validation.

\section{Test Content}
The Tika-MinIO pipeline should process this document and extract the text content.

\subsection{Features}
\begin{itemize}
\item Text extraction
\item Metadata processing
\item MinIO storage
\end{itemize}

\end{document}
EOF
    
    # Check if pdflatex is available
    if ! command -v pdflatex >/dev/null 2>&1; then
        warn "pdflatex not available, using simple test file"
        echo "Test PDF content" > "$test_pdf"
    else
        cd /tmp && pdflatex test.tex >/dev/null 2>&1 && mv test.pdf "$test_pdf" || {
            warn "PDF generation failed, using simple test file"
            echo "Test PDF content" > "$test_pdf"
        }
    fi
    
    # Upload to MinIO
    info "Uploading test PDF to tika-pipe bucket..."
    if ! docker ps --format "{{.Names}}" | grep -q "^minio$"; then
        warn "MinIO is not running; start it first (dashboard or: docker compose up -d minio) then retry."
        return 1
    fi
    local key="test-$(date +%s).pdf"
    if docker run --rm --network "$(get_compose_network_name)" -v "$test_pdf":/test.pdf:ro --entrypoint sh "$(minio_mc_image)" \
        -c "mc alias set local http://minio:9000 admin '${MINIO_ROOT_PASSWORD:-minio123456}' >/dev/null && mc mb --ignore-existing local/tika-pipe >/dev/null && mc cp /test.pdf local/tika-pipe/'$key' >/dev/null"; then
        info "✅ Test PDF uploaded successfully as $key"
        info "⏳ Waiting for Tika processing (30 seconds)..."
        sleep 30
        
        # Check for processed file
        if docker run --rm --network "$(get_compose_network_name)" --entrypoint sh "$(minio_mc_image)" \
            -c "mc alias set local http://minio:9000 admin '${MINIO_ROOT_PASSWORD:-minio123456}' >/dev/null && mc ls local/tika-pipe/ | grep -q '\.txt'"; then
            info "✅ PDF processing likely successful - .txt output detected"
        else
            warn "⚠️  No .txt output detected yet - processing may still be running or failed"
        fi
    else
        error "❌ Failed to upload test PDF to MinIO"
    fi
    
    # Cleanup
    rm -f /tmp/test.tex /tmp/test.aux /tmp/test.log "$test_pdf" 2>/dev/null || true
}

# Show PDF processing logs
show_pdf_logs() {
    local service="$1"
    
    if [[ -z "$service" ]]; then
        info "Available PDF processing services:"
        echo "  - tika (Apache Tika service)"
        echo "  - minio (MinIO object storage)"
        echo "  - processor (Tika-MinIO processor)"
        echo ""
        echo "Usage: ./$SCRIPT_NAME pdf-logs <service_name>"
        return 0
    fi
    
    case "$service" in
        tika)
            info "Showing Tika service logs..."
            docker logs tika --tail=50 -f
            ;;
        minio)
            info "Showing MinIO service logs..."
            docker logs minio --tail=50 -f
            ;;
        processor)
            info "Showing Tika-MinIO processor logs..."
            docker logs tika_minio_processor --tail=50 -f
            ;;
        *)
            error "Unknown PDF processing service: $service"
            echo "Available services: tika, minio, processor"
            ;;
    esac
}

# Reset PDF processing pipeline
reset_pdf_pipeline() {
    warn "Resetting PDF processing pipeline..."
    
    # Stop processor
    info "Stopping Tika-MinIO processor..."
    docker stop tika_minio_processor 2>/dev/null || true
    
    # Clear tika-pipe bucket
    info "Clearing tika-pipe bucket..."
    if docker ps --format "{{.Names}}" | grep -q "^minio$"; then
        local minio_pass="${MINIO_ROOT_PASSWORD:-}"
        if [[ -z "$minio_pass" && -f "$ENV_FILE" ]]; then
            # shellcheck disable=SC1090
            . "$ENV_FILE" 2>/dev/null || true
            minio_pass="${MINIO_ROOT_PASSWORD:-}"
        fi
        minio_pass="${minio_pass:-minio123456}"
        docker run --rm --network "$(get_compose_network_name)" --entrypoint sh "$(minio_mc_image)" \
            -c "mc alias set local http://minio:9000 admin '$minio_pass' >/dev/null && mc rm --recursive --force local/tika-pipe/ >/dev/null 2>&1 || true" \
            >/dev/null 2>&1 || true
    else
        warn "MinIO is not running; bucket cleanup skipped"
    fi
    
    # Restart processor
    info "Restarting Tika-MinIO processor..."
    docker start tika_minio_processor 2>/dev/null || {
        info "Starting processor from docker-compose..."
        local compose_cmd
        compose_cmd=$(get_docker_compose_cmd)
        $compose_cmd up -d tika_minio_processor
    }
    
    info "✅ PDF processing pipeline reset complete"
}

# =============================================================================
# DIAGNOSTIC FUNCTIONS
# =============================================================================

resolve_env_value() {
    local key="$1"
    local default_value="${2:-}"
    local value="${!key:-}"

    if [[ -n "$value" ]]; then
        echo "$value"
        return 0
    fi

    if [[ -f "$ENV_FILE" ]]; then
        value=$(grep -E "^${key}=" "$ENV_FILE" | head -1 | sed -E "s/^${key}=//" | tr -d '"' | tr -d "'" || true)
        if [[ -n "$value" ]]; then
            echo "$value"
            return 0
        fi
    fi

    echo "$default_value"
}

normalize_json_string_value() {
    local value="${1:-}"
    if [[ "$value" == \"*\" ]]; then
        value="${value#\"}"
        value="${value%\"}"
    fi
    echo "$value"
}

is_container_stuck() {
    local container="$1"
    if ! docker inspect "$container" >/dev/null 2>&1; then
        return 1
    fi

    local running pid exec_err
    running="$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null || echo "false")"
    pid="$(docker inspect -f '{{.State.Pid}}' "$container" 2>/dev/null || echo "0")"

    if [[ "$running" != "true" ]]; then
        return 1
    fi

    if [[ "$pid" == "0" ]]; then
        return 0
    fi

    exec_err="$(docker exec "$container" sh -c 'true' 2>&1 >/dev/null || true)"
    if [[ "$exec_err" == *"BaseFS of container"* ]] || [[ "$exec_err" == *"unexpectedly empty"* ]]; then
        return 0
    fi

    return 1
}

recover_openwebui_container() {
    info "Attempting Open WebUI stuck-container recovery..."

    if ! docker inspect openwebui >/dev/null 2>&1; then
        error "Container openwebui not found."
    fi

    local pid compose_cmd
    pid="$(docker inspect -f '{{.State.Pid}}' openwebui 2>/dev/null || echo "0")"
    compose_cmd="$(get_docker_compose_cmd)"

    if [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$pid" -gt 0 ]]; then
        info "Attempting hard kill of host PID $pid via privileged helper..."
        docker run --rm --privileged --pid=host alpine sh -c "kill -9 $pid" >/dev/null 2>&1 || warn "PID kill helper failed (continuing)"
    fi

    if command -v sudo >/dev/null 2>&1; then
        if sudo -n true >/dev/null 2>&1; then
            info "Restarting Docker daemon to clear stale state..."
            sudo systemctl restart docker >/dev/null 2>&1 || warn "Docker daemon restart failed (continuing)"
            sleep 3
        else
            warn "sudo requires interactive password. If recovery fails, run: sudo systemctl restart docker"
        fi
    fi

    # Best-effort recreate. If old container cannot stop, compose may leave it untouched.
    $compose_cmd rm -f open-webui >/dev/null 2>&1 || true
    $compose_cmd up -d --force-recreate open-webui >/dev/null 2>&1 || true

    # If compose created a replacement container but the old one is still named openwebui,
    # swap names so the healthy replacement becomes canonical.
    if is_container_stuck "openwebui"; then
        local replacement
        replacement="$(docker ps -a --format '{{.Names}}' | awk '/_ai_openwebui$/ {print; exit}')"
        if [[ -n "$replacement" ]]; then
            local stuck_name="ai_openwebui_stuck_$(date +%s)"
            docker rename openwebui "$stuck_name" >/dev/null 2>&1 || true
            docker rename "$replacement" openwebui >/dev/null 2>&1 || true
            docker start openwebui >/dev/null 2>&1 || true
        fi
    fi

    info "Recovery attempt complete. Current Open WebUI status:"
    $compose_cmd ps open-webui
}

check_openwebui_websearch_config() {
    info "Checking Open WebUI web-search loader configuration..."

    local loader_engine playwright_ws
    local -a issues=()
    loader_engine="$(resolve_env_value WEB_LOADER_ENGINE safe_web)"
    playwright_ws="$(resolve_env_value PLAYWRIGHT_WS_URL "")"

    echo ""
    echo -e "${WHITE}Open WebUI Web Search Config:${NC}"
    echo "  WEB_LOADER_ENGINE: ${loader_engine:-<empty>}"
    echo "  PLAYWRIGHT_WS_URL: ${playwright_ws:-<empty>}"
    echo ""

    if [[ "$loader_engine" == "playwright" ]]; then
        if [[ -z "$playwright_ws" ]]; then
            issues+=("WEB_LOADER_ENGINE=playwright but PLAYWRIGHT_WS_URL is empty")
        fi
        if ! check_service_health "browserless"; then
            issues+=("browserless is not healthy/running while Playwright loader is selected")
        fi
    fi

    if [[ ${#issues[@]} -eq 0 ]]; then
        info "Open WebUI web-search loader configuration looks consistent."
        return 0
    fi

    warn "Open WebUI web-search loader issues detected:"
    for issue in "${issues[@]}"; do
        warn "  - $issue"
    done
    warn "Use safe fallback: WEB_LOADER_ENGINE=safe_web"
    warn "Or run browserless and set PLAYWRIGHT_WS_URL when using Playwright."
    return 1
}

run_langgraph_chain_smoke() {
    local strict_mode="${1:-false}"
    local -a required_services=("nginx" "open-webui" "mcp_gateway" "langgraph_supervisor" "n8n")
    local -a missing_services=()

    for service in "${required_services[@]}"; do
        if ! check_service_health "$service"; then
            missing_services+=("$service")
        fi
    done

    if [[ ${#missing_services[@]} -gt 0 ]]; then
        if [[ "$strict_mode" == "true" ]]; then
            warn "Chain smoke gate failed: required services not ready (${missing_services[*]})"
            return 1
        fi
        info "Skipping chain smoke (services not all running: ${missing_services[*]})"
        return 0
    fi

    local token
    token="$(resolve_env_value LANGGRAPH_SUPERVISOR_TOKEN "")"
    if [[ -z "$token" ]]; then
        token="$(resolve_env_value MCP_GATEWAY_TOKEN "")"
    fi
    if [[ -z "$token" ]]; then
        warn "Cannot run chain smoke: LANGGRAPH_SUPERVISOR_TOKEN/MCP_GATEWAY_TOKEN not set."
        return 1
    fi

    local smoke_script="$SCRIPT_DIR/scripts/langgraph-e2e-smoke.sh"
    if [[ ! -x "$smoke_script" ]]; then
        warn "Chain smoke script not executable: $smoke_script"
        return 1
    fi

    info "Running chain smoke: Open WebUI -> LangGraph -> MCP Gateway -> n8n"
    LANGGRAPH_SUPERVISOR_TOKEN="$token" SMOKE_RESOLVE_IP="127.0.0.1" "$smoke_script" "https://oweb.tu.lan"
}

check_openwebui_audio_config() {
    info "Checking Open WebUI audio transcription configuration..."

    local pg_user pg_db pg_pass redis_pass
    pg_user="$(resolve_env_value POSTGRES_USER ai_admin)"
    pg_db="$(resolve_env_value POSTGRES_DB ai_platform)"
    pg_pass="$(resolve_env_value POSTGRES_PASSWORD ai_password_2024)"
    redis_pass="$(resolve_env_value REDIS_PASSWORD redis_password_2024)"

    if ! docker inspect postgres >/dev/null 2>&1; then
        warn "PostgreSQL container not found (postgres)."
        return 1
    fi
    if ! docker inspect redis >/dev/null 2>&1; then
        warn "Redis container not found (redis)."
        return 1
    fi

    local db_row
    db_row="$(docker exec -e PGPASSWORD="$pg_pass" postgres psql -U "$pg_user" -d "$pg_db" -At -F '|' -c "SELECT coalesce(data #>> '{audio,stt,engine}',''), coalesce(data #>> '{audio,stt,model}',''), coalesce(data #>> '{audio,stt,openai,api_base_url}',''), coalesce((data #> '{audio,stt,supported_content_types}')::text,'') FROM config WHERE id=1;" 2>/dev/null || true)"

    if [[ -z "$db_row" ]]; then
        warn "Could not read Open WebUI config row from PostgreSQL."
        return 1
    fi

    local db_engine db_model db_base_url db_types
    IFS='|' read -r db_engine db_model db_base_url db_types <<< "$db_row"

    local redis_values redis_engine redis_model redis_base_url redis_types
    mapfile -t redis_values < <(docker exec -e REDISCLI_AUTH="$redis_pass" redis redis-cli --raw MGET open-webui:config:STT_ENGINE open-webui:config:STT_MODEL open-webui:config:STT_OPENAI_API_BASE_URL open-webui:config:STT_SUPPORTED_CONTENT_TYPES 2>/dev/null || true)

    redis_engine="${redis_values[0]:-}"
    redis_model="$(normalize_json_string_value "${redis_values[1]:-}")"
    redis_base_url="${redis_values[2]:-}"
    redis_types="${redis_values[3]:-}"

    echo ""
    echo -e "${WHITE}Open WebUI STT Config:${NC}"
    echo "  DB engine:        ${db_engine:-<empty>}"
    echo "  DB model:         ${db_model:-<empty>}"
    echo "  DB base URL:      ${db_base_url:-<empty>}"
    echo "  DB content types: ${db_types:-<empty>}"
    echo "  Redis engine:     ${redis_engine:-<empty>}"
    echo "  Redis model:      ${redis_model:-<empty>}"
    echo "  Redis base URL:   ${redis_base_url:-<empty>}"
    echo "  Redis types:      ${redis_types:-<empty>}"
    echo ""

    local issues=()
    if [[ "$db_engine" == "openai" && -z "$db_model" ]]; then
        issues+=("DB STT model is empty while STT engine is openai")
    fi
    if [[ "$redis_engine" == "openai" && -z "$redis_model" ]]; then
        issues+=("Redis STT model is empty while STT engine is openai")
    fi
    if [[ -n "$db_model" && -n "$redis_model" && "$db_model" != "$redis_model" ]]; then
        issues+=("DB/Redis STT model mismatch (${db_model} != ${redis_model})")
    fi
    if [[ "$db_types" == "[]" || "$db_types" == "[\"\"]" || -z "$db_types" ]]; then
        issues+=("DB STT supported content types are empty/invalid")
    fi
    if [[ "$redis_types" == "[]" || "$redis_types" == "[\"\"]" || -z "$redis_types" ]]; then
        issues+=("Redis STT supported content types are empty/invalid")
    fi

    if [[ ${#issues[@]} -eq 0 ]]; then
        info "Open WebUI STT configuration looks consistent."
        return 0
    fi

    warn "Open WebUI STT configuration issues detected:"
    for issue in "${issues[@]}"; do
        warn "  - $issue"
    done
    warn "Run: ./$SCRIPT_NAME fix-openwebui-audio [model]"
    return 1
}

fix_openwebui_audio_config() {
    local desired_model="${1:-whisper-1}"
    local desired_types='["audio/*","video/webm"]'

    info "Repairing Open WebUI STT configuration (DB + Redis)..."
    info "Target STT engine=openai, model=${desired_model}"

    local pg_user pg_db pg_pass redis_pass
    pg_user="$(resolve_env_value POSTGRES_USER ai_admin)"
    pg_db="$(resolve_env_value POSTGRES_DB ai_platform)"
    pg_pass="$(resolve_env_value POSTGRES_PASSWORD ai_password_2024)"
    redis_pass="$(resolve_env_value REDIS_PASSWORD redis_password_2024)"

    docker exec -e PGPASSWORD="$pg_pass" postgres psql -U "$pg_user" -d "$pg_db" -c "UPDATE config
SET data = jsonb_set(
            jsonb_set(
                jsonb_set(data::jsonb, '{audio,stt,engine}', '\"openai\"', true),
                '{audio,stt,model}', '\"${desired_model}\"', true
            ),
            '{audio,stt,supported_content_types}', '${desired_types}'::jsonb, true
          )::json
WHERE id = 1;" >/dev/null

    docker exec -e REDISCLI_AUTH="$redis_pass" redis redis-cli --raw SET open-webui:config:STT_ENGINE "\"openai\"" >/dev/null
    docker exec -e REDISCLI_AUTH="$redis_pass" redis redis-cli --raw SET open-webui:config:STT_MODEL "\"${desired_model}\"" >/dev/null
    docker exec -e REDISCLI_AUTH="$redis_pass" redis redis-cli --raw SET open-webui:config:STT_SUPPORTED_CONTENT_TYPES "${desired_types}" >/dev/null

    info "Restarting Open WebUI to apply repaired config..."
    docker restart openwebui >/dev/null
    sleep 6

    check_openwebui_audio_config
}

# Check service health
check_health() {
    info "Checking service health..."
    
    local failed_services=()
    local healthy_services=()
    local tier2_running=()
    local tier2_stopped=()

    for service in "${TIER1_SERVICES[@]}"; do
        if check_service_health "$service"; then
            healthy_services+=("$service")
        else
            failed_services+=("$service")
        fi
    done

    if printf '%s\n' "${failed_services[@]}" | grep -qx "open-webui"; then
        if is_container_stuck "openwebui"; then
            warn "Detected stuck Open WebUI container (Docker BaseFS/exec failure pattern)."
            warn "Run: ./$SCRIPT_NAME recover-openwebui"
        fi
    fi

    for service in "${TIER2_SERVICES[@]}"; do
        local container running
        container="$(get_container_name "$service")"
        running="$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null || echo "false")"
        if [[ "$running" == "true" ]]; then
            tier2_running+=("$service")
        else
            tier2_stopped+=("$service")
        fi
    done
    
    echo ""
    echo -e "${WHITE}Health Summary:${NC}"
    echo "  Tier 1 healthy: ${#healthy_services[@]} services"
    echo "  Tier 1 failed:  ${#failed_services[@]} services"
    echo "  Tier 2 running: ${#tier2_running[@]} services"
    echo "  Tier 2 stopped: ${#tier2_stopped[@]} services"
    echo ""
    
    if [[ ${#healthy_services[@]} -gt 0 ]]; then
        echo -e "${GREEN}${ICON_SUCCESS}${NC} Tier 1 healthy services:"
        for service in "${healthy_services[@]}"; do
            echo "    - $service"
        done
        echo ""
    fi
    
    if [[ ${#failed_services[@]} -gt 0 ]]; then
        echo -e "${RED}${ICON_ERROR}${NC} Tier 1 failed services:"
        for service in "${failed_services[@]}"; do
            echo "    - $service"
        done
        echo ""
        return 1
    fi
    
    return 0
}

# Test service endpoints
test_endpoints() {
    info "Testing service endpoints..."

    local vm_ip
    local failed_tests=()
    local status_code=""
    vm_ip=$(get_vm_ip)

    # Test main landing page
    status_code="$(curl -k -s -o /dev/null -w '%{http_code}' -H "Host: tu.lan" "https://$vm_ip/")"
    if [[ "$status_code" =~ ^[23][0-9][0-9]$ ]]; then
        info "✓ Landing page accessible"
    else
        failed_tests+=("Landing page ($status_code)")
    fi

    # Test Open WebUI
    status_code="$(curl -k -s -o /dev/null -w '%{http_code}' -H "Host: oweb.tu.lan" "https://$vm_ip/")"
    if [[ "$status_code" =~ ^[23][0-9][0-9]$ ]]; then
        info "✓ Open WebUI accessible"
    else
        failed_tests+=("Open WebUI ($status_code)")
    fi

    # Test n8n
    status_code="$(curl -k -s -o /dev/null -w '%{http_code}' -H "Host: n8n.tu.lan" "https://$vm_ip/")"
    if [[ "$status_code" =~ ^[23][0-9][0-9]$ ]]; then
        info "✓ n8n accessible"
    else
        failed_tests+=("n8n ($status_code)")
    fi

    # Test AFFiNE
    status_code="$(curl -k -s -o /dev/null -w '%{http_code}' -H "Host: affine.tu.lan" "https://$vm_ip/")"
    if [[ "$status_code" =~ ^[23][0-9][0-9]$ ]]; then
        info "✓ AFFiNE accessible"
    else
        failed_tests+=("AFFiNE ($status_code)")
    fi

    # Test Pi-hole admin page (root "/" intentionally returns 403)
    status_code="$(curl -k -s -o /dev/null -w '%{http_code}' -H "Host: pihole.tu.lan" "https://$vm_ip/admin/")"
    if [[ "$status_code" =~ ^[23][0-9][0-9]$ ]]; then
        info "✓ Pi-hole accessible"
    else
        failed_tests+=("Pi-hole ($status_code)")
    fi

    if [[ ${#failed_tests[@]} -gt 0 ]]; then
        warn "Failed endpoint tests: ${failed_tests[*]}"
        return 1
    fi

    info "All endpoint tests passed!"
    return 0
}

# Run comprehensive diagnostics
run_diagnostics() {
    info "Running comprehensive diagnostics..."
    echo ""
    
    # System information
    show_system_info
    
    # Service health
    check_health
    echo ""

    # Open WebUI audio STT consistency
    if ! check_openwebui_audio_config; then
        warn "Open WebUI STT configuration needs repair."
    fi
    echo ""

    # Open WebUI web-search loader consistency
    if ! check_openwebui_websearch_config; then
        warn "Open WebUI web-search loader configuration needs attention."
    fi
    echo ""

    # Chain smoke (best effort in diagnostics mode)
    if ! run_langgraph_chain_smoke "false"; then
        warn "Automation chain smoke test reported warnings."
    fi
    echo ""
    
    # Endpoint tests
    test_endpoints
    echo ""
    
    # Docker system info
    info "Docker system information:"
    docker system df
    echo ""
    
    # Disk usage
    info "Disk usage:"
    df -h
    echo ""
    
    # Memory usage
    info "Memory usage:"
    free -h
    echo ""
    
    info "Diagnostics completed!"
}

# =============================================================================
# MAIN EXECUTION
# =============================================================================

main() {
    # Change to script directory
    cd "$SCRIPT_DIR"
    
    # Handle special cases
    case "${1:-}" in
        help|--help|-h|"")
            show_help
            ;;
        version|--version|-v)
            show_info
            ;;
        *)
            # Prerequisites: diagnostics can run without mutating .env
            if [[ "$1" == "release-notes" || "$1" == "lar-onboard" ]]; then
                :
            elif [[ "$1" == "doctor" || "$1" == "check-config" || "$1" == "smoke-test" || "$1" == "helper-contract-check" ]]; then
                check_docker
                check_docker_compose
            elif [[ "$1" != "help" && "$1" != "version" ]]; then
                check_docker
                check_docker_compose
                check_env_file
            fi
            
            # Execute command
            case "$1" in
                quickstart|easy-start|easy)
                    quickstart_beginner "${2:-}"
                    ;;
                setup)
                    setup_platform
                    ;;
                start)
                    start_services "${2:-}"
                    ;;
                portable)
                    start_services --portable
                    ;;
                server)
                    start_services --server
                    ;;
                stop)
                    stop_services
                    ;;
                restart)
                    restart_services
                    ;;
                status)
                    show_status
                    ;;
                logs)
                    show_logs "$2"
                    ;;
                access)
                    show_access_info
                    ;;
                secure)
                    enable_secure
                    ;;
                public)
                    enable_public
                    ;;
                lock)
                    lock_access
                    ;;
                update)
                    update_system
                    ;;
                update-check)
                    update_check
                    ;;
                update-rollback)
                    update_rollback
                    ;;
                test-update)
                    test_update
                    ;;
                install-cron)
                    install_cron_jobs
                    ;;
                backup)
                    create_backup "$2"
                    ;;
                restore)
                    restore_backup "$2"
                    ;;
                cleanup)
                    cleanup
                    ;;
                sync-dns)
                    sync_pihole_dns_records
                    ;;
                enable-exit-node)
                    enable_exit_node
                    ;;
                start-provider-vpn)
                    start_provider_vpn
                    ;;
                stop-provider-vpn)
                    stop_provider_vpn
                    ;;
                provider-vpn-status)
                    provider_vpn_status
                    ;;
                verify-vpn-egress)
                    verify_vpn_egress
                    ;;
                health)
                    check_health
                    ;;
                test)
                    test_endpoints
                    ;;
                diagnose)
                    run_diagnostics
                    ;;
                check-openwebui-audio)
                    check_openwebui_audio_config
                    ;;
                check-openwebui-websearch)
                    check_openwebui_websearch_config
                    ;;
                fix-openwebui-audio)
                    fix_openwebui_audio_config "${2:-whisper-1}"
                    ;;
                chain-smoke)
                    run_langgraph_chain_smoke "true"
                    ;;
                info)
                    show_info
                    show_system_info
                    ;;
                generate-secrets)
                    generate_secrets
                    ;;
                lar-migrate)
                    lar_migrate_cmd "${@:2}"
                    ;;
                doctor)
                    bash "${SCRIPT_DIR}/scripts/doctor.sh" "${@:2}"
                    ;;
                check-config)
                    bash "${SCRIPT_DIR}/scripts/check-config.sh" "${@:2}"
                    ;;
                smoke-test)
                    bash "${SCRIPT_DIR}/scripts/smoke-test.sh" "${@:2}"
                    ;;
                lar-onboard)
                    lar_onboard "${2:-}"
                    ;;
                helper-contract-check)
                    bash "${SCRIPT_DIR}/scripts/helper-contract-check.sh" "${@:2}"
                    ;;
                release-notes)
                    bash "${SCRIPT_DIR}/scripts/release-note-helper.sh" "${@:2}"
                    ;;
                validate-security)
                    validate_security
                    ;;
                whitelist-list)
                    whitelist_list
                    ;;
                whitelist-add)
                    whitelist_add "${2:-}"
                    ;;
                whitelist-remove)
                    whitelist_remove "${2:-}"
                    ;;
                start-service)
                    start_single_service "${2:-}"
                    ;;
                stop-service)
                    stop_single_service "${2:-}"
                    ;;
                start-personal-assistant)
                    start_personal_assistant
                    ;;
                workshop-up)
                    workshop_up
                    ;;
                workshop-down)
                    workshop_down
                    ;;
                setup-minio)
                    setup_minio_buckets
                    ;;
                dns-clients)
                    show_dns_client_setup
                    ;;
                pdf-status)
                    check_pdf_processing_status
                    ;;
                pdf-test)
                    test_pdf_processing
                    ;;
                pdf-logs)
                    show_pdf_logs "$2"
                    ;;
                pdf-reset)
                    reset_pdf_pipeline
                    ;;
                version)
                    show_version
                    ;;
                *)
                    error "Unknown command: $1"
                    echo ""
                    show_help
                    ;;
            esac
            ;;
    esac
}

# Run main function
main "$@"