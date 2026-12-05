"""S11.5 portable export. The archive round-trip does not need Postgres."""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from ulid import ULID

from app import create_app
from export import (
    Bundle,
    ExportError,
    ExportService,
    MemoryCatalog,
    PostgresCatalog,
    assemble,
    generate_identity,
    read_archive,
    recipient_from_identity,
    seal,
    zstd_compress,
    zstd_decompress,
)
from identity import IdentityVerifier, sign_token

ROOT = Path(__file__).resolve().parents[3]
NS = "sebastian"
RESTORED = "restored"
PASSWORD = "CREDENTIAL-PORTAL-DO-NOT-EXPORT-9f3a"
TOKEN = "tok-live-DO-NOT-EXPORT-77ab"
RAW_MAIL = "Subject: confidential grant letter DO-NOT-EXPORT"
ACTIVITY = "activity-payload-DO-NOT-EXPORT-22c1"
CAPTURE = "raw-capture-DO-NOT-EXPORT-88de"
ERASED_TEXT = "erased sentence DO-NOT-EXPORT-4410"
FIELD_MAP = "selector-secret-DO-NOT-EXPORT-55e2"
CLOCK = datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc)
SPEC_IDENTITY = "AGE-SECRET-KEY-1GFPYYSJZGFPYYSJZGFPYYSJZGFPYYSJZGFPYYSJZGFPYYSJZGFPQ4EGAEX"
SPEC_RECIPIENT = "age1zvkyg2lqzraa2lnjvqej32nkuu0ues2s82hzrye869xeexvn73equnujwj"
WITNESS_KEY = b"test-witness-key"


