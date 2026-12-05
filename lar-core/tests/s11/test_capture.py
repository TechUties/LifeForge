"""S11.4 fleeting capture. A thought is not an active memory row or a draft."""
from __future__ import annotations

import base64
import json
import os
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
import secrets as lar_secrets
from app import create_app
from capture import CaptureError, CaptureStore, ObjectStore, render_capture
from identity import IdentityVerifier, sign_token
from namespaces import memory_collection

ROOT = Path(__file__).resolve().parents[3]
PORT = "55446"
NS_A = "alpha"
NS_B = "beta"
API_KEY = "sk-abcdefghijklmnopqrstuvwxyz"
GRANT = "remember that the grant is due Friday and send the note"
WORKSHOP = "the workshop starts at nine"
MILK = "buy oat milk on Monday"


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S11.4 tests need ephemeral Postgres; docker is not available")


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
def capture_pg() -> str:
    _docker()
    container = f"lar-s114-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_cap_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_cap_test@127.0.0.1:{PORT}/lar"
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
                "004_memory.sql",
                "016_classification.sql",
                "019_captures.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(capture_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek = b"c" * 32
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(kek)
    moment = [datetime(2026, 3, 4, tzinfo=timezone.utc)]
    objects = ObjectStore(ready=True)
    previous = {name: os.environ.get(name) for name in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_CAPTURE_BUCKET")}
    os.environ["LAR_DATABASE_URL"] = capture_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ.pop("LAR_CAPTURE_BUCKET", None)
    lar_bus._SCHEMA_CACHE = None
    with psycopg.connect(capture_pg) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s), (%s, 'person', %s)",
            (NS_A, ["owner"], NS_B, ["owner"]),
        )
        conn.commit()
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    from memory import MemoryIndex

    index = MemoryIndex()
    app = create_app(verifier=verifier, start_relay=False)
    app.state.capture_objects = objects
    app.state.capture_clock = lambda: moment[0]
    app.state.capture_embed = _embed
    app.state.memory_index = index
    client = TestClient(app)
    yield {
        "url": capture_pg,
        "kek": kek,
        "objects": objects,
        "index": index,
        "moment": moment,
        "client": client,
        "private": private,
        "edge": edge,
    }
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    client.close()


def _embed(text: str) -> list[float]:
    if "zephyr" in text.casefold():
        return [1.0, 0.0, 0.0]
    return [0.0, 1.0, 0.0]


def _token(private, ns: str, *, iss: str = "svc:mcp_gateway", act: dict | None = None) -> str:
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


def _headers(world, ns: str, *, iss: str = "svc:mcp_gateway", act: dict | None = None, include_ns: bool = True) -> dict[str, str]:
    key = world["edge"] if iss == "edge" else world["private"]
    headers = {"X-Lar-Identity": _token(key, ns, iss=iss, act=act)}
    if include_ns:
        headers["X-Lar-NS"] = ns
    return headers


def _post(world, path: str, body: dict, ns: str = NS_A, **kwargs):
    return world["client"].post(path, headers=_headers(world, ns, **kwargs), json=body)


def _store(world) -> CaptureStore:
    return CaptureStore(
        psycopg.connect(world["url"]),
        world["objects"],
        world["kek"],
        index=world["index"],
        clock=lambda: world["moment"][0],
        embed_fn=_embed,
    )


def _count(url: str, sql: str, args: tuple = ()) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute(sql, args).fetchone()[0])


