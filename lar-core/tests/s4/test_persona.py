"""S4.3: persona does not invent, and identity, voice, and lessons wait for confirmation."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from persona import (
    PersonaError,
    compose_register,
    lesson_grounded,
    load_character,
    readable,
    surface_from,
    write_character,
)

ROOT = Path(__file__).resolve().parents[3]
PORT = "55473"
NS_A = "alpha"
NS_B = "beta"
CHARACTER = ROOT / "personal-assistant/lar/character.yaml"
DIFF = [{"op": "replace", "from": "Hi Mark", "to": "Hello Mr. Weber"}]


def test_character_file_is_not_written_and_persona_does_not_invent():
    before = CHARACTER.read_bytes()
    with pytest.raises(PersonaError) as exc:
        write_character(CHARACTER, {"base": {"name": "Other"}})
    assert exc.value.code == "character_owner_edited"
    assert CHARACTER.read_bytes() == before

    character = load_character(CHARACTER)
    register, weight = compose_register(
        character["traits"],
        character["calibration"],
        None,
        0,
        "apologize",
    )
    assert weight == 0
    assert register["verbosity"] == pytest.approx(0.25)
    assert register["warmth"] == pytest.approx(0.75)
    assert register["directness"] == pytest.approx(0.6)
    assert surface_from(register, weight, None, None) == {}

    edge = {"formality": 0.8, "greeting": "Guten Tag Herr Weber", "directness": 0.6}
    weighted, w_edge = compose_register(character["traits"], character["calibration"], edge, 10, "update")
    assert w_edge == 1
    assert weighted["formality"] == pytest.approx(0.8)
    assert surface_from(weighted, w_edge, edge, None) == {"greeting": "Guten Tag Herr Weber"}
    thin, thin_weight = compose_register(character["traits"], character["calibration"], edge, 4, "update")
    assert thin_weight < 0.5
    assert surface_from(thin, thin_weight, edge, {"greetings": {"casual": ["Hoi"]}}) == {}
    assert "Dear" not in str(surface_from(register, 0, {"greeting": "Dear partner"}, None))

    assert lesson_grounded("Use Hello Mr. Weber with Mark", DIFF)
    assert not lesson_grounded("Always open with synergy", DIFF)
    assert readable("local_only", "personal", "cloud_ok") is False
    assert readable("local_only", "secret", "local_only") is True
    assert readable("tailnet", "secret", "tailnet") is False
    assert readable("tailnet", "personal", "tailnet") is True


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S4.3 tests need ephemeral Postgres; docker is not available")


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
def persona_pg() -> str:
    _docker()
    container = f"lar-s43-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_persona_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_persona_test@127.0.0.1:{PORT}/lar"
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
                "005_identity_graph.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(persona_pg: str, tmp_path_factory: pytest.TempPathFactory):
    import os

    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(b"p" * 32)
    moment = [datetime(2026, 3, 1, tzinfo=timezone.utc)]
    previous = {key: os.environ.get(key) for key in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_QDRANT_FAKE")}
    os.environ["LAR_DATABASE_URL"] = persona_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    with psycopg.connect(persona_pg) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s), (%s, 'person', %s)",
            (NS_A, ["owner"], NS_B, ["owner"]),
        )
        conn.commit()
    private = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "owui": owui.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    app.state.memory_clock = lambda: moment[0]
    client = TestClient(app)
    yield {"url": persona_pg, "client": client, "app": app, "private": private, "owui": owui, "edge": edge}
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    client.close()


def _token(private, ns: str, *, iss: str, sub: str | None = None, act: dict | None = None) -> str:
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


def _edit(edit_id: str, statement: str = "Use Hello Mr. Weber with Mark") -> dict:
    return {
        "edit_id": edit_id,
        "artifact": {"kind": "draft", "id": "card-1"},
        "surface": "dashboard",
        "before": "Hi Mark",
        "after": "Hello Mr. Weber",
        "diff_ops": DIFF,
        "recipient": "person:mark-weber",
        "purpose": "update",
        "lessons": [{"kind": "voice", "statement": statement, "confidence": 0.6}],
    }


def _evidence(count: int) -> list[dict]:
    return [
        {"msg_ref": f"msg:{index}", "ts": "2026-03-01T00:00:00Z", "direction": "out"}
        for index in range(count)
    ]


def _events(url: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events").fetchall()
    return "\n".join(row[0] for row in rows)


def _active_versions(url: str, lineage_id: str) -> list[tuple]:
    with psycopg.connect(url) as conn:
        return conn.execute(
            """
            SELECT version, status FROM lar.memory_records
            WHERE lineage_id = %s ORDER BY version
            """,
            (lineage_id,),
        ).fetchall()


def test_ungrounded_lesson_is_refused_and_confirmed_lesson_is_version_n_plus_1(world):
    client = world["client"]
    refused = client.post("/lar/v1/persona/edits", json=_edit("edit-bad", "Always open with synergy"), headers=_headers(world, NS_A))
    assert refused.status_code == 422
    assert refused.json()["detail"] == "persona_invented"

    missing = client.post("/lar/v1/persona/edits", json=_edit("edit-1"), headers={})
    assert missing.status_code == 401

    first = client.post("/lar/v1/persona/edits", json=_edit("edit-1"), headers=_headers(world, NS_A))
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "proposed"
    assert body["proposal"] is True
    assert body["version"] == 1
    assert body["promotion_proposal_id"] is None
    lineage = body["lineage_id"]

    second = client.post("/lar/v1/persona/edits", json=_edit("edit-2"), headers=_headers(world, NS_A))
    assert second.status_code == 200
    assert second.json()["version"] == 2
    assert second.json()["promotion_proposal_id"] is None

    third = client.post("/lar/v1/persona/edits", json=_edit("edit-3"), headers=_headers(world, NS_A))
    assert third.status_code == 200
    promoted = third.json()
    assert promoted["version"] == 3
    assert promoted["status"] == "proposed"
    assert promoted["promotion_proposal_id"]
    proposal_id = promoted["promotion_proposal_id"]

    composed = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:mark-weber", "purpose": "apologize"},
        headers=_headers(world, NS_A),
    )
    assert composed.status_code == 200
    composed_body = composed.json()
    assert "greeting" not in composed_body
    assert "signoff" not in composed_body
    assert "Hello" not in str(composed_body)
    assert composed_body["register"]["verbosity"] == pytest.approx(0.25)
    assert composed_body["invariants"] == [
        "never claims an action happened without verification evidence",
        "says when it is unsure",
    ]

    owui = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": proposal_id, "decision": "confirm"},
        headers=_headers(world, NS_A, iss="owui"),
    )
    assert owui.status_code == 403
    acted = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": proposal_id, "decision": "confirm"},
        headers=_headers(world, NS_A, act={"sub": "svc:mcp_gateway", "scope": "persona", "exp": int(time.time()) + 20, "origin_jti": "origin-1"}),
    )
    assert acted.status_code == 403
    assert _active_versions(world["url"], lineage)[-1][1] == "proposed"

    confirmed = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": proposal_id, "decision": "confirm"},
        headers=_headers(world, NS_A, iss="edge"),
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    assert confirmed.json()["version"] == 4
    versions = _active_versions(world["url"], lineage)
    assert [row[0] for row in versions] == [1, 2, 3, 4]
    assert sum(1 for row in versions if row[1] == "active") == 1

    still = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:mark-weber", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert "greeting" not in still.json()
    assert "Hello Mr. Weber" not in str(still.json())


def test_identity_link_needs_confirm_and_stays_in_namespace(world):
    client = world["client"]
    url = world["url"]
    with psycopg.connect(url) as conn:
        with pytest.raises(psycopg.Error) as exc:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO lar.identities (principal_id, ns, emails) VALUES (%s, %s, %s)",
                    ("person:blocked", NS_A, ["blocked@example.com"]),
                )
        assert "identity_link_needs_confirm" in str(exc.value)

    proposed = client.post(
        "/lar/v1/identity/link",
        json={"principal_id": "person:ada", "emails": ["ada@example.com"], "owui_user_id": "owui-ada"},
        headers=_headers(world, NS_A),
    )
    assert proposed.status_code == 200
    assert proposed.json()["committed"] is False
    assert proposed.json()["proposal"] is True
    proposal_id = proposed.json()["proposal_id"]

    unresolved = client.post(
        "/lar/v1/identity/resolve",
        json={"kind": "email", "value": "ada@example.com"},
        headers=_headers(world, NS_A),
    )
    assert unresolved.json()["principal_id"] is None
    assert unresolved.json()["thread_id"] is None

    denied = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": proposal_id},
        headers=_headers(world, NS_A, iss="owui"),
    )
    assert denied.status_code == 403

    confirmed = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": proposal_id},
        headers=_headers(world, NS_A, iss="edge"),
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["principal_id"] == "person:ada"
    thread = confirmed.json()["thread_id"]
    by_mail = client.post(
        "/lar/v1/identity/resolve",
        json={"kind": "email", "value": "ada@example.com"},
        headers=_headers(world, NS_A),
    )
    by_owui = client.post(
        "/lar/v1/identity/resolve",
        json={"kind": "owui_user_id", "value": "owui-ada"},
        headers=_headers(world, NS_A),
    )
    assert by_mail.json()["thread_id"] == thread
    assert by_owui.json()["thread_id"] == thread
    assert by_mail.json()["principal_id"] == "person:ada"

    other = client.post(
        "/lar/v1/identity/resolve",
        json={"kind": "email", "value": "ada@example.com"},
        headers=_headers(world, NS_B),
    )
    assert other.json()["principal_id"] is None


def test_edge_version_is_not_rewritten_in_place(world):
    client = world["client"]
    url = world["url"]
    with psycopg.connect(url) as conn:
        with pytest.raises(psycopg.Error) as exc:
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO lar.relationship_edges (
                      id, ns, version, lineage_id, to_principal, relation, strength,
                      register, evidence, evidence_count, status, valid_from
                    ) VALUES (
                      'edge-active', %s, 1, 'line-active', 'person:nope', 'friend', 0.5,
                      '{}'::jsonb, '[]'::jsonb, 0, 'active', now()
                    )
                    """,
                    (NS_A,),
                )
        assert "edge_needs_confirm" in str(exc.value)

    invented = client.post(
        "/lar/v1/persona/edges",
        json={
            "to_principal": "person:edge",
            "relation": "colleague",
            "strength": 0.4,
            "authority": "inferred",
            "register": {"greeting": "Invented hello"},
            "sent_text": "See you soon",
            "evidence": _evidence(5),
        },
        headers=_headers(world, NS_A),
    )
    assert invented.status_code == 422
    assert invented.json()["detail"] == "persona_invented"

    opened = client.post(
        "/lar/v1/persona/edges",
        json={
            "to_principal": "person:edge",
            "relation": "colleague",
            "strength": 0.8,
            "authority": "owner_stated",
            "register": {"greeting": "Hello there", "formality": 0.8},
            "evidence": _evidence(5),
        },
        headers=_headers(world, NS_A),
    )
    assert opened.status_code == 200
    assert opened.json()["status"] == "proposed"
    assert opened.json()["version"] == 1
    lineage = opened.json()["lineage_id"]
    early = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:edge", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert "greeting" not in early.json()

    confirmed = client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": opened.json()["proposal_id"]},
        headers=_headers(world, NS_A, iss="edge"),
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["version"] == 2
    assert confirmed.json()["status"] == "active"
    spoken = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:edge", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert spoken.json()["greeting"] == "Hello there"
    assert "Dear" not in str(spoken.json())

    changed = client.post(
        "/lar/v1/persona/edges",
        json={
            "to_principal": "person:edge",
            "relation": "colleague",
            "strength": 0.8,
            "authority": "owner_stated",
            "lineage_id": lineage,
            "register": {"greeting": "Good morning", "formality": 0.9},
            "evidence": _evidence(6),
        },
        headers=_headers(world, NS_A),
    )
    assert changed.status_code == 200
    assert changed.json()["version"] == 3
    assert changed.json()["status"] == "proposed"
    held = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:edge", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert held.json()["greeting"] == "Hello there"

    client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": changed.json()["proposal_id"]},
        headers=_headers(world, NS_A, iss="edge"),
    )
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            """
            SELECT version, status, register->>'greeting'
            FROM lar.relationship_edges
            WHERE lineage_id = %s
            ORDER BY version
            """,
            (lineage,),
        ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [(1, "superseded"), (2, "superseded"), (3, "superseded"), (4, "active")]
    assert rows[1][2] == "Hello there"
    assert rows[3][2] == "Good morning"
    hidden = client.get(
        "/lar/v1/persona/relationship",
        params={"to_principal": "person:edge", "route_privacy": "cloud_ok"},
        headers=_headers(world, NS_B),
    )
    assert hidden.status_code == 404


