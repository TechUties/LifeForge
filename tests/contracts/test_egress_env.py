"""Frozen egress profiles (§10.7). EGR.1 applies the untrusted profile to the fetchers."""
import yaml
from pathlib import Path

from compose_support import compose_config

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


def _memory_mb(value) -> float:
    if isinstance(value, str) and value.isdigit():
        return int(value) / (1024 * 1024)
    if isinstance(value, (int, float)):
        return float(value) / (1024 * 1024)
    raise AssertionError(value)


def test_fetchers_use_the_untrusted_profile_and_only_egress_may_leave():
    doc = compose_config()
    services = doc["services"]
    for name in ("mcp-fetch", "mcp-playwright"):
        env = services[name]["environment"]
        assert env["NO_PROXY"] == "localhost,127.0.0.1,::1"
        assert env["no_proxy"] == "localhost,127.0.0.1,::1"
        assert env["HTTPS_PROXY"] == "http://lar_egress:3128"
        assert "NET_RAW" in (services[name].get("cap_drop") or [])
        assert services[name]["entrypoint"][0] == "/lar/proxy-env.sh"
    assert "/app/lar-config.json" in services["mcp-playwright"]["command"]
    egress = services["lar_egress"]
    assert not egress.get("ports")
    assert _memory_mb(egress["deploy"]["resources"]["limits"]["memory"]) == 96
    assert egress["networks"]["ai_network"]["ipv4_address"] == "172.20.0.42"
    assert "lar_egress_net" in egress["networks"]
    owners = []
    for name, svc in services.items():
        nets = svc.get("networks") or {}
        if not isinstance(nets, dict):
            continue
        for cfg in nets.values():
            if isinstance(cfg, dict) and cfg.get("ipv4_address") == "172.20.0.42":
                owners.append(name)
    assert owners == ["lar_egress"]
    internal = services["lar_core"]["environment"]["NO_PROXY"]
    for token in ("172.20.0.13", "lar-qdrant-host", "lar_core", "postgres", "lar_bus", "minio"):
        assert token in internal
    pihole = services["pihole"]["environment"]["FTLCONF_dns_upstreams"]
    assert pihole == "86.54.11.13"
    assert doc["networks"]["lar_egress_net"]["internal"] is True
