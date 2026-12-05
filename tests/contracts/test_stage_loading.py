"""Stage registry at wave 0 (§19). Expected entries stay placeholder until their slices land."""
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLOTS = ("clearance", "routing", "local_queue", "canary", "witness_sign")


def test_five_slots_are_placeholders_and_files_are_absent():
    doc = yaml.safe_load((ROOT / "docs/lar/contracts/stages.yaml").read_text(encoding="utf-8"))
    assert list(doc["slots"]) == list(SLOTS)
    assert not (ROOT / "lar-core/app.py").exists()
    for slot, item in doc["slots"].items():
        assert item["expected"] == "placeholder"
        assert not (ROOT / item["module"]).exists()
