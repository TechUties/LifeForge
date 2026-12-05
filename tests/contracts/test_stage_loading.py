"""Stage registry (§2.3a). The coordinator flips expected in the merge commit.

On an owner slice the named module may already be present while stages.yaml still
says placeholder. LAR_STAGES_EXPECTED=<slot>=<module> is the coordinator overlay.
"""
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lar-core"))

from stages import StageConflict, load_stages  # noqa: E402

SLOTS = ("clearance", "routing", "local_queue", "canary", "witness_sign")


def _overlay() -> dict[str, str]:
    found: dict[str, str] = {}
    for part in os.environ.get("LAR_STAGES_EXPECTED", "").split(","):
        if "=" not in part:
            continue
        slot, module = part.split("=", 1)
        found[slot.strip()] = module.strip()
    return found


def test_slots_match_the_contract_or_the_owner_module():
    doc = yaml.safe_load((ROOT / "docs/lar/contracts/stages.yaml").read_text(encoding="utf-8"))
    assert list(doc["slots"]) == list(SLOTS)
    assert (ROOT / "lar-core/app.py").is_file()
    overlay = _overlay()
    registry = load_stages()
    for slot, item in doc["slots"].items():
        named = item["module"]
        assert item["expected"] in {"placeholder", named}
        expected = overlay.get(slot, item["expected"])
        present = (ROOT / named).is_file()
        if expected == "placeholder" and present and slot not in overlay:
            expected = named
        if expected == "placeholder":
            assert not present
            assert registry.is_placeholder(slot)
            assert registry.meta[slot]["impl_module"] == "stages.placeholders"
            continue
        assert expected == named
        assert present
        assert registry.is_placeholder(slot) is False
        assert registry.meta[slot]["owner"] == item["owner"]
        assert registry.meta[slot]["impl_module"] == "stages." + Path(named).stem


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
