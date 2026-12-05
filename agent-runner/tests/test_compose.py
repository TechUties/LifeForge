"""agent_runner is profile-gated, egress-anchored, and 512M / 0.5 CPU."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _config(profile: str | None = None) -> dict:
    env = os.environ.copy()
    env["AFFINE_DB_PASSWORD"] = env.get("AFFINE_DB_PASSWORD") or "dummy"
    holdback = (
        'if [ "${LAR_QDRANT_OUTSIDE:-0}" != 1 ]; then '
        'COMPOSE_FILE="${COMPOSE_FILE}:${PWD}/compose/lar/s9-holdback.yml"; '
        "export COMPOSE_FILE; fi"
    )
    compose = "docker compose"
    if profile:
        compose += f" --profile {profile}"
    cmd = ["bash", "-lc", f"source scripts/lar-compose-env.sh && {holdback} && {compose} config --format json"]
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_agent_runner_profile_and_egress_anchor():
    assert "agent_runner" not in _config()["services"]
    doc = _config("agent-runners")
    service = doc["services"]["agent_runner"]
    assert "ai_network" not in (service.get("networks") or {})
    assert list(service["networks"]) == ["lar_egress_net"]
    assert not service.get("ports")
    limits = service["deploy"]["resources"]["limits"]
    assert str(limits["memory"]) in {"512M", "536870912"}
    assert str(limits["cpus"]) in {"0.5", "500m"}
    assert "NET_RAW" in (service.get("cap_drop") or [])
    assert service["entrypoint"][0] == "/lar/proxy-env.sh"
    env = service["environment"]
    assert env["HTTPS_PROXY"] == "http://lar_egress:3128"
    assert env["LAR_GATE_MODE"] == "enforce"
    contract = yaml.safe_load((ROOT / "docs/lar/contracts/egress-service.yaml").read_text(encoding="utf-8"))
    assert env["NO_PROXY"] == contract["profiles"]["internal_clients"]["no_proxy"]
    assert env["no_proxy"] == env["NO_PROXY"]


def test_litellm_receives_frozen_egress_settings_without_moving_networks():
    service = _config()["services"]["litellm"]
    assert service["networks"]["ai_network"]["ipv4_address"] == "172.20.0.28"
    assert service["entrypoint"] == ["/lar/proxy-env.sh", "docker/prod_entrypoint.sh"]
    assert "NET_RAW" in (service.get("cap_drop") or [])
    command = service.get("command") or []
    assert "/app/config.yaml" in command
    contract = yaml.safe_load((ROOT / "docs/lar/contracts/egress-service.yaml").read_text(encoding="utf-8"))
    assert service["environment"]["NO_PROXY"] == contract["profiles"]["internal_clients"]["no_proxy"]
    assert service["environment"]["HTTPS_PROXY"] == "http://lar_egress:3128"
    webui = _config()["services"]["open-webui"]["environment"]
    assert "OLLAMA_BASE_URL" not in webui
    assert webui["OPENAI_API_BASE_URL"] == "http://litellm:4000/v1"
