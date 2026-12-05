"""Shared-file markers and the one-time values template (§17.1b, item 45)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MARKERS = {
    "docker-compose.yml": ["lar:coordinator", "lar:S0", "lar:S1", "lar:S2", "lar:S8", "lar:S11"],
    "nginx/conf.d/default.conf": ["lar:S1", "lar:S2", "lar:S3", "lar:S8", "lar:S10"],
    "env.example": [f"lar:S{i}" for i in range(14)],
    "lifeforge.sh": [f"lar:S{i}" for i in range(14)],
    "scripts/smoke-test.sh": [f"lar:S{i}" for i in range(14)],
    "personal-assistant/lar/policy.yaml": ["lar:S10", "lar:S11"],
    "mcp-gateway/app.py": ["lar:S6"],
    "langgraph-supervisor/app.py": ["lar:S2"],
    "host/sudoers/lar": ["lar:S13"],
    "CODEOWNERS": ["lar:S6", "lar:S8"],
}


def _has_region(text: str, name: str) -> bool:
    return f">>> {name}" in text and f"<<< {name}" in text


def test_named_regions_exist_and_values_template_is_short():
    for rel, names in MARKERS.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        for name in names:
            assert _has_region(text, name), f"{rel} missing {name}"
    values = (ROOT / "personal-assistant/lar/VALUES.md").read_text(encoding="utf-8").splitlines()
    assert len(values) <= 12
    assert values[0] == "---"
    assert "owner: sebastian" in values
    assert "Your time" in (ROOT / "personal-assistant/lar/VALUES.md").read_text(encoding="utf-8")
    assert "personal-assistant/lar/VALUES.md" in (ROOT / "CODEOWNERS").read_text(encoding="utf-8")
    assert not (ROOT / "helper/lar_memory.py").exists()
