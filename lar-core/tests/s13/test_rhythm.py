"""S13.2: the rhythm model is visible and editable. Suggestions need confirmation."""
from __future__ import annotations

import importlib.util
import json
import os
import re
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
from app import create_app
from identity import IdentityVerifier, sign_token
from rhythm import (
    CELLS,
    FOUR_WEEKS,
    INTERRUPT_DELTA,
    W_INV_ERROR,
    W_LENGTH,
    W_SPEED,
    card_text,
    fastest_window,
    history_ready,
    score_cells,
    uniform_prior,
)

ROOT = Path(__file__).resolve().parents[3]
PORT = "55680"
KEPT = (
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
    "scheduler.py",
    "interrupt.py",
    "budget.py",
    "intake.py",
    "provenance.py",
    "crossref.py",
    "envprofile.py",
    "export.py",
    "correction.py",
    "deepwork.py",
    "model_select.py",
    "dissent.py",
    "urgency.py",
    "lar_delegation.py",
    "location.py",
    "artifacts.py",
    "rhythm.py",
)
ABSENT = ("road.py",)


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.2 tests need ephemeral Postgres; docker is not available")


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
def rhythm_pg() -> str:
    _docker()
    container = f"lar-s132-pg-{PORT}"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", container,
            "-e", "POSTGRES_PASSWORD=lar_s132_test",
            "-e", "POSTGRES_DB=lar",
            "-p", f"127.0.0.1:{PORT}:5432",
            "postgres:15-alpine",
        ],
        check=True,
        capture_output=True,
    )
    url = f"postgresql://postgres:lar_s132_test@127.0.0.1:{PORT}/lar"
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
                "023_rhythm.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def world(rhythm_pg: str):
    previous = os.environ.get("LAR_DATABASE_URL")
    os.environ["LAR_DATABASE_URL"] = rhythm_pg
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": rhythm_pg, "client": client, "private": private, "edge": edge}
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
    name = "r" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, 'person', %s)",
            (name, ["owner"]),
        )
        conn.commit()
    return name


def _cell(grid: dict, dow: int, hour: int) -> dict:
    return next(item for item in grid["cells"] if item["dow"] == dow and item["hour"] == hour)


