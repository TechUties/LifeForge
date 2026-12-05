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


MARKER = "# lar-stage-flow: v1"
WEEKLY = ROOT / "scripts/weekly-stack-update.sh"


def _apply(tmp_path: Path, weekly: Path) -> subprocess.CompletedProcess[str]:
    project = tmp_path / "project"
    project.mkdir()
    shutil.copy(ROOT / "docker-compose.yml", project / "docker-compose.yml")
    _fake_bin(
        "docker",
        "#!/usr/bin/env bash\nif [[ \"${1:-}\" == ps ]]; then echo postgres; exit 0; fi\nexit 0\n",
        tmp_path,
    )
    env = os.environ.copy()
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["SAFE_UPDATE_WEEKLY_SCRIPT"] = str(weekly)
    env["SAFE_UPDATE_PROJECT_DIR"] = str(project)
    env["SAFE_UPDATE_SKIP_VERIFY"] = "1"
    return subprocess.run(
        ["bash", str(SAFE_UPDATE), "--apply"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_integrated_weekly_script_has_stage_marker():
    text = WEEKLY.read_text(encoding="utf-8")
    assert MARKER in text


def test_apply_refuses_missing_marker_without_executing(tmp_path: Path):
    sentinel = tmp_path / "executed"
    weekly = tmp_path / "weekly-stack-update.sh"
    weekly.write_text(
        "#!/bin/sh\nprintf executed > " + str(sentinel) + "\nexit 0\n",
        encoding="utf-8",
    )
    weekly.chmod(weekly.stat().st_mode | stat.S_IEXEC)
    proc = _apply(tmp_path, weekly)
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0
    assert "lar-stage-flow" in combined
    assert "staged; promote" not in combined
    assert not sentinel.exists()


def test_apply_passes_marker_gate_and_only_hands_off_stage(tmp_path: Path):
    calls = tmp_path / "calls"
    weekly = tmp_path / "weekly-stack-update.sh"
    weekly.write_text(
        "#!/bin/sh\n"
        f"{MARKER}\n"
        f"printf '%s\\n' \"$*\" >> {calls}\n"
        "exit 0\n",
        encoding="utf-8",
    )
    weekly.chmod(weekly.stat().st_mode | stat.S_IEXEC)
    proc = _apply(tmp_path, weekly)
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "lacks marker" not in combined
    assert calls.read_text(encoding="utf-8").splitlines() == ["--stage"]


def test_unsigned_promote_and_apply_now_fail_closed(tmp_path: Path):
    stage = tmp_path / "staged"
    stage.mkdir()
    (stage / "digests.lock.candidate").write_text("# lock v2\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_bin("tty", "#!/bin/sh\necho /dev/tty1\n", bin_dir)
    docker_log = tmp_path / "docker.log"
    _fake_bin(
        "docker",
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + str(docker_log) + "\nexit 99\n",
        bin_dir,
    )
    env = os.environ.copy()
    for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "SUDO_USER", "LAR_FLOOR_SIGN_KEY"):
        env.pop(key, None)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["LAR_STAGED_DIR"] = str(stage)
    env["LAR_STAGE_LOCK"] = str(tmp_path / "stage.lock")
    env["LAR_PIN_FILE"] = str(tmp_path / "docker-compose.yml")
    env["LAR_FLOOR_LOCK"] = str(tmp_path / "recovery.lock")
    env["LAR_FLOOR_PUBKEY"] = str(tmp_path / "recovery.pub")
    env["LAR_LOCK_ARCHIVE"] = str(tmp_path / "locks")
    shutil.copy(ROOT / "docker-compose.yml", tmp_path / "docker-compose.yml")
    for command in ("promote", "--apply-now"):
        proc = subprocess.run(
            ["bash", str(WEEKLY), command],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0, combined
        assert "unsigned candidate" in combined
        assert "compose up" not in combined
    assert not docker_log.exists()


def test_apply_sources_compose_helper():
    body = SAFE_UPDATE.read_text(encoding="utf-8")
    assert "scripts/lar-compose-env.sh" in body
    assert "docker compose -f" not in body
    assert "docker-compose.yml" not in body.split("lar-compose-env.sh", 1)[0]