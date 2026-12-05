"""Rendered compose: lar_edge is internal, Open WebUI has no direct Ollama URL."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _config(profile: str | None = None) -> dict:
    env = os.environ.copy()
    env["AFFINE_DB_PASSWORD"] = env.get("AFFINE_DB_PASSWORD") or "dummy"
    # Do not load a developer .env. Compose still reads a project .env if one
    # exists; this worktree must not carry one. The dummy above is enough.
    # s9.yml profiles qdrant. The locked compose helper cannot append the
    # holdback, and a CLI --profile drops COMPOSE_PROFILES on Compose 2.40.
    holdback = (
        'if [ "${LAR_QDRANT_OUTSIDE:-0}" != 1 ]; then '
        'COMPOSE_FILE="${COMPOSE_FILE}:${PWD}/compose/lar/s9-holdback.yml"; '
        "export COMPOSE_FILE; fi"
    )
    cmd = ["bash", "-lc", f"source scripts/lar-compose-env.sh && {holdback} && docker compose config --format json"]
    if profile:
        cmd = [
            "bash",
            "-lc",
            f"source scripts/lar-compose-env.sh && {holdback} && docker compose --profile {profile} config --format json",
        ]
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_profiles_render():
    for profile in (None, "ollama", "tailnet", "agent-runners"):
        doc = _config(profile)
        assert "services" in doc


def _env_map(service: dict) -> dict:
    env = service.get("environment") or {}
    if isinstance(env, dict):
        return env
    out = {}
    for item in env:
        if isinstance(item, str) and "=" in item:
            key, value = item.split("=", 1)
            out[key] = value
    return out


def test_helper_chat_uses_lar_fast():
    env = _env_map(_config()["services"]["helper_index"])
    assert env["LIFEFORGE_CHAT_MODEL"] == "lar-fast"
    assert env["VOICE_TRANSCRIBE_MODEL"] == "openai/whisper-1"


def test_open_webui_goes_through_litellm():
    env = _config()["services"]["open-webui"]["environment"]
    assert "OLLAMA_BASE_URL" not in env
    assert env["ENABLE_OLLAMA_API"] == "false"
    assert env["OPENAI_API_BASE_URL"] == "http://litellm:4000/v1"
    assert env["ENABLE_OPENAI_API"] == "true"


def test_lar_edge_is_internal_and_nginx_has_no_8088_port():
    doc = _config("tailnet")
    edge = doc["networks"]["lar_edge"]
    assert edge.get("internal") is True
    nginx = doc["services"]["nginx"]
    addresses = []
    for name, cfg in nginx["networks"].items():
        addresses.append((name, cfg.get("ipv4_address")))
    assert ("lar_edge", "172.29.0.2") in addresses
    published = json.dumps(nginx.get("ports") or [])
    assert "8088" not in published
    for name in ("ts_lar", "ts_lar_app"):
        service = doc["services"][name]
        assert not service.get("ports")
        assert service["environment"]["TS_USERSPACE"] == "true"
    conf = (ROOT / "nginx" / "conf.d" / "default.conf").read_text(encoding="utf-8")
    assert "listen 172.29.0.2:8088;" in conf
    assert conf.count("listen 172.29.0.2:8088;") == 1
