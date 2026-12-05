"""DOCKER-USER rules and the generated NO_PROXY names."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/lar-egress-rules.sh"


def _run(flag: str) -> str:
    env = os.environ.copy()
    env.pop("LAR_QDRANT_OUTSIDE", None)
    env["AFFINE_DB_PASSWORD"] = env.get("AFFINE_DB_PASSWORD") or "dummy"
    result = subprocess.run([str(SCRIPT), flag], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_rules_drop_subject_egress_and_fetcher_bridge_traffic():
    text = _run("--print")
    assert "-A DOCKER-USER -s 172.20.0.42 -j RETURN" in text
    for ip in ("172.20.0.40", "172.20.0.28", "172.20.0.32", "172.20.0.34"):
        assert f"-A DOCKER-USER -s {ip} ! -d 172.20.0.0/16 -j DROP" in text
        for line in text.splitlines():
            if f"-s {ip} " in line and "-j RETURN" in line:
                assert "ESTABLISHED,RELATED" in line or "--dport 3128" in line
    for ip in ("172.20.0.32", "172.20.0.34"):
        assert f"-A DOCKER-USER -s {ip} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN" in text
        assert f"-A DOCKER-USER -s {ip} -d 172.20.0.42 -p tcp --dport 3128 -j RETURN" in text
        assert f"-A DOCKER-USER -s {ip} -d 172.20.0.0/16 -j DROP" in text
    assert "-s 172.20.0.42 ! -d" not in text


def test_no_proxy_names_are_inside_the_frozen_list():
    frozen = yaml.safe_load((ROOT / "docs/lar/contracts/egress-service.yaml").read_text(encoding="utf-8"))
    allowed = set(frozen["profiles"]["internal_clients"]["no_proxy"].split(","))
    got = set(_run("--no-proxy").strip().split(","))
    assert got <= allowed
    for name in ("ollama", "postgres", "minio", "lar_core", "lar_bus", "mcp_fetch", "mcp-fetch", "open-webui", "openwebui"):
        assert name in got


def test_generate_secrets_writes_egress_files(tmp_path: Path):
    source = (ROOT / "lifeforge.sh").read_text(encoding="utf-8")
    start = source.index("lar_s8_egress_secrets()")
    end = source.index("_lar_s8_wrap_secrets")
    env_file = tmp_path / ".env"
    env_file.write_text("KEEP=1\n", encoding="utf-8")
    result = subprocess.run(
        ["bash", "-c", source[start:end] + "\nlar_s8_egress_secrets\n"],
        cwd=tmp_path,
        env={"SCRIPT_DIR": str(tmp_path), "ENV_FILE": str(env_file), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for name in ("litellm", "lar_core", "mcp_fetch", "mcp_playwright", "agent_runner", "lar_sandbox"):
        path = tmp_path / "secrets" / "egress" / name
        text = path.read_text(encoding="utf-8").strip()
        assert text and text != "placeholder"
        assert stat.S_IMODE(path.stat().st_mode) == 0o400
    saved = env_file.read_text(encoding="utf-8")
    assert "LAR_EGRESS_SECRET_LITELLM=" in saved
    assert "KEEP=1" in saved


def test_playwright_cmd_and_config_carry_the_proxy():
    dockerfile = (ROOT / "mcp-tools/playwright/Dockerfile").read_text(encoding="utf-8")
    fetch = (ROOT / "mcp-tools/fetch/Dockerfile").read_text(encoding="utf-8")
    config = (ROOT / "mcp-tools/playwright/lar-config.json").read_text(encoding="utf-8")
    assert "/lar/proxy-env.sh" in dockerfile
    assert "--config" in dockerfile
    assert "/app/lar-config.json" in dockerfile
    assert "http://lar_egress:3128" in config
    assert "/run/secrets/egress_mcp_playwright" in config
    assert 'ENTRYPOINT ["/lar/proxy-env.sh"]' in fetch
