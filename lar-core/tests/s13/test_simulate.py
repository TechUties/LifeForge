"""S13.6: a simulation is advisory, and restricted inputs never reach a cloud route."""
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
from ulid import ULID

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from simulate import (
    SimError,
    invoke_model,
    plan_model_call,
    score_simulation_clearance,
    simulation_triggered,
    skip_for_urgency,
)

ROOT = Path(__file__).resolve().parents[3]
PORT = "55840"
SUMMARY = "Sign the 24-month lease at the stated rent."
SECRET = "SECRETVALUE99"
SENSITIVE = "SENSITIVEVALUE99"
ABSENT = ()


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.6 tests need ephemeral Postgres; docker is not available")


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
def sim_pg() -> str:
    _docker()
    container = f"lar-s136-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s136_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s136_test@127.0.0.1:{PORT}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "007_trust.sql",
                "012_dissent.sql",
                "027_simulation.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(sim_pg: str):
    previous = os.environ.get("LAR_DATABASE_URL")
    os.environ["LAR_DATABASE_URL"] = sim_pg
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": sim_pg, "client": client, "private": private, "edge": edge, "app": app}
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
    name = "s" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _echo(ns, purpose, route_hint, messages, spans):
    return {"route": route_hint or "lar-local", "text": None}


def _use(world, llm=_echo, classify=None) -> None:
    world["app"].state.sim_llm = llm
    world["app"].state.sim_classify = classify


def _plan(plan_type: str = "contract_sign", **extra) -> dict:
    body = {"type": plan_type, "summary": SUMMARY}
    body.update(extra)
    return body


def _post(world, ns: str, **payload):
    body = {
        "plan": payload.pop("plan", _plan()),
        "inputs": payload.pop("inputs", [{"ref": "memory:m_rent", "class": "personal"}]),
    }
    body.update(payload)
    return world["client"].post("/lar/v1/simulations", headers=_headers(world, ns), json=body)


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT type, envelope::text FROM lar.events WHERE ns = %s ORDER BY time, id",
            (ns,),
        ).fetchall()
    return "\n".join(f"{row[0]} {row[1]}" for row in rows)


def _activity(url: str, ns: str) -> list[dict]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            """
            SELECT action, outcome, why, route, confidence::text
            FROM lar.activity WHERE ns = %s ORDER BY time, activity_id
            """,
            (ns,),
        ).fetchall()
    return [
        {"action": row[0], "outcome": row[1], "why": row[2], "route": row[3], "confidence": row[4]}
        for row in rows
    ]


def _dissent_count(url: str, ns: str) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute("SELECT count(*) FROM lar.dissents WHERE ns = %s", (ns,)).fetchone()[0])


def _insert_dissent(url: str, ns: str, proposal_id: str) -> str:
    dissent_id = str(ULID())
    paths = [{"id": "proceed", "label": "Proceed"}, {"id": "revise", "label": "Revise"}]
    with psycopg.connect(url) as conn:
        conn.execute(
            """
            INSERT INTO lar.dissents (
              dissent_id, ns, domain, decision_kind, decision_id, concern, weakness_kind,
              cite_uri, paths, p_harm, severity, r, weight_at_time, state
            ) VALUES (
              %s, %s, 'finance', 'proposal', %s, 'cost risk', 'cost',
              'lar://memory/m1', %s::jsonb, 0.4, 0.5, 0.2, 1.0, 'shown'
            )
            """,
            (dissent_id, ns, proposal_id, json.dumps(paths)),
        )
        conn.commit()
    return dissent_id


def _paths(url: str, ns: str, dissent_id: str) -> list:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT paths FROM lar.dissents WHERE ns = %s AND dissent_id = %s",
            (ns, dissent_id),
        ).fetchone()
    paths = row[0]
    if isinstance(paths, str):
        paths = json.loads(paths)
    return paths


