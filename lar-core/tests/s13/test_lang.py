"""S13.5: draft language is visible, and an override applies only after edge confirms."""
from __future__ import annotations

import importlib.util
import json
import os
import re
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
from identity import IdentityVerifier, sign_token
from lang import (
    DISTANCE_MAX,
    choose_audience,
    choose_language,
    persona_change_allowed,
    realize,
    score_register_parity,
)
from llm import call as llm_call

ROOT = Path(__file__).resolve().parents[3]
PORT = "55684"
GLOSS = "the pilot date stays in March"
FORMAL = {"formality": 0.9, "warmth": 0.2, "directness": 0.8, "brevity": 0.3}
KEPT = (
    "classify.py", "redact.py", "memory.py", "persona.py", "activity.py", "confidence.py",
    "calibrate.py", "pwa_push.py", "canary.py", "capture.py", "onboard_source.py",
    "scheduler.py", "interrupt.py", "budget.py", "intake.py", "provenance.py", "crossref.py",
    "envprofile.py", "export.py", "correction.py", "deepwork.py", "model_select.py",
    "dissent.py", "urgency.py", "lar_delegation.py", "location.py", "artifacts.py", "lang.py",
)
ABSENT = ("road.py",)


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.5 tests need ephemeral Postgres; docker is not available")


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
def lang_pg() -> str:
    _docker()
    container = f"lar-s135-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s135_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s135_test@127.0.0.1:{PORT}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "025_lang.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(lang_pg: str):
    previous = os.environ.get("LAR_DATABASE_URL")
    os.environ["LAR_DATABASE_URL"] = lang_pg
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": lang_pg, "client": client, "private": private, "edge": edge, "app": app}
    client.close()
    if previous is None:
        os.environ.pop("LAR_DATABASE_URL", None)
    else:
        os.environ["LAR_DATABASE_URL"] = previous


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
    return {"X-Lar-Identity": _token(key, ns, iss=iss, act=act), "X-Lar-NS": ns}


def _ns(url: str) -> str:
    name = "l" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT envelope::text FROM lar.events WHERE ns = %s",
            (ns,),
        ).fetchall()
    return "\n".join(row[0] for row in rows)


def test_register_parity_gate_and_language_rule(tmp_path: Path):
    seen: dict[str, object] = {}

    def spy(ns, purpose, route_hint, messages, spans):
        seen["messages"] = messages
        seen["purpose"] = purpose
        return llm_call(ns, purpose, route_hint, messages, spans)

    report = score_register_parity(llm=spy)
    assert seen["messages"] is None
    assert seen["purpose"] == "lang.register_parity"
    assert report["ok"] is True
    assert {item["relation"] for item in report["cases"]} >= {
        "colleague", "manager", "report", "client", "vendor", "friend", "family", "official", "other",
    }
    for case in report["cases"]:
        assert case["distance"] <= DISTANCE_MAX
        assert case["tv_ok"] is True
        assert case["salutation_ok"] is True
    assert persona_change_allowed(llm=spy) is True
    bad = tmp_path / "bad.jsonl"
    bad.write_text(
        json.dumps({
            "case_id": "bad-friend",
            "relation": "friend",
            "register": {"formality": 0.2, "warmth": 0.8, "directness": 0.3, "brevity": 0.6},
            "intent": {"gloss": GLOSS, "fields": {"act": "inform"}},
            "expect": {"de_tv": "Sie", "en_tv": "titles"},
        }) + "\n",
        encoding="utf-8",
    )
    assert persona_change_allowed(bad, llm=spy) is False
    assert choose_language(override=None, edge_preferred="de", last_owner_sent="en", thread_lang="en") == "de"
    assert choose_language(override="en", edge_preferred="de", last_owner_sent="de", thread_lang="de") == "en"
    assert choose_language(override=None, edge_preferred=None, last_owner_sent="de", thread_lang="en") == "de"
    assert choose_language(override=None, edge_preferred=None, last_owner_sent=None, thread_lang="en") == "en"
    assert choose_language(override=None, edge_preferred=None, last_owner_sent=None, thread_lang=None) == "en"
    assert choose_audience("mystery") == "shared"
    assert choose_audience(None) == "shared"
    assert choose_audience("private") == "private"
    german = realize({"gloss": GLOSS}, FORMAL, "de")
    english = realize({"gloss": GLOSS}, FORMAL, "en")
    assert german["chip"] == "Deutsch · Sie"
    assert english["chip"] == "English · titles"
    assert GLOSS in german["body"] and GLOSS in english["body"]

    def cloud(ns, purpose, route_hint, messages, spans):
        assert messages is None
        return {"route": "cloud-model", "text": GLOSS, "clearance_decision": "cloud_ok"}

    with pytest.raises(Exception) as caught:
        score_register_parity(llm=cloud)
    assert getattr(caught.value, "code", "") == "cloud_refused"