def _event_blob(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events WHERE ns = %s", (ns,)).fetchall()
    return "\n".join(row[0] for row in rows)


def test_dockerfile_union_keeps_capture_and_existing_modules():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copy_lines = [line for line in text.splitlines() if line.startswith("COPY ") and "capture.py" in line]
    assert copy_lines
    line = copy_lines[0]
    for name in ("classify.py", "redact.py", "memory.py", "capture.py"):
        assert name in line
    assert "COPY stages /app/stages" in text
    assert "COPY routers /app/routers" in text


def test_migration_does_not_replace_namespace_or_clearance_functions():
    sql = (ROOT / "personal-assistant/lar/migrations/019_captures.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/019_captures.down.sql").read_text(encoding="utf-8")
    assert "lar.ns_visible" in sql
    assert "lar.class_rank" in sql
    assert "DROP FUNCTION" not in sql
    assert "DROP FUNCTION" not in down
    assert "CREATE OR REPLACE" not in sql


def test_cloud_placeholder_and_secret_block_without_database():
    shown = render_capture(WORKSHOP, "personal", "cloud_llm_default", "01ARZ3NDEKTSV4RRFFQ69G5FAV", NS_A)
    assert WORKSHOP not in json.dumps(shown)
    assert shown["text"].startswith("[CAPTURE_")
    assert shown["decision"] == "redact"
    blocked = render_capture(API_KEY, "secret", "cloud_llm_default", "01ARZ3NDEKTSV4RRFFQ69G5FAV", NS_A)
    assert blocked["decision"] == "block"
    assert blocked["text"] == ""
    assert API_KEY not in json.dumps(blocked)
    local = render_capture(API_KEY, "secret", "lar-local", "01ARZ3NDEKTSV4RRFFQ69G5FAV", NS_A)
    assert local["text"] == API_KEY
    assert local["decision"] == "local_only"


def test_missing_identity_is_401(world):
    denied = world["client"].post("/lar/v1/capture", json={"text": WORKSHOP})
    assert denied.status_code == 401
    assert denied.json()["detail"] == "NEEDS_IDENTITY"
    nameless = world["client"].post(
        "/lar/v1/capture",
        headers={"X-Lar-Identity": _token(world["private"], NS_A)},
        json={"text": WORKSHOP},
    )
    assert nameless.status_code == 401


def test_effect_is_a_proposal_and_not_an_active_memory(world):
    before = _count(world["url"], "SELECT count(*) FROM lar.memory_records")
    created = _post(world, "/lar/v1/capture", {"text": GRANT})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "raw"
    assert body["stored"] is True
    assert body["gate"] == "confirm"
    tools = {item["tool"]: item["status"] for item in body["proposals"]}
    assert tools == {"memory.commit": "pending", "message.send": "pending"}
    assert _count(world["url"], "SELECT count(*) FROM lar.memory_records") == before
    with psycopg.connect(world["url"]) as conn:
        rows = conn.execute(
            """
            SELECT tool, status, arguments::text, preview
            FROM lar.proposals
            WHERE arguments->>'capture_id' = %s
            ORDER BY tool
            """,
            (body["id"],),
        ).fetchall()
        active = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE status = 'active'"
        ).fetchone()[0]
    assert [row[0] for row in rows] == ["memory.commit", "message.send"]
    assert {row[1] for row in rows} == {"pending"}
    blob = " ".join(row[2] + row[3] for row in rows)
    assert GRANT not in blob
    assert "grant is due" not in blob
    assert active == 0
    drafts = world["client"].get("/lar/v1/capture/drafts", headers=_headers(world, NS_A))
    assert drafts.status_code == 200, drafts.text
    assert body["id"] not in drafts.json()["capture_ids"]


