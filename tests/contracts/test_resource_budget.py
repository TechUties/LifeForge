"""Resource budget arithmetic (§10.3c). Compose limits are applied by EGR.1, not this wave."""
import yaml
from pathlib import Path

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