def _witness_fake():
    path = ROOT / "tests/contracts/fakes/witness.py"
    spec = importlib.util.spec_from_file_location("witness_fake_s115", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _sign(ns: str, payload: bytes) -> dict[str, str]:
    mac = hmac.new(WITNESS_KEY, ns.encode() + b"\0" + payload, hashlib.sha256).hexdigest()
    return {"sig": mac, "key_id": "test-witness"}


def _verify(ns: str, payload: bytes, sig: str, key_id: str) -> bool:
    if key_id != "test-witness":
        return False
    return hmac.compare_digest(_sign(ns, payload)["sig"], sig)


def _ulid() -> str:
    return str(ULID())


def _bundle() -> Bundle:
    lineage = _ulid()
    first = _ulid()
    second = _ulid()
    erased = _ulid()
    return Bundle(
        ns=NS,
        memory=[
            {
                "id": first,
                "ns": NS,
                "lineage_id": lineage,
                "version": 1,
                "kind": "fact",
                "authority": "owner_stated",
                "status": "superseded",
                "statement": "the grant review is on Friday",
                "supersedes": None,
                "key_id": "dek-should-stay-home",
            },
            {
                "id": second,
                "ns": NS,
                "lineage_id": lineage,
                "version": 2,
                "kind": "fact",
                "authority": "owner_stated",
                "status": "active",
                "statement": "the grant review moved to Monday",
                "supersedes": first,
            },
            {
                "id": erased,
                "ns": NS,
                "lineage_id": _ulid(),
                "version": 1,
                "kind": "fact",
                "authority": "inferred",
                "status": "retracted",
                "statement": ERASED_TEXT,
            },
        ],
        persona=[
            {
                "id": "persona-ana",
                "principal": "ana",
                "relation": "colleague",
                "register": {"formality": 0.2, "warmth": 0.8},
                "voice": {"opted_in": True, "sample_count": 3, "profile_id": "voice-ana"},
                "messages": [{"body": RAW_MAIL}],
                "raw_mail": RAW_MAIL,
            }
        ],
        graph=[
            {
                "id": _ulid(),
                "ns": NS,
                "lineage_id": _ulid(),
                "version": 1,
                "from_principal": "owner",
                "to_principal": "ana",
                "relation": "colleague",
                "strength": 0.6,
                "status": "active",
                "supersedes": None,
                "evidence": {"quote": RAW_MAIL},
            }
        ],
        connectors=[
            {
                "id": "uni-portal-zhaw",
                "template": "web_portal_playwright",
                "template_version": "1.2",
                "tier": "read",
                "default_class": "personal",
                "egress_hosts": ["portal.example-university.ch"],
                "schedule": {"poll": "PT6H"},
                "created_via": "conversation",
                "created_at": "2026-11-30T18:02:11Z",
                "confirmed_by": "sebastian",
                "onboarding_id": "so_01ARZ3NDEKTSV4RRFFQ69G5FAV",
                "learned": {
                    "selectors_hash": "sha256:" + "ab" * 32,
                    "field_map_ref": "lar://export/uni-portal-zhaw#field_map",
                    "field_map": {"grade": FIELD_MAP},
                },
                "auth": {
                    "kind": "password",
                    "credential_ref": "lar://secrets/portal",
                    "password": PASSWORD,
                    "token": TOKEN,
                    "needs_reauth": False,
                },
                "status": "active",
                "sync_started": True,
            }
        ],
        values_md="# values\nBe kind.\n",
        erasures=[],
        activity_payloads=[{"payload": ACTIVITY}],
        captures=[{"transcript": CAPTURE}],
    )


def _with_erasure(bundle: Bundle) -> Bundle:
    bundle.erasures = [bundle.memory[-1]["id"]]
    return bundle


def _service(tmp_path: Path, catalog: MemoryCatalog, *, signer=None, verifier=None) -> tuple[ExportService, str, str]:
    recipient, identity = generate_identity()
    service = ExportService(
        catalog,
        tmp_path,
        recipient,
        identity,
        signer=signer,
        verifier=verifier,
        clock=lambda: CLOCK,
        version="abc123",
    )
    return service, recipient, identity


def _forbidden() -> tuple[str, ...]:
    return (PASSWORD, TOKEN, RAW_MAIL, ACTIVITY, CAPTURE, ERASED_TEXT, FIELD_MAP, "lar://secrets/portal")


def test_age_identity_matches_the_spec_vector() -> None:
    assert recipient_from_identity(SPEC_IDENTITY) == SPEC_RECIPIENT


def test_zstd_frame_round_trips() -> None:
    raw = b"lar-export hello"
    frame = zstd_compress(raw)
    assert zstd_decompress(frame) == raw
    if shutil.which("zstd"):
        completed = subprocess.run(["zstd", "-d", "-c"], input=frame, capture_output=True, check=False)
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout == raw


def test_contract_fake_refuses_unsigned_export_and_writes_nothing(tmp_path: Path) -> None:
    fake = _witness_fake()
    catalog = MemoryCatalog()
    bundle = _with_erasure(_bundle())
    catalog.save(bundle)
    service, _, _ = _service(tmp_path, catalog, signer=fake.witness_sign, verifier=fake.witness_verify)
    with pytest.raises(ExportError) as exc:
        service.export(NS, "sebastian")
    assert exc.value.code == "WITNESS_UNAVAILABLE"
    assert exc.value.card["state"] == "needs_you"
    assert list(tmp_path.glob("*.age")) == []
    assert catalog.load(NS).cards[-1]["state"] == "needs_you"
    assert service.events[-1]["type"] == "lar.ui.card.needs_you"
    assert set(service.events[-1]["data"]) <= {"card_id", "kind", "state"}


def test_round_trip_keeps_versions_and_drops_secrets(tmp_path: Path) -> None:
    catalog = MemoryCatalog()
    bundle = _with_erasure(_bundle())
    erased_id = bundle.erasures[0]
    lineage = bundle.memory[0]["lineage_id"]
    catalog.save(bundle)
    service, _, identity = _service(tmp_path, catalog, signer=_sign, verifier=_verify)
    saved = service.export(NS, "sebastian")
    archive = tmp_path / saved["name"]
    assert archive.name == "lar-export-sebastian-20261204T210000Z.tar.zst.age"
    raw = archive.read_bytes()
    assert raw.startswith(b"age-encryption.org/v1\n")
    for secret in _forbidden():
        assert secret.encode() not in raw
    manifest, files = read_archive(raw, identity=identity, verifier=_verify)
    assert manifest["format"] == "lar-export/1"
    assert manifest["ns"] == NS
    assert manifest["created_at"] == "2026-12-04T21:00:00Z"
    assert manifest["lar_version"] == "abc123"
    assert manifest["schema_versions"] == {"memory": "1", "connector_manifest": "1", "envelope": "1"}
    assert manifest["excluded"] == ["credentials", "raw_intake", "activity_payloads"]
    assert "memory/qdrant_snapshot.bin" not in files
    assert manifest["sections"]["memory"]["records"] == 2
    assert manifest["sections"]["memory"]["sha256"] == hashlib.sha256(files["memory/records.jsonl"]).hexdigest()
    assert manifest["sections"]["connectors"]["count"] == 1
    assert manifest["sections"]["connectors"]["sha256"] == hashlib.sha256(files["connectors/manifests.jsonl"]).hexdigest()
    blob = b"\n".join(files.values())
    for secret in _forbidden():
        assert secret.encode() not in blob
    schema = json.loads((ROOT / "personal-assistant/lar/schemas/export_connector.json").read_text(encoding="utf-8"))
    connector = json.loads(files["connectors/manifests.jsonl"].splitlines()[0])
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(connector)
    assert connector["auth"]["credential_ref"] is None
    assert connector["auth"]["needs_reauth"] is True
    assert connector["needs_reauth"] is True
    assert "password" not in connector["auth"]
    assert "field_map" not in connector.get("learned", {})
    erasures = [json.loads(line) for line in files["erasures.jsonl"].splitlines()]
    assert erasures == [{"id": erased_id}]
    assert ERASED_TEXT.encode() not in files["memory/records.jsonl"]
    persona = json.loads(files["persona/deltas.jsonl"].splitlines()[0])
    assert "messages" not in persona and "raw_mail" not in persona
    assert persona["register"]["formality"] == 0.2
    assert persona["voice"]["sample_count"] == 3
    imported = service.import_bytes(RESTORED, raw, "sebastian")
    restored = catalog.load(RESTORED)
    versions = sorted((row["version"], row["statement"], row["supersedes"]) for row in restored.memory)
    assert versions == [
        (1, "the grant review is on Friday", None),
        (2, "the grant review moved to Monday", bundle.memory[0]["id"]),
    ]
    assert {row["lineage_id"] for row in restored.memory} == {lineage}
    assert all(row["ns"] == RESTORED for row in restored.memory)
    assert erased_id not in {row["id"] for row in restored.memory}
    assert restored.erasures == [erased_id]
    assert restored.connectors[0]["status"] == "disabled"
    assert restored.connectors[0]["needs_reauth"] is True
    assert restored.connectors[0]["sync_started"] is False
    assert restored.connectors[0]["auth"]["credential_ref"] is None
    assert catalog.secrets == []
    assert catalog.syncs == []
    assert restored.values_md == "# values\nBe kind.\n"
    assert imported["card"]["state"] == "needs_you"
    assert imported["card"]["sources"][0]["uri_ref"] == "uni-portal-zhaw"
    restored_events = [event for event in imported["events"] if event["type"] == "lar.export.connector.restored"]
    assert len(restored_events) == 1
    assert set(restored_events[0]["data"]) <= {"connector_id", "onboarding_id"}
    assert restored_events[0]["data"]["connector_id"] == "uni-portal-zhaw"
    for secret in _forbidden():
        assert secret not in json.dumps(restored.connectors)
        assert secret not in json.dumps(imported["events"])


def test_import_into_a_non_empty_namespace_is_refused(tmp_path: Path) -> None:
    catalog = MemoryCatalog()
    bundle = _with_erasure(_bundle())
    catalog.save(bundle)
    service, _, _ = _service(tmp_path, catalog, signer=_sign, verifier=_verify)
    saved = service.export(NS, "sebastian")
    raw = (tmp_path / saved["name"]).read_bytes()
    before = len(catalog.load(NS).memory)
    with pytest.raises(ExportError) as exc:
        service.import_bytes(NS, raw, "sebastian")
    assert exc.value.code == "NAMESPACE_NONEMPTY"
    assert len(catalog.load(NS).memory) == before
    assert catalog.load(NS).connectors[0]["status"] == "active"


def test_hash_mismatch_is_refused(tmp_path: Path) -> None:
    catalog = MemoryCatalog()
    bundle = _with_erasure(_bundle())
    manifest, files, secrets = assemble(bundle, created_at="2026-12-04T21:00:00Z", lar_version="abc123")
    files = dict(files)
    files["memory/records.jsonl"] += b'{"id":"tampered"}\n'
    recipient, identity = generate_identity()
    blob = seal(NS, manifest, files, signer=_sign, recipient=recipient, secrets=secrets)
    service = ExportService(
        catalog,
        tmp_path,
        recipient,
        identity,
        signer=_sign,
        verifier=_verify,
        clock=lambda: CLOCK,
        version="abc123",
    )
    with pytest.raises(ExportError) as exc:
        service.import_bytes(RESTORED, blob, "sebastian")
    assert exc.value.code == "HASH_MISMATCH"
    assert catalog.empty(RESTORED)


def test_migration_is_export_only() -> None:
    sql = (ROOT / "personal-assistant/lar/migrations/020_export.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/020_export.down.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in sql
    assert "DROP FUNCTION" not in down
    assert "DROP TABLE IF EXISTS lar.export_rows" in down
    assert not (ROOT / "personal-assistant/lar/migrations/018_artifacts.sql").exists()
    assert not (ROOT / "lar-core/artifacts.py").exists()
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "classify.py",
        "redact.py",
        "memory.py",
        "persona.py",
        "onboard_source.py",
        "capture.py",
        "pwa_push.py",
        "canary.py",
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "export.py",
    ):
        assert name in copied
    assert "artifacts.py" not in copied
    assert "COPY stages /app/stages" in dockerfile
    assert "COPY routers /app/routers" in dockerfile


def _token(private: Ed25519PrivateKey, iss: str, ns: str, *, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": iss if iss.startswith("svc:") else "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": str(ULID()),
    }
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def test_http_export_requires_edge_and_placeholder_writes_nothing(tmp_path: Path) -> None:
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    core = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier(
        {"edge": edge.public_key(), "owui": owui.public_key(), "svc:lar_core": core.public_key()}
    )
    catalog = MemoryCatalog()
    catalog.save(_with_erasure(_bundle()))
    recipient, identity = generate_identity()
    app = create_app(verifier=verifier, start_relay=False)
    app.state.export_catalog = catalog
    app.state.export_dir = tmp_path
    app.state.export_recipient = recipient
    app.state.export_identity = identity
    app.state.export_clock = lambda: CLOCK
    app.state.export_version = "abc123"

    def headers(private: Ed25519PrivateKey, iss: str, ns: str = NS, *, act: dict | None = None) -> dict[str, str]:
        return {"X-Lar-Identity": _token(private, iss, ns, act=act), "X-Lar-NS": ns}

    with TestClient(app) as client:
        missing = client.post("/lar/v1/export")
        assert missing.status_code == 401
        denied = client.post("/lar/v1/export", headers=headers(owui, "owui"))
        assert denied.status_code == 403
        acted = client.post(
            "/lar/v1/export",
            headers=headers(
                core,
                "svc:lar_core",
                act={"scope": "turn", "sub": "owner", "origin_iss": "edge", "origin_jti": "jti-1", "exp": int(time.time()) + 30},
            ),
        )
        assert acted.status_code == 403
        refused = client.post("/lar/v1/export", headers=headers(edge, "edge"))
        assert refused.status_code == 503
        assert refused.json()["detail"]["code"] == "WITNESS_UNAVAILABLE"
        assert refused.json()["detail"]["card"]["state"] == "needs_you"
        assert list(tmp_path.glob("*.age")) == []

        app.state.export_signer = _sign
        app.state.export_verifier = _verify
        exported = client.post("/lar/v1/export", headers=headers(edge, "edge"))
        assert exported.status_code == 200, exported.text
        name = exported.json()["name"]
        raw = (tmp_path / name).read_bytes()
        imported = client.post(
            "/lar/v1/export/import",
            json={"archive_b64": base64.b64encode(raw).decode("ascii")},
            headers=headers(edge, "edge", RESTORED),
        )
        assert imported.status_code == 200, imported.text
        body = imported.json()
        assert body["connectors"][0]["status"] == "disabled"
        assert body["connectors"][0]["needs_reauth"] is True
        assert body["connectors"][0]["sync_started"] is False
        busy = client.post(
            "/lar/v1/export/import",
            json={"archive_b64": base64.b64encode(raw).decode("ascii")},
            headers=headers(edge, "edge"),
        )
        assert busy.status_code == 409


def _wait(url: str) -> None:
    import psycopg

    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.Error:
            time.sleep(0.5)
    pytest.fail("ephemeral Postgres did not become ready")


@pytest.fixture(scope="module")
def export_pg() -> str:
    if not shutil.which("docker"):
        pytest.fail("S11.5 migration test needs ephemeral Postgres; docker is not available")
    import psycopg

    port = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55560")
    container = f"lar-s115-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_export_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(started.stderr.decode("utf-8", errors="replace"))
    url = f"postgresql://postgres:lar_export_test@127.0.0.1:{port}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in ("000_ledger.sql", "001_bus.sql", "001a_secrets.sql", "020_export.sql"):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


def test_postgres_restore_is_disabled_and_hidden_across_namespaces(export_pg: str, tmp_path: Path) -> None:
    import psycopg

    recipient, identity = generate_identity()
    source = _with_erasure(_bundle())
    erased_id = source.erasures[0]
    with psycopg.connect(export_pg) as conn:
        bad = dict(source.connectors[0])
        bad["status"] = "active"
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO lar.export_rows (ns, kind, row_id, body)
                    VALUES (%s, 'connector', %s, %s::jsonb)
                    """,
                    (NS, bad["id"], json.dumps(bad)),
                )
        catalog = PostgresCatalog(conn)
        catalog.save(source)
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden_count = conn.execute("SELECT count(*) FROM lar.export_rows").fetchone()[0]
        assert int(hidden_count) == 0
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
            visible = conn.execute("SELECT count(*) FROM lar.export_rows WHERE kind = 'memory'").fetchone()[0]
        assert int(visible) == 2
        service = ExportService(
            catalog,
            tmp_path,
            recipient,
            identity,
            signer=_sign,
            verifier=_verify,
            clock=lambda: CLOCK,
            version="abc123",
        )
        saved = service.export(NS, "sebastian")
        raw = (tmp_path / saved["name"]).read_bytes()
        for secret in _forbidden():
            assert secret.encode() not in raw
        imported = service.import_bytes(RESTORED, raw, "sebastian")
        assert imported["connectors"][0]["status"] == "disabled"
        restored = catalog.load(RESTORED)
        assert len(restored.memory) == 2
        assert erased_id not in {row["id"] for row in restored.memory}
        assert restored.erasures == [erased_id]
        assert restored.connectors[0]["sync_started"] is False
        assert restored.connectors[0]["auth"]["credential_ref"] is None
        secrets = conn.execute("SELECT count(*) FROM lar.secrets").fetchone()[0]
        assert int(secrets) == 0
        with conn.transaction():
            conn.execute("SAVEPOINT before_down")
            conn.execute((ROOT / "personal-assistant/lar/migrations/020_export.down.sql").read_text(encoding="utf-8"))
            assert conn.execute("SELECT to_regclass('lar.export_rows')").fetchone()[0] is None
            conn.execute("ROLLBACK TO SAVEPOINT before_down")
