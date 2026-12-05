from pathlib import Path


def test_lar_core_dockerfile_pins_python_and_offline_env():
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "python@sha256:" in dockerfile
    assert "HF_HUB_OFFLINE=1" in dockerfile
    assert "TRANSFORMERS_OFFLINE=1" in dockerfile
    assert "huggingface_hub" in dockerfile
    migrate_root = Path(__file__).resolve().parents[1] / "lar_migrate"
    for path in migrate_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "huggingface" not in text.lower()
        assert "snapshot_download" not in text