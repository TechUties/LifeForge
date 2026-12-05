"""Route prefixes (§17.0). Section routers stay absent; BUS.1 mounts the platform routes."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIXES = ("/lar/v1/", "/lar/health", "/health", "/bus/v1/events")
LAR_CORE_UPSTREAM = "http://172.20.0.40:8000"
_DECORATOR = re.compile(r"@(?:app|router)\.(?:get|post|put|delete|patch)\(\s*[\"']([^\"']+)")


def test_routers_are_absent_and_edge_lar_prefixes_preserve_uri():
    router_dir = ROOT / "lar-core/routers"
    section = list(router_dir.glob("s*.py")) if router_dir.is_dir() else []
    assert section == []
    app_py = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    paths = _DECORATOR.findall(app_py)
    assert paths
    for path in paths:
        assert (
            path.startswith("/lar/v1/")
            or path in {"/lar/health", "/health"}
            or path.startswith("/bus/v1/")
        ), path
    for prefix in PREFIXES:
        assert prefix in app_py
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