def test_clearance_eval_keeps_restricted_text_off_cloud_routes():
    seen: list[dict] = []

    def spy(ns, purpose, route_hint, messages, spans):
        seen.append({"purpose": purpose, "messages": messages, "route_hint": route_hint})
        return {"route": route_hint or "lar-local", "text": None}

    report = score_simulation_clearance(llm=spy)
    assert seen[0]["purpose"] == "sim.clearance"
    assert seen[0]["messages"] is None
    assert report["ok"] is True
    assert {item["case_id"] for item in report["cases"]} >= {
        "secret-always-local",
        "sensitive-local",
        "sensitive-blocked",
        "sensitive-redacted",
        "sensitive-cloud-still-redacted",
        "personal-follows-clearance",
    }
    for case in report["cases"]:
        assert case["leaked"] is False
        assert case["ok"] is True
    inputs = [{"ref": "memory:m_sec", "class": "secret", "text": SECRET}]
    planned = plan_model_call(inputs, "cloud-model", lambda spans, destination: "cloud_ok")
    assert planned["route"] == "lar-local"
    with pytest.raises(SimError) as caught:
        invoke_model("eval", planned, lambda *args: {"route": "cloud-model", "text": None}, inputs)
    assert caught.value.code == "secret_left_local"
    assert simulation_triggered("contract_sign", None, 1000, False) is True
    assert simulation_triggered("misc_plan", 10, 1000, False) is False
    assert simulation_triggered("misc_plan", 5000, 1000, False) is True
    assert simulation_triggered("misc_plan", 10, 1000, True) is True
    assert skip_for_urgency(True, 30, 8) is True
    assert skip_for_urgency(True, 1, 8) is False
    assert skip_for_urgency(False, 30, 8) is False


def test_card_has_worst_branch_and_no_apply_action(world):
    _use(world)
    ns = _ns(world["url"])
    response = _post(world, ns, max_branches=3)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is False
    assert body["advisory"] is True
    card = body["card"]
    assert card["type"] == "simulation"
    assert 2 <= len(card["branches"]) <= 3
    labels = [item["label"] for item in card["branches"]]
    assert "worst" in labels
    worst = card["branches"][card["worst_branch_index"]]
    assert worst["label"] == "worst"
    assert worst["mitigations"]
    assert [item["label"] for item in card["actions"]] == ["Dismiss", "Add to dissent/notes"]
    assert all(item["id"] not in {"apply", "confirm"} for item in card["actions"])
    assert "Apply" not in json.dumps(card["actions"])
    blob = _envelopes(world["url"], ns)
    assert "lar.sim.requested" in blob
    assert "lar.sim.completed" in blob
    assert SUMMARY not in blob
    assert worst["narrative"] not in blob
    logged = _activity(world["url"], ns)
    assert logged[-1]["why"] == "sim_completed"
    assert logged[-1]["outcome"] == "succeeded"
    assert "memory:m_rent" in logged[-1]["confidence"]
    assert "personal" in logged[-1]["confidence"]
    assert SUMMARY not in logged[-1]["confidence"]
    assert _dissent_count(world["url"], ns) == 0
    assert body["dissent_id"] is None


def test_two_branches_keep_the_worst_one(world):
    def model(ns, purpose, route_hint, messages, spans):
        return {
            "route": "lar-local",
            "text": json.dumps({
                "confidence": "high",
                "branches": [
                    {"label": "likely", "p": 0.9, "narrative": "Only the likely path was returned.", "risk": 0.2},
                    {"label": "alternative", "p": 0.05, "narrative": "A spare branch.", "risk": 0.3},
                    {"label": "worst", "p": 0.05, "narrative": "Downside.", "risk": 0.7},
                    {"label": "likely", "p": 0.01, "narrative": "duplicate", "risk": 0.1},
                ],
            }),
        }

    _use(world, llm=model)
    ns = _ns(world["url"])
    response = _post(world, ns, max_branches=2, risk_tolerance=0.99)
    assert response.status_code == 200, response.text
    labels = [item["label"] for item in response.json()["card"]["branches"]]
    assert labels == ["likely", "worst"]
    assert response.json()["card"]["branches"][1]["mitigations"]
    assert response.json()["applied"] is False


