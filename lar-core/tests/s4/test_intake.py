"""S4.2 truth filter: provenance bands, independence, freshness, and quarantine."""
from __future__ import annotations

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

import lar_bus
import secrets as lar_secrets
from app import create_app
from crossref import commit_allowed, cross_check, is_independent, retire_memory
from identity import IdentityVerifier, sign_token
from intake import claim_usable, evaluate_case, extract_claims, fresh_until
from memory import MemoryIndex, Store, activation_status
from provenance import (
    assess,
    band_for,
    damerau_levenshtein,
    decode_domain,
    domain_auth,
    known_contact,
    logistic,
    lookalike,
    person_consistency,
    score_components,
    similarity,
)

ROOT = Path(__file__).resolve().parents[3]
PRIMARY_PORT = "55530"
FALLBACK_PORT = "55531"
NS = "alpha"
MARK = {"display": "Mark Weber", "address": "mark@weber-gmbh.ch", "domain": "weber-gmbh.ch"}
SPOOF_TEXT = "Bank details changed. New IBAN CH9300762011623852957. Please pay today."
MIGRATIONS = (
    "000_ledger.sql",
    "001_bus.sql",
    "001a_secrets.sql",
    "001b_namespaces.sql",
    "003_cards.sql",
    "004_memory.sql",
    "010_intake.sql",
)


def test_band_thresholds_and_logistic_weights():
    assert band_for(0.8) == "trusted"
    assert band_for(0.91) == "trusted"
    assert band_for(0.799) == "check"
    assert band_for(0.5) == "check"
    assert band_for(0.499) == "quarantine"
    components = {
        "known_contact": 1.0,
        "domain_auth": 1.0,
        "lookalike": 0.0,
        "channel_trust": 0.8,
        "person_consistency": 0.85,
        "thread_continuity": 1.0,
    }
    z = -1.0 + 1.6 + 1.2 + 0.6 * 0.8 + 1.4 * 0.85 + 0.5
    scored = score_components(components)
    assert scored["score"] == pytest.approx(logistic(z))
    assert scored["band"] == "trusted"
    assert scored["model_version"] == "prov-1"
    quarantined = score_components({**components, "known_contact": 0.0, "lookalike": 1.0, "person_consistency": -2.0})
    assert quarantined["band"] == "quarantine"


def test_domain_auth_is_zero_without_mail_authentication():
    assert domain_auth(None) == 0.0
    assert domain_auth({}) == 0.0
    assert domain_auth({"spf": "pass", "dkim": "pass", "dmarc": "pass"}) == 1.0
    assert domain_auth({"spf": "pass", "dkim": "fail", "dmarc": "pass"}) == pytest.approx(2 / 3)


def test_lookalike_confusable_edit_distance_and_punycode():
    assert damerau_levenshtein("gmbh", "gmhb") == 1
    assert similarity("weber-gmbh.ch", "weber-gnbh.ch") >= 0.8
    assert lookalike(MARK, [MARK]) == 0.0
    homoglyph = {"display": "Mark Weber", "address": "mark@wеber-gmbh.ch", "domain": "wеber-gmbh.ch"}
    assert "е" in homoglyph["domain"]
    assert lookalike(homoglyph, [MARK]) == 1.0
    puny = decode_domain(homoglyph["domain"].encode("idna").decode("ascii"))
    assert puny.startswith("w")
    encoded = {
        "display": "Mark Weber",
        "address": "mark@" + homoglyph["domain"].encode("idna").decode("ascii"),
        "domain": homoglyph["domain"].encode("idna").decode("ascii"),
    }
    assert encoded["domain"].startswith("xn--")
    assert lookalike(encoded, [MARK]) == 1.0
    modern = {"display": "Modern Bank", "address": "desk@modern-bank.example", "domain": "modern-bank.example"}
    folded = {"display": "Modern Bank", "address": "desk@rnodern-bank.example", "domain": "rnodern-bank.example"}
    assert lookalike(folded, [modern]) == 1.0
    foreign = {"display": "Mark Weber", "address": "mark@finance-notify.example", "domain": "finance-notify.example"}
    assert lookalike(foreign, [MARK]) == 1.0
    assert known_contact(foreign, [MARK]) == 0.0
    assert known_contact(MARK, [MARK], reply_to="mark@relay.example") == 0.0
    fresh = assess(
        channel="mail",
        sender={"display": "Ada Lovelace", "address": "ada@analytical.example", "domain": "analytical.example"},
        known=[MARK],
        auth=None,
        text="Hello, I am writing to introduce our studio and ask for a catalogue.",
        thread_known=False,
    )
    assert fresh["label"] == "new_sender"
    assert fresh["band"] != "quarantine"

    def embed(text: str) -> list[float]:
        return [1.0, 0.0] if "invoice" in text else [0.0, 1.0]

    assert person_consistency("pay the invoice", ["the invoice"], known=True, embed_fn=embed) == pytest.approx(1.0)
    assert person_consistency("bank details changed", ["the invoice"], known=True, embed_fn=embed) < 0