def test_promote_memory_stays_proposed_even_with_act(world):
    created = _post(world, "/lar/v1/capture", {"text": WORKSHOP})
    assert created.status_code == 200, created.text
    capture_id = created.json()["id"]
    act = {
        "scope": "turn",
        "sub": "svc:mcp_gateway",
        "origin_jti": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "exp": int(time.time()) + 20,
    }
    promoted = _post(
        world,
        f"/lar/v1/capture/{capture_id}/promote",
        {"action": "memory"},
        act=act,
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["memory_status"] == "proposed"
    assert promoted.json()["gate"] == "confirm"
    assert promoted.json()["status"] == "promoted"
    with psycopg.connect(world["url"]) as conn:
        rows = conn.execute(
            "SELECT status FROM lar.memory_records WHERE lineage_id = %s",
            (promoted.json()["lineage_id"],),
        ).fetchall()
    assert [row[0] for row in rows] == ["proposed"]
    assert memory_collection(NS_A) not in world["index"].points or world["index"].points[memory_collection(NS_A)] == {}
    drafts = world["client"].get("/lar/v1/capture/drafts", headers=_headers(world, NS_A))
    assert capture_id not in drafts.json()["capture_ids"]


def test_unpromoted_capture_stays_out_of_drafts(world):
    raw = _post(world, "/lar/v1/capture", {"text": "pack the blue notebook"})
    assert raw.status_code == 200, raw.text
    raw_id = raw.json()["id"]
    drafted = _post(world, "/lar/v1/capture", {"text": "outline the Friday workshop"})
    assert drafted.status_code == 200, drafted.text
    draft_id = drafted.json()["id"]
    promoted = _post(world, f"/lar/v1/capture/{draft_id}/promote", {"action": "draft"})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["promoted_to"] == "draft"
    listed = world["client"].get("/lar/v1/capture/drafts", headers=_headers(world, NS_A))
    assert listed.status_code == 200, listed.text
    assert draft_id in listed.json()["capture_ids"]
    assert raw_id not in listed.json()["capture_ids"]


def test_events_and_redis_stay_content_free(world):
    thought = "the harbor walk is at dusk"
    created = _post(world, "/lar/v1/capture", {"text": f"!c {thought}", "place_id": "office", "place_granted": False})
    assert created.status_code == 200, created.text
    capture_id = created.json()["id"]
    assert created.json()["data_ref"] == f"lar://captures/{capture_id}"
    packed = world["objects"].objects[created.json()["object_ref"]]
    assert thought.encode("utf-8") not in packed
    with psycopg.connect(world["url"]) as conn:
        place = conn.execute("SELECT place_id FROM lar.captures WHERE id = %s", (capture_id,)).fetchone()
        events = conn.execute(
            "SELECT type, envelope::text FROM lar.events WHERE subject = %s AND type LIKE 'lar.capture.%%'",
            (capture_id,),
        ).fetchall()
    assert place[0] is None
    assert events
    blob = " ".join(row[1] for row in events)
    assert thought not in blob
    assert "!c" not in blob
    data = json.loads(events[0][1])["data"]
    assert set(data) == {"capture_id", "kind", "status", "data_ref"}
    assert "text" not in data
    found = world["client"].post(
        "/lar/v1/capture/search",
        headers=_headers(world, NS_A),
        json={"query": "harbor", "destination": "lar-local", "clearance": "secret"},
    )
    assert found.status_code == 200, found.text
    assert any(hit["text"] == thought for hit in found.json()["hits"])
    month = world["client"].post(
        "/lar/v1/capture/search",
        headers=_headers(world, NS_A),
        json={"query": "2026-03", "destination": "lar-local", "clearance": "secret"},
    )
    assert any(hit["id"] == capture_id for hit in month.json()["hits"])
    blob = _event_blob(world["url"], NS_A)
    assert thought not in blob

    class FakeRedis:
        def __init__(self) -> None:
            self.items: list[dict] = []

        def xadd(self, stream, fields, minid=None, approximate=None):
            self.items.append({"stream": stream, "fields": fields})
            return "1-0"

    fake = FakeRedis()
    with psycopg.connect(world["url"]) as conn:
        lar_bus.relay_once(conn, fake)
    redis_blob = json.dumps(fake.items)
    assert thought not in redis_blob
    assert GRANT not in redis_blob
    assert API_KEY not in redis_blob
    assert fake.items
    assert all(item["stream"] == lar_bus.STREAM for item in fake.items)


def test_related_chip_does_not_persist_an_embedding(world):
    first = _post(world, "/lar/v1/capture", {"text": "zephyr budget notes for the office"})
    second = _post(world, "/lar/v1/capture", {"text": "zephyr figures for the proposal"})
    third = _post(world, "/lar/v1/capture", {"text": MILK})
    assert first.status_code == second.status_code == third.status_code == 200
    points_before = json.dumps(world["index"].points)
    related = world["client"].post(
        "/lar/v1/capture/related",
        headers=_headers(world, NS_A),
        json={"task": "zephyr budget", "destination": "lar-local", "clearance": "secret"},
    )
    assert related.status_code == 200, related.text
    body = related.json()
    assert body["chip"] == "you noted 2 things"
    assert third.json()["id"] not in body["capture_ids"]
    assert set(body["capture_ids"]) == {first.json()["id"], second.json()["id"]}
    assert MILK not in body["titles"]
    assert json.dumps(world["index"].points) == points_before
    blob = _event_blob(world["url"], NS_A)
    assert "zephyr budget notes for the office" not in blob
    assert "zephyr figures for the proposal" not in blob


def test_lower_clearance_and_other_namespace_cannot_read(world):
    secret = _post(world, "/lar/v1/capture", {"text": API_KEY})
    assert secret.status_code == 200, secret.text
    assert secret.json()["class"] == "secret"
    capture_id = secret.json()["id"]
    personal = _post(world, "/lar/v1/capture", {"text": "the reading list is on the desk"})
    assert personal.status_code == 200, personal.text
    hidden = _post(
        world,
        f"/lar/v1/capture/{capture_id}/read",
        {"destination": "lar-local", "clearance": "personal"},
    )
    assert hidden.status_code == 404
    assert API_KEY not in hidden.text
    shown = _post(
        world,
        f"/lar/v1/capture/{personal.json()['id']}/read",
        {"destination": "lar-local", "clearance": "personal"},
    )
    assert shown.status_code == 200, shown.text
    assert shown.json()["text"] == "the reading list is on the desk"
    cloud = _post(
        world,
        f"/lar/v1/capture/{personal.json()['id']}/read",
        {"destination": "cloud_llm_default", "clearance": "secret"},
    )
    assert cloud.status_code == 200, cloud.text
    assert "reading list" not in cloud.json()["text"]
    assert cloud.json()["text"].startswith("[CAPTURE_")
    cloud_secret = _post(
        world,
        f"/lar/v1/capture/{capture_id}/read",
        {"destination": "cloud_llm_default", "clearance": "secret"},
    )
    assert cloud_secret.status_code == 404
    assert API_KEY not in cloud_secret.text
    other = _post(world, f"/lar/v1/capture/{capture_id}/read", {"destination": "lar-local"}, ns=NS_B)
    assert other.status_code == 404
    assert API_KEY not in other.text
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_A,))
            conn.execute("SELECT set_config('lar.ns_joint', '', true)")
            conn.execute("SELECT set_config('lar.clearance', 'personal', true)")
            seen = {row[0] for row in conn.execute("SELECT id FROM lar.captures").fetchall()}
        assert capture_id not in seen
        assert personal.json()["id"] in seen
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_B,))
            conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            foreign = conn.execute("SELECT id FROM lar.captures").fetchall()
        assert foreign == []
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS_A,))
            conn.execute("SELECT set_config('lar.clearance', '', true)")
            closed = conn.execute("SELECT id FROM lar.captures").fetchall()
        assert closed == []
    blob = _event_blob(world["url"], NS_A)
    assert API_KEY not in blob

    class FakeRedis:
        def __init__(self) -> None:
            self.items: list[dict] = []

        def xadd(self, stream, fields, minid=None, approximate=None):
            self.items.append(fields)
            return "1-0"

    fake = FakeRedis()
    with psycopg.connect(world["url"]) as conn:
        lar_bus.relay_once(conn, fake)
    assert API_KEY not in json.dumps(fake.items)


