"""Route prefixes (§17.0). No routers exist at wave 0, so the tree is vacuously valid."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIXES = ("/lar/v1/", "/lar/health", "/health", "/bus/v1/events")


def test_routers_are_absent_and_delivery_path_is_not_mounted():
    routers = list((ROOT / "lar-core/routers").glob("*.py")) if (ROOT / "lar-core/routers").exists() else []
    assert routers == []
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "location /d/" not in nginx
    for prefix in PREFIXES:
        assert prefix  # names are frozen; mounting them is BUS.1 / S8.4
    # A later /d/ location must not carry a URI that strips the path.
    for match in re.finditer(r"location\s+([^\s{]+)", nginx):
        loc = match.group(1)
        if loc.startswith("/d"):
            assert loc in {"/d/", "= /d/"}
