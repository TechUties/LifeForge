"""S4.1 versioned memory: supersession, the confirmation gate, and namespace isolation."""
from __future__ import annotations

import json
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

import lar_bus
import secrets as lar_secrets
from app import create_app
from identity import IdentityVerifier, sign_token
from memory import MemoryIndex, MemoryStoreError, Store, activation_status, hash_embed, retrieval_score

ROOT = Path(__file__).resolve().parents[2]
PORT = "55443"
NS_A = "alpha"
NS_B = "beta"
NS_C = "gamma"
NS_JOINT = "joint:ab01"


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S4.1 tests need ephemeral Postgres; docker is not available")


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
def memory_pg() -> str:
    _docker()
    container = f"lar-s41-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_mem_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_mem_test@127.0.0.1:{PORT}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "004_memory.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(memory_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek = b"m" * 32
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(kek)
    moment = [datetime(2026, 3, 1, tzinfo=timezone.utc)]
    index = MemoryIndex()
    previous = {
        "LAR_DATABASE_URL": os_env("LAR_DATABASE_URL"),
        "LAR_SECRETS_KEK_FILE": os_env("LAR_SECRETS_KEK_FILE"),
        "LAR_REPO_ROOT": os_env("LAR_REPO_ROOT"),
        "LAR_QDRANT_FAKE": os_env("LAR_QDRANT_FAKE"),
    }
    import os

    os.environ["LAR_DATABASE_URL"] = memory_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    with psycopg.connect(memory_pg) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s), (%s, 'person', %s), (%s, 'person', %s)",
            (NS_A, ["owner"], NS_B, ["owner"], NS_C, ["owner"]),
        )
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'joint', %s)",
            (NS_JOINT, ["owner", "ada"]),
        )
        conn.commit()
    private = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier(
        {
            "svc:mcp_gateway": private.public_key(),
            "owui": owui.public_key(),
            "edge": edge.public_key(),
        }
    )
    app = create_app(verifier=verifier, start_relay=False)
    app.state.memory_index = index
    app.state.memory_clock = lambda: moment[0]
    client = TestClient(app)
    yield {
        "url": memory_pg,
        "kek": kek,
        "index": index,
        "moment": moment,
        "client": client,
        "private": private,
        "owui": owui,
        "edge": edge,
    }
    import os

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    client.close()


def os_env(name: str) -> str | None:
    import os

    return os.environ.get(name)