def test_erase_shreds_the_key_for_object_and_transcript(world):
    transcript = "whispered note about the harbor walk"
    created = _post(
        world,
        "/lar/v1/capture",
        {
            "kind": "voice",
            "text": "",
            "object_b64": base64.b64encode(b"webm-bytes").decode("ascii"),
            "transcript": transcript,
            "transcript_enabled": True,
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    object_packed = world["objects"].objects[body["object_ref"]].decode("ascii")
    assert b"webm-bytes" not in world["objects"].objects[body["object_ref"]]
    with psycopg.connect(world["url"]) as conn:
        transcript_packed = conn.execute(
            "SELECT transcript FROM lar.captures WHERE id = %s",
            (body["id"],),
        ).fetchone()[0]
    assert transcript not in transcript_packed
    store = _store(world)
    try:
        opened = store.decrypt_saved(NS_A, body["key_id"], body["id"], object_packed, "object")
        heard = store.decrypt_saved(NS_A, body["key_id"], body["id"], transcript_packed, "transcript")
        assert opened == b"webm-bytes"
        assert heard.decode("utf-8") == transcript
    finally:
        store.conn.close()
    removed = world["client"].delete(f"/lar/v1/capture/{body['id']}", headers=_headers(world, NS_A))
    assert removed.status_code == 200, removed.text
    assert removed.json()["erased"] is True
    assert body["object_ref"] not in world["objects"].objects
    store = _store(world)
    try:
        with pytest.raises(CaptureError) as object_error:
            store.decrypt_saved(NS_A, body["key_id"], body["id"], object_packed, "object")
        with pytest.raises(CaptureError) as transcript_error:
            store.decrypt_saved(NS_A, body["key_id"], body["id"], transcript_packed, "transcript")
    finally:
        store.conn.close()
    assert object_error.value.code == "shredded"
    assert transcript_error.value.code == "shredded"
    blob = _event_blob(world["url"], NS_A)
    assert transcript not in blob
    assert "webm-bytes" not in blob


def test_missing_bucket_raises_one_needs_you_card(world):
    thought = "do not store this while the bucket is missing"
    before = _count(world["url"], "SELECT count(*) FROM lar.captures")
    world["objects"].ready = False
    try:
        first = _post(world, "/lar/v1/capture", {"text": thought})
        second = _post(world, "/lar/v1/capture", {"text": thought})
    finally:
        world["objects"].ready = True
    assert _count(world["url"], "SELECT count(*) FROM lar.captures") == before
    assert first.status_code == 200, first.text
    assert first.json()["stored"] is False
    assert first.json()["enabled"] is False
    assert first.json()["human_step"] == "L-S8.4"
    assert first.json()["card"]["state"] == "needs_you"
    assert first.json()["card"]["title_code"] == "l-s8.4"
    assert second.json()["card"]["card_id"] == first.json()["card"]["card_id"]
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT count(*) FROM lar.captures WHERE object_ref LIKE %s",
            ("%do not store%",),
        ).fetchone()[0]
        cards = conn.execute(
            "SELECT card_id, card FROM lar.cards WHERE card->>'title_code' = 'l-s8.4'"
        ).fetchall()
        events = conn.execute(
            "SELECT envelope::text FROM lar.events WHERE type = 'lar.ui.card.needs_you' AND ns = %s",
            (NS_A,),
        ).fetchall()
    assert stored == 0
    assert len(cards) == 1
    card = cards[0][1]
    if isinstance(card, str):
        card = json.loads(card)
    assert thought not in json.dumps(card)
    body_id = card["body_ref"].rsplit("/", 1)[-1]
    with psycopg.connect(world["url"]) as conn:
        opened = lar_secrets._open  # noqa: SLF001 - local decrypt of the card body
        row = conn.execute(
            "SELECT ciphertext, nonce, key_wrapped FROM lar.card_bodies WHERE body_id = %s",
            (body_id,),
        ).fetchone()
    assert thought.encode("utf-8") not in bytes(row[0])
    dek = lar_secrets._unwrap_dek(bytes(row[2]), world["kek"])
    plain = opened(bytes(row[0]), bytes(row[1]), dek, NS_A.encode("utf-8")).decode("utf-8")
    assert plain == "Capture stays disabled until human step L-S8.4 creates the lar-capture bucket."
    assert thought not in plain
    assert len(events) == 1
    data = json.loads(events[0][0])["data"]
    assert set(data) == {"card_id", "kind", "state"}
    assert thought not in events[0][0]


def test_live_voice_is_deferred(world):
    before = _count(world["url"], "SELECT count(*) FROM lar.captures")
    deferred = _post(world, "/lar/v1/capture", {"kind": "voice", "live": True, "text": "say the grant aloud"})
    assert deferred.status_code == 200, deferred.text
    assert deferred.json()["stored"] is False
    assert deferred.json()["deferred"] == "live_voice"
    assert _count(world["url"], "SELECT count(*) FROM lar.captures") == before
    blob = _event_blob(world["url"], NS_A)
    assert "say the grant aloud" not in blob
