"""Stage registry (§2.3a). Expected entries stay placeholder until their owners land."""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lar-core"))

from stages import StageConflict, load_stages  # noqa: E402

SLOTS = ("clearance", "routing", "local_queue", "canary", "witness_sign")


def test_five_slots_are_placeholders_and_files_are_absent():
    doc = yaml.safe_load((ROOT / "docs/lar/contracts/stages.yaml").read_text(encoding="utf-8"))
    assert list(doc["slots"]) == list(SLOTS)
    assert (ROOT / "lar-core/app.py").is_file()
    registry = load_stages()
    for slot, item in doc["slots"].items():
        assert item["expected"] == "placeholder"
        assert not (ROOT / item["module"]).exists()
        assert registry.is_placeholder(slot)
        assert registry.meta[slot]["impl_module"] == "stages.placeholders"


def test_fake_stage_replaces_placeholder_and_two_files_refuse(tmp_path: Path):
    impl = (
        "def impl(*_a, **_k):\n"
        "    return {'alias': 'lar-fast', 'decision_id': 'fixed', 'defer': False}\n"
        "STAGE = {'slot': 'routing', 'impl': impl, 'owner': 'S5.4'}\n"
    )
    (tmp_path / "s5_route_decide.py").write_text(impl, encoding="utf-8")
    registry = load_stages(tmp_path)
    assert registry.is_placeholder("routing") is False
    assert registry.get("routing")("ns", "chat", [], "lar-local")["alias"] == "lar-fast"
    assert registry.is_placeholder("clearance") is True
    (tmp_path / "s5_route_other.py").write_text(impl, encoding="utf-8")
    try:
        load_stages(tmp_path)
    except StageConflict:
        return
    raise AssertionError("two files for one slot must refuse startup")