def _token(private, ns: str, *, iss: str = "svc:mcp_gateway", sub: str | None = None, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub or iss,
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


def _headers(world, ns: str, *, iss: str = "svc:mcp_gateway", act: dict | None = None, include_ns: bool = True) -> dict[str, str]:
    key = {"svc:mcp_gateway": world["private"], "owui": world["owui"], "edge": world["edge"]}[iss]
    sub = "owner" if iss in {"owui", "edge"} else None
    headers = {"X-Lar-Identity": _token(key, ns, iss=iss, sub=sub, act=act)}
    if include_ns:
        headers["X-Lar-NS"] = ns
    return headers


def _advance(world, hours: int = 1) -> datetime:
    world["moment"][0] = world["moment"][0] + timedelta(hours=hours)
    return world["moment"][0]


def _store(world, embed=None) -> Store:
    conn = psycopg.connect(world["url"])
    return Store(conn, world["index"], world["kek"], clock=lambda: world["moment"][0], embed_fn=embed)


def test_activation_stays_proposed_for_inferred_and_gated_kinds():
    assert activation_status("fact", "owner_stated", "trusted") == "active"
    assert activation_status("bootstrap", "owner_stated", "trusted") == "active"
    assert activation_status("fact", "inferred", "trusted") == "proposed"
    assert activation_status("fact", "owner_stated", "untrusted") == "proposed"
    assert activation_status("person", "owner_stated", "trusted") == "proposed"
    assert activation_status("standing_decision", "owner_confirmed", "trusted") == "proposed"


def test_unconfirmed_write_stays_proposed_and_chain_versions(world):
    client = world["client"]
    proposed = client.post(
        "/lar/v1/memory/propose",
        headers=_headers(world, NS_A),
        json={"statement": "I take Fridays off", "kind": "fact", "authority": "owner_stated"},
    )
    assert proposed.status_code == 200, proposed.text
    body = proposed.json()
    assert body["status"] == "proposed"
    assert body["proposal"] is True
    assert body["version"] == 1
    lineage = body["lineage_id"]
    proposed_at = world["moment"][0]
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT statement, status FROM lar.memory_records WHERE lineage_id = %s AND version = 1",
            (lineage,),
        ).fetchone()
    ciphertext, status = stored
    assert status == "proposed"
    assert "Fridays" not in ciphertext

    _advance(world)
    active = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "I take Fridays off",
            "kind": "fact",
            "authority": "owner_stated",
            "lineage_id": lineage,
        },
    )
    assert active.status_code == 200, active.text
    assert active.json()["status"] == "active"
    assert active.json()["version"] == 2
    assert active.json()["proposal"] is False

    _advance(world)
    corrected = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "I take Thursdays off",
            "kind": "fact",
            "authority": "owner_stated",
            "lineage_id": lineage,
            "supersession_reason": "corrected",
        },
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["status"] == "active"
    assert corrected.json()["version"] == 3

    with psycopg.connect(world["url"]) as conn:
        rows = conn.execute(
            "SELECT version, status, statement FROM lar.memory_records WHERE lineage_id = %s ORDER BY version",
            (lineage,),
        ).fetchall()
        active_count = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE lineage_id = %s AND status = 'active'",
            (lineage,),
        ).fetchone()[0]
        events = conn.execute(
            "SELECT type, envelope::text FROM lar.events WHERE type LIKE 'lar.memory.record.%%' AND ns = %s",
            (NS_A,),
        ).fetchall()
    assert [row[0] for row in rows] == [1, 2, 3]
    assert [row[1] for row in rows] == ["superseded", "superseded", "active"]
    assert rows[0][2] == ciphertext
    assert active_count == 1
    blob = " ".join(item[1] for item in events)
    assert "Fridays" not in blob
    assert "Thursdays" not in blob
    for _event_type, raw in events:
        data = json.loads(raw)["data"]
        assert set(data) == {"record_id", "lineage_id", "version", "kind", "authority", "status"}

    history = client.get(f"/lar/v1/memory/{lineage}/history", headers=_headers(world, NS_A))
    assert history.status_code == 200, history.text
    versions = history.json()["versions"]
    assert [item["statement"] for item in versions] == [
        "I take Fridays off",
        "I take Fridays off",
        "I take Thursdays off",
    ]
    assert len(versions) == 3

    store = _store(world)
    try:
        seen = store.as_of(NS_A, proposed_at)
    finally:
        store.conn.close()
    matched = [item for item in seen if item["lineage_id"] == lineage]
    assert len(matched) == 1
    assert matched[0]["statement"] == "I take Fridays off"
    assert matched[0]["version"] == 1


def test_inplace_statement_update_is_rejected(world):
    with psycopg.connect(world["url"]) as conn:
        row = conn.execute(
            "SELECT id FROM lar.memory_records WHERE ns = %s AND version = 1 LIMIT 1",
            (NS_A,),
        ).fetchone()
        with pytest.raises(psycopg.Error):
            conn.execute(
                "UPDATE lar.memory_records SET statement = 'rewritten in place' WHERE id = %s",
                (row[0],),
            )
        conn.rollback()
        with pytest.raises(psycopg.Error):
            conn.execute(
                "UPDATE lar.memory_records SET status = 'active' WHERE id = %s AND status = 'superseded'",
                (row[0],),
            )
        conn.rollback()


def test_inferred_cannot_supersede_owner_stated(world):
    client = world["client"]
    owner = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={"statement": "The office is on King Street", "kind": "fact", "authority": "owner_stated"},
    )
    assert owner.status_code == 200, owner.text
    lineage = owner.json()["lineage_id"]
    inferred = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "The office is on Queen Street",
            "kind": "fact",
            "authority": "inferred",
            "lineage_id": lineage,
        },
    )
    assert inferred.status_code == 200, inferred.text
    assert inferred.json()["proposal"] is True
    assert inferred.json()["status"] == "proposed"
    assert inferred.json()["blocked_authority"] == "owner_stated"
    with psycopg.connect(world["url"]) as conn:
        active = conn.execute(
            """
            SELECT statement_plain.status, statement_plain.version
            FROM (
              SELECT status, version FROM lar.memory_records
              WHERE lineage_id = %s AND status = 'active'
            ) AS statement_plain
            """,
            (lineage,),
        ).fetchall()
    assert active == [("active", 1)]


