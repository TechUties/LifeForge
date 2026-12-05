"""S13.1: a correction changes the next turn at once and memory only after confirm."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import lar_bus
from app import create_app
from correction import CorrectionError, detect
from identity import IdentityVerifier, sign_token

ROOT = Path(__file__).resolve().parents[3]
PORT = "55573"
NS = "alpha"


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.1 tests need ephemeral Postgres; docker is not available")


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
def correction_pg() -> str:
    _docker()
    container = f"lar-s131-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s131_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s131_test@127.0.0.1:{PORT}/lar"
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
                "004_memory.sql",
                "022_corrections.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(correction_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek = b"c" * 32
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(kek)
    previous = {name: os.environ.get(name) for name in (
        "LAR_DATABASE_URL",
        "LAR_SECRETS_KEK_FILE",
        "LAR_REPO_ROOT",
        "LAR_QDRANT_FAKE",
    )}
    os.environ["LAR_DATABASE_URL"] = correction_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier(
        {
            "svc:mcp_gateway": private.public_key(),
            "edge": edge.public_key(),
        }
    )
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": correction_pg, "client": client, "private": private, "edge": edge}
    client.close()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _token(private, ns: str, *, iss: str, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": "owner" if iss == "edge" else iss,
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


def _headers(world, ns: str, *, iss: str = "edge", act: dict | None = None) -> dict[str, str]:
    key = world["edge"] if iss == "edge" else world["private"]
    return {
        "X-Lar-Identity": _token(key, ns, iss=iss, act=act),
        "X-Lar-NS": ns,
    }


def _ns(url: str) -> str:
    name = "c" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _tid() -> str:
    return "t" + uuid.uuid4().hex


def _memory_count(url: str, ns: str) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute("SELECT count(*) FROM lar.memory_records WHERE ns = %s", (ns,)).fetchone()[0])


def _envelopes(url: str, ns: str) -> list[tuple[str, str]]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT type, envelope::text FROM lar.events WHERE ns = %s ORDER BY time, id",
            (ns,),
        ).fetchall()
    return [(row[0], row[1]) for row in rows]


def _history(world, ns: str, lineage_id: str) -> list[dict]:
    response = world["client"].get(
        f"/lar/v1/memory/{lineage_id}/history",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
    )
    assert response.status_code == 200, response.text
    return response.json()["versions"]


def _seed_fact(world, ns: str, statement: str) -> dict:
    response = world["client"].post(
        "/lar/v1/memory/commit",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"statement": statement, "kind": "fact", "authority": "owner_stated", "source": {"type": "owner"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "active"
    return body


def _turn(world, ns: str, conversation: str, text: str, *, record_id: str | None = None) -> dict:
    payload = {"turn_id": _tid(), "conversation_id": conversation, "text": text}
    if record_id:
        payload["record_id"] = record_id
    response = world["client"].post(
        "/lar/v1/correction/turn",
        headers=_headers(world, ns),
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_detector_patterns_and_deterministic_spans():
    thursday = detect("no, it's Thursday")
    assert thursday is not None
    assert thursday.new == "Thursday"
    assert thursday.old is None
    assert thursday.kind == "fact"
    assert thursday.field == "date"
    assert "no, it's Thursday"[thursday.start:thursday.end] == "Thursday"

    dated = detect("No, it is Thursday the 10th")
    assert dated is not None
    assert dated.new == "Thursday the 10th"
    assert dated.kind == "fact"
    assert dated.field == "date"

    rename = detect("not Anna, Anne")
    assert rename is not None
    assert rename.old == "Anna"
    assert rename.new == "Anne"
    assert rename.kind == "person"
    assert rename.field == "name"
    assert "not Anna, Anne"[rename.start:rename.end] == "Anne"

    denied = detect("don't cc him")
    assert denied is not None
    assert denied.new == "don't cc him"
    assert denied.kind == "instruction"
    assert denied.field == "action"
    assert detect("do not cc him") is not None
    assert detect("do not cc him").kind == "instruction"
    assert detect("hello there") is None


def test_model_call_is_optional_and_cannot_replace_the_value():
    def refuse(*_args, **_kwargs):
        raise AssertionError("llm")

    assert detect("no, it's Thursday", llm=refuse).new == "Thursday"

    def local(ns, purpose, route_hint, messages, spans):
        assert ns == "alpha"
        assert purpose == "s13.correction"
        assert route_hint == "lar-local"
        assert messages[0]["content"] == "span"
        return {"text": "Friday", "route": "lar-local", "clearance_decision": "local_only"}

    found = detect("no, it's Thursday", ns="alpha", llm=local, use_model=True)
    assert found is not None
    assert found.new == "Thursday"
    assert found.kind == "fact"

    def cloud(*_args, **_kwargs):
        return {"text": "Friday", "route": "lar-fast", "clearance_decision": "cloud_ok"}

    with pytest.raises(CorrectionError) as caught:
        detect("no, it's Thursday", ns="alpha", llm=cloud, use_model=True)
    assert caught.value.code == "correction_route_forbidden"


def test_next_turn_sees_the_override_and_dependent_actions_do_not_run(world):
    ns = _ns(world["url"])
    seeded = _seed_fact(world, ns, "Wednesday")
    conversation = "conv" + uuid.uuid4().hex[:8]
    before = _memory_count(world["url"], ns)
    first = _turn(world, ns, conversation, "no, it's Thursday", record_id=seeded["lineage_id"])
    assert first["held"] is False
    assert first["detected"] is True
    assert first["confirmed"] is False
    assert any(item["value"] == "Thursday" and item["confirmed"] is False for item in first["overrides"])
    assert _memory_count(world["url"], ns) == before

    follow = _turn(world, ns, conversation, "what day works for you")
    assert follow["held"] is False
    assert follow["detected"] is False
    assert any(item["value"] == "Thursday" for item in follow["overrides"])
    fetched = world["client"].get(
        "/lar/v1/correction/context",
        headers=_headers(world, ns),
        params={"conversation_id": conversation},
    )
    assert fetched.status_code == 200
    assert any(item["value"] == "Thursday" for item in fetched.json()["overrides"])

    for action in ("send", "memory_commit"):
        blocked = world["client"].post(
            "/lar/v1/correction/action",
            headers=_headers(world, ns),
            json={"correction_id": first["correction_id"], "action": action},
        )
        assert blocked.status_code == 200, blocked.text
        body = blocked.json()
        assert body["proposal"] is True
        assert body["ran"] is False
        assert body["gate"] == "confirm"
        assert body["prompt"]
    assert _memory_count(world["url"], ns) == before
    versions = _history(world, ns, seeded["lineage_id"])
    assert len(versions) == 1
    assert versions[0]["status"] == "active"
    assert versions[0]["statement"] == "Wednesday"


def test_edge_confirm_supersedes_and_revert_does_not_delete(world):
    ns = _ns(world["url"])
    seeded = _seed_fact(world, ns, "Wednesday")
    conversation = "conv" + uuid.uuid4().hex[:8]
    turn = _turn(world, ns, conversation, "no, it's Thursday", record_id=seeded["lineage_id"])
    correction_id = turn["correction_id"]
    not_yet = world["client"].post(
        "/lar/v1/correction/decision",
        headers=_headers(world, ns),
        json={"correction_id": correction_id, "word": "yes please"},
    )
    assert not_yet.status_code == 400
    acted = {
        "scope": "turn",
        "sub": "owner",
        "origin_jti": uuid.uuid4().hex,
        "exp": int(time.time()) + 30,
    }
    gateway = world["client"].post(
        "/lar/v1/correction/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway", act=acted),
        json={"correction_id": correction_id, "word": "yes"},
    )
    assert gateway.status_code == 403
    edge_act = world["client"].post(
        "/lar/v1/correction/decision",
        headers=_headers(world, ns, act=acted),
        json={"correction_id": correction_id, "word": "yes"},
    )
    assert edge_act.status_code in {401, 403}
    assert _history(world, ns, seeded["lineage_id"])[0]["statement"] == "Wednesday"

    confirmed = world["client"].post(
        "/lar/v1/correction/decision",
        headers=_headers(world, ns),
        json={"correction_id": correction_id, "word": "yes"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["confirmed"] is True
    assert body["memory_status"] == "active"
    assert body["authority"] == "owner_stated"
    assert body["version"] == 2
    versions = _history(world, ns, seeded["lineage_id"])
    assert [item["version"] for item in versions] == [1, 2]
    assert versions[0]["status"] == "superseded"
    assert versions[0]["statement"] == "Wednesday"
    assert versions[1]["status"] == "active"
    assert versions[1]["statement"] == "Thursday"
    assert versions[1]["authority"] == "owner_stated"
    assert versions[1]["source"]["type"] == "chat"
    assert versions[1]["supersedes"] == versions[0]["id"]
    assert {item["id"] for item in versions} >= {seeded["id"], body["memory_record_id"]}

    allowed = world["client"].post(
        "/lar/v1/correction/action",
        headers=_headers(world, ns),
        json={"correction_id": correction_id, "action": "send"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["ran"] is True
    assert len(_history(world, ns, seeded["lineage_id"])) == 2

    reverted = world["client"].post(
        "/lar/v1/correction/revert",
        headers=_headers(world, ns),
        json={"correction_id": correction_id},
    )
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["deleted"] is False
    assert reverted.json()["status"] == "reverted"
    assert all(item["correction_id"] != correction_id for item in reverted.json()["overrides"])
    restored = _history(world, ns, seeded["lineage_id"])
    assert [item["version"] for item in restored] == [1, 2, 3]
    assert restored[2]["status"] == "active"
    assert restored[2]["statement"] == "Wednesday"
    assert restored[2]["source"]["type"] == "chat"
    assert {item["id"] for item in restored} >= {versions[0]["id"], versions[1]["id"]}
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT status, new_value, prior_statement FROM lar.corrections WHERE id = %s",
            (correction_id,),
        ).fetchone()
    assert stored[0] == "reverted"
    assert stored[1] == "Thursday"
    assert stored[2] == "Wednesday"

    blob = "\n".join(envelope for _type, envelope in _envelopes(world["url"], ns))
    assert "Wednesday" not in blob
    assert "Thursday" not in blob
    correction_events = [item for item in _envelopes(world["url"], ns) if item[0].startswith("lar.memory.correction.")]
    assert [item[0] for item in correction_events] == [
        "lar.memory.correction.applied",
        "lar.memory.correction.confirmed",
        "lar.memory.correction.reverted",
    ]
    allowed_keys = {
        "correction_id",
        "ns",
        "turn_id",
        "target_kind",
        "record_id",
        "memory_record_id",
        "superseded_record_id",
    }
    for _event_type, envelope in correction_events:
        data = json.loads(envelope)["data"]
        assert set(data) <= allowed_keys
        assert data["correction_id"] == correction_id
        assert data["ns"] == ns
        assert data["target_kind"] == "fact"
        assert "turn_id" in data


def test_new_fact_stays_unwritten_until_edge_confirm_then_becomes_active(world):
    ns = _ns(world["url"])
    conversation = "conv" + uuid.uuid4().hex[:8]
    turn = _turn(world, ns, conversation, "no, it's Thursday")
    assert _memory_count(world["url"], ns) == 0
    confirmed = world["client"].post(
        "/lar/v1/correction/decision",
        headers=_headers(world, ns),
        json={"correction_id": turn["correction_id"], "word": "yes"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["memory_status"] == "active"
    assert body["version"] == 2
    versions = _history(world, ns, body["memory_lineage_id"])
    assert [item["status"] for item in versions] == ["superseded", "active"]
    assert versions[0]["version"] == 1
    assert versions[1]["version"] == 2
    assert versions[1]["statement"] == "Thursday"
    assert versions[1]["authority"] == "owner_stated"
    assert versions[1]["source"]["type"] == "chat"
    assert versions[1]["supersedes"] == versions[0]["id"]
    assert _memory_count(world["url"], ns) == 2
    blob = "\n".join(envelope for _type, envelope in _envelopes(world["url"], ns))
    assert "Thursday" not in blob


def test_repeated_corrections_leave_a_proposed_lesson_for_s43(world):
    ns = _ns(world["url"])
    conversation = "conv" + uuid.uuid4().hex[:8]
    lesson = None
    for text in ("no, it's Monday", "no, it's Friday", "no, it's Saturday"):
        turn = _turn(world, ns, conversation, text)
        confirmed = world["client"].post(
            "/lar/v1/correction/decision",
            headers=_headers(world, ns),
            json={"correction_id": turn["correction_id"], "word": "ok"},
        )
        assert confirmed.status_code == 200, confirmed.text
        lesson = confirmed.json()["lesson"]
    assert lesson is not None
    assert lesson["proposal"] is True
    assert lesson["status"] == "proposed"
    versions = _history(world, ns, lesson["lineage_id"])
    assert len(versions) == 1
    assert versions[0]["status"] == "proposed"
    assert versions[0]["kind"] == "preference"
    assert versions[0]["authority"] == "inferred"
    with psycopg.connect(world["url"]) as conn:
        tool = conn.execute(
            "SELECT tool, status FROM lar.proposals WHERE id = %s",
            (lesson["proposal_id"],),
        ).fetchone()
        voice = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE ns = %s AND kind = 'voice' AND status = 'active'",
            (ns,),
        ).fetchone()[0]
    assert tool == ("persona.lesson_promote", "pending")
    assert voice == 0

    promoted = world["client"].post(
        "/lar/v1/persona/decision",
        headers=_headers(world, ns),
        json={"proposal_id": lesson["proposal_id"], "decision": "confirm"},
    )
    assert promoted.status_code == 200, promoted.text
    after = _history(world, ns, lesson["lineage_id"])
    assert after[-1]["status"] == "active"
    assert after[0]["status"] == "superseded"


def test_rename_keeps_old_and_new_on_the_row_not_the_bus(world):
    ns = _ns(world["url"])
    conversation = "conv" + uuid.uuid4().hex[:8]
    turn = _turn(world, ns, conversation, "not Anna, Anne")
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT old_value, new_value, target_kind FROM lar.corrections WHERE id = %s",
            (turn["correction_id"],),
        ).fetchone()
    assert stored == ("Anna", "Anne", "person")
    blob = "\n".join(envelope for _type, envelope in _envelopes(world["url"], ns))
    assert "Anna" not in blob
    assert "Anne" not in blob
    assert "lar.memory.correction.applied" in blob


def test_missing_identity_is_401(world):
    response = world["client"].post(
        "/lar/v1/correction/turn",
        json={"turn_id": "t1", "conversation_id": "c1", "text": "no, it's Thursday"},
    )
    assert response.status_code == 401
    namespaced = world["client"].post(
        "/lar/v1/correction/decision",
        headers={"X-Lar-NS": NS},
        json={"correction_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "word": "yes"},
    )
    assert namespaced.status_code == 401


def test_corrections_rls_hides_other_namespaces(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    turn = _turn(world, left, "conv" + uuid.uuid4().hex[:8], "don't cc him")
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.corrections").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute(
                "SELECT count(*) FROM lar.corrections WHERE id = %s",
                (turn["correction_id"],),
            ).fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_dockerfile_keeps_existing_modules_and_does_not_add_021():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = text.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "memory.py",
        "persona.py",
        "classify.py",
        "redact.py",
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "pwa_push.py",
        "canary.py",
        "capture.py",
        "onboard_source.py",
        "correction.py",
    ):
        assert name in copied
    assert "COPY stages /app/stages" in text
    assert "COPY routers /app/routers" in text
    source = (ROOT / "lar-core/correction.py").read_text(encoding="utf-8")
    assert "import redis" not in source
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert (migrations / "022_corrections.sql").is_file()
    assert (migrations / "022_corrections.down.sql").is_file()
    assert (migrations / "022_corrections.manifest.yaml").is_file()
    assert not (migrations / "021_reflection.sql").exists()
    spec = importlib.util.spec_from_file_location(
        "ns_rls_s131", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    resilience = (migrations / "021_resilience.sql").read_text(encoding="utf-8")
    assert module.lint(resilience) == []
    sql = (migrations / "022_corrections.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "USING (lar.ns_visible(ns))" in sql
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "022_corrections.down.sql").read_text(encoding="utf-8")
