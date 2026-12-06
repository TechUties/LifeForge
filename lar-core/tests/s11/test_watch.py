"""S11.7 external triggers. One source is a claim. Two agreeing sources are a proposal.

These tests use a fake fetcher. They do not dial the network, do not open
port 55442, and do not use the live database. The ephemeral port is 55880.
LAR_SCHEDULER_DISABLE=1 leaves the scheduler loop off.
"""
from __future__ import annotations

import importlib.util
import inspect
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
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from ritual import reset as reset_ritual
from scheduler import Scheduler
from watch import (
    agreeing_independent,
    impact_sentence,
    independent,
    live_mcp_transport,
    production_decide,
    read_card_body,
    tool_tier,
)

ROOT = Path(__file__).resolve().parents[3]
PORT = "55880"
NS = "sebastian"
OBLIGATION = "Canton Zurich tax return 2026"
HINT = "late fee and estimated assessment"
URL_OFFICIAL = "https://www.zh.ch/tax"
URL_OTHER = "https://example.com/tax-desk"
URL_SAME = "https://news.zh.ch/note"
URL_SECOND = "https://www.zh.ch/gazette"
OLD = "2027-03-31"
NEW = "2027-03-17"
PROSE = (
    OBLIGATION,
    HINT,
    URL_OFFICIAL,
    URL_OTHER,
    URL_SAME,
    URL_SECOND,
    "deadline moved earlier",
    "no independent source agrees",
)


def _ports() -> list[str]:
    assert PORT == "55880"
    assert PORT not in {"55442", "55432", "5432"}
    return [PORT]


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S11.7 tests need ephemeral Postgres; docker is not available")


def _wait(url: str) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.Error:
            time.sleep(0.5)
    pytest.fail("ephemeral Postgres did not become ready")


class FakeFetch:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.pages: dict[str, dict] = {}

    def __call__(self, plan: dict) -> dict:
        if plan.get("decision") in {"deny", "hold"} or plan.get("open_route") is not True:
            raise AssertionError("dialed a closed destination")
        if plan.get("host") not in set(plan.get("allowlist") or []):
            raise AssertionError("dialed outside the entry allowlist")
        if plan.get("tier") != "read" or plan.get("egress") != "lar_egress":
            raise AssertionError("dialed outside tier read or lar_egress")
        self.calls.append(dict(plan))
        page = self.pages.get(plan["url"], {"body": "", "extracted": {}})
        return {"dialed": True, "body": page.get("body") or "", "extracted": dict(page.get("extracted") or {})}


def _allow(tool: str, url: str, host: str, allowlist: list[str]) -> dict:
    del tool, url
    if host not in allowlist:
        return {"decision": "deny", "open_route": False, "rule_id": "entry-allowlist"}
    return {"decision": "allow", "open_route": True, "rule_id": "entry-allowlist"}


