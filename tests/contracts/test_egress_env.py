"""Frozen egress profiles (§10.7). Services are not required to use them until S1.3 / EGR.1."""
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = (
    "localhost", "127.0.0.1", "::1", "172.20.0.0/16", "172.29.0.0/28", "10.255.0.1",
    "172.20.0.13", "172.20.0.10", "172.20.0.21", "172.20.0.40", "172.20.0.41",
    "lar-qdrant-host", "lar-local", "ollama", "postgres", "minio",
    "litellm", "mcp_gateway", "openwebui", "open-webui",
    "qdrant", "redis", "tika", "n8n",
    "langgraph_supervisor", "lar_core", "lar_bus", "lar_egress",
    "lar_migrate", "lar_sandbox", "ts_lar", "ts_lar_app", "agent_runner",
)


def test_profiles_and_compose_anchor():
    doc = yaml.safe_load((ROOT / "docs/lar/contracts/egress-service.yaml").read_text(encoding="utf-8"))
    internal = doc["profiles"]["internal_clients"]["no_proxy"]
    untrusted = doc["profiles"]["untrusted_fetchers"]["no_proxy"]
    assert untrusted == "localhost,127.0.0.1,::1"
    for name in REQUIRED:
        assert name in internal
    assert doc["profiles"]["internal_clients"]["services"] == ["lar_core", "litellm", "agent_runner"]
    assert doc["profiles"]["untrusted_fetchers"]["services"] == ["mcp-fetch", "mcp-playwright", "lar_sandbox"]
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "x-lar-egress:" in compose
    assert "lar-egress-untrusted-fetchers" in compose
    assert 'NO_PROXY: "localhost,127.0.0.1,::1"' in compose
    assert "172.20.0.21" in compose
    assert "lar_egress_net:" in compose
    assert "internal: true" in compose
