"""The hospital shift eval passes on the synthetic timeline."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _scorer():
    path = Path(__file__).resolve().parent / "score_hospital.py"
    spec = importlib.util.spec_from_file_location("score_hospital", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_hospital_shift_eval_passes() -> None:
    score_path = _scorer().score_path
    result = score_path(ROOT / "personal-assistant/lar/evals/hospital_shift.jsonl")
    assert result["probes"] == 0
    assert result["staleness_compliance"] == 1.0
    assert result["errors"] == []
    assert result["ok"] is True
    assert "card-interrupt" in result["surfaced"]
    assert "card-low" in result["withheld"]
    assert "card-mid" in result["withheld"]
