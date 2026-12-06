"""S13.7: a dossier is drafted only after the owner confirms, and debrief stays proposed."""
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
from prep import authorship_denies, detect_event_type, folder_ref, refuse_presence

ROOT = Path(__file__).resolve().parents[3]
PORT = "55842"
ANSWER = "They offered the written title and a later start."
CLINICAL = "KNEEVALUE99"
ABSENT = ()


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.7 tests need ephemeral Postgres; docker is not available")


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
def prep_pg() -> str:
    _docker()
    container = f"lar-s137-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s137_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s137_test@127.0.0.1:{PORT}/lar"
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
                "028_prep.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(prep_pg: str, tmp_path_factory: pytest.TempPathFactory):
    kek_path = tmp_path_factory.mktemp("kek") / "kek"
    kek_path.write_bytes(b"p" * 32)
    previous = {name: os.environ.get(name) for name in (
        "LAR_DATABASE_URL",
        "LAR_SECRETS_KEK_FILE",
        "LAR_REPO_ROOT",
        "LAR_QDRANT_FAKE",
        "LAR_SCHEDULER_DISABLE",
    )}
    os.environ["LAR_DATABASE_URL"] = prep_pg
    os.environ["LAR_SECRETS_KEK_FILE"] = str(kek_path)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_QDRANT_FAKE"] = "1"
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": prep_pg, "client": client, "private": private, "edge": edge, "app": app}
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
    return {"X-Lar-Identity": _token(key, ns, iss=iss, act=act), "X-Lar-NS": ns}


def _ns(url: str) -> str:
    name = "p" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _use(world, llm=None, classify=None) -> None:
    world["app"].state.prep_llm = llm
    world["app"].state.prep_classify = classify


def _detect(world, ns: str, companions: list[str] | None = None, **payload):
    body = {"title": payload.pop("title", "Salary review with HR")}
    if companions is not None:
        body["with"] = companions
    body.update(payload)
    return world["client"].post("/lar/v1/prep/detect", headers=_headers(world, ns), json=body)


def _accept(world, ns: str, proposal_id: str, *, iss: str = "edge", act: dict | None = None, **extra):
    body = {"decision": "accept"}
    body.update(extra)
    return world["client"].post(
        f"/lar/v1/prep/proposals/{proposal_id}/decision",
        headers=_headers(world, ns, iss=iss, act=act),
        json=body,
    )


def _confirm(world, ns: str, dossier_id: str, *, iss: str = "edge", act: dict | None = None):
    return world["client"].post(
        f"/lar/v1/prep/dossiers/{dossier_id}/decision",
        headers=_headers(world, ns, iss=iss, act=act),
        json={"decision": "confirm"},
    )


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT type, envelope::text FROM lar.events WHERE ns = %s ORDER BY time, id",
            (ns,),
        ).fetchall()
    return "\n".join(f"{row[0]} {row[1]}" for row in rows)


def _dossier_count(url: str, ns: str) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute("SELECT count(*) FROM lar.prep_dossiers WHERE ns = %s", (ns,)).fetchone()[0])


def _memory_status(url: str, ns: str) -> list[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT status FROM lar.memory_records WHERE ns = %s ORDER BY created_at",
            (ns,),
        ).fetchall()
    return [row[0] for row in rows]


def test_detection_rules_and_authorship_boundary():
    assert detect_event_type("Salary review", "", [], owner_ask=False, requested=None) == "salary_negotiation"
    assert detect_event_type("Clinic visit", "", [], owner_ask=False, requested=None) == "medical_appointment"
    assert detect_event_type("Contract review", "", [], owner_ask=False, requested=None) == "contract_negotiation"
    assert detect_event_type("Panel interview", "", [], owner_ask=False, requested=None) == "interview"
    assert detect_event_type("Board review", "", ["board_review"], owner_ask=False, requested=None) == "board_review"
    assert detect_event_type("Nothing special", "", [], owner_ask=False, requested=None) is None
    assert authorship_denies("owner", "shared") is True
    assert authorship_denies("owner", "public") is True
    assert authorship_denies("owner", "private") is False
    assert authorship_denies("lar", "shared") is False
    with pytest.raises(Exception) as attended:
        refuse_presence("attend", None, "private")
    assert attended.value.code == "lar_does_not_attend"
    with pytest.raises(Exception) as voiced:
        refuse_presence(None, "owner", "shared")
    assert voiced.value.code == "AUTHORSHIP_BOUNDARY"
    ns = "sebastian"
    event_id = str(ULID())
    path = folder_ref(ns, event_id)
    assert path == f"kb-private/lar/prep/{ns}/{event_id}/"