def test_person_commit_returns_a_proposal(world):
    client = world["client"]
    denied = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A, iss="owui"),
        json={"statement": "Ada is a colleague", "kind": "person", "authority": "owner_stated"},
    )
    assert denied.status_code == 401
    missing = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A, include_ns=False),
        json={"statement": "Ada is a colleague", "kind": "person", "authority": "owner_stated"},
    )
    assert missing.status_code == 401
    acted = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A, act={"sub": "owner", "scope": "turn", "exp": int(time.time()) + 30}),
        json={"statement": "Ada is a colleague", "kind": "person", "authority": "owner_stated"},
    )
    assert acted.status_code == 200, acted.text
    assert acted.json()["proposal"] is True
    assert acted.json()["status"] == "proposed"
    assert acted.json()["gate"] == "confirm"
    assert acted.json()["kind"] == "person"
    standing = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={"statement": "Do not schedule Fridays", "kind": "standing_decision", "authority": "owner_stated"},
    )
    assert standing.status_code == 200, standing.text
    assert standing.json()["status"] == "proposed"
    with psycopg.connect(world["url"]) as conn:
        active = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE ns = %s AND kind IN ('person', 'standing_decision') AND status = 'active'",
            (NS_A,),
        ).fetchone()[0]
    assert active == 0


def test_untrusted_commit_stays_proposed(world):
    response = world["client"].post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "A tool said the gate code is 1234",
            "kind": "fact",
            "authority": "owner_stated",
            "content_trust": "untrusted",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "proposed"
    assert response.json()["proposal"] is True


def test_namespace_isolation(world):
    created = world["client"].post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={"statement": "Namespace alpha keeps this fact", "kind": "fact", "authority": "owner_stated"},
    )
    assert created.status_code == 200, created.text
    lineage = created.json()["lineage_id"]
    foreign = world["client"].get(f"/lar/v1/memory/{lineage}/history", headers=_headers(world, NS_B))
    assert foreign.status_code == 404
    searched = world["client"].post(
        "/lar/v1/memory/search",
        headers=_headers(world, NS_B),
        json={"query": "Namespace alpha keeps this fact", "route_privacy": "local_only"},
    )
    assert searched.status_code == 200, searched.text
    assert searched.json()["hits"] == []
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_B,))
            conn.execute("SELECT set_config('lar.ns_joint', '', true)")
            visible = conn.execute("SELECT count(*) FROM lar.memory_records").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_A,))
            own = conn.execute(
                "SELECT count(*) FROM lar.memory_records WHERE lineage_id = %s",
                (lineage,),
            ).fetchone()[0]
    assert visible == 0
    assert own == 1
    assert "lar_memory" not in world["index"].points
    assert f"lar_memory__{NS_B}" not in world["index"].points or lineage not in {
        item["payload"]["lineage_id"] for item in world["index"].points.get(f"lar_memory__{NS_B}", {}).values()
    }


def test_search_hides_local_only_from_cloud_route(world):
    client = world["client"]
    local = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "The spare key is in the blue tin",
            "kind": "fact",
            "authority": "owner_stated",
            "privacy_class": "local_only",
        },
    )
    cloud = client.post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_A),
        json={
            "statement": "The public office hour is Tuesday",
            "kind": "fact",
            "authority": "owner_stated",
            "privacy_class": "cloud_ok",
        },
    )
    assert local.status_code == 200 and cloud.status_code == 200
    hidden = client.post(
        "/lar/v1/memory/search",
        headers=_headers(world, NS_A),
        json={"query": "The spare key is in the blue tin", "route_privacy": "cloud_ok", "k": 5},
    )
    assert hidden.status_code == 200, hidden.text
    assert all(hit["privacy_class"] != "local_only" for hit in hidden.json()["hits"])
    assert all("blue tin" not in hit["statement"] for hit in hidden.json()["hits"])
    shown = client.post(
        "/lar/v1/memory/search",
        headers=_headers(world, NS_A),
        json={"query": "The public office hour is Tuesday", "route_privacy": "cloud_ok", "k": 5},
    )
    assert shown.status_code == 200, shown.text
    hit = next(item for item in shown.json()["hits"] if item["statement"] == "The public office hour is Tuesday")
    assert hit["score"] == pytest.approx(
        retrieval_score(1.0, "owner_stated", 1, world["moment"][0], world["moment"][0], None)
    )


