"""Resource budget arithmetic (§10.3c). Compose limits for present services match the frozen file."""
import yaml
from pathlib import Path

from compose_support import compose_config

ROOT = Path(__file__).resolve().parents[2]


def test_sums_fit_both_profiles():
    doc = yaml.safe_load((ROOT / "docs/lar/contracts/resource_budget.yaml").read_text(encoding="utf-8"))
    groups = {"existing": 0, "lar": 0, "host": 0}
    for item in doc["services"]:
        groups[item["group"]] += item["limit_mb"]
    assert groups == {"existing": 9040, "lar": 2464, "host": 768}
    assert groups["existing"] + groups["lar"] + groups["host"] == doc["total_mb"] == 12272
    assert doc["total_mb"] <= doc["ceiling_mb"] == 12288
    assert doc["profile_8gb_mb"] == 7792
    assert doc["profile_8gb_mb"] <= doc["profile_8gb_ceiling_mb"] == 8192
    assert set(doc["excluded"]) == {"open_terminal", "qdrant"}
    expected = {item["name"]: item["limit_mb"] for item in doc["services"]}
    rendered = compose_config()
    for name, svc in rendered["services"].items():
        limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits") or {}
        memory = limits.get("memory")
        assert memory is not None, name
        if isinstance(memory, str) and memory.isdigit():
            got = int(memory) / (1024 * 1024)
        else:
            got = float(memory) / (1024 * 1024)
        if name in doc["excluded"]:
            continue
        assert name in expected, name
        assert got == expected[name], name