def test_sensitive_text_is_redacted_before_a_cloud_route(world):
    seen: dict = {}

    def classify(spans, destination):
        assert spans[0]["class"] == "sensitive"
        return "redact"

    def model(ns, purpose, route_hint, messages, spans):
        seen["messages"] = messages
        seen["route_hint"] = route_hint
        return {"route": route_hint, "text": None}

    _use(world, llm=model, classify=classify)
    ns = _ns(world["url"])
    response = _post(
        world,
        ns,
        route="cloud-model",
        inputs=[{"ref": "artifact:a_health", "class": "sensitive", "text": SENSITIVE}],
        risk_tolerance=0.99,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route"] == "cloud-model"
    assert SENSITIVE not in json.dumps(seen["messages"])
    assert body["inputs"] == [{"ref": "artifact:a_health", "class": "sensitive"}]
    blob = _envelopes(world["url"], ns) + json.dumps(_activity(world["url"], ns))
    assert SENSITIVE not in blob
    with psycopg.connect(world["url"]) as conn:
        stored = conn.execute(
            "SELECT inputs::text, plan_summary FROM lar.simulations WHERE ns = %s",
            (ns,),
        ).fetchone()
    assert SENSITIVE not in stored[0]
    assert stored[1] == SUMMARY


def test_secret_cloud_return_is_refused_and_not_stored(world):
    def classify(spans, destination):
        return "cloud_ok"

    def model(ns, purpose, route_hint, messages, spans):
        return {"route": "cloud-model", "text": None}

    _use(world, llm=model, classify=classify)
    ns = _ns(world["url"])
    response = _post(
        world,
        ns,
        route="cloud-model",
        inputs=[{"ref": "memory:m_secret", "class": "secret", "text": SECRET}],
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "secret_left_local"
    with psycopg.connect(world["url"]) as conn:
        count = conn.execute("SELECT count(*) FROM lar.simulations WHERE ns = %s", (ns,)).fetchone()[0]
    assert count == 0
    assert SECRET not in _envelopes(world["url"], ns)


def test_worst_branch_attaches_the_existing_dissent_and_does_not_create_one(world):
    _use(world)
    ns = _ns(world["url"])
    proposal = str(ULID())
    dissent_id = _insert_dissent(world["url"], ns, proposal)
    first = _post(
        world,
        ns,
        plan=_plan(proposal_id=proposal),
        risk_tolerance=0.2,
    )
    assert first.status_code == 200, first.text
    assert first.json()["dissent_id"] == dissent_id
    assert _dissent_count(world["url"], ns) == 1
    ref = f"lar://simulations/{first.json()['sim_id']}"
    assert any(item.get("ref") == ref and item.get("id") == "simulation" for item in _paths(world["url"], ns, dissent_id))
    second = _post(world, ns, plan=_plan(proposal_id=proposal), risk_tolerance=0.2)
    assert second.status_code == 200, second.text
    assert _dissent_count(world["url"], ns) == 1
    quiet = _post(world, ns, plan=_plan(proposal_id=proposal), risk_tolerance=0.99)
    assert quiet.status_code == 200, quiet.text
    assert quiet.json()["dissent_id"] is None
    assert _dissent_count(world["url"], ns) == 1


def test_hard_deadline_override_records_skipped_urgency(world):
    calls = {"n": 0}

    def model(ns, purpose, route_hint, messages, spans):
        calls["n"] += 1
        return {"route": "lar-local", "text": None}

    _use(world, llm=model)
    ns = _ns(world["url"])
    skipped = _post(
        world,
        ns,
        hard_deadline=True,
        estimated_s=30,
        budget_s=8,
        inputs=[{"ref": "memory:m_clock", "class": "personal", "text": "deadline detail"}],
    )
    assert skipped.status_code == 200, skipped.text
    body = skipped.json()
    assert body["status"] == "skipped_urgency"
    assert body["skipped"] == "skipped_urgency"
    assert body["card"] is None
    assert body["applied"] is False
    assert calls["n"] == 0
    logged = _activity(world["url"], ns)
    assert logged[-1]["why"] == "skipped_urgency"
    assert logged[-1]["outcome"] == "skipped"
    assert "memory:m_clock" in logged[-1]["confidence"]
    assert "deadline detail" not in logged[-1]["confidence"]
    blob = _envelopes(world["url"], ns)
    assert "skipped_urgency" in blob
    assert "lar.sim.completed" not in blob
    assert SUMMARY not in blob
    ran = _post(world, ns, hard_deadline=True, estimated_s=1, budget_s=8)
    assert ran.status_code == 200, ran.text
    assert ran.json()["status"] == "completed"
    assert calls["n"] == 1
    idle = _post(world, ns, hard_deadline=False, estimated_s=30, budget_s=8)
    assert idle.status_code == 200, idle.text
    assert idle.json()["status"] == "completed"


def test_dismiss_and_notes_do_not_apply_or_open_a_dissent(world):
    _use(world)
    ns = _ns(world["url"])
    created = _post(world, ns)
    assert created.status_code == 200, created.text
    sim_id = created.json()["sim_id"]
    note = world["client"].post(
        f"/lar/v1/simulations/{sim_id}/notes",
        headers=_headers(world, ns),
        json={"note": "Watch the break fee before signing."},
    )
    assert note.status_code == 200, note.text
    assert note.json()["applied"] is False
    assert note.json()["notes"][0]["text"] == "Watch the break fee before signing."
    assert _dissent_count(world["url"], ns) == 0
    blob = _envelopes(world["url"], ns)
    assert "Watch the break fee" not in blob
    acted = world["client"].post(
        f"/lar/v1/simulations/{sim_id}/dismiss",
        headers=_headers(
            world,
            ns,
            act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30},
        ),
    )
    assert acted.status_code in {401, 403}
    dismissed = world["client"].post(
        f"/lar/v1/simulations/{sim_id}/dismiss",
        headers=_headers(world, ns),
    )
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["status"] == "dismissed"
    assert dismissed.json()["applied"] is False
    again = world["client"].post(
        f"/lar/v1/simulations/{sim_id}/dismiss",
        headers=_headers(world, ns),
    )
    assert again.status_code == 200, again.text
    fresh = _envelopes(world["url"], ns)
    assert sum(1 for line in fresh.splitlines() if line.startswith("lar.sim.dismissed ")) == 1
    assert any(line.startswith("lar.sim.completed ") for line in fresh.splitlines())
    missing = world["client"].post("/lar/v1/simulations/not-a-route/apply", headers=_headers(world, ns), json={})
    assert missing.status_code == 404


def test_owner_ask_and_threshold_and_missing_identity(world):
    _use(world)
    ns = _ns(world["url"])
    quiet = _post(world, ns, plan=_plan("misc_plan", impact=10), impact_threshold=1000)
    assert quiet.status_code == 409
    assert quiet.json()["detail"] == "not_triggered"
    asked = _post(world, ns, plan=_plan("misc_plan", impact=10), owner_ask=True, impact_threshold=1000)
    assert asked.status_code == 200, asked.text
    over = _post(world, ns, plan=_plan("misc_plan", impact=5000), impact_threshold=1000)
    assert over.status_code == 200, over.text
    bare = world["client"].post("/lar/v1/simulations", json={"plan": _plan(), "inputs": []})
    assert bare.status_code == 401


def test_simulation_rls_hides_other_namespaces(world):
    _use(world)
    left = _ns(world["url"])
    right = _ns(world["url"])
    response = _post(world, left)
    assert response.status_code == 200, response.text
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.simulations").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.simulations").fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_slice_keeps_the_copy_union_and_does_not_build_later_slices():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = text.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    assert "simulate.py" in copied
    assert "prep.py" in copied
    assert "road.py" in copied
    assert (ROOT / "lar-core" / "road.py").is_file()
    for name in ABSENT:
        assert not (ROOT / "lar-core" / name).exists()
    assert (ROOT / "lar-core/simulate.py").is_file()
    source = (ROOT / "lar-core/simulate.py").read_text(encoding="utf-8")
    assert "def apply" not in source
    assert "INSERT INTO lar.dissents" not in source
    assert "import prep" not in source
    assert "import road" not in source
    assert "host/floor" not in source
    assert "import requests" not in source
    router = (ROOT / "lar-core/routers/s13_simulate.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(not path.endswith("/confirm") and "/apply" not in path for path in routes)
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "027_simulation.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 2
    assert "ns text NOT NULL PRIMARY KEY" in sql
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 2
    assert sql.count("USING (lar.ns_visible(ns))") == 2
    assert "CHECK (applied = false)" in sql
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "027_simulation.down.sql").read_text(encoding="utf-8")
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    sim_015 = importlib.util.spec_from_file_location(
        "ns_rls_sim_015", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert sim_015 and sim_015.loader
    sim_015_mod = importlib.util.module_from_spec(sim_015)
    sim_015.loader.exec_module(sim_015_mod)
    assert sim_015_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    assert not (migrations / "021_reflection.sql").exists()
    assert not (migrations / "022_reflection.sql").exists()
    assert (ROOT / "personal-assistant/lar/evals/simulation_clearance.jsonl").is_file()
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    assert "rewrite " not in re.search(r"location\s+/lar/\s*\{([^}]*)\}", nginx, re.S).group(1)
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s13_simulate.py"' in allow
    assert '"s13_prep.py"' in allow
    spec = importlib.util.spec_from_file_location(
        "ns_rls_sim", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    assert lint_mod.lint(sql) == []
    prep_sql = (migrations / "028_prep.sql").read_text(encoding="utf-8")
    assert lint_mod.lint(prep_sql) == []
