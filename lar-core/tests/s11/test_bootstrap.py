"""S11.8 cold-start bootstrapping.

Interview answers stay on the memory row. An outward draft is blocked until
the owner confirms the review card with a direct iss=edge token. These tests
use port 55900. They do not open 55442 and they do not use the live database.
LAR_SCHEDULER_DISABLE=1 leaves the scheduler loop off.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import lar_bus
from app import create_app
from bootstrap import evaluate_policy
from identity import IdentityVerifier, sign_token

ROOT = Path(__file__).resolve().parents[3]
PORT = "55900"
NS = "sebastian"
NAME = "Ada Lovelace"
ZONE = "Europe/Zurich"
WORK = "research"
MATTERS = "ship the paper"
NEVER = "send mail in my voice"
PERSON = "Riley Quinn"
ADDRESS = "riley@house.test"
LABEL = "mailbox"
PHRASES = (NAME, ZONE, WORK, MATTERS, NEVER, PERSON, ADDRESS, LABEL, "quiet hours")
STEPS = (
    "preflight",
    "identity",
    "models",
    "tailnet",
    "connectors",
    "budgets",
    "character",
    "first_value",
)


def _ports() -> list[str]:
    assert PORT == "55900"
    assert PORT not in {"55442", "55432", "5432"}
    return [PORT]


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S11.8 tests need ephemeral Postgres; docker is not available")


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
def bootstrap_pg() -> str:
    _docker()
    assert os.environ.get("LAR_SCHEDULER_DISABLE") == "1"
    container = f"lar-s118-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    started = subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s118_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        capture_output=True,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(started.stderr.decode("utf-8", errors="replace"))
    url = f"postgresql://postgres:lar_s118_test@127.0.0.1:{PORT}/lar"
    assert "55442" not in url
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
                "005_identity_graph.sql",
                "016_classification.sql",
                "017_sources.sql",
                "030_bootstrap.sql",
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
def world(bootstrap_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(b"b" * 32)
    previous = {
        name: os.environ.get(name)
        for name in ("LAR_DATABASE_URL", "LAR_SECRETS_KEK_FILE", "LAR_REPO_ROOT", "LAR_SCHEDULER_DISABLE", "LAR_QDRANT_FAKE")
    }
    os.environ["LAR_DATABASE_URL"] = bootstrap_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    os.environ["LAR_QDRANT_FAKE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": bootstrap_pg, "client": client, "edge": edge, "owui": owui}
    client.close()
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    lar_bus._SCHEMA_CACHE = None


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


def _interview(skipped: set[str] | None = None) -> dict:
    skipped = skipped or set()
    body = {
        "you": {
            "name_forms": [NAME],
            "languages": ["en"],
            "work": WORK,
            "timezone": ZONE,
        },
        "rhythm": {
            "wake": "07:00",
            "sleep": "23:30",
            "focus_start": "09:00",
            "focus_end": "12:00",
        },
        "people": {"skip": True},
        "priorities": {"matters": MATTERS, "never": NEVER},
        "sources": {"accounts": [{"template": "imap", "label": LABEL}]},
    }
    for name in skipped:
        body[name] = {"skip": True}
    return body


def _reinterview() -> dict:
    return {
        "you": {"skip": True},
        "rhythm": {
            "wake": "08:00",
            "sleep": "22:00",
            "focus_start": "14:00",
            "focus_end": "16:00",
        },
        "people": {"people": [{"name": PERSON, "relation": "friend", "address": ADDRESS}]},
        "priorities": {"skip": True},
        "sources": {"accounts": [{"template": "rss_atom", "label": "feed"}]},
    }


def _event_blob(url: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events").fetchall()
    return "\n".join(row[0] for row in rows)


def _one(url: str, sql: str, args: tuple = ()):
    with psycopg.connect(url) as conn:
        return conn.execute(sql, args).fetchone()


def test_static_contracts_allow_bootstrap_and_keep_the_gate():
    assert PORT == "55900"
    assert os.environ.get("LAR_SCHEDULER_DISABLE") == "1"
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in ("bootstrap.py", "attention.py", "watch.py", "scheduler.py", "route_policy.py", "road.py"):
        assert name in copied
    assert (ROOT / "lar-core/bootstrap.py").is_file()
    assert (ROOT / "lar-core/road.py").is_file()
    source = (ROOT / "lar-core/bootstrap.py").read_text(encoding="utf-8")
    router = (ROOT / "lar-core/routers/s11_bootstrap.py").read_text(encoding="utf-8")
    assert "redis" not in source.lower()
    assert "VALUES.md" not in source
    for path in ("scheduler.py", "route_policy.py", "ritual.py"):
        assert "bootstrap" not in (ROOT / "lar-core" / path).read_text(encoding="utf-8")
    routes = [line.split('"')[1] for line in router.splitlines() if line.strip().startswith("@router.")]
    assert routes
    assert all(path.startswith("/lar/v1/bootstrap/") or path == "/lar/v1/bootstrap" for path in routes)
    assert not any(path.endswith("/confirm") for path in routes)
    mig = ROOT / "personal-assistant/lar/migrations"
    assert sorted(path.name for path in mig.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    assert sorted(path.name for path in mig.glob("029*")) == [
        "029_watchlist.down.sql",
        "029_watchlist.manifest.yaml",
        "029_watchlist.sql",
    ]
    assert (mig / "030_bootstrap.sql").is_file()
    assert (mig / "030_bootstrap.down.sql").is_file()
    assert (mig / "030_bootstrap.manifest.yaml").is_file()
    import sys

    sys.path.insert(0, str(ROOT / "tests/contracts"))
    from test_migration_ns_rls import lint

    assert lint((mig / "030_bootstrap.sql").read_text(encoding="utf-8")) == []
    assert lint((mig / "031_road.sql").read_text(encoding="utf-8")) == []
    text = (ROOT / "lifeforge.sh").read_text(encoding="utf-8")
    region = text.split("# >>> lar:S7", 1)[1].split("# <<< lar:S7", 1)[0]
    assert "bootstrap.py" not in region
    assert "lar_onboard_model_hook" in region
    assert "/lar/v1/bootstrap/wizard" in region
    for step in STEPS:
        assert f"lar_onboard_{step}()" in text
    doc = yaml.safe_load((ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8"))
    ids = [rule["id"] for rule in doc["rules"]]
    assert ids[:7] == [
        "values-file-immutable",
        "authorship-boundary",
        "declared-lane",
        "delivery-share-external",
        "standing-delegation",
        "delegation-outside",
        "tainted-run-commits",
    ]
    assert ids[7] == "bootstrap-unconfirmed-no-outward"
    assert ids.index("bootstrap-unconfirmed-no-outward") < ids.index("drafts-and-proposals")
    rule = doc["rules"][7]
    assert rule["match"] == {"bootstrap_record": "unconfirmed", "outward_use": True}
    assert rule["decision"] == "deny"
    assert rule["failure_class"] == "POLICY_DENIED"
    assert "hard" not in rule
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    ordinary = evaluate_policy({
        "side_effect": "commit",
        "tainted": False,
        "external": False,
        "reversible": True,
        "is_ns_owner": True,
        "autonomy_level": 1,
        "actor_kind": "lar",
    })
    assert ordinary["rule_id"] == "internal-reversible-owner"
    assert ordinary["decision"] == "allow"
    missing = evaluate_policy({"side_effect": "draft"})
    assert missing["rule_id"] == "drafts-and-proposals"
    half = evaluate_policy({"side_effect": "draft", "bootstrap_record": "unconfirmed"})
    assert half["rule_id"] == "drafts-and-proposals"
    blocked = evaluate_policy({
        "side_effect": "draft",
        "bootstrap_record": "unconfirmed",
        "outward_use": True,
    })
    assert blocked["rule_id"] == "bootstrap-unconfirmed-no-outward"
    assert blocked["decision"] == "deny"
    assert blocked["failure_class"] == "POLICY_DENIED"


def test_interview_review_rollback_and_outward_gate(world):
    client = world["client"]
    url = world["url"]

    def headers(ns: str = NS, *, iss: str = "edge", act: dict | None = None) -> dict[str, str]:
        return _headers(world, ns, iss=iss, act=act)

    first = client.post("/lar/v1/bootstrap/interview", headers=headers(), json=_interview())
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["version"] == 1
    assert body["lineage_id"] == "bootstrap:sebastian"
    assert body["status"] == "proposed"
    assert body["outward_use"] is False
    assert "people" in body["skipped"]
    review = client.get("/lar/v1/bootstrap/review", headers=headers())
    assert review.status_code == 200, review.text
    page = review.json()["page"]
    assert page["title"] == "here is what I think I know"
    assert NAME in page["sections"]["you"]["name_forms"]
    assert ZONE == page["sections"]["you"]["timezone"]
    current = client.get("/lar/v1/bootstrap", headers=headers())
    assert current.status_code == 200
    assert current.json()["sections"]["you"]["name_forms"] == [NAME]
    assert current.json()["statement"] == "bootstrap"
    assert current.json()["memory_status"] == "proposed"
    blob = _event_blob(url)
    for phrase in PHRASES:
        assert phrase not in blob
    with psycopg.connect(url) as conn:
        types = [
            row[0]
            for row in conn.execute(
                "SELECT envelope->>'type' FROM lar.events WHERE envelope->>'type' LIKE 'lar.bootstrap.%'"
            ).fetchall()
        ]
    assert "lar.bootstrap.section" in types
    assert "lar.bootstrap.review" in types
    outward = client.post("/lar/v1/bootstrap/draft", headers=headers(), json={"outward_use": True})
    assert outward.status_code == 403, outward.text
    denied = outward.json()["detail"]
    assert denied["rule_id"] == "bootstrap-unconfirmed-no-outward"
    assert denied["decision"] == "deny"
    assert denied["sent"] is False
    assert denied["blocked"] is True
    internal = client.post("/lar/v1/bootstrap/draft", headers=headers(), json={"outward_use": False})
    assert internal.status_code == 200, internal.text
    suggestion = internal.json()
    assert suggestion["decision"] == "allow"
    assert suggestion["sent"] is False
    assert suggestion["audience"] == "owner"
    assert suggestion["suggestion"] == "quiet hours 23:30-07:00"
    omitted = client.post("/lar/v1/bootstrap/draft", headers=headers(), json={})
    assert omitted.status_code == 200, omitted.text
    assert omitted.json()["rule_id"] == "drafts-and-proposals"
    act = {
        "scope": "lar.confirm",
        "sub": "owner",
        "origin_jti": uuid.uuid4().hex,
        "exp": int(time.time()) + 30,
    }
    refused = client.post("/lar/v1/bootstrap/review", headers=headers(act=act))
    assert refused.status_code == 401
    foreign = client.post("/lar/v1/bootstrap/review", headers=headers(iss="owui"))
    assert foreign.status_code == 403
    assert foreign.json()["detail"] == "CONFIRM_NEEDS_EDGE"
    second = client.post("/lar/v1/bootstrap/interview", headers=headers(), json=_reinterview())
    assert second.status_code == 200, second.text
    later = second.json()
    assert later["version"] == 2
    assert later["lineage_id"] == "bootstrap:sebastian"
    assert later["status"] == "proposed"
    assert later["outward_use"] is False
    created = {item["kind"]: item for item in later["created"]}
    assert "edge" in created
    assert "source" in created
    still = client.post("/lar/v1/bootstrap/draft", headers=headers(), json={"outward_use": True})
    assert still.status_code == 403
    assert still.json()["detail"]["rule_id"] == "bootstrap-unconfirmed-no-outward"
    prior = _one(url, "SELECT settings->'rhythm_prior' FROM lar.namespaces WHERE ns = %s", (NS,))
    assert prior[0][9] == pytest.approx(0.4)
    rolled = client.post("/lar/v1/bootstrap/rollback", headers=headers(), json={"version": 1})
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["retracted_count"] >= 4
    assert rolled.json()["status"] == "retracted"
    for item in later["created"]:
        if item["kind"] != "memory":
            continue
        row = _one(url, "SELECT status FROM lar.memory_records WHERE id = %s", (item["id"],))
        assert row[0] == "retracted"
    for item in body["created"]:
        if item["kind"] != "memory":
            continue
        row = _one(url, "SELECT status FROM lar.memory_records WHERE id = %s", (item["id"],))
        assert row[0] == "proposed"
    edge = _one(url, "SELECT status FROM lar.relationship_edges WHERE id = %s", (created["edge"]["id"],))
    assert edge[0] == "retracted"
    source = _one(url, "SELECT state FROM lar.source_onboarding WHERE id = %s", (created["source"]["id"],))
    assert source[0] == "ABANDONED"
    v1_source = _one(
        url,
        "SELECT state FROM lar.source_onboarding WHERE ns = %s AND template = 'imap'",
        (NS,),
    )
    assert v1_source[0] == "IDENTIFIED"
    v1_memory = _one(
        url,
        "SELECT status, statement IS NOT NULL FROM lar.memory_records WHERE lineage_id = %s AND version = 1",
        ("bootstrap:sebastian",),
    )
    assert v1_memory[0] == "superseded"
    v2_memory = _one(
        url,
        "SELECT status FROM lar.memory_records WHERE lineage_id = %s AND version = 2",
        ("bootstrap:sebastian",),
    )
    assert v2_memory[0] == "retracted"
    restored = client.get("/lar/v1/bootstrap", headers=headers())
    assert restored.status_code == 200
    assert restored.json()["version"] == 1
    assert restored.json()["status"] == "proposed"
    assert restored.json()["outward_use"] is False
    assert restored.json()["sections"]["you"]["name_forms"] == [NAME]
    assert restored.json()["statement"] == "bootstrap"
    again = client.get("/lar/v1/bootstrap/review", headers=headers())
    assert NAME in again.json()["page"]["sections"]["you"]["name_forms"]
    prior = _one(url, "SELECT settings->'rhythm_prior' FROM lar.namespaces WHERE ns = %s", (NS,))
    assert prior[0][9] == pytest.approx(0.8)
    confirmed = client.post("/lar/v1/bootstrap/review", headers=headers())
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["outward_use"] is True
    after = client.get("/lar/v1/bootstrap", headers=headers())
    assert after.json()["status"] == "confirmed"
    assert after.json()["outward_use"] is True
    assert after.json()["memory_status"] == "superseded"
    allowed = client.post("/lar/v1/bootstrap/draft", headers=headers(), json={"outward_use": True})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["decision"] == "allow"
    assert allowed.json()["sent"] is False
    assert allowed.json()["blocked"] is False
    blob = _event_blob(url)
    for phrase in PHRASES:
        assert phrase not in blob
    with psycopg.connect(url) as conn:
        conn.execute("SET ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', 'other', false)")
        hidden = conn.execute("SELECT count(*) FROM lar.bootstrap_runs").fetchone()[0]
        conn.execute("SELECT set_config('lar.ns', %s, false)", (NS,))
        visible = conn.execute("SELECT count(*) FROM lar.bootstrap_runs").fetchone()[0]
    assert hidden == 0
    assert visible == 2
    hook = client.post("/lar/v1/bootstrap/wizard", headers=headers())
    assert hook.status_code == 200, hook.text
    assert hook.json()["hook"] == "wizard"
    assert hook.json()["outward_use"] is False
    blob = _event_blob(url)
    for phrase in PHRASES:
        assert phrase not in blob
