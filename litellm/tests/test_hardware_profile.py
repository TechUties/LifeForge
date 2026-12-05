"""Hardware profile: compose caps and the 0.8 memory gate."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "litellm"))

from hardware_profile import (  # noqa: E402
    build_profile,
    hardware_refusal,
    limits_match,
    load_compose,
    model_fits,
    ollama_limits,
    sizes_from_tags,
)


def test_committed_profile_matches_compose_caps():
    compose = load_compose(ROOT / "docker-compose.yml")
    mem, cpus = ollama_limits(compose)
    assert mem == 2048
    assert cpus == 1.0
    profile = json.loads((ROOT / "personal-assistant" / "lar" / "hardware.json").read_text(encoding="utf-8"))
    assert limits_match(profile, compose) == []
    assert profile["gpu"] is False
    assert profile["models"] == []
    assert set(profile) == {"ollama_mem_mb", "ollama_cpus", "gpu", "models"}


def test_fit_rule_uses_eighty_percent_of_the_cap():
    assert model_fits(1638, 2048) is True
    assert model_fits(1639, 2048) is False
    assert model_fits(2000, 2048) is False
    oversized = build_profile(2048, 1.0, False, [{"name": "qwen2.5:1.5b", "size_mb": 2000}])
    config = yaml.safe_load((ROOT / "litellm" / "config.yaml").read_text(encoding="utf-8"))
    assert hardware_refusal("lar-local", oversized, config)
    assert hardware_refusal("lar-default", oversized, config)
    assert hardware_refusal("lar-fast", oversized, config) is None
    unknown = build_profile(2048, 1.0, False, [])
    assert hardware_refusal("lar-local", unknown, config) is None
    fitting = build_profile(2048, 1.0, False, [{"name": "qwen2.5:1.5b", "size_mb": 986}])
    assert hardware_refusal("lar-local", fitting, config) is None


def test_tags_bytes_become_size_mb():
    sizes = sizes_from_tags({"models": [{"name": "qwen2.5:1.5b", "size": 986 * 1048576}]})
    assert sizes == [{"name": "qwen2.5:1.5b", "size_mb": 986}]


def test_silent_cap_change_is_a_mismatch():
    compose = {"services": {"ollama": {"deploy": {"resources": {"limits": {"memory": "4G", "cpus": "2.0"}}}}}}
    profile = build_profile(2048, 1.0, False, [])
    errors = limits_match(profile, compose)
    assert any("ollama_mem_mb" in item for item in errors)
    assert any("ollama_cpus" in item for item in errors)


def test_check_script_passes_and_write_is_static(tmp_path):
    script = ROOT / "scripts" / "lar-hw-profile.sh"
    check = subprocess.run([str(script), "--check"], cwd=ROOT, capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    dest = tmp_path / "hardware.json"
    tags = tmp_path / "tags.json"
    tags.write_text(json.dumps({"models": [{"name": "qwen2.5:1.5b", "size": 1000 * 1048576}]}), encoding="utf-8")
    wrote = subprocess.run(
        [str(script), "--write", "--tags", str(tags), "--out", str(dest)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert wrote.returncode == 0, wrote.stderr
    profile = json.loads(dest.read_text(encoding="utf-8"))
    assert profile["ollama_mem_mb"] == 2048
    assert profile["gpu"] is False
    assert profile["models"] == [{"name": "qwen2.5:1.5b", "size_mb": 1000}]
    committed = (ROOT / "personal-assistant" / "lar" / "hardware.json").read_text(encoding="utf-8")
    assert '"models": []' in committed