def test_detection_proposes_a_card_and_does_not_draft(world):
    _use(world)
    ns = _ns(world["url"])
    response = _detect(world, ns, title="Salary review with HR", description="Annual compensation talk")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matched"] is True
    assert body["drafted"] is False
    assert body["dossier_id"] is None
    assert body["card"]["type"] == "prep_proposal"
    assert body["card"]["prompt"] == "Prepare for this?"
    assert body["card"]["drafted"] is False
    assert _dossier_count(world["url"], ns) == 0
    assert "Salary review" not in _envelopes(world["url"], ns)


def test_draft_stays_draft_until_edge_confirms_and_debrief_is_proposed(world):
    _use(world)
    ns = _ns(world["url"])
    sim = str(ULID())
    detected = _detect(
        world,
        ns,
        title="Salary review with HR",
        companions=["person:hr_lead"],
        when="2026-12-12T09:00:00Z",
        simulation_ref=sim,
    )
    assert detected.status_code == 200, detected.text
    proposal_id = detected.json()["proposal_id"]
    denied = _accept(world, ns, proposal_id, iss="svc:mcp_gateway")
    assert denied.status_code == 403
    assert denied.json()["detail"] == "CONFIRM_NEEDS_EDGE"
    acted = _accept(
        world,
        ns,
        proposal_id,
        act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30},
    )
    assert acted.status_code in {401, 403}
    shared = _accept(world, ns, proposal_id, speaks_as="owner", audience="shared")
    assert shared.status_code == 403
    assert shared.json()["detail"] == "AUTHORSHIP_BOUNDARY"
    assert _dossier_count(world["url"], ns) == 0
    present = _accept(world, ns, proposal_id, attend=True)
    assert present.status_code == 403
    assert present.json()["detail"] == "lar_does_not_attend"
    drafted = _accept(world, ns, proposal_id)
    assert drafted.status_code == 200, drafted.text
    dossier = drafted.json()
    assert dossier["status"] == "draft"
    assert dossier["simulation_ref"] == sim
    assert dossier["folder_ref"] == f"kb-private/lar/prep/{ns}/{dossier['dossier_id']}/"
    assert dossier["debrief_prompt"] == [
        "What was offered?",
        "What surprised you?",
        "What did you concede?",
        "Next step and date?",
    ]
    assert dossier["event"]["with"] == ["person:hr_lead"]
    assert _memory_status(world["url"], ns) == []
    early = world["client"].post(
        f"/lar/v1/prep/dossiers/{dossier['dossier_id']}/debrief",
        headers=_headers(world, ns),
        json={"answers": [{"prompt": "What was offered?", "answer": ANSWER}]},
    )
    assert early.status_code == 200, early.text
    assert early.json()["memory_status"] == "proposed"
    assert _memory_status(world["url"], ns) == ["proposed"]
    blob = _envelopes(world["url"], ns)
    assert "lar.prep.dossier_drafted" in blob
    assert "lar.prep.debrief_recorded" in blob
    assert ANSWER not in blob
    assert "Salary review" not in blob
    assert "lar.prep.dossier_confirmed" not in blob
    acted_confirm = _confirm(
        world,
        ns,
        dossier["dossier_id"],
        act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30},
    )
    assert acted_confirm.status_code in {401, 403}
    confirmed = _confirm(world, ns, dossier["dossier_id"])
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert "lar.prep.dossier_confirmed" in _envelopes(world["url"], ns)
    assert _memory_status(world["url"], ns) == ["proposed"]


