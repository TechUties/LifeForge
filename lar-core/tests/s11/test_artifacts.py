"""S11.6 physical documents. Dates stay proposed until a direct edge confirm."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_KEYBYTES

import lar_bus
import secrets as lar_secrets
from app import create_app
from artifacts import MemoryTika, ObjectStore, object_aad
from identity import IdentityVerifier, sign_token
from scheduler import Scheduler, start_scheduled

ROOT = Path(__file__).resolve().parents[3]
NS_A = "alpha"
NS_B = "beta"
LOCATION = "blue folder, office shelf 2"
PLAINTEXT = b"LEASE AGREEMENT\nIssued: 2024-01-15\nExpires: 2026-12-31\nTenant copy of the harbor flat.\n"
PHRASE = "Tenant copy of the harbor flat."
NOTICE = "2026-10-02"
CLOCK = datetime(2026, 6, 1, tzinfo=timezone.utc)


def _ports() -> list[str]:
    preferred = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55640")
    ports = []
    for port in (preferred, "55641"):
        if port in {"55432", "55442", "5432"}:
            continue
        if port not in ports:
            ports.append(port)
    return ports or ["55640"]


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S11.6 tests need ephemeral Postgres; docker is not available")


def _wait(url: str) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.Error:
            time.sleep(0.5)
    pytest.fail("ephemeral Postgres did not become ready")


@pytest.fixture(scope="module")
def artifact_pg() -> str:
    _docker()
    errors: list[str] = []
    container = ""
    url = ""
    for port in _ports():
        container = f"lar-s116-pg-{port}"
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        started = subprocess.run(
            [
                "docker", "run", "-d", "--rm", "--name", container,
                "-e", "POSTGRES_PASSWORD=lar_art_test",
                "-e", "POSTGRES_DB=lar",
                "-p", f"127.0.0.1:{port}:5432",
                "postgres:15-alpine",
            ],
            capture_output=True,
            check=False,
        )
        if started.returncode != 0:
            errors.append(started.stderr.decode("utf-8", errors="replace"))
            continue
        url = f"postgresql://postgres:lar_art_test@127.0.0.1:{port}/lar"
        break
    if not url:
        pytest.fail("ephemeral Postgres did not start\n" + "\n".join(errors))
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "002_registry_proposals.sql",
                "003_cards.sql",
                "006_sched.sql",
                "016_classification.sql",
                "018_artifacts.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(artifact_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek = b"d" * 32
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(kek)
    objects = ObjectStore(ready=True)
    tika = MemoryTika()
    scheduler = Scheduler()
    previous = {
        name: os.environ.get(name)
        for name in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_DOCS_BUCKET")
    }
    os.environ["LAR_DATABASE_URL"] = artifact_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ.pop("LAR_DOCS_BUCKET", None)
    lar_bus._SCHEMA_CACHE = None
    with psycopg.connect(artifact_pg) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s), (%s, 'person', %s)",
            (NS_A, ["owner"], NS_B, ["owner"]),
        )
        conn.commit()
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    app.state.artifact_objects = objects
    app.state.artifact_tika = tika
    app.state.artifact_clock = lambda: CLOCK
    app.state.artifact_scheduler = scheduler
    client = TestClient(app)
    yield {
        "url": artifact_pg,
        "kek": kek,
        "objects": objects,
        "tika": tika,
        "scheduler": scheduler,
        "client": client,
        "edge": edge,
        "owui": owui,
    }
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    client.close()


def _token(private: Ed25519PrivateKey, ns: str, *, iss: str = "edge", act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": uuid.uuid4().hex,
    }
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def _headers(world, ns: str, *, iss: str = "edge", act: dict | None = None, header_ns: str | None = None) -> dict[str, str]:
    key = world["owui"] if iss == "owui" else world["edge"]
    return {
        "X-Lar-Identity": _token(key, ns, iss=iss, act=act),
        "X-Lar-NS": header_ns or ns,
    }


def _cipher() -> dict[str, str]:
    dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
    nonce, ciphertext = lar_secrets.seal_with_key(PLAINTEXT, dek, object_aad(NS_A))
    return {
        "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "key_b64": base64.b64encode(dek).decode("ascii"),
        "physical_location": LOCATION,
    }


def _count(url: str, sql: str, args: tuple = ()) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute(sql, args).fetchone()[0])


def _event_blob(url: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events").fetchall()
    return "\n".join(row[0] for row in rows)


def test_image_keeps_export_and_does_not_watch_lar_docs():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "export.py",
        "onboard_source.py",
        "capture.py",
        "classify.py",
        "redact.py",
        "artifacts.py",
        "scheduler.py",
    ):
        assert name in copied
    source = (ROOT / "lar-core/artifacts.py").read_text(encoding="utf-8")
    for banned in ("make_bucket", "create_bucket", "boto3", "Minio("):
        assert banned not in source
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "WATCH_BUCKETS=tika-pipe,n8n-workflows,kb-public" in compose
    assert "lar-docs" not in compose
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    sql = (ROOT / "personal-assistant/lar/migrations/018_artifacts.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/018_artifacts.down.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "'lease'" in sql and "'prescription'" in sql and "'insurance_policy'" in sql
    assert "'proposed'" in sql and "'active'" in sql and "'retired'" in sql
    assert "DEFAULT 'sensitive'" in sql
    assert "dates jsonb" in sql
    assert "CREATE FUNCTION" not in sql
    assert "CREATE OR REPLACE" not in sql
    assert "DROP FUNCTION" not in sql
    assert "DROP FUNCTION" not in down
    assert "lar.artifacts" not in (ROOT / "personal-assistant/lar/migrations/020_export.sql").read_text(encoding="utf-8")


def test_missing_bucket_raises_one_needs_you_card(world):
    phrase = "do not store this scan while the bucket is missing"
    secret = phrase.encode("utf-8")
    dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
    nonce, ciphertext = lar_secrets.seal_with_key(secret, dek, object_aad(NS_A))
    body = {
        "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "key_b64": base64.b64encode(dek).decode("ascii"),
        "physical_location": LOCATION,
        "title": phrase,
    }
    missing = world["client"].post("/lar/v1/artifacts", json={})
    assert missing.status_code == 401
    assert missing.json()["detail"] == "NEEDS_IDENTITY"
    before_rows = _count(world["url"], "SELECT count(*) FROM lar.artifacts")
    before_calls = len(world["tika"].calls)
    before_objects = dict(world["objects"].objects)
    world["objects"].ready = False
    try:
        first = world["client"].post("/lar/v1/artifacts", headers=_headers(world, NS_A), json=body)
        second = world["client"].post("/lar/v1/artifacts", headers=_headers(world, NS_A), json=body)
    finally:
        world["objects"].ready = True
    assert first.status_code == 200, first.text
    assert first.json()["stored"] is False
    assert first.json()["enabled"] is False
    assert first.json()["human_step"] == "L-S8.4"
    assert first.json()["card"]["state"] == "needs_you"
    assert first.json()["card"]["title_code"] == "l-s8.4"
    assert second.json()["card"]["card_id"] == first.json()["card"]["card_id"]
    assert phrase not in first.text
    assert LOCATION not in first.text
    assert _count(world["url"], "SELECT count(*) FROM lar.artifacts") == before_rows
    assert len(world["tika"].calls) == before_calls
    assert world["objects"].objects == before_objects
    with psycopg.connect(world["url"]) as conn:
        cards = conn.execute(
            "SELECT card FROM lar.cards WHERE card->>'title_code' = 'l-s8.4'"
        ).fetchall()
        events = conn.execute(
            "SELECT count(*) FROM lar.events WHERE type = 'lar.ui.card.needs_you' AND envelope::text LIKE %s",
            (f"%{first.json()['card']['card_id']}%",),
        ).fetchone()[0]
    assert len(cards) == 1
    card = cards[0][0]
    if isinstance(card, str):
        card = json.loads(card)
    assert phrase not in json.dumps(card)
    assert int(events) == 1
    blob = _event_blob(world["url"])
    assert phrase not in blob
    assert PHRASE not in blob


def test_lease_stays_proposed_until_edge_confirm(world):
    before_calls = len(world["tika"].calls)
    created = world["client"].post("/lar/v1/artifacts", headers=_headers(world, NS_A), json=_cipher())
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["stored"] is True
    assert body["status"] == "proposed"
    assert body["kind"] == "lease"
    assert body["class"] == "sensitive"
    assert body["dates"]["state"] == "proposed"
    assert body["dates"]["issued"] == "2024-01-15"
    assert body["dates"]["expires"] == "2026-12-31"
    assert body["dates"]["renewal_notice_by"] == NOTICE
    assert body["gate"] == "confirm"
    assert PHRASE not in created.text
    artifact_id = body["id"]
    assert len(world["tika"].calls) == before_calls + 1
    assert world["tika"].calls[-1] == PLAINTEXT
    stored = world["objects"].objects[body["scan_ref"]]
    assert PLAINTEXT not in stored
    assert PHRASE.encode("utf-8") not in stored
    with psycopg.connect(world["url"]) as conn:
        row = conn.execute(
            "SELECT title, physical_location, extracted, status, dates FROM lar.artifacts WHERE id = %s",
            (artifact_id,),
        ).fetchone()
        proposals = conn.execute("SELECT count(*) FROM lar.proposals").fetchone()[0]
        triggers = conn.execute("SELECT count(*) FROM lar.triggers").fetchone()[0]
    assert row[3] == "proposed"
    assert "LEASE AGREEMENT" not in row[0]
    assert LOCATION not in (row[1] or "")
    assert PHRASE not in (row[2] or "")
    assert _json(row[4])["state"] == "proposed"
    assert int(proposals) == 0
    assert int(triggers) == 0
    acted = world["client"].post(
        f"/lar/v1/artifacts/{artifact_id}/accept",
        headers=_headers(world, NS_A, act={"sub": "owner", "exp": int(time.time()) + 30}),
    )
    assert acted.status_code == 401
    assert acted.json()["detail"] == "ACT_ABUSE"
    owui = world["client"].post(
        f"/lar/v1/artifacts/{artifact_id}/accept",
        headers=_headers(world, NS_A, iss="owui"),
    )
    assert owui.status_code == 403
    assert owui.json()["detail"] == "CONFIRM_NEEDS_EDGE"
    assert _count(world["url"], "SELECT count(*) FROM lar.artifacts WHERE id = %s AND status = 'proposed'", (artifact_id,)) == 1
    other = world["client"].get(f"/lar/v1/artifacts/{artifact_id}", headers=_headers(world, NS_B))
    assert other.status_code == 401
    assert LOCATION not in other.text
    assert PHRASE not in other.text
    mismatched = world["client"].get(
        f"/lar/v1/artifacts/{artifact_id}",
        headers=_headers(world, NS_A, header_ns=NS_B),
    )
    assert mismatched.status_code == 401
    confirmed = world["client"].post(
        f"/lar/v1/artifacts/{artifact_id}/accept",
        headers=_headers(world, NS_A),
    )
    assert confirmed.status_code == 200, confirmed.text
    view = confirmed.json()
    assert view["status"] == "active"
    assert view["dates"]["state"] == "active"
    assert view["reminder"]["status"] == "pending"
    assert view["reminder"]["tool"] == "artifact.renewal"
    assert view["calendar"]["tool"] == "calendar.propose_slot"
    assert view["calendar"]["status"] == "pending"
    assert view["calendar"]["booked"] is False
    assert view["trigger"]["confirmed_by"] is None
    assert view["card"]["state"] == "needs_you"
    assert view["card"]["fields"]["physical_location"] == LOCATION
    assert PHRASE not in confirmed.text
    trigger_id = view["trigger"]["id"]
    with psycopg.connect(world["url"]) as conn:
        proposal = conn.execute(
            "SELECT status, arguments::text FROM lar.proposals WHERE id = %s",
            (view["reminder"]["id"],),
        ).fetchone()
        calendar = conn.execute(
            "SELECT status, tool, arguments::text, result FROM lar.proposals WHERE id = %s",
            (view["calendar"]["id"],),
        ).fetchone()
        event = conn.execute(
            "SELECT kind, state, lead_time_days, calendar_ref FROM lar.artifact_events WHERE artifact_id = %s",
            (artifact_id,),
        ).fetchone()
        trigger = conn.execute(
            "SELECT confirmed_by, spec::text FROM lar.triggers WHERE id = %s",
            (trigger_id,),
        ).fetchone()
        card = conn.execute(
            "SELECT card FROM lar.cards WHERE card_id = %s",
            (view["card"]["card_id"],),
        ).fetchone()[0]
    assert proposal[0] == "pending"
    assert LOCATION not in proposal[1]
    assert PHRASE not in proposal[1]
    assert calendar[0] == "pending"
    assert calendar[1] == "calendar.propose_slot"
    assert calendar[3] is None
    assert LOCATION not in calendar[2]
    assert "booked" in calendar[2]
    assert event[0] == "renews"
    assert event[1] == "proposed"
    assert int(event[2]) == 90
    assert event[3] == view["calendar"]["id"]
    assert trigger[0] is None
    assert LOCATION not in trigger[1]
    assert PHRASE not in trigger[1]
    assert '"lead_time_h":2160' in trigger[1].replace(" ", "")
    if isinstance(card, str):
        card = json.loads(card)
    assert card["fields"]["physical_location"] == LOCATION
    assert card["state"] == "needs_you"
    blob = _event_blob(world["url"])
    assert LOCATION not in blob
    assert PHRASE not in blob
    assert "LEASE AGREEMENT" not in blob
    registered = world["scheduler"].triggers[-1]
    assert registered["id"] == trigger_id
    assert registered["confirmed_by"] is None
    assert LOCATION not in json.dumps(registered)
    with psycopg.connect(world["url"]) as conn:
        unconfirmed = start_scheduled(
            NS_A,
            {"id": trigger_id, "ns": NS_A, "confirmed_by": None},
            str(uuid.uuid4()),
            conn=conn,
            exp=int(time.time()) + 3600,
        )
    assert unconfirmed["run"]["act"] is None
    assert unconfirmed["commit"]["executed"] is False
    assert unconfirmed["commit"]["decision"] == "allow_as_proposal"
    again = world["client"].post(
        f"/lar/v1/artifacts/{artifact_id}/accept",
        headers=_headers(world, NS_A),
    )
    assert again.status_code == 200, again.text
    assert again.json()["reminder"]["id"] == view["reminder"]["id"]
    assert _count(world["url"], "SELECT count(*) FROM lar.triggers WHERE spec->>'artifact_id' = %s", (artifact_id,)) == 1
    edge_trigger = world["client"].post(
        f"/lar/v1/triggers/{trigger_id}/confirm",
        headers=_headers(world, NS_A),
    )
    assert edge_trigger.status_code == 200, edge_trigger.text
    assert edge_trigger.json()["confirmed_by"] == "owner"
    with psycopg.connect(world["url"]) as conn:
        hooked = start_scheduled(
            NS_A,
            {"id": trigger_id, "ns": NS_A, "confirmed_by": "owner"},
            str(uuid.uuid4()),
            conn=conn,
            exp=int(time.time()) + 3600,
        )
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_B,))
            conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            hidden = conn.execute("SELECT count(*) FROM lar.artifacts").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_A,))
            conn.execute("SELECT set_config('lar.clearance', 'personal', true)")
            lowered = conn.execute(
                "SELECT count(*) FROM lar.artifacts WHERE id = %s",
                (artifact_id,),
            ).fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_A,))
            conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            visible = conn.execute(
                "SELECT count(*) FROM lar.artifacts WHERE id = %s",
                (artifact_id,),
            ).fetchone()[0]
    assert hooked["run"]["act"] is not None
    assert hooked["run"]["act"]["sub"] == "owner"
    assert int(hidden) == 0
    assert int(lowered) == 0
    assert int(visible) == 1
    assert LOCATION not in _event_blob(world["url"])
    assert (datetime(2026, 12, 31, tzinfo=timezone.utc) - timedelta(days=90)).date().isoformat() == NOTICE


def test_down_migration_rolls_back(world):
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SAVEPOINT before_down")
            conn.execute((ROOT / "personal-assistant/lar/migrations/018_artifacts.down.sql").read_text(encoding="utf-8"))
            assert conn.execute("SELECT to_regclass('lar.artifacts')").fetchone()[0] is None
            assert conn.execute("SELECT to_regclass('lar.artifact_events')").fetchone()[0] is None
            conn.execute("ROLLBACK TO SAVEPOINT before_down")
            assert conn.execute("SELECT to_regclass('lar.artifacts')").fetchone()[0] == "lar.artifacts"


def _json(value):
    if isinstance(value, str):
        return json.loads(value)
    return value
