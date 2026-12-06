"""S13.4: every revision carries a semantic diff. Changes stay proposed until edge accepts."""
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
from jsonschema import Draft202012Validator

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from llm import call as llm_call
from semdiff import SemdiffError, align, build_diff, extract_claims, rule_claims

ROOT = Path(__file__).resolve().parents[3]
PORT = "55682"
REV1 = "This will cut costs by 30%. We will deliver the pilot by March. Competitor X failed."
REV2 = "This could cut costs by up to 30%. We will deliver the pilot by March."
MAPS = {
    "requirements": [{"ref": "req:brief-3", "text": "deliver the pilot by March"}],
    "critiques": [{"ref": "crit:cr1", "text": "cut costs by up to 30 percent"}],
}
KEPT = (
    "classify.py", "redact.py", "memory.py", "persona.py", "activity.py", "confidence.py",
    "calibrate.py", "pwa_push.py", "canary.py", "capture.py", "onboard_source.py",
    "scheduler.py", "interrupt.py", "budget.py", "intake.py", "provenance.py", "crossref.py",
    "envprofile.py", "export.py", "correction.py", "deepwork.py", "model_select.py",
    "dissent.py", "urgency.py", "lar_delegation.py", "location.py", "artifacts.py", "semdiff.py",
)
ABSENT = ("road.py",)


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.4 tests need ephemeral Postgres; docker is not available")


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
def semdiff_pg() -> str:
    _docker()
    container = f"lar-s134-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s134_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s134_test@127.0.0.1:{PORT}/lar"
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001a_secrets.sql",
                "001b_namespaces.sql",
                "024_semdiff.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(semdiff_pg: str, tmp_path_factory: pytest.TempPathFactory):
    review = tmp_path_factory.mktemp("review")
    previous = {name: os.environ.get(name) for name in ("LAR_DATABASE_URL", "LAR_REVIEW_DIR", "LAR_REPO_ROOT")}
    os.environ["LAR_DATABASE_URL"] = semdiff_pg
    os.environ["LAR_REVIEW_DIR"] = str(review)
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": semdiff_pg, "client": client, "private": private, "edge": edge, "app": app, "review": review}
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
    name = "d" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _revise(world, ns: str, draft_id: str, rev: int, text: str) -> dict:
    response = world["client"].post(
        "/lar/v1/drafts",
        headers=_headers(world, ns),
        json={"draft_id": draft_id, "rev": rev, "text": text, **MAPS},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT envelope::text FROM lar.events WHERE ns = %s",
            (ns,),
        ).fetchall()
    return "\n".join(row[0] for row in rows)


