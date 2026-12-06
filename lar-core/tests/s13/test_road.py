"""S13.8: entries exist only when the owner flags them, and erase leaves a tombstone."""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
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
from ulid import ULID

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from scheduler import Scheduler

ROOT = Path(__file__).resolve().parents[3]
PORT = "55910"
ALT = "ALTSTAY9 counter offer"
WHY = "WHYITLOST9 scope stayed capped"
BECAUSE = "BECAUSE9 ten percent"
FACT = "employer.role_scope"


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.8 tests need ephemeral Postgres; docker is not available")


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
def road_pg() -> str:
    _docker()
    container = f"lar-s138-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s138_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s138_test@127.0.0.1:{PORT}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "003_cards.sql",
                "004_memory.sql",
                "006_sched.sql",
                "007_trust.sql",
                "020_export.sql",
                "029_watchlist.sql",
                "031_road.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(road_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(b"r" * 32)
    previous = {name: os.environ.get(name) for name in (
        "LAR_DATABASE_URL",
        "LAR_SECRETS_KEK_FILE",
        "LAR_REPO_ROOT",
        "LAR_QDRANT_FAKE",
        "LAR_SCHEDULER_DISABLE",
    )}
    os.environ["LAR_DATABASE_URL"] = road_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    from memory import MemoryIndex
    from road import VersionStore

    app = create_app(verifier=verifier, start_relay=False)
    app.state.road_index = MemoryIndex()
    app.state.road_objects = VersionStore()
    client = TestClient(app)
    yield {
        "url": road_pg,
        "client": client,
        "private": private,
        "edge": edge,
        "app": app,
        "index": app.state.road_index,
        "objects": app.state.road_objects,
    }
    client.close()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _token(private, ns: str, *, iss: str, act: dict | None = None, sub: str | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub or ("owner" if iss == "edge" else iss),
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


def _headers(world, ns: str, *, iss: str = "edge", act: dict | None = None, sub: str | None = None) -> dict[str, str]:
    key = world["edge"] if iss == "edge" else world["private"]
    return {"X-Lar-Identity": _token(key, ns, iss=iss, act=act, sub=sub), "X-Lar-NS": ns}


def _ns(url: str) -> str:
    name = "r" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _decision() -> str:
    return "d_" + str(ULID())


def _flag_body(decision_id: str, *, source: str, expr: str, flagged_by: str = "owner") -> dict:
    return {
        "decision_id": decision_id,
        "alternative": ALT,
        "why_it_lost": WHY,
        "considered_seriously_because": BECAUSE,
        "flagged_by": flagged_by,
        "class": "personal",
        "reopen_trigger": {
            "kind": "condition",
            "expr": expr,
            "watch": {"source": source, "check": "P7D"},
        },
        "links": {
            "witness": "wr_" + str(ULID()),
            "dissent": "ds_" + str(ULID()),
            "simulation": str(ULID()),
        },
    }


def _envelopes(url: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events").fetchall()
    return "\n".join(row[0] for row in rows)


def _count(url: str, sql: str, args: tuple = ()) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute(sql, args).fetchone()[0])


def test_static_contracts_allow_road_and_keep_the_upstream():
    assert PORT == "55910"
    assert os.environ.get("LAR_SCHEDULER_DISABLE") == "1"
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("road.py", "attention.py", "watch.py", "simulate.py", "prep.py", "bootstrap.py"):
        assert name in copied
        assert (ROOT / "lar-core" / name).is_file()
    assert (ROOT / "personal-assistant/lar/migrations/030_bootstrap.sql").is_file()
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "031_road.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lar.model_posteriors" not in sql
    assert "CREATE TABLE lar.shred_keys" not in sql
    assert "CREATE FUNCTION" not in sql
    assert "ns text NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "GRANT DELETE ON lar.shred_keys" in sql
    assert "DROP FUNCTION" not in (migrations / "031_road.down.sql").read_text(encoding="utf-8")
    spec = importlib.util.spec_from_file_location("ns_rls_road", ROOT / "tests/contracts/test_migration_ns_rls.py")
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    assert lint_mod.lint(sql) == []
    bootstrap_sql = (migrations / "030_bootstrap.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in bootstrap_sql
    assert "ENABLE ROW LEVEL SECURITY" in bootstrap_sql
    assert lint_mod.lint(bootstrap_sql) == []
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    for prefix in ("/lar/", "/d/"):
        block = re.search(rf"location\s+{re.escape(prefix)}\s*\{{([^}}]*)\}}", nginx, re.S)
        assert block
        assert "rewrite " not in block.group(1)
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s13_road.py"' in allow
    router = (ROOT / "lar-core/routers/s13_road.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    confirm = [path for path in routes if path.endswith("/confirm")]
    assert confirm == ["/lar/v1/road/triggers/{trigger_id}/confirm"]
    source = (ROOT / "lar-core/road.py").read_text(encoding="utf-8")
    assert "boto3" not in source
    assert "import watch" not in source
    assert "scan_due" not in inspect.getsource(Scheduler.serve)
    assert "scan_due" not in inspect.getsource(Scheduler.tick)
    assert "import road" not in (ROOT / "lar-core/watch.py").read_text(encoding="utf-8")


def test_owner_flag_records_and_lar_proposal_waits(world):
    ns = _ns(world["url"])
    missing = world["client"].post(
        "/lar/v1/road/flags",
        json=_flag_body(_decision(), source="calendar", expr="date >= '2028-01-01'"),
    )
    assert missing.status_code == 401
    decision = _decision()
    recorded = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(decision, source="calendar", expr="date >= '2028-01-01'"),
    )
    assert recorded.status_code == 200, recorded.text
    body = recorded.json()
    assert body["status"] == "recorded"
    assert body["flagged_by"] == "owner"
    assert ALT not in recorded.text
    view = world["client"].get(f"/lar/v1/road/entries/{body['entry_id']}", headers=_headers(world, ns))
    assert view.status_code == 200, view.text
    assert view.json()["alternative"] == ALT
    assert view.json()["why_it_lost"] == WHY
    assert view.json()["links"]["witness"].startswith("wr_")
    assert ALT not in _envelopes(world["url"])
    assert WHY not in _envelopes(world["url"])
    lar_decision = _decision()
    proposed = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json=_flag_body(lar_decision, source="calendar", expr="date >= '2028-02-01'", flagged_by="lar"),
    )
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["status"] == "proposed"
    assert _count(world["url"], "SELECT count(*) FROM lar.road_not_taken WHERE decision_id = %s", (lar_decision,)) == 0
    proposal_id = proposed.json()["proposal_id"]
    preview = world["client"].get(f"/lar/v1/road/proposals/{proposal_id}", headers=_headers(world, ns))
    assert preview.status_code == 200
    assert preview.json()["alternative"] == ALT
    denied = world["client"].post(
        f"/lar/v1/road/proposals/{proposal_id}/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"decision": "confirm"},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == "CONFIRM_NEEDS_EDGE"
    acted = world["client"].post(
        f"/lar/v1/road/proposals/{proposal_id}/decision",
        headers=_headers(
            world,
            ns,
            iss="svc:mcp_gateway",
            act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30},
        ),
        json={"decision": "confirm"},
    )
    assert acted.status_code == 403
    confirmed = world["client"].post(
        f"/lar/v1/road/proposals/{proposal_id}/decision",
        headers=_headers(world, ns),
        json={"decision": "confirm"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "recorded"
    assert confirmed.json()["flagged_by"] == "lar"


def test_nothing_is_inferred(world):
    ns = _ns(world["url"])
    before = _count(world["url"], "SELECT count(*) FROM lar.road_not_taken WHERE ns = %s", (ns,))
    response = world["client"].post(
        "/lar/v1/road/conversations",
        headers=_headers(world, ns),
        json={"decision_id": _decision(), "options": [ALT, "Leave for the other offer"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] is False
    assert response.json()["inferred"] is False
    assert _count(world["url"], "SELECT count(*) FROM lar.road_not_taken WHERE ns = %s", (ns,)) == before
    stranger = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json=_flag_body(_decision(), source="calendar", expr="date >= '2028-03-01'"),
    )
    assert stranger.status_code == 403


def test_trigger_fixtures_surface_reopen_cards(world):
    ns = _ns(world["url"])
    memory = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(
            _decision(),
            source="memory",
            expr=f"memory.fact('{FACT}') changes",
        ),
    )
    assert memory.status_code == 200, memory.text
    early = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"memory_facts": [FACT]},
    )
    assert early.status_code == 200, early.text
    assert early.json()["cards"] == []
    confirmed = world["client"].post(
        f"/lar/v1/road/triggers/{memory.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    assert confirmed.status_code == 200, confirmed.text
    quiet = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"memory_facts": ["unrelated.fact"]},
    )
    assert quiet.json()["cards"] == []
    surfaced = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"memory_facts": [FACT]},
    )
    assert surfaced.status_code == 200, surfaced.text
    cards = surfaced.json()["cards"]
    assert len(cards) == 1
    assert cards[0]["actions"] == ["Dismiss", "Snooze", "Reopen"]
    assert ALT in cards[0]["sentence"]
    assert WHY in cards[0]["sentence"]
    blob = _envelopes(world["url"])
    assert "lar.road.reopen_triggered" in blob
    assert ALT not in blob and WHY not in blob
    again = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"memory_facts": [FACT]},
    )
    assert again.json()["cards"] == []

    dated = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(_decision(), source="calendar", expr="date >= '2027-06-01'"),
    )
    assert dated.status_code == 200, dated.text
    world["client"].post(
        f"/lar/v1/road/triggers/{dated.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    waiting = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"now": "2027-05-01T00:00:00Z"},
    )
    assert all(card["entry_id"] != dated.json()["entry_id"] for card in waiting.json()["cards"])
    due = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"now": "2027-06-02T00:00:00Z"},
    )
    assert any(card["entry_id"] == dated.json()["entry_id"] for card in due.json()["cards"])

    watch_id = "w_tax_notice"
    watched = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(
            _decision(),
            source=f"watchlist:{watch_id}",
            expr="watchlist entry changed",
        ),
    )
    assert watched.status_code == 200, watched.text
    world["client"].post(
        f"/lar/v1/road/triggers/{watched.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    held = world["client"].post("/lar/v1/road/watches/check", headers=_headers(world, ns), json={})
    assert all(card["entry_id"] != watched.json()["entry_id"] for card in held.json()["cards"])
    fired = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"watchlist_ids": [watch_id]},
    )
    match = [card for card in fired.json()["cards"] if card["entry_id"] == watched.json()["entry_id"]]
    assert len(match) == 1
    assert match[0]["actions"] == ["Dismiss", "Snooze", "Reopen"]