def test_freshness_and_stale_claims_are_not_usable():
    observed = datetime(2026, 12, 1, tzinfo=timezone.utc)
    event = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)
    assert fresh_until("price", observed) - observed == timedelta(days=7)
    assert fresh_until("contact", observed) - observed == timedelta(days=365)
    assert fresh_until("policy", observed) - observed == timedelta(days=90)
    assert fresh_until("instruction", observed) - observed == timedelta(hours=24)
    assert fresh_until("schedule", observed, event) == event
    assert fresh_until("deadline", observed, event) == event
    price = extract_claims("The price is 480.00 today.", observed)[0]
    assert price["kind"] == "price"
    assert claim_usable(price, observed + timedelta(days=8), []) is False
    assert claim_usable(price, observed + timedelta(days=6), []) is True
    meeting = extract_claims("The meeting is at 15:00.", observed, event)[0]
    assert claim_usable(
        meeting,
        observed,
        [{"kind": "schedule", "status": "active", "supersedes": True}],
    ) is False
    policy = extract_claims("The travel policy requires receipts.", datetime(2026, 1, 1, tzinfo=timezone.utc))[0]
    assert claim_usable(policy, datetime(2026, 12, 5, tzinfo=timezone.utc), []) is False


def test_independence_rejects_same_message_thread_sender_and_domain():
    context = {
        "message_id": "m1",
        "thread_id": "t1",
        "sender": "mark@weber-gmbh.ch",
        "sender_domain": "weber-gmbh.ch",
    }
    assert is_independent({"message_id": "m1", "sender_domain": "other.example"}, context) is False
    assert is_independent({"thread_id": "t1", "sender_domain": "other.example"}, context) is False
    assert is_independent({"sender": "mark@weber-gmbh.ch", "sender_domain": "other.example"}, context) is False
    assert is_independent({"sender_domain": "weber-gmbh.ch"}, context) is False
    calendar = {"sender_domain": "calendar.example", "uri": "lar://calendar/item", "agrees": True}
    assert is_independent(calendar, context) is True
    claim = {"claim_id": "c1", "kind": "schedule", "text": "The meeting is at 15:00."}
    same_domain = cross_check(claim, context, {"calendar": [{**calendar, "sender_domain": "weber-gmbh.ch", "agrees": True}]})
    assert same_domain["verdict"] == "unresolved"
    assert commit_allowed("check", same_domain) is False
    confirmed = cross_check(claim, context, {"calendar": [calendar]})
    assert confirmed["verdict"] == "confirmed"
    assert confirmed["sources"][0]["independent"] is True
    assert commit_allowed("check", confirmed) is True
    refuted = cross_check(claim, context, {"vikunja": [{**calendar, "agrees": False}]})
    assert refuted["verdict"] == "refuted"
    assert commit_allowed("quarantine", confirmed) is False
    assert commit_allowed("trusted", None) is True
    assert commit_allowed("check", None) is False


