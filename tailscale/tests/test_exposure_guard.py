"""Exposure guard passes on the committed Serve configs and fails on bad fixtures."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "check-tailnet-exposure.sh"
COMPOSE = ROOT / "docker-compose.yml"


def _run(serve: Path | None = None, compose: Path | None = None):
    cmd = [str(GUARD)]
    if serve is not None:
        cmd.extend(["--serve", str(serve)])
    if compose is not None:
        cmd.extend(["--compose", str(compose)])
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


def test_committed_configs_pass():
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr


def _write(directory: Path, name: str, doc: dict | None = None, raw: str | None = None):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_funnel_true_fails(tmp_path):
    good = json.loads((ROOT / "tailscale" / "serve" / "lar.json").read_text(encoding="utf-8"))
    good["AllowFunnel"] = {"${TS_CERT_DOMAIN}:443": True, "${TS_CERT_DOMAIN}:8443": False}
    _write(tmp_path, "lar.json", good)
    result = _run(serve=tmp_path, compose=COMPOSE)
    assert result.returncode == 1
    assert "AllowFunnel true" in result.stdout


def test_unknown_upstream_fails(tmp_path):
    doc = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {"${TS_CERT_DOMAIN}:443": {"Handlers": {"/": {"Proxy": "http://10.1.2.3:9/"}}}},
        "AllowFunnel": {"${TS_CERT_DOMAIN}:443": False},
    }
    _write(tmp_path, "lar.json", doc)
    result = _run(serve=tmp_path, compose=COMPOSE)
    assert result.returncode == 1
    assert "not allowlisted" in result.stdout


def test_litellm_off_v1_fails(tmp_path):
    doc = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {"${TS_CERT_DOMAIN}:443": {"Handlers": {"/": {"Proxy": "http://172.20.0.28:4000/"}}}},
        "AllowFunnel": {"${TS_CERT_DOMAIN}:443": False},
    }
    _write(tmp_path, "lar.json", doc)
    result = _run(serve=tmp_path, compose=COMPOSE)
    assert result.returncode == 1
    assert "LiteLLM mounted on /" in result.stdout


def test_duplicate_root_on_lar_app_fails(tmp_path):
    raw = """
{
  "TCP": {"443": {"HTTPS": true}},
  "Web": {
    "${TS_CERT_DOMAIN}:443": {
      "Handlers": {
        "/": {"Proxy": "http://172.29.0.2:8088"},
        "/": {"Proxy": "http://172.29.0.2:8088"}
      }
    }
  },
  "AllowFunnel": {"${TS_CERT_DOMAIN}:443": false}
}
"""
    _write(tmp_path, "lar-app.json", raw=raw)
    result = _run(serve=tmp_path, compose=COMPOSE)
    assert result.returncode == 1
    assert "claimed twice" in result.stdout


def test_host_port_on_ts_lar_fails(tmp_path):
    compose = tmp_path / "compose.yml"
    compose.write_text(
        """
services:
  ts_lar:
    ports:
      - "443:443"
    environment:
      TS_USERSPACE: "true"
  ts_lar_app:
    environment:
      TS_USERSPACE: "true"
""",
        encoding="utf-8",
    )
    result = _run(serve=ROOT / "tailscale" / "serve", compose=compose)
    assert result.returncode == 1
    assert "ts_lar has a ports key" in result.stdout
