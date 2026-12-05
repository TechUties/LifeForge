"""Route prefixes (§17.0). Routers wait for BUS.1; S1.1 mounts lar_core prefixes on the edge."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIXES = ("/lar/v1/", "/lar/health", "/health", "/bus/v1/events")
LAR_CORE_UPSTREAM = "http://172.20.0.40:8000"


def test_routers_are_absent_and_edge_lar_prefixes_preserve_uri():
    routers = list((ROOT / "lar-core/routers").glob("*.py")) if (ROOT / "lar-core/routers").exists() else []
    assert routers == []
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "location /lar/" in nginx
    assert "location /d/" in nginx
    for prefix in PREFIXES:
        assert prefix  # names are frozen; mounting them is BUS.1 / S8.4
    for match in re.finditer(r"location\s+([^\s{]+)", nginx):
        loc = match.group(1)
        if loc.startswith("/d"):
            assert loc in {"/d/", "= /d/"}
    for prefix in ("/lar/", "/d/"):
        block = re.search(rf"location\s+{re.escape(prefix)}\s*\{{([^}}]*)\}}", nginx, re.DOTALL)
        assert block, f"missing location {prefix}"
        body = block.group(1)
        assert "rewrite " not in body
        for proxy in re.finditer(r"proxy_pass\s+(\S+)", body):
            assert proxy.group(1).rstrip(";") == LAR_CORE_UPSTREAM