import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

COMPOSE_PROFILES = (
    "ollama",
    "open-terminal",
    "personal-os",
    "provider-vpn",
    "personal-assistant",
    "tailnet",
    "lar-ops",
    "legacy-qdrant",
)


def compose_config(profiles=COMPOSE_PROFILES) -> dict:
    """Merged compose with the s9 holdback and a dummy AFFiNE password."""
    env = os.environ.copy()
    env.pop("LAR_QDRANT_OUTSIDE", None)
    env["AFFINE_DB_PASSWORD"] = env.get("AFFINE_DB_PASSWORD") or "dummy"
    flags = " ".join(f"--profile {name}" for name in profiles)
    holdback = (
        'if [ "${LAR_QDRANT_OUTSIDE:-0}" != 1 ]; then '
        'COMPOSE_FILE="${COMPOSE_FILE}:${PWD}/compose/lar/s9-holdback.yml"; '
        "export COMPOSE_FILE; fi"
    )
    cmd = ["bash", "-lc", f"source scripts/lar-compose-env.sh && {holdback} && docker compose {flags} config --format json"]
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)