def _observe(world, ns: str, kind: str, value: float, when: datetime, *, source: str = "own_writing") -> dict:
    response = world["client"].post(
        "/lar/v1/rhythm/observations",
        headers=_headers(world, ns),
        json={"source": source, "kind": kind, "value": value, "observed_at": when.strftime("%Y-%m-%dT%H:%M:%SZ")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _grid(world, ns: str) -> dict:
    response = world["client"].get("/lar/v1/rhythm/grid", headers=_headers(world, ns))
    assert response.status_code == 200, response.text
    return response.json()


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT envelope::text FROM lar.events WHERE ns = %s ORDER BY time, id",
            (ns,),
        ).fetchall()
    return "\n".join(row[0] for row in rows)


def test_weights_prior_and_signal_direction():
    assert W_LENGTH == 0.3
    assert W_SPEED == 0.3
    assert W_INV_ERROR == 0.4
    assert sum(uniform_prior()) == 0
    assert len(uniform_prior()) == CELLS
    longer = score_cells(
        [
            {"dow": 0, "hour": 9, "kind": "length", "value": 20},
            {"dow": 0, "hour": 15, "kind": "length", "value": 200},
        ],
        None,
    )
    assert longer[0 * 24 + 15]["focus_score"] > longer[0 * 24 + 9]["focus_score"]
    faster = score_cells(
        [
            {"dow": 1, "hour": 9, "kind": "decision", "value": 5},
            {"dow": 1, "hour": 16, "kind": "decision", "value": 90},
        ],
        None,
    )
    assert faster[1 * 24 + 9]["focus_score"] > faster[1 * 24 + 16]["focus_score"]
    cleaner = score_cells(
        [
            {"dow": 2, "hour": 10, "kind": "error", "value": 0.05},
            {"dow": 2, "hour": 18, "kind": "error", "value": 0.8},
        ],
        None,
    )
    assert cleaner[2 * 24 + 10]["focus_score"] > cleaner[2 * 24 + 18]["focus_score"]
    start = datetime(2026, 1, 5, 0, 15, tzinfo=timezone.utc)
    observations = []
    for dow in range(7):
        for hour in range(24):
            observations.append({
                "kind": "decision",
                "dow": dow,
                "hour": hour,
                "value": 5.0 if dow in (1, 2, 3) and hour in (9, 10, 11) else 80.0,
                "observed_at": start + timedelta(days=dow, hours=hour),
            })
    observations.append({
        "kind": "length",
        "dow": 0,
        "hour": 0,
        "value": 40,
        "observed_at": start + FOUR_WEEKS,
    })
    window = fastest_window(observations)
    assert window is not None
    assert (window["dow_start"], window["dow_end"], window["hour_start"], window["hour_end"]) == (1, 3, 9, 12)
    assert "Tue–Thu 09–12" in card_text(window)
    assert history_ready(observations) is True
    assert history_ready(observations[:-1]) is False


def test_uniform_prior_is_visible_until_bootstrap_exists(world):
    ns = _ns(world["url"])
    grid = _grid(world, ns)
    assert grid["prior"] == "uniform"
    assert grid["version"] == 0
    assert grid["proposed_version"] is None
    assert grid["weeks_ready"] is False
    assert len(grid["cells"]) == CELLS
    assert all(cell["focus_score"] == 0 and cell["band"] == "steady" and cell["source"] == "model" for cell in grid["cells"])
    feeds = world["client"].get("/lar/v1/rhythm/feeds", headers=_headers(world, ns))
    assert feeds.status_code == 200, feeds.text
    assert all(item["delta"] == 0 for item in feeds.json()["interrupt_cost_delta"])
    assert feeds.json()["applied"] is False
    prior = [0.4] * CELLS
    with psycopg.connect(world["url"]) as conn:
        conn.execute(
            "UPDATE lar.namespaces SET settings = %s::jsonb WHERE ns = %s",
            (json.dumps({"rhythm_prior": prior}), ns),
        )
        conn.commit()
    boot = _grid(world, ns)
    assert boot["prior"] == "bootstrap"
    assert all(cell["focus_score"] == pytest.approx(0.4) and cell["band"] == "high_focus" for cell in boot["cells"])


def test_other_people_and_prose_are_refused(world):
    ns = _ns(world["url"])
    refused = world["client"].post(
        "/lar/v1/rhythm/observations",
        headers=_headers(world, ns),
        json={"source": "roommate", "kind": "length", "value": 12, "observed_at": "2026-01-05T09:15:00Z"},
    )
    assert refused.status_code == 403
    prose = world["client"].post(
        "/lar/v1/rhythm/observations",
        headers=_headers(world, ns),
        json={
            "source": "own_writing",
            "kind": "length",
            "value": 12,
            "text": "their private sentence",
            "observed_at": "2026-01-05T09:15:00Z",
        },
    )
    assert prose.status_code == 422
    with psycopg.connect(world["url"]) as conn:
        count = conn.execute("SELECT count(*) FROM lar.rhythm_observations WHERE ns = %s", (ns,)).fetchone()[0]
    assert count == 0


def test_no_monthly_card_before_four_weeks(world):
    ns = _ns(world["url"])
    start = datetime(2026, 3, 2, 9, 15, tzinfo=timezone.utc)
    _observe(world, ns, "decision", 5, start)
    _observe(world, ns, "decision", 5, start + timedelta(days=27))
    suggestion = world["client"].post("/lar/v1/rhythm/suggestions", headers=_headers(world, ns))
    assert suggestion.status_code == 200, suggestion.text
    body = suggestion.json()
    assert body["status"] == "withheld"
    assert body["reason"] == "insufficient_history"
    assert body["card"] is None
    assert body["applied"] is False
    assert body["proposal_ids"] == []
    decided = world["client"].post(
        f"/lar/v1/rhythm/suggestions/{body['suggestion_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert decided.status_code == 409
    blob = _envelopes(world["url"], ns)
    assert "want deep-work" not in blob
    assert "insufficient_history" in blob


def test_suggestion_confirms_into_pending_proposals_only(world):
    ns = _ns(world["url"])
    start = datetime(2026, 1, 5, 0, 15, tzinfo=timezone.utc)
    for dow in range(7):
        for hour in range(24):
            _observe(
                world,
                ns,
                "decision",
                5.0 if dow in (1, 2, 3) and hour in (9, 10, 11) else 80.0,
                start + timedelta(days=dow, hours=hour),
            )
    _observe(world, ns, "length", 40, start + FOUR_WEEKS)
    before = _grid(world, ns)
    assert before["weeks_ready"] is True
    assert before["version"] == 0
    suggestion = world["client"].post("/lar/v1/rhythm/suggestions", headers=_headers(world, ns))
    assert suggestion.status_code == 200, suggestion.text
    body = suggestion.json()
    assert body["status"] == "proposed"
    assert body["card"] == "Your decisions are fastest Tue–Thu 09–12; want deep-work blocks there?"
    assert body["applied"] is False
    assert body["proposal_ids"] == []
    blocked = world["client"].post(
        f"/lar/v1/rhythm/suggestions/{body['suggestion_id']}/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"decision": "accept"},
    )
    assert blocked.status_code == 403
    acted = world["client"].post(
        f"/lar/v1/rhythm/suggestions/{body['suggestion_id']}/decision",
        headers=_headers(world, ns, act={"scope": "turn", "sub": "owner", "origin_jti": "j", "exp": int(time.time()) + 30}),
        json={"decision": "accept"},
    )
    assert acted.status_code in {401, 403}
    accepted = world["client"].post(
        f"/lar/v1/rhythm/suggestions/{body['suggestion_id']}/decision",
        headers=_headers(world, ns),
        json={"decision": "accept"},
    )
    assert accepted.status_code == 200, accepted.text
    done = accepted.json()
    assert done["status"] == "confirmed"
    assert done["applied"] is False
    assert len(done["proposal_ids"]) == 2
    assert _grid(world, ns)["version"] == 0
    with psycopg.connect(world["url"]) as conn:
        rows = conn.execute(
            "SELECT tool, status FROM lar.proposals WHERE ns = %s ORDER BY tool",
            (ns,),
        ).fetchall()
    assert rows == [("rhythm.deepwork_window", "pending"), ("rhythm.sched_block", "pending")]
    blob = _envelopes(world["url"], ns)
    assert "want deep-work" not in blob
    assert "Tue" not in blob
    assert "lar.rhythm.suggestion" in blob


def test_paint_stays_proposed_until_edge_writes_next_version(world):
    ns = _ns(world["url"])
    painted = world["client"].post(
        "/lar/v1/rhythm/paint",
        headers=_headers(world, ns),
        json={"cells": [{"dow": 0, "hour": 9, "focus_score": 1.0}]},
    )
    assert painted.status_code == 200, painted.text
    assert painted.json()["proposed_version"] == 1
    assert painted.json()["applied"] is False
    assert _cell(painted.json(), 0, 9)["focus_score"] == 0
    assert _cell(painted.json(), 0, 9)["source"] == "model"
    feeds = world["client"].get("/lar/v1/rhythm/feeds", headers=_headers(world, ns)).json()
    assert next(item["delta"] for item in feeds["interrupt_cost_delta"] if item["dow"] == 0 and item["hour"] == 9) == 0
    denied = world["client"].post(
        "/lar/v1/rhythm/paint/decision",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"decision": "accept", "version": 1},
    )
    assert denied.status_code == 403
    assert _grid(world, ns)["version"] == 0
    accepted = world["client"].post(
        "/lar/v1/rhythm/paint/decision",
        headers=_headers(world, ns),
        json={"decision": "accept", "version": 1},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["version"] == 1
    morning = _cell(accepted.json(), 0, 9)
    assert morning["focus_score"] == 1
    assert morning["band"] == "high_focus"
    assert morning["source"] == "owner"
    assert morning["constrained"] is True
    assert morning["model_focus_score"] == 0
    feeds = world["client"].get("/lar/v1/rhythm/feeds", headers=_headers(world, ns)).json()
    assert next(item["delta"] for item in feeds["interrupt_cost_delta"] if item["dow"] == 0 and item["hour"] == 9) == INTERRUPT_DELTA
    again = world["client"].post(
        "/lar/v1/rhythm/paint",
        headers=_headers(world, ns),
        json={"cells": [{"dow": 2, "hour": 11, "focus_score": 1.0}]},
    )
    assert again.status_code == 200, again.text
    assert again.json()["proposed_version"] == 2
    assert _cell(_grid(world, ns), 2, 11)["source"] == "model"
    rejected = world["client"].post(
        "/lar/v1/rhythm/paint/decision",
        headers=_headers(world, ns),
        json={"decision": "reject", "version": 2},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["version"] == 1
    assert _cell(rejected.json(), 2, 11)["source"] == "model"
    assert _cell(rejected.json(), 0, 9)["constrained"] is True
    blob = _envelopes(world["url"], ns)
    assert "lar.rhythm.edited" in blob
    assert "Mornings" not in blob


def test_missing_identity_is_401(world):
    response = world["client"].get("/lar/v1/rhythm/grid")
    assert response.status_code == 401
    named = world["client"].post(
        "/lar/v1/rhythm/paint/decision",
        headers={"X-Lar-NS": "alpha"},
        json={"decision": "accept", "version": 1},
    )
    assert named.status_code == 401


def test_rhythm_rls_hides_other_namespaces(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    _observe(world, left, "length", 30, datetime(2026, 4, 6, 10, 0, tzinfo=timezone.utc))
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.rhythm_observations").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.rhythm_observations").fetchone()[0]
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
    source = (ROOT / "lar-core/rhythm.py").read_text(encoding="utf-8")
    assert "import scheduler" not in source
    assert "import deepwork" not in source
    assert "import attention" not in source
    assert "host/floor" not in source
    router = (ROOT / "lar-core/routers/s13_rhythm.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(not path.endswith("/confirm") for path in routes)
    migrations = ROOT / "personal-assistant/lar/migrations"
    assert (migrations / "023_rhythm.sql").is_file()
    assert (migrations / "023_rhythm.down.sql").is_file()
    assert (migrations / "023_rhythm.manifest.yaml").is_file()
    assert sorted(path.name for path in migrations.glob("011*")) == [
        "011_circadian.down.sql",
        "011_circadian.manifest.yaml",
        "011_circadian.sql",
    ]
    spec = importlib.util.spec_from_file_location(
        "ns_rls_rhythm", ROOT / "tests/contracts/test_migration_ns_rls.py"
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
    sql = (migrations / "023_rhythm.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 3
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 3
    assert sql.count("USING (lar.ns_visible(ns))") == 3
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "023_rhythm.down.sql").read_text(encoding="utf-8")
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