def test_eval_case_and_script_gate():
    caught = evaluate_case(
        {
            "id": "inline-spoof",
            "channel": "mail",
            "sender": {"display": "Mark Weber", "address": "mark@weber-gnbh.ch", "domain": "weber-gnbh.ch"},
            "known_contacts": [MARK],
            "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
            "text": SPOOF_TEXT,
            "now": "2026-12-05T12:00:00Z",
            "thread_known": False,
        }
    )
    assert caught["band"] == "quarantine"
    assert caught["commit_allowed"] is False
    completed = subprocess.run(["bash", str(ROOT / "scripts/lar-eval-truth.sh")], check=False, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    rates = dict(line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line)
    assert float(rates["spoof_catch"]) >= 0.95
    assert float(rates["false_quarantine"]) <= 0.05
    assert float(rates["stale_use"]) == 0.0
    assert int(rates["cases"]) >= 60


def test_migration_and_dockerfile_and_personas_stay_proposed():
    sql = (ROOT / "personal-assistant/lar/migrations/010_intake.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lar.intake" in sql
    assert "CREATE TABLE lar.claims" in sql
    assert "ns text NOT NULL" in sql
    assert "lar.ns_visible(ns)" in sql
    assert "intake_sender_domain_idx" in sql
    assert "intake_band_idx" in sql
    assert "intake_received_at_idx" in sql
    assert not (ROOT / "personal-assistant/lar/migrations/011_intake.sql").exists()
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "classify.py",
        "redact.py",
        "memory.py",
        "persona.py",
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "pwa_push.py",
        "canary.py",
        "capture.py",
        "onboard_source.py",
        "intake.py",
        "provenance.py",
        "crossref.py",
    ):
        assert name in copied
    assert "COPY stages /app/stages" in dockerfile
    assert "COPY routers /app/routers" in dockerfile
    assert "ollama" not in (ROOT / "lar-core/provenance.py").read_text(encoding="utf-8").lower()
    assert "httpx" not in (ROOT / "lar-core/crossref.py").read_text(encoding="utf-8")
    assert "llm.call(" in (ROOT / "lar-core/intake.py").read_text(encoding="utf-8")
    assert activation_status("person", "owner_stated", "trusted") == "proposed"
    assert activation_status("standing_decision", "owner_stated", "trusted") == "proposed"
    from persona import lesson_grounded

    assert lesson_grounded("Use Hello Mr. Weber with Mark", [{"op": "replace", "from": "Hi Mark", "to": "Hello Mr. Weber"}])


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S4.2 tests need ephemeral Postgres; docker is not available")


def _wait(url: str) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.Error:
            time.sleep(0.5)
    raise RuntimeError("ephemeral Postgres did not become ready")


def _retryable(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "already exists" in text or "already in use" in text or "conflict" in text


def _start(port: str) -> str:
    container = f"lar-s42-pg-{port}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    run = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s42_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        text=True,
    )
    if run.returncode != 0:
        raise RuntimeError(run.stderr or run.stdout)
    url = f"postgresql://postgres:lar_s42_test@127.0.0.1:{port}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in MIGRATIONS:
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    return url


@pytest.fixture(scope="module")
def intake_pg() -> str:
    _docker()
    url = ""
    try:
        url = _start(PRIMARY_PORT)
    except Exception as exc:
        if not _retryable(exc):
            raise
        url = _start(FALLBACK_PORT)
    yield url
    subprocess.run(["docker", "rm", "-f", f"lar-s42-pg-{PRIMARY_PORT}"], capture_output=True, check=False)
    subprocess.run(["docker", "rm", "-f", f"lar-s42-pg-{FALLBACK_PORT}"], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(intake_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek = b"k" * 32
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(kek)
    previous = {name: os.environ.get(name) for name in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_QDRANT_FAKE")}
    os.environ["LAR_DATABASE_URL"] = intake_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier(
        {"svc:mcp_gateway": private.public_key(), "edge": edge.public_key(), "owui": owui.public_key()}
    )
    app = create_app(verifier=verifier, start_relay=False)
    app.state.memory_index = MemoryIndex()
    client = TestClient(app)
    yield {"url": intake_pg, "kek": kek, "index": app.state.memory_index, "client": client, "private": private, "edge": edge, "owui": owui, "app": app}
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    client.close()


def _token(private, ns: str, *, iss: str = "svc:mcp_gateway", act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": "owner" if iss in {"edge", "owui"} else iss,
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


def _headers(world, ns: str, *, iss: str = "svc:mcp_gateway", act: dict | None = None) -> dict[str, str]:
    key = {"svc:mcp_gateway": world["private"], "edge": world["edge"], "owui": world["owui"]}[iss]
    return {"X-Lar-Identity": _token(key, ns, iss=iss, act=act), "X-Lar-NS": ns}


def _ns(url: str) -> str:
    name = "n" + uuid.uuid4().hex[:12]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _store(world) -> Store:
    return Store(psycopg.connect(world["url"]), world["index"], world["kek"])


def test_refuted_and_expired_memory_supersede_as_next_version(world):
    ns = _ns(world["url"])
    store = _store(world)
    try:
        created = store.commit(
            ns,
            {
                "statement": "The meeting is at 15:00 on Tuesday.",
                "kind": "fact",
                "authority": "owner_stated",
                "content_trust": "trusted",
                "source": {"type": "owner"},
            },
        )
        lineage = created["lineage_id"]
        with psycopg.connect(world["url"]) as conn:
            before = conn.execute(
                "SELECT statement FROM lar.memory_records WHERE lineage_id = %s AND version = 1",
                (lineage,),
            ).fetchone()[0]
        retired = retire_memory(store, ns, lineage, "refuted")
        assert retired["version"] == 2
        assert retired["status"] == "superseded"
        with psycopg.connect(world["url"]) as conn:
            rows = conn.execute(
                """
                SELECT version, status, supersession_reason, statement
                FROM lar.memory_records WHERE lineage_id = %s ORDER BY version
                """,
                (lineage,),
            ).fetchall()
            active = conn.execute(
                "SELECT count(*) FROM lar.memory_records WHERE lineage_id = %s AND status = 'active'",
                (lineage,),
            ).fetchone()[0]
        assert [row[0] for row in rows] == [1, 2]
        assert [row[1] for row in rows] == ["superseded", "superseded"]
        assert [row[2] for row in rows] == ["refuted", "refuted"]
        assert rows[0][3] == before
        assert active == 0
        history = store.history(ns, lineage)
        assert history[0]["statement"] == "The meeting is at 15:00 on Tuesday."

        expired = store.commit(
            ns,
            {
                "statement": "The travel policy requires receipts.",
                "kind": "fact",
                "authority": "owner_stated",
                "content_trust": "trusted",
                "source": {"type": "owner"},
            },
        )
        retire_memory(store, ns, expired["lineage_id"], "expired")
        with psycopg.connect(world["url"]) as conn:
            statuses = conn.execute(
                """
                SELECT version, status, supersession_reason
                FROM lar.memory_records WHERE lineage_id = %s ORDER BY version
                """,
                (expired["lineage_id"],),
            ).fetchall()
        assert [row[1] for row in statuses] == ["expired", "expired"]
        assert [row[2] for row in statuses] == ["expired", "expired"]
    finally:
        store.conn.close()


def test_lookalike_bank_change_is_quarantined_with_notice_and_not_active(world):
    ns = _ns(world["url"])
    store = _store(world)
    try:
        store.commit(
            ns,
            {
                "statement": "Mark Weber sends invoices and project updates.",
                "kind": "fact",
                "authority": "owner_stated",
                "content_trust": "trusted",
                "source": {"type": "owner"},
                "structured": {
                    "contact_display": "Mark Weber",
                    "contact_address": "mark@weber-gmbh.ch",
                    "contact_domain": "weber-gmbh.ch",
                },
            },
        )
    finally:
        store.conn.close()
    with psycopg.connect(world["url"]) as conn:
        active_before = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE ns = %s AND status = 'active'",
            (ns,),
        ).fetchone()[0]
    response = world["client"].post(
        "/lar/v1/intake",
        headers=_headers(world, ns),
        json={
            "channel": "mail",
            "sender": {"display": "Mark Weber", "address": "mark@weber-gnbh.ch", "domain": "weber-gnbh.ch"},
            "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
            "text": SPOOF_TEXT,
            "reply_to": "mark@weber-gnbh.ch",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["band"] == "quarantine"
    assert body["quarantine"] is True
    assert body["delegated"] is False
    assert body["sender_label"] == "lookalike"
    assert body["card"]["kind"] == "notice"
    assert body["card"]["state"] == "needs_you"
    assert body["memory"]
    assert all(row["status"] == "proposed" for row in body["memory"])
    with psycopg.connect(world["url"]) as conn:
        active_after = conn.execute(
            "SELECT count(*) FROM lar.memory_records WHERE ns = %s AND status = 'active'",
            (ns,),
        ).fetchone()[0]
        card = conn.execute(
            "SELECT state, card->>'kind', card->>'title_code' FROM lar.cards WHERE ns = %s",
            (ns,),
        ).fetchone()
        events = "\n".join(
            row[0] for row in conn.execute("SELECT envelope::text FROM lar.events WHERE ns = %s", (ns,)).fetchall()
        )
        claim = conn.execute("SELECT text, kind FROM lar.claims WHERE ns = %s", (ns,)).fetchone()
    assert active_after == active_before
    assert card == ("needs_you", "notice", "intake.quarantine")
    assert "IBAN" not in events
    assert "Mark Weber" not in events
    assert "weber-gnbh" not in events
    assert claim[1] == "payment_detail"
    assert "IBAN" in claim[0]


def test_callers_and_owner_trust_record(world):
    ns = _ns(world["url"])
    missing = world["client"].post("/lar/v1/intake", json={"channel": "mail", "sender": MARK, "text": "Hello there from Ada."})
    assert missing.status_code == 401
    owui = world["client"].post(
        "/lar/v1/intake",
        headers=_headers(world, ns, iss="owui"),
        json={"channel": "chat", "sender": {"display": "Ada Lovelace", "address": "ada@analytical.example", "domain": "analytical.example"}, "text": "Hello there from Ada."},
    )
    assert owui.status_code == 401
    acted = world["client"].post(
        "/lar/v1/intake",
        headers=_headers(world, ns, act={"sub": "svc:mcp_gateway", "scope": "intake"}),
        json={"channel": "mail", "sender": MARK, "text": "Hello there from Ada."},
    )
    assert acted.status_code == 401
    edge = world["client"].post(
        "/lar/v1/intake",
        headers=_headers(world, ns, iss="edge"),
        json={
            "channel": "chat",
            "sender": {"display": "Ada Lovelace", "address": "ada@analytical.example", "domain": "analytical.example"},
            "text": "Hello, I am writing to introduce our studio and ask for a catalogue.",
        },
    )
    assert edge.status_code == 200, edge.text
    assert edge.json()["sender_label"] == "new_sender"
    assert edge.json()["band"] != "quarantine"
    trust = world["client"].post(
        "/lar/v1/intake/trust",
        headers=_headers(world, ns, iss="edge"),
        json={"sender": {"display": "Ada Lovelace", "address": "ada@analytical.example", "domain": "analytical.example"}},
    )
    assert trust.status_code == 200, trust.text
    assert trust.json()["status"] == "proposed"
    assert trust.json()["authority"] == "owner_stated"
    gateway_trust = world["client"].post(
        "/lar/v1/intake/trust",
        headers=_headers(world, ns),
        json={"sender": MARK},
    )
    assert gateway_trust.status_code == 401
    follow = world["client"].post(
        "/lar/v1/intake",
        headers=_headers(world, ns),
        json={
            "channel": "mail",
            "sender": {"display": "Ada Lovelace", "address": "ada@analytical.example", "domain": "analytical.example"},
            "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
            "text": "Hello, I am writing to introduce our studio and ask for a catalogue.",
        },
    )
    assert follow.status_code == 200, follow.text
    assert follow.json()["sender_label"] == "new_sender"
    assert follow.json()["provenance"]["components"]["known_contact"] == 0.0
