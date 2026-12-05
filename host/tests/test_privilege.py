"""S8.3 privilege tiers. Repo side only: no sudo, no /etc, no systemd start."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
LIBEXEC = REPO / "host/libexec"
GUARD_LINT = REPO / "scripts/lar-privilege-lint.py"


def _lint():
    spec = importlib.util.spec_from_file_location("lar_privilege_lint", GUARD_LINT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _hostd():
    spec = importlib.util.spec_from_file_location("lar_hostd", REPO / "host/lar-hostd/lar_hostd.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _run(script: str, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.update(env)
    merged["LAR_WRAPPER_EXECUTE"] = "0"
    return subprocess.run(
        ["bash", str(LIBEXEC / script), *args],
        check=False,
        capture_output=True,
        text=True,
        env=merged,
    )


def _reason(proc: subprocess.CompletedProcess[str]) -> str:
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    return str(payload["reason"])


def test_sudoers_matches_roadmap_and_has_no_tier3():
    roadmap = (REPO / "docs/lar/LIFEFORGE_ROADMAP.md").read_text(encoding="utf-8")
    start = roadmap.index("```\n# /etc/sudoers.d/50-lar")
    block = roadmap[start + 4 : roadmap.index("```", start + 4)]
    assert (REPO / "host/sudoers/50-lar").read_text(encoding="utf-8") == block
    assert "LAR_T3" not in block
    assert "NOPASSWD: LAR_T1, LAR_T2" in block


def test_tier3_paths_and_traversal_are_rejected(tmp_path: Path):
    root = tmp_path / "srv"
    root.mkdir()
    (root / "data").mkdir()
    link = root / "shadow-link"
    link.symlink_to("/etc/shadow")
    env = {"LAR_DATA_ROOT": str(root)}
    good = _run("t1-own-datadir", ["--path", str(root / "data")], env)
    assert good.returncode == 0
    assert json.loads(good.stdout)["executed"] is False
    denied = [
        ["t1-own-datadir", "--path", str(link)],
        ["t1-own-datadir", "--path", str(root / "data" / ".." / ".." / ".." / "etc" / "shadow")],
        ["t1-own-datadir", "--path", "/etc/shadow"],
        ["t1-own-datadir", "--path", "/home/someone"],
        ["t1-own-datadir", "--path", "/root"],
        ["t1-own-datadir", "--path", "/etc/sudoers"],
        ["t1-own-datadir", "--path", "/etc/sudoers.d/50-lar"],
        ["t1-own-datadir", "--path", "/etc/pam.d/common-auth"],
        ["t1-own-datadir", "--path", "/etc/ssh/sshd_config"],
        ["t1-own-datadir", "--path", "/boot/efi"],
        ["t1-own-datadir", "--path", "/sys/firmware/efi"],
        ["t1-restart-own", "--service", "docker"],
        ["t1-mount-volume", "--volume", "../etc"],
        ["t1-mount-volume", "--volume", "Bad"],
    ]
    for script, flag, value in denied:
        proc = _run(script, [flag, value], env)
        assert proc.returncode != 0, value
        assert json.loads(proc.stdout)["failure_class"] == "PRIVILEGE_FORBIDDEN"
    allowed = _run("t1-restart-own", ["--service", "lar_core"], env)
    assert allowed.returncode == 0
    named = _run("t1-mount-volume", ["--volume", "lardata"], env)
    assert named.returncode == 0


def _sign(tmp: Path, record: dict) -> tuple[str, Path]:
    tmp.mkdir(parents=True, exist_ok=True)
    key = tmp / "key.pem"
    pub = tmp / "pub.pem"
    msg = tmp / "msg"
    sig = tmp / "sig"
    subprocess.check_call(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], stdout=subprocess.DEVNULL)
    subprocess.check_call(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)], stdout=subprocess.DEVNULL)
    body = (
        '{"arguments_hash":"%s","exp":%s,"jti":"%s","ns":"%s","proposal_id":"%s","sub":"%s"}'
        % (record["arguments_hash"], record["exp"], record["jti"], record["ns"], record["proposal_id"], record["sub"])
    )
    msg.write_text(body, encoding="utf-8")
    subprocess.check_call(
        ["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(msg), "-out", str(sig)],
        stdout=subprocess.DEVNULL,
    )
    return base64.b64encode(sig.read_bytes()).decode("ascii"), pub


def _approval(tmp: Path, canon: str, *, exp: int, jti: str) -> tuple[list[str], dict[str, str]]:
    digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()
    record = {
        "proposal_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "arguments_hash": digest,
        "sub": "owner",
        "ns": "shared",
        "exp": exp,
        "jti": jti,
    }
    signature, pub = _sign(tmp, record)
    store = tmp / "jti"
    store.mkdir()
    env = {"LAR_CONFIRM_PUB": str(pub), "LAR_JTI_STORE": str(store)}
    args = [
        "--approval", signature,
        "--proposal", record["proposal_id"],
        "--exp", str(exp),
        "--sub", record["sub"],
        "--ns", record["ns"],
        "--jti", jti,
        "--arguments-hash", digest,
    ]
    return args, env


def test_approval_verifies_and_rejects_expiry_and_reused_jti(tmp_path: Path):
    root = tmp_path / "srv"
    disk = root / "disk"
    disk.parent.mkdir()
    disk.write_text("not-a-device", encoding="utf-8")
    resolved = os.path.realpath(disk)
    canon = '{"action":"format_disk","device":"%s"}' % resolved
    exp = int(time.time()) + 120
    args, env = _approval(tmp_path / "ok", canon, exp=exp, jti="jti-once-01")
    env["LAR_DATA_ROOT"] = str(root)
    first = _run("t2-format-disk", ["--device", str(disk), *args], env)
    assert first.returncode == 0, first.stdout + first.stderr
    assert json.loads(first.stdout)["executed"] is False
    second = _run("t2-format-disk", ["--device", str(disk), *args], env)
    assert second.returncode != 0
    assert _reason(second) == "reused_jti"
    old_args, old_env = _approval(tmp_path / "old", canon, exp=int(time.time()) - 30, jti="jti-old-0001")
    old_env["LAR_DATA_ROOT"] = str(root)
    expired = _run("t2-format-disk", ["--device", str(disk), *old_args], old_env)
    assert expired.returncode != 0
    assert _reason(expired) == "expired"
    missing = _run("t2-install-package", ["--package", "bash"], {"LAR_DATA_ROOT": str(root)})
    assert missing.returncode != 0
    assert _reason(missing) == "approval_required"


def test_signed_tier3_path_is_still_refused(tmp_path: Path):
    canon = '{"action":"format_disk","device":"/etc/shadow"}'
    args, env = _approval(tmp_path, canon, exp=int(time.time()) + 120, jti="jti-shadow1")
    env["LAR_DATA_ROOT"] = str(tmp_path / "srv")
    (tmp_path / "srv").mkdir()
    proc = _run("t2-format-disk", ["--device", "/etc/shadow", *args], env)
    assert proc.returncode != 0
    assert _reason(proc) == "tier3_path"
    assert not (tmp_path / "jti" / "jti-shadow1").exists()


def test_lint_passes_and_rejects_mismatch_wildcard_and_tier3(tmp_path: Path):
    lint = _lint()
    assert lint.main([]) == 0
    wild = tmp_path / "wild"
    wild.write_text((REPO / "host/sudoers/50-lar").read_text(encoding="utf-8").replace(
        "/usr/local/libexec/lar/t1-mount-volume",
        "/usr/local/libexec/lar/t1-mount-volume *",
    ), encoding="utf-8")
    assert any("wildcard" in item for item in lint.lint(wild, REPO / "personal-assistant/lar/registry/tools/host"))
    bad = tmp_path / "manifests"
    bad.mkdir()
    (bad / "mount_volume.yaml").write_text(
        (REPO / "personal-assistant/lar/registry/tools/host/mount_volume.yaml").read_text(encoding="utf-8").replace(
            "reversible: true", "reversible: false"
        ),
        encoding="utf-8",
    )
    irreversible = lint.manifest_errors(bad, lint.sudoers_tiers((REPO / "host/sudoers/50-lar").read_text(encoding="utf-8"))[0])
    assert any("tier-1 irreversible" in item for item in irreversible)
    tier3 = tmp_path / "tier3"
    tier3.mkdir()
    text = (REPO / "personal-assistant/lar/registry/tools/host/format_disk.yaml").read_text(encoding="utf-8")
    (tier3 / "format_disk.yaml").write_text(text.replace("tier: 2", "tier: 3"), encoding="utf-8")
    forbidden = lint.manifest_errors(tier3, { "t2-format-disk": 2 })
    assert any(item.startswith("PRIVILEGE_FORBIDDEN") for item in forbidden)
    mismatch = tmp_path / "mismatch"
    mismatch.mkdir()
    (mismatch / "format_disk.yaml").write_text(text.replace("t2-format-disk", "t1-restart-own"), encoding="utf-8")
    crossed = lint.manifest_errors(mismatch, lint.sudoers_tiers((REPO / "host/sudoers/50-lar").read_text(encoding="utf-8"))[0])
    assert any("tier mismatch" in item for item in crossed)


def test_tier3_manifest_fails_registry_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sys.path.insert(0, str(REPO / "mcp-gateway"))
    import lar_connectors
    import lar_registry

    source = (REPO / "personal-assistant/lar/registry/tools/host/format_disk.yaml").read_text(encoding="utf-8")
    (tmp_path / "format_disk.yaml").write_text(source.replace("tier: 2", "tier: 3"), encoding="utf-8")
    monkeypatch.setenv("LAR_REGISTRY_DIR", str(tmp_path))
    lar_registry._CACHE = None
    lar_connectors._CATALOG = None
    with pytest.raises(lar_registry.RegistryError):
        lar_registry.load(force=True)
    lint = _lint()
    errors = lint.manifest_errors(tmp_path, {"t2-format-disk": 2})
    assert any(item.startswith("PRIVILEGE_FORBIDDEN") for item in errors)


def test_real_registry_loads_host_tools(monkeypatch: pytest.MonkeyPatch):
    sys.path.insert(0, str(REPO / "mcp-gateway"))
    import lar_connectors
    import lar_registry

    monkeypatch.delenv("LAR_REGISTRY_DIR", raising=False)
    monkeypatch.setenv("LAR_REPO_ROOT", str(REPO))
    lar_registry._CACHE = None
    lar_connectors._CATALOG = None
    found = lar_registry.load(force=True)
    assert found["host.mount_volume"]["privilege"]["tier"] == 1
    assert found["host.format_disk"]["side_effect"]["reversible"] is False
    assert found["host.format_disk"]["privilege"]["tier"] == 2


def test_hostd_stats_and_forbidden_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_WRAPPER_DIR", str(LIBEXEC))
    monkeypatch.setenv("LAR_HOSTD_SUDO", "0")
    monkeypatch.setenv("LAR_WRAPPER_EXECUTE", "0")
    hostd = _hostd()
    stats = hostd.handle('{"action":"container_stats","args":{}}\n')
    assert stats["ok"] is True
    assert stats["containers"] == []
    denied = hostd.handle('{"action":"edit_sudoers","args":{"path":"/etc/sudoers"}}\n')
    assert denied["failure_class"] == "PRIVILEGE_FORBIDDEN"
    sock = tmp_path / "hostd.sock"
    monkeypatch.setenv("LAR_HOSTD_SOCK", str(sock))
    thread = threading.Thread(target=hostd.serve, args=(str(sock),), daemon=True)
    thread.start()
    client = None
    last = None
    for _ in range(50):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.connect(str(sock))
            last = None
            break
        except OSError as exc:
            last = exc
            client.close()
            time.sleep(0.02)
    if last is not None or client is None:
        raise last or RuntimeError("hostd socket did not accept")
    client.sendall(b'{"action":"container_stats","args":{}}\n')
    data = b""
    while b"\n" not in data:
        data += client.recv(65536)
    client.close()
    payload = json.loads(data.decode("utf-8"))
    assert payload["ok"] is True
    assert "containers" in payload
    mode = oct(sock.stat().st_mode & 0o777)
    assert mode == "0o660"


def test_playbook_lists_host_steps_and_rollback():
    text = (REPO / "docs/playbooks/lar-host-install.md").read_text(encoding="utf-8")
    for phrase in (
        "useradd --system",
        "/srv/lar",
        "install -o root -g root -m 0440 host/sudoers/50-lar /etc/sudoers.d/50-lar",
        "visudo -cf",
        "0755",
        "/etc/lar/confirm.pub",
        "systemctl enable --now lar-hostd",
        "systemctl disable --now lar-hostd",
        "userdel lar",
    ):
        assert phrase in text, phrase
    codeowners = (REPO / "CODEOWNERS").read_text(encoding="utf-8")
    assert "/host/ " in codeowners
    assert "/personal-assistant/lar/policy.yaml " in codeowners
    smoke = (REPO / "scripts/smoke-test.sh").read_text(encoding="utf-8")
    assert "lar-privilege-lint.py" in smoke
    assert yaml.safe_load((REPO / "personal-assistant/lar/registry/tools/host/container_stats.yaml").read_text())["privilege"]["tier"] == 1