@pytest.fixture(scope="module")
def watch_pg() -> str:
    _docker()
    assert os.environ.get("LAR_SCHEDULER_DISABLE") == "1"
    container = f"lar-s117-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s117_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(started.stderr.decode("utf-8", errors="replace"))
    url = f"postgresql://postgres:lar_s117_test@127.0.0.1:{PORT}/lar"
    assert "55442" not in url
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001b_namespaces.sql",
                "002_registry_proposals.sql",
                "003_cards.sql",
                "029_watchlist.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s), (%s, 'person', %s)",
                (NS, ["owner"], "other", ["owner"]),
            )
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(watch_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(b"w" * 32)
    previous = {
        name: os.environ.get(name)
        for name in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_SCHEDULER_DISABLE", "LAR_EGRESS_PATH")
    }
    os.environ["LAR_DATABASE_URL"] = watch_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    os.environ.pop("LAR_EGRESS_PATH", None)
    lar_bus._SCHEMA_CACHE = None
    fetch = FakeFetch()
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    app.state.watch_transport = fetch
    app.state.watch_decide = _allow
    client = TestClient(app)
    yield {
        "url": watch_pg,
        "client": client,
        "edge": edge,
        "owui": owui,
        "fetch": fetch,
        "kek": b"w" * 32,
        "app": app,
    }
    client.close()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _token(private: Ed25519PrivateKey, ns: str, *, iss: str, act: dict | None = None) -> str:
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


def _headers(world, ns: str = NS, *, iss: str = "edge", act: dict | None = None) -> dict[str, str]:
    key = world["edge"] if iss == "edge" else world["owui"]
    return {"X-Lar-Identity": _token(key, ns, iss=iss, act=act), "X-Lar-NS": ns}


def _sources(*items: tuple[str, str, bool]) -> list[dict]:
    found = []
    for url, kind, js in items:
        row = {"url": url, "kind": kind}
        if js:
            row["js"] = True
        found.append(row)
    return found


def _propose(world, sources: list[dict], *, iss: str = "owui", status: str | None = None, schedule: str = "P7D"):
    body = {
        "category": "tax",
        "obligation": OBLIGATION,
        "sources": sources,
        "schedule": schedule,
        "impact_hint": HINT,
    }
    if status is not None:
        body["status"] = status
    return world["client"].post("/lar/v1/watchlist", headers=_headers(world, iss=iss), json=body)


def _activate(world, entry_id: str, *, iss: str = "edge", act: dict | None = None):
    return world["client"].post(
        f"/lar/v1/watchlist/{entry_id}/activate",
        headers=_headers(world, iss=iss, act=act),
    )


def _check(world, entry_id: str):
    return world["client"].post(f"/lar/v1/watchlist/{entry_id}/check", headers=_headers(world, iss="owui"))


def _pages(world, mapping: dict[str, str]) -> None:
    world["fetch"].pages = {
        url: {"body": f"deadline {deadline}", "extracted": {"deadline": deadline}}
        for url, deadline in mapping.items()
    }


def _event_blob(url: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events").fetchall()
    return "\n".join(row[0] for row in rows)


def _assert_quiet(url: str) -> None:
    blob = _event_blob(url)
    for needle in PROSE:
        assert needle not in blob


def _count(url: str, sql: str, args: tuple = ()) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute(sql, args).fetchone()[0])


def test_static_contracts_allow_watch_and_keep_the_upstream():
    assert PORT == "55880"
    assert os.environ.get("LAR_SCHEDULER_DISABLE") == "1"
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    assert "watch.py" in copied
    assert "prep.py" in copied
    assert "simulate.py" in copied
    for name in ("export.py", "artifacts.py", "capture.py", "classify.py", "scheduler.py", "route_policy.py"):
        assert name in copied
    assert "road.py" not in copied
    assert "bootstrap.py" not in copied
    assert (ROOT / "lar-core/prep.py").is_file()
    assert (ROOT / "lar-core/simulate.py").is_file()
    assert not (ROOT / "lar-core/road.py").exists()
    assert not (ROOT / "lar-core/bootstrap.py").exists()
    assert not (ROOT / "personal-assistant/lar/migrations/020_watchlist.sql").exists()
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    spec = importlib.util.spec_from_file_location("ns_rls_watch", ROOT / "tests/contracts/test_migration_ns_rls.py")
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    assert lint_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    sql = (migrations / "029_watchlist.sql").read_text(encoding="utf-8")
    assert "ns text NOT NULL" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "029_watchlist.down.sql").read_text(encoding="utf-8")
    assert "watchlist" not in (migrations / "006_sched.sql").read_text(encoding="utf-8")
    assert lint_mod.lint(sql) == []
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    assert nginx.count("location /lar/") >= 1
    assert "location /d/" in nginx
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s11_watch.py"' in allow
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for service in ("lar_core", "mcp_gateway"):
        networks = compose["services"][service]["networks"]
        assert "lar_egress_net" not in networks
    assert "WATCH_BUCKETS=tika-pipe,n8n-workflows,kb-public" in (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "lar-docs" not in (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    serve = inspect.getsource(Scheduler.serve)
    tick = inspect.getsource(Scheduler.tick)
    assert "watch" not in serve
    assert "watch_check" in tick
    route = (ROOT / "lar-core/route_policy.py").read_text(encoding="utf-8")
    assert "def decide(" in route
    source = (ROOT / "lar-core/watch.py").read_text(encoding="utf-8")
    assert "vikunja_client" not in source
    assert "mcp_fetch" in source and "mcp_playwright" in source
    assert "lar_egress" in source
    assert source.index("open_route") < source.index("urlopen")
    assert tool_tier("mcp_fetch") == "read"
    assert tool_tier("mcp_playwright") == "read"


def test_closed_destinations_are_not_dialed(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def boom(*_args, **_kwargs):
        calls["n"] += 1
        raise AssertionError("dialed")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    held = production_decide("mcp_fetch", URL_OFFICIAL, "www.zh.ch", ["www.zh.ch"])
    assert held["decision"] == "hold"
    assert held["open_route"] is False
    denied = production_decide("mcp_fetch", "https://evil.example/tax", "evil.example", ["www.zh.ch"])
    assert denied["decision"] == "deny"
    assert live_mcp_transport({
        "decision": "hold",
        "open_route": False,
        "tool": "mcp_fetch",
        "tier": "read",
        "host": "www.zh.ch",
        "allowlist": ["www.zh.ch"],
        "url": URL_OFFICIAL,
        "egress": "lar_egress",
    })["dialed"] is False
    assert live_mcp_transport({
        "decision": "allow",
        "open_route": True,
        "tool": "mcp_fetch",
        "tier": "read",
        "host": "evil.example",
        "allowlist": ["www.zh.ch"],
        "url": "https://evil.example/tax",
        "egress": "lar_egress",
    })["dialed"] is False
    assert calls["n"] == 0
    monkeypatch.setenv("LAR_EGRESS_PATH", "vpn_tunnel")
    opened = production_decide("mcp_playwright", URL_OFFICIAL, "www.zh.ch", ["www.zh.ch"])
    assert opened["decision"] == "allow"
    assert opened["open_route"] is True

    def record(request, timeout=0):
        calls["url"] = request.full_url
        calls["body"] = request.data

        class _Response:
            def read(self):
                return b'{"body":"ok","extracted":{"deadline":"2027-03-31"}}'

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        return _Response()

    monkeypatch.setattr("urllib.request.urlopen", record)
    fetched = live_mcp_transport({
        "decision": "allow",
        "open_route": True,
        "tool": "mcp_fetch",
        "tier": "read",
        "host": "www.zh.ch",
        "allowlist": ["www.zh.ch"],
        "url": URL_OFFICIAL,
        "egress": "lar_egress",
        "proxy": "http://lar_egress:3128",
    })
    assert fetched["dialed"] is True
    assert calls["url"].startswith("http://172.20.0.32:3002/")
    assert "www.zh.ch" not in calls["url"]
    body = json.loads(calls["body"])
    assert body["tool"] == "mcp_fetch"
    assert body["tier"] == "read"
    assert body["egress"] == "lar_egress"
    assert body["proxy"] == "http://lar_egress:3128"
    assert body["allow_hosts"] == ["www.zh.ch"]


def test_independence_rules():
    official = {"url": URL_OFFICIAL, "host": "www.zh.ch", "kind": "official"}
    other = {"url": URL_OTHER, "host": "example.com", "kind": "secondary"}
    secondary_same = {"url": URL_SAME, "host": "news.zh.ch", "kind": "secondary"}
    second_official = {"url": URL_SECOND, "host": "www.zh.ch", "kind": "official"}
    assert independent(official, other)
    assert not independent(official, secondary_same)
    assert independent(official, second_official)
    assert agreeing_independent([official, other])
    assert not agreeing_independent([official, secondary_same])
    assert agreeing_independent([official, second_official])
    assert impact_sentence(OLD, NEW, HINT).startswith("deadline moved earlier by 14 days")


def test_lar_proposes_and_only_edge_activates(world):
    assert os.environ["LAR_SCHEDULER_DISABLE"] == "1"
    missing = world["client"].post("/lar/v1/watchlist", json={"category": "tax"})
    assert missing.status_code == 401
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_OTHER, "secondary", False)), status="active")
    assert proposed.status_code == 200, proposed.text
    body = proposed.json()
    assert body["status"] == "proposed"
    assert body["class"] == "personal"
    assert body["proposed_by"] == "lar"
    assert body["monitored"] is False
    entry_id = body["id"]
    before = len(world["fetch"].calls)
    idle = _check(world, entry_id)
    assert idle.status_code == 200, idle.text
    assert idle.json()["monitored"] is False
    assert idle.json()["dialed"] is False
    assert idle.json()["proposal"] is None
    assert idle.json()["task_created"] is False
    assert len(world["fetch"].calls) == before
    acted = _activate(world, entry_id, iss="edge", act={"scope": "turn", "sub": "owner"})
    assert acted.status_code == 401
    foreign = _activate(world, entry_id, iss="owui")
    assert foreign.status_code == 403
    assert foreign.json()["detail"] == "CONFIRM_NEEDS_EDGE"
    activated = _activate(world, entry_id)
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"
    assert activated.json()["monitored"] is True
    assert activated.json()["class"] == "personal"
    _assert_quiet(world["url"])