def test_reopen_links_a_new_decision_and_reminder_shows_once(world):
    ns = _ns(world["url"])
    decision = _decision()
    flagged = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(decision, source="calendar", expr="date >= '2029-01-01'"),
    )
    assert flagged.status_code == 200, flagged.text
    entry_id = flagged.json()["entry_id"]
    world["client"].post(
        f"/lar/v1/road/triggers/{flagged.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    first = world["client"].post(
        "/lar/v1/road/reminders",
        headers=_headers(world, ns),
        json={"decision_id": decision},
    )
    assert first.status_code == 200, first.text
    assert first.json()["shown"] is True
    assert first.json()["trigger_fired"] is False
    assert first.json()["why_it_lost"] == WHY
    second = world["client"].post(
        "/lar/v1/road/reminders",
        headers=_headers(world, ns),
        json={"decision_id": decision},
    )
    assert second.json()["already_shown"] is True
    assert "why_it_lost" not in second.json()
    assert WHY not in second.text

    dated = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(_decision(), source="calendar", expr="date >= '2027-01-01'"),
    )
    world["client"].post(
        f"/lar/v1/road/triggers/{dated.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    card = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"now": "2027-02-01T00:00:00Z"},
    )
    opened = [item for item in card.json()["cards"] if item["entry_id"] == dated.json()["entry_id"]]
    assert opened
    reopened = world["client"].post(
        f"/lar/v1/road/entries/{dated.json()['entry_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "reopen"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["linked_entry_id"] == dated.json()["entry_id"]
    assert reopened.json()["decision_id"].startswith("d_")
    assert reopened.json()["decision_id"] != dated.json()["decision_id"]
    follow = world["client"].get(
        f"/lar/v1/road/entries/{dated.json()['entry_id']}",
        headers=_headers(world, ns),
    )
    assert follow.json()["successor_decision_id"] == reopened.json()["decision_id"]
    assert set(follow.json()["links"]) <= {"witness", "dissent", "simulation"}
    repeat = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"now": "2027-03-01T00:00:00Z"},
    )
    assert all(item["entry_id"] != dated.json()["entry_id"] for item in repeat.json()["cards"])
    assert entry_id