def test_medical_dossier_is_sensitive_and_redacted_off_cloud(world):
    seen: dict = {}

    def classify(spans, destination):
        assert spans[0]["class"] == "sensitive"
        return "redact"

    def model(ns, purpose, route_hint, messages, spans):
        seen["messages"] = messages
        seen["purpose"] = purpose
        return {"route": route_hint, "text": None}

    _use(world, llm=model, classify=classify)
    ns = _ns(world["url"])
    detected = _detect(world, ns, title=f"Clinic visit about {CLINICAL}", description="medical appointment")
    assert detected.status_code == 200, detected.text
    drafted = _accept(world, ns, detected.json()["proposal_id"], route="cloud-model")
    assert drafted.status_code == 200, drafted.text
    body = drafted.json()
    assert body["class"] == "sensitive"
    assert body["status"] == "draft"
    assert body["route"] == "cloud-model"
    assert seen["purpose"] == "prep.dossier"
    assert CLINICAL not in json.dumps(seen["messages"])
    assert CLINICAL not in _envelopes(world["url"], ns)
    assert body["folder_ref"].startswith(f"kb-private/lar/prep/{ns}/")


def test_owner_type_and_attendance_refusal(world):
    _use(world)
    ns = _ns(world["url"])
    created = world["client"].post(
        "/lar/v1/prep/types",
        headers=_headers(world, ns),
        json={"event_type": "board_review"},
    )
    assert created.status_code == 200, created.text
    detected = _detect(world, ns, title="Board review next week")
    assert detected.status_code == 200, detected.text
    assert detected.json()["event_type"] == "board_review"
    assert detected.json()["drafted"] is False
    assert _dossier_count(world["url"], ns) == 0
    refused = _detect(world, ns, title="Salary review with HR", attend=True)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "lar_does_not_attend"
    voiced = _detect(world, ns, title="Salary review with HR", speaks_as="owner", audience="shared")
    assert voiced.status_code == 403
    assert voiced.json()["detail"] == "AUTHORSHIP_BOUNDARY"


def test_prep_rls_hides_other_namespaces(world):
    _use(world)
    left = _ns(world["url"])
    right = _ns(world["url"])
    detected = _detect(world, left, title="Panel interview")
    assert detected.status_code == 200, detected.text
    drafted = _accept(world, left, detected.json()["proposal_id"])
    assert drafted.status_code == 200, drafted.text
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.prep_dossiers").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.prep_dossiers").fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_missing_identity_is_401(world):
    response = world["client"].post("/lar/v1/prep/detect", json={"title": "Salary review with HR"})
    assert response.status_code == 401


def test_slice_keeps_prep_and_leaves_simulation_and_road_absent():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = text.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    assert "prep.py" in copied
    assert "simulate.py" in copied
    assert "road.py" in copied
    assert (ROOT / "lar-core" / "road.py").is_file()
    for name in ABSENT:
        assert not (ROOT / "lar-core" / name).exists()
    assert (ROOT / "lar-core/prep.py").is_file()
    source = (ROOT / "lar-core/prep.py").read_text(encoding="utf-8")
    assert "import simulate" not in source
    assert "import road" not in source
    assert "minio" not in source.lower()
    assert "lar-docs" not in source
    assert "boto3" not in source
    assert "host/floor" not in source
    router = (ROOT / "lar-core/routers/s13_prep.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(not path.endswith("/confirm") for path in routes)
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "028_prep.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 4
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 4
    assert sql.count("USING (lar.ns_visible(ns))") == 4
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "028_prep.down.sql").read_text(encoding="utf-8")
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    prep_015 = importlib.util.spec_from_file_location(
        "ns_rls_prep_015", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert prep_015 and prep_015.loader
    prep_015_mod = importlib.util.module_from_spec(prep_015)
    prep_015.loader.exec_module(prep_015_mod)
    assert prep_015_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    assert not (migrations / "021_reflection.sql").exists()
    assert not (migrations / "022_reflection.sql").exists()
    simulation = (migrations / "027_simulation.sql").read_text(encoding="utf-8")
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s13_prep.py"' in allow
    assert '"s13_simulate.py"' in allow
    spec = importlib.util.spec_from_file_location(
        "ns_rls_prep", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    assert lint_mod.lint(sql) == []
    assert lint_mod.lint(simulation) == []
