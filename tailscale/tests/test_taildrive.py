"""Taildrive stays two named shares under /srv/lar, and a write needs the owner gate."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "check-tailnet-exposure.sh"
SHARES = ROOT / "tailscale" / "drive" / "shares.json"
POLICY = ROOT / "tailscale" / "policy.example.hujson"


def _run(shares: Path | None = None, policy: Path | None = None, compose: Path | None = None):
    cmd = [str(GUARD)]
    if shares is not None:
        cmd.extend(["--shares", str(shares)])
    if policy is not None:
        cmd.extend(["--policy", str(policy)])
    if compose is not None:
        cmd.extend(["--compose", str(compose)])
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


def _shares():
    return json.loads(SHARES.read_text(encoding="utf-8"))


def _write_shares(directory: Path, doc: dict) -> Path:
    path = directory / "shares.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_committed_shares_and_policy_pass():
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr
    doc = _shares()
    assert doc["apply"] == "never"
    assert doc["human_gate"] == "admin_console_policy"
    assert [row["name"] for row in doc["shares"]] == ["lar-inbox", "lar-outbox"]
    assert "/home/srv/tu-vm" in doc["deny"]
    policy = POLICY.read_text(encoding="utf-8")
    assert '"shares": ["lar-inbox"], "access": "rw"' in policy
    assert '"shares": ["lar-outbox"], "access": "ro"' in policy


def test_repo_path_is_denied(tmp_path):
    doc = _shares()
    doc["shares"][0]["path"] = "/home/srv/tu-vm"
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "repo checkout /home/srv/tu-vm" in result.stdout


def test_deny_list_must_name_the_repo(tmp_path):
    doc = _shares()
    doc["deny"] = [item for item in doc["deny"] if item != "/home/srv/tu-vm"]
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "not on guard deny list (/home/srv/tu-vm)" in result.stdout


def test_secret_and_volume_paths_are_denied(tmp_path):
    cases = {
        "/srv/lar/.env": ".env",
        "/srv/ssl/certs": "ssl/",
        "/srv/lar/vpn": "vpn/",
        "/srv/lar/volumes/cold": "volumes",
        "/var/lib/docker/volumes/tu-vm_postgres": "volumes",
    }
    for path, reason in cases.items():
        doc = _shares()
        doc["shares"][0]["path"] = path
        result = _run(shares=_write_shares(tmp_path, doc))
        assert result.returncode == 1, path
        assert reason in result.stdout, path


def test_path_outside_srv_lar_is_denied(tmp_path):
    doc = _shares()
    doc["shares"][0]["path"] = "/tmp/lar-inbox"
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "not under /srv/lar" in result.stdout


def test_extra_share_is_denied(tmp_path):
    doc = _shares()
    doc["shares"].append(
        {
            "name": "lar-repo",
            "path": "/srv/lar/repo",
            "access": "ro",
            "human_gate": "required",
        }
    )
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "not lar-inbox or lar-outbox" in result.stdout


def test_outbox_writable_is_denied(tmp_path):
    doc = _shares()
    doc["shares"][1]["access"] = "rw"
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "lar-outbox" in result.stdout
    assert "must be ro" in result.stdout


def test_write_without_human_gate_is_denied(tmp_path):
    doc = _shares()
    doc["shares"][0]["human_gate"] = "absent"
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "writable Taildrive mount ships without the human gate" in result.stdout


def test_auto_apply_of_writable_share_is_denied(tmp_path):
    doc = _shares()
    doc["apply"] = "on-start"
    result = _run(shares=_write_shares(tmp_path, doc))
    assert result.returncode == 1
    assert "writable Taildrive mount ships without the human gate" in result.stdout


def test_wildcard_policy_share_is_denied(tmp_path):
    policy = tmp_path / "policy.hujson"
    policy.write_text(
        """
{
  "grants": [
    { "src": ["group:lar-owner"], "dst": ["lf-host"], "app": { "tailscale.com/cap/drive": [
        { "shares": ["*"], "access": "rw" },
        { "shares": ["lar-outbox"], "access": "ro" } ] } }
  ],
  "nodeAttrs": [
    { "target": ["lf-host"], "attr": ["drive:share"] },
    { "target": ["group:lar-owner"], "attr": ["drive:access"] }
  ]
}
""",
        encoding="utf-8",
    )
    result = _run(policy=policy)
    assert result.returncode == 1
    assert "wildcard" in result.stdout


def test_policy_outbox_rw_is_denied(tmp_path):
    policy = tmp_path / "policy.hujson"
    policy.write_text(
        """
{
  "grants": [
    { "src": ["group:lar-owner"], "dst": ["lf-host"], "app": { "tailscale.com/cap/drive": [
        { "shares": ["lar-inbox"], "access": "rw" },
        { "shares": ["lar-outbox"], "access": "rw" } ] } }
  ],
  "nodeAttrs": [
    { "target": ["lf-host"], "attr": ["drive:share"] },
    { "target": ["group:lar-owner"], "attr": ["drive:access"] }
  ]
}
""",
        encoding="utf-8",
    )
    result = _run(policy=policy)
    assert result.returncode == 1
    assert "lar-outbox" in result.stdout
    assert "must be ro" in result.stdout


def test_policy_funnel_is_denied(tmp_path):
    policy = tmp_path / "policy.hujson"
    policy.write_text(
        """
{
  "grants": [
    { "src": ["group:lar-owner"], "dst": ["lf-host"], "app": { "tailscale.com/cap/drive": [
        { "shares": ["lar-inbox"], "access": "rw" },
        { "shares": ["lar-outbox"], "access": "ro" } ] } }
  ],
  "nodeAttrs": [
    { "target": ["*"], "attr": ["funnel", "drive:share"] },
    { "target": ["group:lar-owner"], "attr": ["drive:access"] }
  ]
}
""",
        encoding="utf-8",
    )
    result = _run(policy=policy)
    assert result.returncode == 1
    assert "funnel nodeAttr" in result.stdout


def test_compose_share_mount_is_denied(tmp_path):
    compose = tmp_path / "compose.yml"
    compose.write_text(
        """
services:
  ts_lar:
    environment:
      TS_USERSPACE: "true"
    volumes:
      - /srv/lar/inbox:/mnt/inbox
  ts_lar_app:
    environment:
      TS_USERSPACE: "true"
""",
        encoding="utf-8",
    )
    result = _run(compose=compose)
    assert result.returncode == 1
    assert "mounts a Taildrive or repo path" in result.stdout
