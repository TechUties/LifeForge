"""MIG.1 safe-update staged apply guardrails (roadmap §10.2 v1.8/v1.9)."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAFE_UPDATE = ROOT / "scripts/safe-update.sh"


def _fake_bin(name: str, body: str, tmp: Path) -> Path:
    path = tmp / name
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_apply_refuses_without_stage_marker(tmp_path: Path):
    weekly = tmp_path / "weekly-stack-update.sh"
    shutil.copy(ROOT / "scripts/weekly-stack-update.sh", weekly)
    fake_docker = _fake_bin(
        "docker",
        "#!/usr/bin/env bash\nif [[ \"${1:-}\" == ps ]]; then echo postgres; exit 0; fi\nexit 0\n",
        tmp_path,
    )
    env = os.environ.copy()
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["SAFE_UPDATE_WEEKLY_SCRIPT"] = str(weekly)
    env["SAFE_UPDATE_PROJECT_DIR"] = str(ROOT)
    env["SAFE_UPDATE_SKIP_VERIFY"] = "1"
    proc = subprocess.run(
        ["bash", str(SAFE_UPDATE), "--apply"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    combined = proc.stdout + proc.stderr
    assert "lar-stage-flow" in combined
    assert "staged; promote" not in combined


def test_apply_sources_compose_helper():
    body = SAFE_UPDATE.read_text(encoding="utf-8")
    assert "scripts/lar-compose-env.sh" in body
    assert "docker compose -f" not in body
    assert "docker-compose.yml" not in body.split("lar-compose-env.sh", 1)[0]