def test_alignment_flags_unmapped_and_validates_schema():
    previous = rule_claims(REV1)
    current = rule_claims(REV2)
    kinds = [item["op"] for item in align(previous, current)]
    assert kinds == ["softened", "removed"]
    payload, rows = build_diff(
        diff_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        draft_id="dw1",
        from_rev=1,
        to_rev=2,
        previous=previous,
        current=current,
        requirements=MAPS["requirements"],
        edits=[],
        critiques=MAPS["critiques"],
        lessons=[],
    )
    schema = json.loads((ROOT / "personal-assistant/lar/schemas/semantic_diff.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(payload)
    assert payload["unmapped_changes"]
    ids = {item["change_id"] for item in payload["changes"]}
    assert set(payload["unmapped_changes"]) <= ids
    assert any(row["op"] == "removed" and row["unmapped"] for row in rows)
    assert "Competitor X failed." not in json.dumps(payload)
    seen: dict[str, object] = {}

    def spy(ns, purpose, route_hint, messages, spans):
        seen["messages"] = messages
        seen["purpose"] = purpose
        return llm_call(ns, purpose, route_hint, messages, spans)

    claims = extract_claims(REV1, ns="alpha", llm=spy)
    assert seen["messages"] is None
    assert seen["purpose"] == "semdiff.extract"
    assert len(claims) == 3

    def cloud(ns, purpose, route_hint, messages, spans):
        assert messages is None
        return {"route": "cloud-model", "text": REV1, "clearance_decision": "cloud_ok"}

    with pytest.raises(SemdiffError) as caught:
        extract_claims(REV1, ns="alpha", llm=cloud)
    assert caught.value.code == "cloud_refused"


def test_unmapped_claim_is_kept_and_diff_file_has_no_claim_text(world):
    ns = _ns(world["url"])
    seen: dict[str, object] = {}

    def spy(ns_name, purpose, route_hint, messages, spans):
        seen["messages"] = messages
        return llm_call(ns_name, purpose, route_hint, messages, spans)

    world["app"].state.semdiff_llm = spy
    try:
        body = _revise(world, ns, "dw1", 1, REV1)
    finally:
        world["app"].state.semdiff_llm = None
    assert seen["messages"] is None
    assert body["applied"] is False
    unmapped = [item for item in body["review"] if item["unmapped"]]
    assert unmapped
    assert any(item["claim"] == "Competitor X failed." for item in unmapped)
    assert set(body["diff"]["unmapped_changes"]) <= {item["change_id"] for item in body["diff"]["changes"]}
    deliver = next(item for item in body["review"] if "pilot" in item["claim"])
    assert deliver["maps_to"][0]["kind"] == "requirement"
    diff_json = (world["review"] / "dw1.diff.json").read_text(encoding="utf-8")
    diff_txt = (world["review"] / "dw1.diff.txt").read_text(encoding="utf-8")
    assert "Competitor X failed." not in diff_json
    assert "UNMAPPED" in diff_txt
    assert "Competitor X failed." in diff_txt
    schema = json.loads((ROOT / "personal-assistant/lar/schemas/semantic_diff.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(json.loads(diff_json))
    blob = _envelopes(world["url"], ns)
    assert "Competitor X failed." not in blob
    assert "lar.draft.diff.computed" in blob


def test_softened_change_stays_proposed_until_edge_accepts(world):
    ns = _ns(world["url"])
    _revise(world, ns, "dwsoft", 1, REV1)
    second = _revise(world, ns, "dwsoft", 2, REV2)
    softened = next(item for item in second["review"] if item["op"] == "softened")
    assert softened["status"] == "proposed"
    assert softened["maps_to"][0]["kind"] == "critique"
    assert any(item["op"] == "removed" and item["unmapped"] for item in second["review"])
    denied = world["client"].post(
        f"/lar/v1/drafts/dwsoft/diffs/{second['diff_id']}/changes/{softened['change_id']}/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"decision": "accept"},
    )
    assert denied.status_code == 403
    accepted = world["client"].post(
        f"/lar/v1/drafts/dwsoft/diffs/{second['diff_id']}/changes/{softened['change_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert accepted.status_code == 200, accepted.text
    done = accepted.json()
    assert done["status"] == "accepted"
    assert done["applied"] is False
    assert done["body_unchanged"] is True
    assert done["body"] == second["body"]
    assert "up to 30%" in done["body"]


def test_reject_reverts_on_the_next_revision_and_feeds_a_proposed_edit(world):
    ns = _ns(world["url"])
    first = _revise(world, ns, "dwrej", 1, REV1)
    added = next(item for item in first["review"] if item["claim"] == "Competitor X failed.")
    rejected = world["client"].post(
        f"/lar/v1/drafts/dwrej/diffs/{first['diff_id']}/changes/{added['change_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "reject"},
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    assert body["applied"] is False
    assert body["body_unchanged"] is True
    assert "Competitor X failed." in body["body"]
    assert body["edit_signal_status"] == "proposed"
    with psycopg.connect(world["url"]) as conn:
        status = conn.execute(
            "SELECT status FROM lar.semantic_edit_signals WHERE ns = %s",
            (ns,),
        ).fetchone()[0]
    assert status == "proposed"
    nxt = _revise(world, ns, "dwrej", 2, REV1)
    assert added["change_id"] in nxt["reverted"]
    assert "Competitor X failed." not in nxt["body"]
    assert nxt["applied"] is False
    blob = _envelopes(world["url"], ns)
    assert "Competitor X failed." not in blob
    assert "lar.draft.diff.change_rejected" in blob


def test_draft_cannot_be_final_while_changes_are_undecided(world):
    ns = _ns(world["url"])
    first = _revise(world, ns, "dwfin", 1, REV1)
    blocked = world["client"].post(
        "/lar/v1/drafts/dwfin/final/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert blocked.status_code == 409
    one = first["review"][0]
    accepted = world["client"].post(
        f"/lar/v1/drafts/dwfin/diffs/{first['diff_id']}/changes/{one['change_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert accepted.status_code == 200
    still = world["client"].post(
        "/lar/v1/drafts/dwfin/final/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert still.status_code == 409
    final = world["client"].post(
        "/lar/v1/drafts/dwfin/final/decision",
        headers=_headers(world, ns),
        json={"decision": "accept_all"},
    )
    assert final.status_code == 200, final.text
    done = final.json()
    assert done["status"] == "final"
    assert done["applied"] is False
    assert done["body_unchanged"] is True
    assert done["body"] == REV1


def test_missing_identity_is_401(world):
    response = world["client"].post("/lar/v1/drafts", json={"draft_id": "dw", "rev": 1, "text": REV1})
    assert response.status_code == 401


def test_cloud_route_is_refused(world):
    ns = _ns(world["url"])

    def cloud(ns_name, purpose, route_hint, messages, spans):
        assert messages is None
        return {"route": "cloud-model", "text": REV1, "clearance_decision": "cloud_ok"}

    world["app"].state.semdiff_llm = cloud
    try:
        response = world["client"].post(
            "/lar/v1/drafts",
            headers=_headers(world, ns),
            json={"draft_id": "dwcloud", "rev": 1, "text": REV1, **MAPS},
        )
    finally:
        world["app"].state.semdiff_llm = None
    assert response.status_code == 403
    assert response.json()["detail"] == "cloud_refused"
    with psycopg.connect(world["url"]) as conn:
        count = conn.execute("SELECT count(*) FROM lar.semantic_drafts WHERE ns = %s", (ns,)).fetchone()[0]
    assert count == 0


def test_semdiff_rls_hides_other_namespaces(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    _revise(world, left, "dwrls", 1, REV1)
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.semantic_drafts").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.semantic_drafts").fetchone()[0]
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
    source = (ROOT / "lar-core/semdiff.py").read_text(encoding="utf-8")
    assert "import persona" not in source
    assert "import requests" not in source
    assert "host/floor" not in source
    router = (ROOT / "lar-core/routers/s13_semdiff.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(not path.endswith("/confirm") for path in routes)
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "024_semdiff.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 5
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 5
    assert sql.count("USING (lar.ns_visible(ns))") == 5
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "024_semdiff.down.sql").read_text(encoding="utf-8")
    assert sorted(path.name for path in migrations.glob("011*")) == [
        "011_circadian.down.sql",
        "011_circadian.manifest.yaml",
        "011_circadian.sql",
    ]
    spec = importlib.util.spec_from_file_location(
        "ns_rls_semdiff", ROOT / "tests/contracts/test_migration_ns_rls.py"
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
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