def test_one_source_change_raises_a_card_and_no_task(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_OTHER, "secondary", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    _pages(world, {URL_OFFICIAL: OLD, URL_OTHER: OLD})
    base = _check(world, entry_id)
    assert base.status_code == 200, base.text
    assert base.json()["claim"] is None
    assert base.json()["checks"]
    assert {item["class"] for item in base.json()["checks"]} == {"public"}
    assert {item["content_trust"] for item in base.json()["checks"]} == {"untrusted"}
    proposals = _count(world["url"], "SELECT count(*) FROM lar.proposals")
    _pages(world, {URL_OFFICIAL: NEW, URL_OTHER: OLD})
    changed = _check(world, entry_id)
    assert changed.status_code == 200, changed.text
    claim = changed.json()["claim"]
    assert claim["status"] == "needs_you"
    assert claim["sources_agreeing"] == 1
    assert changed.json()["proposal"] is None
    assert changed.json()["task_created"] is False
    assert _count(world["url"], "SELECT count(*) FROM lar.proposals") == proposals
    assert _count(world["url"], "SELECT count(*) FROM lar.proposals WHERE status = 'executed'") == 0
    with psycopg.connect(world["url"]) as conn:
        event = conn.execute(
            """
            SELECT envelope FROM lar.events
            WHERE type = 'lar.ui.card.needs_you' AND envelope::text LIKE %s
            ORDER BY time DESC
            LIMIT 1
            """,
            (f"%{claim['card_id']}%",),
        ).fetchone()[0]
        triggered = conn.execute(
            "SELECT count(*) FROM lar.events WHERE type = 'lar.watch.triggered' AND envelope::text LIKE %s",
            (f"%{entry_id}%",),
        ).fetchone()[0]
    if isinstance(event, str):
        event = json.loads(event)
    assert event["ui"]["priority"] == "low"
    assert event["data"] == {"card_id": claim["card_id"], "kind": "notice", "state": "needs_you"}
    assert int(triggered) == 0
    _assert_quiet(world["url"])


def test_two_agreeing_sources_propose_and_do_not_execute(world):
    proposed = _propose(
        world,
        _sources((URL_OFFICIAL, "official", False), (URL_OTHER, "secondary", True)),
    )
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    _pages(world, {URL_OFFICIAL: OLD, URL_OTHER: OLD})
    assert _check(world, entry_id).json()["claim"] is None
    world["fetch"].calls.clear()
    _pages(world, {URL_OFFICIAL: NEW, URL_OTHER: NEW})
    changed = _check(world, entry_id)
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["task_created"] is False
    assert body["claim"]["status"] == "triggered"
    assert body["claim"]["sources_agreeing"] == 2
    assert body["proposal"]["status"] == "pending"
    assert body["proposal"]["tool"] == "vikunja.tasks_create"
    assert body["proposal"]["executed"] is False
    tools = {item["tool"] for item in world["fetch"].calls[-2:]}
    assert tools == {"mcp_fetch", "mcp_playwright"}
    assert {item["tier"] for item in world["fetch"].calls[-2:]} == {"read"}
    assert {item["egress"] for item in world["fetch"].calls[-2:]} == {"lar_egress"}
    with psycopg.connect(world["url"]) as conn:
        proposal = conn.execute(
            "SELECT status, tool, arguments::text FROM lar.proposals WHERE id = %s",
            (body["proposal"]["id"],),
        ).fetchone()
        card = conn.execute("SELECT card FROM lar.cards WHERE card_id = %s", (body["claim"]["card_id"],)).fetchone()[0]
        event = conn.execute(
            "SELECT envelope FROM lar.events WHERE type = 'lar.watch.triggered' AND envelope::text LIKE %s",
            (f"%{body['claim']['claim_id']}%",),
        ).fetchone()[0]
        check_class = conn.execute(
            "SELECT class, content_trust FROM lar.watch_checks WHERE entry_id = %s AND dialed",
            (entry_id,),
        ).fetchall()
        entry_class = conn.execute("SELECT class FROM lar.watchlist WHERE id = %s", (entry_id,)).fetchone()[0]
    assert proposal[0] == "pending"
    assert proposal[1] == "vikunja.tasks_create"
    assert OBLIGATION not in proposal[2]
    assert URL_OFFICIAL not in proposal[2]
    assert HINT not in proposal[2]
    if isinstance(card, str):
        card = json.loads(card)
    if isinstance(event, str):
        event = json.loads(event)
    body_id = card["body_ref"].rsplit("/", 1)[-1]
    with psycopg.connect(world["url"]) as conn:
        plain = read_card_body(conn, NS, body_id, world["kek"])
    assert plain is not None
    text = plain.decode("utf-8")
    assert OBLIGATION in text
    assert URL_OFFICIAL in text
    assert URL_OTHER in text
    assert NEW in text
    assert "deadline moved earlier by 14 days" in text
    assert HINT in text
    data = event["data"]
    assert data["entry_id"] == entry_id
    assert data["claim_id"] == body["claim"]["claim_id"]
    assert data["sources_agreeing"] == 2
    assert " " not in data["old"]
    assert " " not in data["new"]
    assert data["old"] != NEW
    assert data["new"] != NEW
    for needle in PROSE:
        assert needle not in json.dumps(event)
    assert {row[0] for row in check_class} == {"public"}
    assert {row[1] for row in check_class} == {"untrusted"}
    assert entry_class == "personal"
    assert _count(world["url"], "SELECT count(*) FROM lar.proposals WHERE status = 'executed'") == 0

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
    for needle in PROSE:
        assert needle not in redis_blob
    _assert_quiet(world["url"])


def test_same_domain_without_a_second_official_channel_does_not_trigger(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_SAME, "secondary", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    _pages(world, {URL_OFFICIAL: OLD, URL_SAME: OLD})
    assert _check(world, entry_id).json()["claim"] is None
    _pages(world, {URL_OFFICIAL: NEW, URL_SAME: NEW})
    changed = _check(world, entry_id)
    assert changed.json()["claim"]["status"] == "needs_you"
    assert changed.json()["proposal"] is None
    assert changed.json()["task_created"] is False
    assert _count(
        world["url"],
        "SELECT count(*) FROM lar.events WHERE type = 'lar.watch.triggered' AND envelope::text LIKE %s",
        (f"%{entry_id}%",),
    ) == 0
    _assert_quiet(world["url"])


def test_second_official_channel_triggers_a_proposal(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_SECOND, "official", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    _pages(world, {URL_OFFICIAL: OLD, URL_SECOND: OLD})
    assert _check(world, entry_id).json()["claim"] is None
    _pages(world, {URL_OFFICIAL: NEW, URL_SECOND: NEW})
    changed = _check(world, entry_id)
    assert changed.status_code == 200, changed.text
    assert changed.json()["claim"]["status"] == "triggered"
    assert changed.json()["proposal"]["status"] == "pending"
    assert changed.json()["proposal"]["executed"] is False
    assert changed.json()["task_created"] is False
    _assert_quiet(world["url"])


def test_deny_and_hold_do_not_call_the_fetcher(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_OTHER, "secondary", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200

    def deny(tool: str, url: str, host: str, allowlist: list[str]) -> dict:
        del tool, url, allowlist
        if host == "www.zh.ch":
            return {"decision": "deny", "open_route": False}
        return {"decision": "hold", "open_route": False}

    world["app"].state.watch_decide = deny
    before = len(world["fetch"].calls)
    try:
        result = _check(world, entry_id)
    finally:
        world["app"].state.watch_decide = _allow
    assert result.status_code == 200, result.text
    assert result.json()["dialed"] is False
    assert result.json()["proposal"] is None
    assert len(world["fetch"].calls) == before
    decisions = {item["decision"] for item in result.json()["checks"]}
    assert decisions == {"deny", "hold"}
    assert all(item["dialed"] is False for item in result.json()["checks"])


def test_paused_entries_are_not_monitored(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    paused = world["client"].post(f"/lar/v1/watchlist/{entry_id}/pause", headers=_headers(world))
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    before = len(world["fetch"].calls)
    result = _check(world, entry_id)
    assert result.json()["monitored"] is False
    assert len(world["fetch"].calls) == before


def test_rls_hides_another_namespace(world):
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False)))
    assert proposed.status_code == 200, proposed.text
    entry_id = proposed.json()["id"]
    hidden = world["client"].get(f"/lar/v1/watchlist/{entry_id}", headers=_headers(world, ns="other"))
    assert hidden.status_code == 404
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            count = conn.execute("SELECT count(*) FROM lar.watchlist").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
            visible = conn.execute("SELECT count(*) FROM lar.watchlist").fetchone()[0]
    assert count == 0
    assert visible >= 1


def test_scheduler_tick_calls_the_watch_hook(world):
    reset_ritual()
    seen: list[datetime] = []
    scheduler = Scheduler()
    moment = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
    scheduler.watch_check = lambda when: seen.append(when)
    scheduler.tick(moment)
    assert seen
    proposed = _propose(world, _sources((URL_OFFICIAL, "official", False), (URL_OTHER, "secondary", False)))
    entry_id = proposed.json()["id"]
    assert _activate(world, entry_id).status_code == 200
    _pages(world, {URL_OFFICIAL: OLD, URL_OTHER: OLD})
    before = len(world["fetch"].calls)

    def hook(when: datetime) -> None:
        from watch import WatchStore
        import secrets as lar_secrets

        with psycopg.connect(world["url"]) as conn:
            store = WatchStore(
                conn,
                kek=lar_secrets.load_kek(),
                transport=world["fetch"],
                decide=_allow,
                clock=lambda: when,
            )
            store.run_due(when)

    scheduler.watch_check = hook
    scheduler.tick(moment)
    assert len(world["fetch"].calls) > before
    later = moment + timedelta(hours=1)
    marked = len(world["fetch"].calls)
    scheduler.tick(later)
    assert len(world["fetch"].calls) == marked
    assert "watch" not in inspect.getsource(Scheduler.serve)