def test_bootstrap_and_joint_collection(world):
    response = world["client"].post(
        "/lar/v1/memory/commit",
        headers=_headers(world, NS_JOINT),
        json={"statement": "Joint bootstrap note", "kind": "bootstrap", "authority": "owner_stated"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "bootstrap"
    assert body["status"] == "active"
    assert body["qdrant_collection"] == "lar_memory__joint_ab01"
    points = world["index"].points["lar_memory__joint_ab01"]
    payload = next(iter(points.values()))["payload"]
    assert set(payload) == {"record_id", "lineage_id", "ns"}
    assert "bootstrap" not in json.dumps(payload)
    assert "lar_memory" not in world["index"].points


def test_contradiction_becomes_a_proposal(world):
    shared = hash_embed("same-vector")

    def embed(text: str) -> list[float]:
        if text in {"Ada likes tea", "Ada likes coffee"}:
            return shared
        return hash_embed(text)

    store = _store(world, embed=embed)
    try:
        first = store.commit(
            NS_C,
            {"statement": "Ada likes tea", "kind": "fact", "authority": "owner_stated"},
        )
        second = store.commit(
            NS_C,
            {"statement": "Ada likes coffee", "kind": "fact", "authority": "owner_stated"},
        )
    finally:
        store.conn.close()
    assert first["status"] == "active"
    assert second["proposal"] is True
    assert second["status"] == "proposed"
    assert second["conflict_lineage_id"] == first["lineage_id"]
    with psycopg.connect(world["url"]) as conn:
        status = conn.execute(
            "SELECT status FROM lar.memory_records WHERE id = %s",
            (first["id"],),
        ).fetchone()[0]
    assert status == "active"


def test_retract_removes_statement_and_embedding(world):
    store = _store(world)
    try:
        created = store.commit(
            NS_C,
            {"statement": "Forget the locker code", "kind": "fact", "authority": "owner_stated"},
        )
        point_id = created["embedding_id"]
        collection = created["qdrant_collection"]
        assert point_id in world["index"].points[collection]
        retracted = store.retract(NS_C, created["lineage_id"])
        versions = store.history(NS_C, created["lineage_id"])
    finally:
        store.conn.close()
    assert retracted["statement"] == "[retracted]"
    assert point_id not in world["index"].points[collection]
    assert versions[-1]["statement"] == "[retracted]"
    assert all("locker code" not in item["statement"] for item in versions)
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT statement FROM lar.memory_records WHERE lineage_id = %s",
            (created["lineage_id"],),
        ).fetchall()
    assert all("locker code" not in row[0] for row in stored)


def test_erase_shreds_the_key_and_blocks_reembed(world):
    store = _store(world)
    try:
        created = store.commit(
            NS_C,
            {"statement": "Erase this private fact", "kind": "fact", "authority": "owner_stated"},
        )
        with psycopg.connect(world["url"]) as conn:
            ciphertext, key_id = conn.execute(
                "SELECT statement, key_id FROM lar.memory_records WHERE id = %s",
                (created["id"],),
            ).fetchone()
        erased = store.erase(NS_C, created["lineage_id"])
        assert erased["erased"] is True
        with pytest.raises(lar_secrets.SecretError):
            with psycopg.connect(world["url"]) as conn:
                lar_secrets.load_shred_key(conn, NS_C, key_id, world["kek"])
        restored = store.restore_embedding(NS_C, created["lineage_id"], "Erase this private fact")
    finally:
        store.conn.close()
    assert restored == {"reembedded": False, "reason": "tombstone", "lineage_id": created["lineage_id"]}
    assert created["embedding_id"] not in world["index"].points.get(created["qdrant_collection"], {})
    assert "Erase this private fact" not in ciphertext
    with psycopg.connect(world["url"]) as conn:
        left = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE lineage_id = %s",
            (created["lineage_id"],),
        ).fetchone()[0]
    assert left == 0


def test_memory_calls_without_namespace_are_rejected(world):
    response = world["client"].post(
        "/lar/v1/memory/search",
        headers={"X-Lar-Identity": _token(world["private"], NS_A)},
        json={"query": "anything"},
    )
    assert response.status_code == 401