def test_chip_follows_the_choice_rule_and_unknown_audience_stays_shared(world):
    ns = _ns(world["url"])
    response = world["client"].post(
        "/lar/v1/lang/drafts",
        headers=_headers(world, ns),
        json={
            "person": "ada",
            "gloss": GLOSS,
            "fields": {"act": "inform", "topic": "pilot"},
            "audience": "mystery",
            "register": FORMAL,
            "preferred_lang": "de",
            "last_owner_sent_lang": "en",
            "thread_lang": "en",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lang"] == "de"
    assert body["tv"] == "Sie"
    assert body["chip"] == "Deutsch · Sie"
    assert body["audience"] == "shared"
    assert body["applied"] is False
    assert GLOSS in body["body"]
    blob = _envelopes(world["url"], ns)
    assert GLOSS not in blob
    assert "Deutsch" not in blob
    assert "lar.lang.draft_language_chosen" in blob
    assert '"lang":"de"' in blob or '"lang": "de"' in blob


def test_override_waits_for_edge_then_regenerates_from_intent(world):
    ns = _ns(world["url"])
    created = world["client"].post(
        "/lar/v1/lang/drafts",
        headers=_headers(world, ns),
        json={
            "person": "ada",
            "gloss": GLOSS,
            "register": FORMAL,
            "preferred_lang": "de",
            "thread_lang": "en",
        },
    )
    assert created.status_code == 200, created.text
    original = created.json()
    assert original["lang"] == "de"
    proposed = world["client"].post(
        "/lar/v1/lang/overrides",
        headers=_headers(world, ns),
        json={"person": "ada", "lang": "en"},
    )
    assert proposed.status_code == 200, proposed.text
    override = proposed.json()
    assert override["status"] == "proposed"
    assert override["applied"] is False
    assert override["version"] == 1
    early = world["client"].post(
        f"/lar/v1/lang/drafts/{original['draft_id']}/regenerate",
        headers=_headers(world, ns),
    )
    assert early.status_code == 200, early.text
    assert early.json()["lang"] == "de"
    assert early.json()["body"] == original["body"]
    denied = world["client"].post(
        f"/lar/v1/lang/overrides/{override['override_id']}/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"decision": "accept"},
    )
    assert denied.status_code == 403
    acted = world["client"].post(
        f"/lar/v1/lang/overrides/{override['override_id']}/decision",
        headers=_headers(
            world,
            ns,
            act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30},
        ),
        json={"decision": "accept"},
    )
    assert acted.status_code in {401, 403}
    accepted = world["client"].post(
        f"/lar/v1/lang/overrides/{override['override_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "active"
    assert accepted.json()["drafts_rewritten"] is False
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT body, lang FROM lar.lang_drafts WHERE ns = %s AND id = %s",
            (ns, original["draft_id"]),
        ).fetchone()
    assert stored[1] == "de"
    assert stored[0] == original["body"]
    regenerated = world["client"].post(
        f"/lar/v1/lang/drafts/{original['draft_id']}/regenerate",
        headers=_headers(world, ns),
    )
    assert regenerated.status_code == 200, regenerated.text
    fresh = regenerated.json()
    expected = realize({"gloss": GLOSS, "fields": {}}, FORMAL, "en")
    assert fresh["lang"] == "en"
    assert fresh["chip"] == "English · titles"
    assert fresh["body"] == expected["body"]
    assert fresh["body"] != original["body"]
    assert fresh["regenerated_from_intent"] is True
    assert fresh["applied"] is False
    blob = _envelopes(world["url"], ns)
    assert GLOSS not in blob
    assert "I'd note" not in blob


def test_missing_identity_is_401(world):
    response = world["client"].post(
        "/lar/v1/lang/drafts",
        json={"person": "ada", "gloss": GLOSS},
    )
    assert response.status_code == 401


def test_lang_rls_hides_other_namespaces(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    response = world["client"].post(
        "/lar/v1/lang/drafts",
        headers=_headers(world, left),
        json={"person": "ada", "gloss": GLOSS, "preferred_lang": "en"},
    )
    assert response.status_code == 200, response.text
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.lang_drafts").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.lang_drafts").fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_slice_keeps_the_copy_union_and_does_not_build_later_slices():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = text.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in KEPT:
        assert name in copied
    for name in ABSENT:
        assert name not in copied
        assert not (ROOT / "lar-core" / name).exists()
    assert "COPY stages /app/stages" in text
    assert "COPY routers /app/routers" in text
    source = (ROOT / "lar-core/lang.py").read_text(encoding="utf-8")
    assert "def translate" not in source
    assert "host/floor" not in source
    assert "import requests" not in source
    router = (ROOT / "lar-core/routers/s13_lang.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(not path.endswith("/confirm") for path in routes)
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "025_lang.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 4
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 4
    assert sql.count("USING (lar.ns_visible(ns))") == 4
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "025_lang.down.sql").read_text(encoding="utf-8")
    assert sorted(path.name for path in migrations.glob("011*")) == [
        "011_circadian.down.sql",
        "011_circadian.manifest.yaml",
        "011_circadian.sql",
    ]
    spec = importlib.util.spec_from_file_location(
        "ns_rls_lang", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    assert lint_mod.lint((migrations / "011_circadian.sql").read_text(encoding="utf-8")) == []
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    assert lint_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    assert not (migrations / "021_reflection.sql").exists()
    assert (ROOT / "personal-assistant/lar/evals/register_parity.jsonl").is_file()
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
