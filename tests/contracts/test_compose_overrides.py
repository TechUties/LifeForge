"""Compose override order and empty stage files (§19)."""
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_files_list_and_empty_overrides_parse():
    listed = (ROOT / "compose/lar/FILES").read_text(encoding="utf-8").splitlines()
    assert listed[0] == "docker-compose.yml"
    assert listed[1:] == [f"compose/lar/s{i}.yml" for i in range(14)]
    for rel in listed:
        doc = yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))
        assert isinstance(doc, dict)
    env = (ROOT / "scripts/lar-compose-env.sh").read_text(encoding="utf-8")
    assert "COMPOSE_PATH_SEPARATOR=:" in env
    assert "set -e" not in env
    assert "BASH_SOURCE" in env