def test_voice_is_opt_in_and_uses_only_sent_text(world):
    client = world["client"]
    message = "Guten Tag Herr Weber\n\nDie Rechnung ist bereit.\nFreundliche Grüsse"
    blocked = client.post(
        "/lar/v1/persona/voice/sent",
        json={"messages": [{"direction": "out", "text": message}]},
        headers=_headers(world, NS_A),
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "voice_opt_in_required"

    opt = client.post("/lar/v1/persona/voice/opt-in", headers=_headers(world, NS_A))
    assert opt.json()["committed"] is False
    client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": opt.json()["proposal_id"]},
        headers=_headers(world, NS_A, iss="edge"),
    )
    ingested = client.post(
        "/lar/v1/persona/voice/sent",
        json={"messages": [{"direction": "out", "text": message}, {"direction": "in", "text": "synergy please"}]},
        headers=_headers(world, NS_A),
    )
    assert ingested.status_code == 200
    assert ingested.json()["status"] == "proposed"
    assert ingested.json()["built_from_messages"] == 1
    withheld = client.get("/lar/v1/persona/voice", headers=_headers(world, NS_A))
    assert withheld.status_code == 404

    client.post(
        "/lar/v1/persona/decision",
        json={"proposal_id": ingested.json()["proposal_id"]},
        headers=_headers(world, NS_A, iss="edge"),
    )
    casual = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:voice", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert "greeting" not in casual.json()
    client.post(
        "/lar/v1/memory/commit",
        json={
            "statement": "Prefer a formal register",
            "kind": "preference",
            "authority": "owner_confirmed",
            "structured": {"calibration": {"formality": 0.9}},
            "privacy_class": "local_only",
        },
        headers=_headers(world, NS_A),
    )
    formal = client.post(
        "/lar/v1/persona/compose",
        json={"recipient": "person:voice", "purpose": "update"},
        headers=_headers(world, NS_A),
    )
    assert formal.json()["greeting"] == "Guten Tag Herr Weber"
    assert formal.json()["signoff"] == "Freundliche Grüsse"
    assert "synergy" not in str(formal.json())
    cloud = client.get("/lar/v1/persona/voice", params={"route_privacy": "cloud_ok"}, headers=_headers(world, NS_A))
    assert cloud.status_code == 403
    assert cloud.json()["detail"] == "voice_withheld"
    local = client.get("/lar/v1/persona/voice", headers=_headers(world, NS_A))
    assert local.status_code == 200
    assert "synergy" not in str(local.json()["profile"]["lexicon_prefer"])
    profile_text = str(local.json()["profile"])
    assert "Guten Tag Herr Weber" in profile_text
    assert "synergy please" not in profile_text


def test_events_do_not_carry_voice_or_edit_text(world):
    blob = _events(world["url"])
    for phrase in ("Hello Mr. Weber", "ada@example.com", "Guten Tag Herr Weber", "Freundliche Grüsse", "synergy", "Good morning"):
        assert phrase not in blob
    assert "lar.memory.edit.learned" in blob
    assert "lar.memory.edge.updated" in blob
    digest = hashlib.sha256(CHARACTER.read_bytes()).hexdigest()
    assert CHARACTER.read_bytes()
    assert hashlib.sha256(CHARACTER.read_bytes()).hexdigest() == digest