def test_snooze_hides_the_card_until_the_interval_passes(world):
    ns = _ns(world["url"])
    flagged = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(_decision(), source="calendar", expr="date >= '2027-06-01'"),
    )
    assert flagged.status_code == 200, flagged.text
    world["client"].post(
        f"/lar/v1/road/triggers/{flagged.json()['trigger_id']}/confirm",
        headers=_headers(world, ns),
    )
    due = world["client"].post(
        "/lar/v1/road/watches/check",
        headers=_headers(world, ns),
        json={"now": "2027-06-02T00:00:00Z"},
    )
    assert any(card["entry_id"] == flagged.json()["entry_id"] for card in due.json()["cards"])
    world["app"].state.road_clock = lambda: datetime(2027, 6, 2, tzinfo=timezone.utc)
    try:
        snoozed = world["client"].post(
            f"/lar/v1/road/entries/{flagged.json()['entry_id']}/decision",
            headers=_headers(world, ns),
            json={"decision": "snooze"},
        )
        assert snoozed.status_code == 200, snoozed.text
        assert snoozed.json()["decision"] == "snooze"
        hidden = world["client"].post(
            "/lar/v1/road/watches/check",
            headers=_headers(world, ns),
            json={"now": "2027-06-03T00:00:00Z"},
        )
        assert all(card["entry_id"] != flagged.json()["entry_id"] for card in hidden.json()["cards"])
        back = world["client"].post(
            "/lar/v1/road/watches/check",
            headers=_headers(world, ns),
            json={"now": "2027-06-10T00:00:00Z"},
        )
        assert any(card["entry_id"] == flagged.json()["entry_id"] for card in back.json()["cards"])
    finally:
        if hasattr(world["app"].state, "road_clock"):
            del world["app"].state.road_clock


