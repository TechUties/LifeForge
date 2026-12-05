"""S8.2 storage judgment, purge proposals, discovery, and backup plan.

The live backup target (L-S8.2) and the human quarterly drill (L-DRILL-Q) stay parked.
hostd has no volume_usage action in this slice; the scan uses it only when a caller answers.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest

from backup import (
    DRILL_SENTENCE,
    plan_commands,
    record_drill,
    register_offline_drill,
    stage_key_bundle,
    tick_drill,
)
from scheduler import Scheduler
from storage import (
    ConfirmationRequired,
    Dataset,
    Scanner,
    cold_tier_proposal,
    days_to_full,
    discover,
    dry_run,
    exclusion_reason,
    execute_delete,
    judge_inventory,
    purge_priority,
    retention_value,
)

ROOT = Path(__file__).resolve().parents[3]
PORT = "55740"
NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
ZURICH = ZoneInfo("Europe/Zurich")


def _ds(dataset_id: str, *, kind: str, nbytes: int, days: float, recoverability: float, **kwargs) -> Dataset:
    return Dataset(
        dataset_id=dataset_id,
        kind=kind,
        location=dataset_id,
        volume="/",
        bytes=nbytes,
        last_access=NOW - timedelta(days=days),
        last_modified=NOW - timedelta(days=days),
        recoverability=recoverability,
        recover_how="fixture",
        sensitivity=kwargs.pop("sensitivity", "personal"),
        **kwargs,
    )


def _inventory() -> list[Dataset]:
    return [
        _ds("minio:processed/2025", kind="minio", nbytes=40, days=120, recoverability=0.8, active_refs=0),
        _ds("minio:thumbnails/old", kind="minio", nbytes=20, days=200, recoverability=0.8, active_refs=0),
        _ds("backup:db/2026-01-01", kind="backup", nbytes=10, days=100, recoverability=0.5, family="db"),
        _ds("log:nginx/old", kind="log", nbytes=50, days=10, recoverability=0.5, active_refs=0),
        _ds("ollama:qwen", kind="ollama", nbytes=40, days=400, recoverability=1.0, active_refs=0),
        _ds("minio:pinned", kind="minio", nbytes=500, days=400, recoverability=0.0, owner_pin=True),
        _ds("minio:secret", kind="minio", nbytes=500, days=400, recoverability=0.0, sensitivity="secret"),
        _ds("minio:only", kind="minio", nbytes=500, days=400, recoverability=0.0, sole_copy=True, active_refs=2),
        _ds("backup:db/2026-05-01", kind="backup", nbytes=500, days=10, recoverability=0.5, family="db"),
        _ds("log:open", kind="log", nbytes=100, days=400, recoverability=0.0, open_file=True),
        _ds("event:2026-05", kind="event_partition", nbytes=80, days=20, recoverability=0.5),
    ]


def test_scoring_table_and_exclusions():
    fresh = _ds("a", kind="minio", nbytes=100, days=0, recoverability=1.0, active_refs=0)
    assert retention_value(fresh, NOW) == pytest.approx(0.35)
    assert purge_priority(fresh, 100, NOW) == pytest.approx(0.65)
    aged = _ds("b", kind="minio", nbytes=400, days=30, recoverability=0.0, active_refs=3)
    expected = 0.35 * (2.718281828 ** -1) + 0.30 + 0.35
    assert retention_value(aged, NOW) == pytest.approx(expected)
    pinned = _ds("c", kind="minio", nbytes=400, days=30, recoverability=0.0, active_refs=3, owner_pin=True)
    assert purge_priority(pinned, 100, NOW) == 0
    rows = _inventory()
    reasons = {row.dataset_id: exclusion_reason(row, rows, NOW) for row in rows}
    assert reasons["minio:pinned"] == "pinned"
    assert reasons["minio:secret"] == "secret"
    assert reasons["minio:only"] == "sole_copy"
    assert reasons["backup:db/2026-05-01"] == "newest_backup"
    assert reasons["log:open"] == "open_file"
    assert reasons["event:2026-05"] == "young_partition"
    assert reasons["backup:db/2026-01-01"] is None
    assert reasons["minio:processed/2025"] is None


def test_purge_order_stops_at_target_and_dry_run_frees_it():
    rows = _inventory()
    judged = judge_inventory(rows, used_bytes=930, capacity=1000, now=NOW)
    proposal = judged["proposal"]
    assert proposal is not None
    assert proposal["decision"] == "allow_as_proposal"
    assert judged["pressure"]["level"] == "urgent"
    assert judged["digest"]
    actions = [item["action"] for item in proposal["items"]]
    rank = {"move_cold": 0, "compress": 1, "delete": 2}
    assert actions == sorted(actions, key=lambda name: rank[name])
    assert actions[0] == "move_cold"
    assert "compress" in actions
    assert actions[-1] == "delete"
    excluded = {
        "minio:pinned",
        "minio:secret",
        "minio:only",
        "backup:db/2026-05-01",
        "log:open",
        "event:2026-05",
    }
    assert excluded.isdisjoint({item["dataset_id"] for item in proposal["items"]})
    ran = dry_run(proposal)
    assert ran["freed_bytes"] >= proposal["target_free_bytes"]
    assert ran["held"] == []
    assert all(event["data"] == {} for event in ran["events"])
    assert all(event["type"] == "lar.ops.storage.purged" for event in ran["events"])
    decisions = [
        event["data"].get("decision")
        for event in proposal["events"]
        if event["type"] == "lar.agent.tool.call.decided"
    ]
    assert decisions == ["allow_as_proposal"]
    assert "allow" not in decisions


def test_irreversible_delete_needs_per_item_confirmation():
    only = [_ds("ollama:custom", kind="ollama", nbytes=100, days=10, recoverability=0.2, active_refs=0)]
    judged = judge_inventory(only, used_bytes=930, capacity=1000, now=NOW)
    proposal = judged["proposal"]
    assert proposal["items"][0]["action"] == "delete"
    assert proposal["items"][0]["irreversible"] is True
    held = dry_run(proposal)
    assert held["freed_bytes"] == 0
    assert held["held"] == ["ollama:custom"]
    with pytest.raises(ConfirmationRequired):
        execute_delete(proposal["items"][0], confirmed=False)
    freed = dry_run(proposal, {"ollama:custom"})
    assert freed["freed_bytes"] == 100
    execute_delete(proposal["items"][0], confirmed=True)


def test_pressure_thresholds_and_forecast():
    quiet = judge_inventory([], used_bytes=840, capacity=1000, now=NOW)
    assert quiet["pressure"]["level"] is None
    assert quiet["proposal"] is None
    digest = judge_inventory([], used_bytes=850, capacity=1000, now=NOW)
    assert digest["pressure"]["level"] == "digest"
    assert digest["proposal"] is None
    assert digest["digest"][0]["label_code"] == "storage.pressure"
    urgent = judge_inventory([], used_bytes=900, capacity=1000, now=NOW, samples=[
        (NOW - timedelta(days=1), 200),
        (NOW, 900),
    ])
    assert urgent["pressure"]["days_to_full"] is not None
    assert urgent["pressure"]["days_to_full"] < 3
    assert urgent["pressure"]["level"] == "urgent"
    flat = days_to_full([(NOW - timedelta(days=2), 100), (NOW, 100)], 1000, NOW)
    assert flat is None


def test_scan_skips_without_readonly_minio_or_volume_usage(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("LAR_MINIO_RO_ACCESS_KEY", raising=False)
    monkeypatch.delenv("LAR_MINIO_RO_SECRET_KEY", raising=False)
    monkeypatch.setenv("MINIO_ROOT_USER", "admin")
    monkeypatch.setenv("MINIO_ROOT_PASSWORD", "secret")
    scanner = Scanner()
    moment = NOW
    first = scanner.scan(moment, env=dict(os.environ))
    assert first is not None
    assert "minio" in first.skipped
    assert "volume_usage" in first.skipped
    assert any("read-only" in warning for warning in first.warnings)
    assert scanner.scan(moment + timedelta(minutes=30), env=dict(os.environ)) is None
    called = []

    def hostd(action, args):
        called.append(action)
        if action != "volume_usage":
            return {"ok": False}
        return {
            "ok": True,
            "datasets": [
                {
                    "dataset_id": "docker:ollama_data",
                    "kind": "docker_volume",
                    "bytes": 10,
                    "recoverability": 1.0,
                    "sensitivity": "personal",
                }
            ],
        }

    forced = scanner.scan(
        moment + timedelta(hours=2),
        force=True,
        env={"LAR_MINIO_RO_ACCESS_KEY": "ro", "LAR_MINIO_RO_SECRET_KEY": "ro-secret"},
        minio_lister=lambda access, secret: [
            _ds("minio:kb", kind="minio", nbytes=5, days=1, recoverability=0.8)
        ],
        hostd=hostd,
    )
    assert forced is not None
    ids = {row.dataset_id for row in forced.datasets}
    assert "docker:ollama_data" in ids
    assert "minio:kb" in ids
    assert called == ["volume_usage"]
    denied = scanner.scan(moment + timedelta(hours=3), force=True, env={}, hostd=lambda action, args: {"ok": False, "failure_class": "PRIVILEGE_FORBIDDEN"})
    assert "volume_usage" in denied.skipped


def test_discovery_blank_disk_is_format_proposal_only(tmp_path: Path):
    spool = tmp_path / "storage-events"
    spool.mkdir()
    (spool / "1.json").write_text('{"kind":"blank","dev":"sdb","fs_type":""}\n', encoding="utf-8")
    (spool / "2.json").write_text('{"kind":"labelled","label":"LARDATA-photos","name":"photos"}\n', encoding="utf-8")
    actions = []

    def hostd(action, args):
        actions.append(action)
        return {"ok": True, "executed": False}

    found = discover(spool, hostd=hostd, now=NOW)
    assert actions == ["mount_volume"]
    assert found["proposals"][0]["tool"] == "storage.format"
    assert found["proposals"][0]["decision"] == "allow_as_proposal"
    assert found["proposals"][0]["applied"] is False
    assert found["mounted"] == ["/srv/lar/volumes/photos"]
    types = [event["type"] for event in found["events"]]
    assert "lar.ops.storage.discovered" in types
    assert "lar.ops.storage.mounted" in types
    assert all(event["data"] == {} for event in found["events"] if event["type"].startswith("lar.ops.storage."))
    assert "format_disk" not in actions


def test_cold_tier_stays_a_proposal():
    proposal = cold_tier_proposal(now=NOW)
    assert proposal["applied"] is False
    assert proposal["decision"] == "allow_as_proposal"
    assert proposal["profile"] == "lar-cold"
    assert proposal["transition_days"] == 90
    assert "mc ilm tier add" in proposal["command"]
    assert all(event["data"].get("decision") != "allow" for event in proposal["events"])


def test_backup_plan_has_tombstones_keys_mirror_and_restic_and_no_qdrant():
    plan = plan_commands(staging="/work", restic_target="rest:owner")
    text = "\n".join(plan["commands"])
    assert "pg_dump -Fc --username=lar_backup --dbname=lar" in text
    assert "--table=lar.shred_keys" in text
    assert plan["includes_shred_tombstones"] is True
    assert "mc mirror --overwrite src/lar-docs" in text
    assert "mc mirror --overwrite src/kb-private/lar" in text
    assert "lar_egress:3128" in text
    assert "--keep-daily 7 --keep-weekly 4 --keep-monthly 12" in text
    assert "--tag shred_keys" in text
    assert "qdrant" not in text
    assert "snapshot" not in text
    assert plan["off_box_qdrant_snapshot"] is False


def test_bundle_copy_is_byte_for_byte_and_stale_bundle_raises_a_card(tmp_path: Path):
    source = tmp_path / "keybundle"
    source.mkdir()
    payload = b"ciphertext-fixture-not-a-key\n"
    age = source / "bundle-2026-01-01.age"
    age.write_bytes(payload)
    (source / "bundle-2026-01-01.json").write_text('{"date":"2026-01-01"}\n', encoding="utf-8")
    dest = tmp_path / "keys"
    copied = stage_key_bundle(source, dest, rotation="2026-06-01")
    assert copied["status"] == "stale"
    assert copied["card"]["state"] == "needs_you"
    assert (dest / "bundle-2026-01-01.age").read_bytes() == payload
    missing = stage_key_bundle(tmp_path / "empty", tmp_path / "none")
    assert missing["status"] == "missing"
    assert missing["card"]["state"] == "needs_you"


def test_host_backup_copies_bundle_and_restore_honors_tombstones(tmp_path: Path):
    source = tmp_path / "bundles"
    source.mkdir()
    payload = (ROOT / "host/tests/fixtures/backup/sample/keys/k-keep").read_bytes() + b"-bundle"
    (source / "bundle-2026-01-02.age").write_bytes(payload)
    (source / "bundle-2026-01-02.json").write_text("{}\n", encoding="utf-8")
    staging = tmp_path / "staging"
    target = tmp_path / "target"
    env = os.environ.copy()
    env.update(
        {
            "LAR_BACKUP_FIXTURE": "1",
            "LAR_BACKUP_STAGING": str(staging),
            "LAR_BACKUP_TARGET": str(target),
            "LAR_KEYBUNDLE_DIR": str(source),
            "LAR_KEY_ROTATION_DATE": "2026-06-01",
        }
    )
    script = ROOT / "host/libexec/lar-backup"
    proc = subprocess.run([str(script)], check=False, capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    assert (target / "keys" / "bundle-2026-01-02.age").read_bytes() == payload
    card = json.loads((staging / "cards" / "bundle.json").read_text(encoding="utf-8"))
    assert card["state"] == "needs_you"
    assert card["reason"] == "stale"
    plan = (staging / "PLAN.txt").read_text(encoding="utf-8")
    assert "lar.shred_keys" in plan
    assert "lar_backup" in plan
    assert "qdrant" not in plan
    archive = ROOT / "host/tests/fixtures/backup/sample"
    restored = tmp_path / "restored"
    good = subprocess.run(
        [str(ROOT / "host/libexec/lar-restore"), "--archive", str(archive), "--target", str(restored)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert good.returncode == 0, good.stderr
    assert (restored / "plain" / "k-keep").read_bytes() == (archive / "records" / "k-keep.blob").read_bytes()
    assert (restored / "plain" / "k-shred").is_file()
    blocked = tmp_path / "blocked"
    after = ROOT / "host/tests/fixtures/backup/tombstones-after.json"
    failed = subprocess.run(
        [
            str(ROOT / "host/libexec/lar-restore"),
            "--archive", str(archive),
            "--target", str(blocked),
            "--tombstones", str(after),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert failed.returncode == 4
    assert "decrypt failed" in failed.stderr
    assert not (blocked / "plain" / "k-shred").exists()
    assert (blocked / "plain" / "k-keep").is_file()
    refused = subprocess.run(
        [
            str(ROOT / "host/libexec/lar-restore"),
            "--archive", str(archive),
            "--target", str(tmp_path / "refused"),
            "--tombstones", str(tmp_path / "missing-list.json"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert refused.returncode == 3
    assert "refuse decrypt" in refused.stderr


def test_backup_sources_do_not_reference_key_paths():
    banned = ("/etc/lar/keys", "confirm.key", "secrets.kek", "lar-witness", "age -r", "age -R")
    paths = [ROOT / "lar-core/backup.py", * (ROOT / "host/libexec").glob("lar-backup*")]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in text, (path.name, token)
    rules = (ROOT / "host/udev/99-lar-storage.rules").read_text(encoding="utf-8")
    assert 'ENV{ID_FS_LABEL}=="LARDATA-*"' in rules
    assert "t0-report-blank" in rules
    unit = (ROOT / "host/systemd/lar-restore-drill.service").read_text(encoding="utf-8")
    assert "User=root" in unit
    assert "/run/lar-drill/was-running" in unit
    assert "browserless" in unit and "mcp-playwright" in unit
    assert "lar-compose-env.sh" in unit
    assert "ExecStopPost=" in unit
    timer = (ROOT / "host/systemd/lar-backup.timer").read_text(encoding="utf-8")
    assert "02:30" in timer
    assert "Europe/Zurich" in timer
    app = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    assert "reset()" in app
    copied = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    body = copied.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("storage.py", "backup.py", "health.py", "diagnose.py", "ritual.py"):
        assert name in body


def test_quarterly_drill_reminder_uses_the_scheduler_clock():
    last = datetime(2026, 1, 1, 10, 0, tzinfo=ZURICH)
    clock = {"now": last}
    scheduler = Scheduler(now=lambda: clock["now"])
    register_offline_drill(scheduler, namespace="shared", last_recorded=last, now=last)
    early = last + timedelta(days=89)
    assert tick_drill(scheduler, early) == []
    due = last + timedelta(days=90)
    first = tick_drill(scheduler, due)
    assert len(first) == 1
    assert first[0]["state"] == "needs_you"
    assert first[0]["sentence"] == DRILL_SENTENCE
    assert tick_drill(scheduler, due + timedelta(days=1)) == []
    second = tick_drill(scheduler, due + timedelta(days=7, seconds=1))
    assert len(second) == 1
    assert second[0]["state"] == "needs_you"
    record_drill(scheduler)
    assert tick_drill(scheduler, due + timedelta(days=21)) == []


def _launch(port: str) -> str:
    if shutil.which("docker") is None:
        pytest.fail("S8.2 migration test needs ephemeral Postgres")
    container = f"lar-s82-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s82_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(started.stderr)
    url = f"postgresql://postgres:lar_s82_test@127.0.0.1:{port}/lar"
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return url
        except psycopg.Error:
            time.sleep(0.4)
    pytest.fail("postgres did not start")


def test_storage_migration_up_down_up_has_no_ns_column():
    url = _launch(PORT)
    up = (ROOT / "personal-assistant/lar/migrations/008b_storage.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/008b_storage.down.sql").read_text(encoding="utf-8")
    try:
        with psycopg.connect(url) as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS lar")
            conn.execute(
                """
                DO $$ BEGIN
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_migrate') THEN CREATE ROLE lar_migrate; END IF;
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_app') THEN CREATE ROLE lar_app; END IF;
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_worker') THEN CREATE ROLE lar_worker; END IF;
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_backup') THEN CREATE ROLE lar_backup; END IF;
                END $$
                """
            )
            conn.execute(up)
            conn.execute(down)
            conn.execute(up)
            columns = [
                row[0]
                for row in conn.execute(
                    """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = 'lar' AND table_name = 'storage_datasets'
                    """
                ).fetchall()
            ]
            assert "ns" not in columns
            assert "dataset_id" in columns
            conn.execute(
                """
                INSERT INTO lar.storage_datasets
                  (dataset_id, kind, location, volume, bytes, recoverability, sensitivity)
                VALUES ('minio:fixture', 'minio', 'fixture', '/', 1, 0.8, 'personal')
                """
            )
            found = conn.execute("SELECT count(*) FROM lar.storage_datasets").fetchone()
            assert found[0] == 1
    finally:
        subprocess.run(["docker", "rm", "-f", f"lar-s82-pg-{PORT}"], capture_output=True, check=False)