def test_erase_deletes_key_row_and_fakes_and_keeps_the_tombstone(world):
    ns = _ns(world["url"])
    flagged = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, ns),
        json=_flag_body(_decision(), source="memory", expr=f"memory.fact('{FACT}') changes"),
    )
    assert flagged.status_code == 200, flagged.text
    entry_id = flagged.json()["entry_id"]
    with psycopg.connect(world["url"]) as conn:
        key_id = conn.execute(
            "SELECT key_id, object_key FROM lar.road_not_taken WHERE entry_id = %s",
            (entry_id,),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO lar.export_rows (ns, kind, row_id, body)
            VALUES (%s, 'road', %s, %s::jsonb)
            """,
            (ns, entry_id, json.dumps({"entry_id": entry_id, "alternative": ALT})),
        )
        conn.commit()
    assert key_id is not None
    stored_key, object_key = key_id
    world["objects"].put(object_key, b"version-2")
    assert len(world["objects"].list_versions(object_key)) == 2
    collection = f"lar_memory__{ns}"
    assert entry_id in world["index"].points[collection]
    denied = world["client"].post(
        f"/lar/v1/road/entries/{entry_id}/erase",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
    )
    assert denied.status_code == 403
    intruder = world["client"].post(
        f"/lar/v1/road/entries/{entry_id}/erase",
        headers=_headers(world, ns, sub="intruder"),
    )
    assert intruder.status_code == 403
    assert intruder.json()["detail"] == "NS_OWNER"
    erased = world["client"].post(
        f"/lar/v1/road/entries/{entry_id}/erase",
        headers=_headers(world, ns),
    )
    assert erased.status_code == 200, erased.text
    body = erased.json()
    assert body["status"] == "erased_by_owner"
    assert body["owner_copies_kept"] is True
    assert body["exports"] == [{"kind": "road", "row_id": entry_id}]
    assert ALT not in erased.text and WHY not in erased.text
    assert "7 days" in body["backup_note"]
    assert _count(world["url"], "SELECT count(*) FROM lar.road_not_taken WHERE entry_id = %s", (entry_id,)) == 0
    assert _count(world["url"], "SELECT count(*) FROM lar.shred_keys WHERE id = %s", (stored_key,)) == 0
    assert entry_id not in world["index"].points.get(collection, {})
    assert world["objects"].list_versions(object_key) == []
    kept = _count(
        world["url"],
        "SELECT count(*) FROM lar.export_rows WHERE ns = %s AND row_id = %s",
        (ns, entry_id),
    )
    assert kept == 1
    with psycopg.connect(world["url"]) as conn:
        export_body = conn.execute(
            "SELECT body::text FROM lar.export_rows WHERE ns = %s AND row_id = %s",
            (ns, entry_id),
        ).fetchone()[0]
        tomb = conn.execute(
            """
            SELECT envelope->'data'
            FROM lar.events
            WHERE ns = %s AND type = 'lar.road.erased'
            ORDER BY time DESC
            LIMIT 1
            """,
            (ns,),
        ).fetchone()[0]
    assert ALT in export_body
    if isinstance(tomb, str):
        tomb = json.loads(tomb)
    assert set(tomb) == {"entry_id", "erased_at", "by"}
    assert tomb["entry_id"] == entry_id
    assert tomb["by"] == "owner"
    assert ALT not in json.dumps(tomb)
    resolved = world["client"].get(f"/lar/v1/road/entries/{entry_id}", headers=_headers(world, ns))
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "erased_by_owner"
    assert "alternative" not in resolved.json()
    assert ALT not in _envelopes(world["url"])


def test_rls_hides_another_namespace(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    flagged = world["client"].post(
        "/lar/v1/road/flags",
        headers=_headers(world, left),
        json=_flag_body(_decision(), source="calendar", expr="date >= '2028-04-01'"),
    )
    assert flagged.status_code == 200, flagged.text
    hidden = world["client"].get(
        f"/lar/v1/road/entries/{flagged.json()['entry_id']}",
        headers=_headers(world, right),
    )
    assert hidden.status_code == 404
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            other = conn.execute("SELECT count(*) FROM lar.road_not_taken").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            own = conn.execute("SELECT count(*) FROM lar.road_not_taken").fetchone()[0]
    assert other == 0
    assert own == 1
