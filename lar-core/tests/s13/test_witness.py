"""S13.3 accountable witness. Ephemeral Postgres only. Not the live database.

Signing goes through the fake wrapper, which still enforces the real rate
limit, the hash chain, and the anchor check. No witness key is generated.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from ulid import ULID

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from witness import SCHEMA_ID, canonical_bytes, content_hash, genesis_hash

ROOT = Path(__file__).resolve().parents[3]
FAKE = ROOT / "lar-core/tests/s13/fake_witness_sign.py"
WRAPPER = ROOT / "host/libexec/lar-witness-sign"
ANCHOR = ROOT / "host/floor/libexec/witness-anchor.sh"
SCHEMA = json.loads((ROOT / "personal-assistant/lar/schemas/witness.json").read_text(encoding="utf-8"))
HEAD_RE = re.compile(
    r'^\{"ns":"([A-Za-z0-9_.:-]{1,128})","seq":(0|[1-9][0-9]*),'
    r'"head_hash":"(sha256:[0-9a-f]{64})","ts":"([0-9]{4}-[0-9]{2}-[0-9]{2}T'
    r'[0-9]{2}:[0-9]{2}:[0-9]{2}Z)"\}\n?$'
)
ASK = "Ask for a written title before signing the offer."
CHOSE = "Signed after the title was written down."
SUMMARY = "offer letter v2"
KEPT = (
    "rhythm.py",
    "semdiff.py",
    "lang.py",
    "ritual.py",
    "health.py",
    "diagnose.py",
    "witness.py",
)
ABSENT = ("prep.py", "simulate.py", "road.py")


def _minisign() -> str:
    found = shutil.which("minisign")
    if found:
        return found
    fallback = Path.home() / ".local/bin/minisign"
    if fallback.is_file():
        return str(fallback)
    pytest.fail("minisign is required to verify the test anchor pubkey")


def _docker() -> None:
    if not shutil.which("docker"):
        pytest.fail("S13.3 tests need ephemeral Postgres; docker is not available")


def _wait(url: str) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.Error:
            time.sleep(0.5)
    pytest.fail("ephemeral Postgres did not become ready")


def _start_postgres() -> tuple[str, str]:
    _docker()
    base = int(os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55760"))
    last = ""
    for offset in range(8):
        port = base + offset
        container = f"lar-s133-pg-{port}"
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        started = subprocess.run(
            [
                "docker", "run", "-d", "--rm", "--name", container,
                "-e", "POSTGRES_PASSWORD=lar_s133_test",
                "-e", "POSTGRES_DB=lar",
                "-p", f"127.0.0.1:{port}:5432",
                "postgres:15-alpine",
            ],
            capture_output=True,
            check=False,
        )
        if started.returncode == 0:
            return container, f"postgresql://postgres:lar_s133_test@127.0.0.1:{port}/lar"
        last = started.stderr.decode("utf-8", errors="replace")
        lowered = last.lower()
        if "already" in lowered or "address already in use" in lowered:
            continue
        pytest.fail(last)
    pytest.skip(f"postgres port collision is not a product failure: {last}")


@pytest.fixture(scope="module")
def witness_pg() -> str:
    container, url = _start_postgres()
    try:
        _wait(url)
        mig = ROOT / "personal-assistant/lar/migrations"
        with psycopg.connect(url) as conn:
            for name in (
                "000_ledger.sql",
                "001_bus.sql",
                "001b_namespaces.sql",
                "007_trust.sql",
                "026_witness.sql",
            ):
                conn.execute((mig / name).read_text(encoding="utf-8"))
            conn.commit()
    except Exception:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        raise
    yield url
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("witness-home")


@pytest.fixture(scope="module")
def world(witness_pg: str, home: Path):
    previous = {
        key: os.environ.get(key)
        for key in (
            "LAR_DATABASE_URL",
            "LAR_REPO_ROOT",
            "LAR_SCHEDULER_DISABLE",
            "LAR_WITNESS_WRAPPER",
            "LAR_WITNESS_HEAD_DIR",
            "LAR_WITNESS_LOG",
            "LAR_WITNESS_ANCHORS",
            "LAR_WITNESS_ANCHOR_PUB",
            "LAR_FLOOR_MINISIGN",
            "LAR_WITNESS_FAKE",
            "LAR_WITNESS_ALLOW_HOST",
        )
    }
    os.environ["LAR_DATABASE_URL"] = witness_pg
    os.environ["LAR_REPO_ROOT"] = str(ROOT)
    os.environ["LAR_SCHEDULER_DISABLE"] = "1"
    os.environ["LAR_WITNESS_WRAPPER"] = str(FAKE)
    os.environ["LAR_WITNESS_HEAD_DIR"] = str(home / "head")
    os.environ["LAR_WITNESS_LOG"] = str(home / "signatures.jsonl")
    os.environ["LAR_WITNESS_ANCHORS"] = str(home / "anchors.jsonl")
    os.environ["LAR_WITNESS_ANCHOR_PUB"] = str(home / "anchor.pub")
    os.environ["LAR_FLOOR_MINISIGN"] = _minisign()
    os.environ.pop("LAR_WITNESS_FAKE", None)
    os.environ.pop("LAR_WITNESS_ALLOW_HOST", None)
    lar_bus._SCHEMA_CACHE = None
    private = Ed25519PrivateKey.generate()
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"svc:mcp_gateway": private.public_key(), "edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    client = TestClient(app)
    yield {"url": witness_pg, "client": client, "private": private, "edge": edge, "home": home}
    client.close()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _token(private, ns: str, *, iss: str, sub: str | None = None, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub if sub is not None else ("owner" if iss == "edge" else iss),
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


def _headers(world, ns: str, *, iss: str = "edge", sub: str | None = None, act: dict | None = None) -> dict[str, str]:
    key = world["edge"] if iss == "edge" else world["private"]
    return {"X-Lar-Identity": _token(key, ns, iss=iss, sub=sub, act=act), "X-Lar-NS": ns}


def _ns(url: str, *, kind: str = "person", principals: list[str] | None = None) -> str:
    if kind == "joint":
        name = "joint:j" + uuid.uuid4().hex[:8]
    else:
        name = "w" + uuid.uuid4().hex[:8]
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO lar.namespaces (ns, kind, principals) VALUES (%s, %s, %s)",
            (name, kind, principals or ["owner"]),
        )
        conn.commit()
    return name


def _body(decision_id: str, category: str = "employment", *, prose: bool = False) -> dict:
    body = {
        "decision_id": decision_id,
        "category": category,
        "decided_at": "2026-12-06T00:00:00Z",
    }
    if prose:
        body.update(
            {
                "information_available": [
                    {"ref": "event:offer-v2", "summary": SUMMARY, "class": "sensitive"},
                ],
                "recommendation": {
                    "by": "lar",
                    "text": ASK,
                    "confidence": "medium",
                    "ref": "activity:rec-1",
                },
                "dissent": [{"dissent_id": "ds_01", "raised": True, "owner_choice": "proceed"}],
                "simulation_ref": "sim_01",
                "choice": {"by": "owner", "text": CHOSE, "ref": "proposal:p1"},
                "road_not_taken_refs": ["rn_01"],
            }
        )
    return body


def _opt(world, ns: str, category: str, *, iss: str = "edge", sub: str | None = None):
    return world["client"].post(
        "/lar/v1/witness/opt-in",
        headers=_headers(world, ns, iss=iss, sub=sub),
        json={"category": category},
    )


def _record(world, ns: str, decision_id: str, category: str = "employment", *, prose: bool = False, iss: str = "edge"):
    return world["client"].post(
        "/lar/v1/witness",
        headers=_headers(world, ns, iss=iss),
        json=_body(decision_id, category, prose=prose),
    )


def _envelopes(url: str, ns: str) -> str:
    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT envelope::text FROM lar.events WHERE ns = %s", (ns,)).fetchall()
    return "\n".join(row[0] for row in rows)


def _chain_record(ns: str, prev: str, number: int) -> tuple[dict, bytes]:
    record = {
        "witness_id": "wr_" + str(ULID()),
        "ns": ns,
        "decision_id": f"d{number}",
        "category": "employment",
        "prev_hash": prev,
    }
    record["hash"] = content_hash(record)
    return record, canonical_bytes(record)


def _sign(wrapper: Path, ns: str, payload: bytes, env: dict[str, str]) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(wrapper), "--ns", ns],
        input=payload,
        capture_output=True,
        env=env,
        check=False,
    )
    try:
        body = json.loads(proc.stdout.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        body = {"raw": proc.stdout.decode("utf-8", errors="replace"), "err": proc.stderr.decode("utf-8", errors="replace")}
    return proc.returncode, body


def _wrapper_env(tmp: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["LAR_WITNESS_HEAD_DIR"] = str(tmp / "head")
    env["LAR_WITNESS_LOG"] = str(tmp / "signatures.jsonl")
    env["LAR_WITNESS_ANCHORS"] = str(tmp / "anchors.jsonl")
    env["LAR_WITNESS_ANCHOR_PUB"] = str(tmp / "anchor.pub")
    env.pop("LAR_WITNESS_FAKE", None)
    env.pop("LAR_WITNESS_ALLOW_HOST", None)
    return env


def test_fake_wrapper_enforces_rate_limit_chain_and_parks_the_key(tmp_path: Path):
    env = _wrapper_env(tmp_path)
    ns = "rate" + uuid.uuid4().hex[:8]
    prev = genesis_hash(ns)
    first_hash = ""
    for number in range(60):
        _record_body, payload = _chain_record(ns, prev, number)
        code, body = _sign(FAKE, ns, payload, env)
        assert code == 0, body
        assert body["unanchored"] is True
        assert body["key_id"] == "fake-witness"
        if number == 0:
            first_hash = body["head_hash"]
        if number == 1:
            assert json.loads(payload)["prev_hash"] == first_hash
        prev = body["head_hash"]
    head = (tmp_path / "head" / f"{ns}.json").read_text(encoding="utf-8")
    assert HEAD_RE.fullmatch(head)
    assert '"seq":60' in head
    _record_body, payload = _chain_record(ns, prev, 60)
    code, body = _sign(FAKE, ns, payload, env)
    assert code == 2
    assert body["code"] == "RATE_LIMITED"
    assert (tmp_path / "head" / f"{ns}.json").read_text(encoding="utf-8") == head

    other = "fork" + uuid.uuid4().hex[:8]
    _bad, bad_payload = _chain_record(other, "sha256:" + ("ab" * 32), 0)
    code, body = _sign(FAKE, other, bad_payload, env)
    assert code == 2 and body["code"] == "CHAIN_REJECTED"
    assert not (tmp_path / "head" / f"{other}.json").exists()
    _good, good_payload = _chain_record(other, genesis_hash(other), 0)
    code, body = _sign(FAKE, other, good_payload, env)
    assert code == 0 and body["seq"] == 1 and body["unanchored"] is True

    parked = tmp_path / "parked"
    parked_env = _wrapper_env(parked)
    before = Path("/var/lib/lar-witness/keys").exists()
    code, body = _sign(WRAPPER, "parkedns", b"{}", parked_env)
    assert code == 2 and body["code"] == "WITNESS_KEY_PARKED"
    assert not parked.exists() or not any(path.is_file() for path in parked.rglob("*"))
    assert Path("/var/lib/lar-witness/keys").exists() is before
    source = "\n".join(
        line for line in WRAPPER.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("#")
    )
    assert "-G" not in source
    assert "-Sm" not in source
    assert "-Vm" in source
    assert str(tmp_path).startswith("/var/lib") is False


def test_opt_in_stays_off_until_edge_and_a_non_owner_cannot_read(world):
    ns = _ns(world["url"])
    missing = world["client"].post("/lar/v1/witness", json=_body("d_early"))
    assert missing.status_code == 401
    early = _record(world, ns, "d_early")
    assert early.status_code == 403 and early.json()["detail"] == "CATEGORY_OFF"
    denied = _opt(world, ns, "employment", iss="svc:mcp_gateway")
    assert denied.status_code == 403
    state = world["client"].get("/lar/v1/witness/opt-in", headers=_headers(world, ns))
    assert state.status_code == 200
    flags = {item["category"]: item["on"] for item in state.json()["categories"]}
    assert flags["employment"] is False and flags["medical"] is False

    opted = _opt(world, ns, "employment")
    assert opted.status_code == 200 and opted.json()["on"] is True
    medical = _record(world, ns, "d_med", "medical")
    assert medical.status_code == 403 and medical.json()["detail"] == "CATEGORY_OFF"
    created = _record(world, ns, "d_offer", prose=True)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["schema"] == SCHEMA_ID
    assert body["unanchored"] is True
    assert body["prev_hash"] == genesis_hash(ns)
    Draft202012Validator(SCHEMA).validate(body["record"])
    assert ASK not in json.dumps(body["record"])
    assert CHOSE not in json.dumps(body["record"])
    assert SUMMARY not in json.dumps(body["record"])
    assert body["record"]["recommendation"]["text_ref"].startswith("lar://witness/")

    second = _record(world, ns, "d_follow")
    assert second.status_code == 200, second.text
    assert second.json()["prev_hash"] == body["hash"]
    assert second.json()["unanchored"] is True
    assert second.json()["seq"] == body["seq"] + 1

    witness_id = body["witness_id"]
    owner = world["client"].get(f"/lar/v1/witness/{witness_id}", headers=_headers(world, ns))
    assert owner.status_code == 200
    assert owner.json()["prose"]["recommendation"] == ASK
    assert owner.json()["prose"]["choice"] == CHOSE
    stranger = world["client"].get(
        f"/lar/v1/witness/{witness_id}",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
    )
    assert stranger.status_code == 403 and stranger.json()["detail"] == "NOT_OWNER"
    intruder = world["client"].get(
        f"/lar/v1/witness/{witness_id}",
        headers=_headers(world, ns, sub="intruder"),
    )
    assert intruder.status_code == 403 and intruder.json()["detail"] == "NOT_OWNER"
    exported = world["client"].post(
        "/lar/v1/witness/export",
        headers=_headers(world, ns, iss="svc:mcp_gateway"),
        json={"ids": [witness_id]},
    )
    assert exported.status_code == 403
    owner_export = world["client"].post(
        "/lar/v1/witness/export",
        headers=_headers(world, ns),
        json={"ids": [witness_id, second.json()["witness_id"]]},
    )
    assert owner_export.status_code == 200, owner_export.text
    bundle = owner_export.json()
    assert bundle["schema"] == SCHEMA_ID
    assert f"{witness_id}.minisig" in bundle["files"]
    assert bundle["prose"][witness_id]["recommendation"] == ASK
    assert bundle["signatures"][0]["unanchored"] is True
    assert bundle["anchors"] == []

    envelopes = _envelopes(world["url"], ns)
    assert "lar.witness.recorded" in envelopes
    assert "lar.witness.exported" in envelopes
    assert ASK not in envelopes and CHOSE not in envelopes and SUMMARY not in envelopes
    head = (world["home"] / "head" / f"{ns}.json").read_text(encoding="utf-8")
    log = (world["home"] / "signatures.jsonl").read_text(encoding="utf-8")
    assert ASK not in head and ASK not in log
    assert HEAD_RE.fullmatch(head)
    with psycopg.connect(world["url"]) as conn:
        prose, stored, why = conn.execute(
            """
            SELECT r.prose::text, r.record::text, a.why
            FROM lar.witness_records r
            JOIN lar.activity a ON a.ns = r.ns AND a.target = r.witness_id
            WHERE r.ns = %s AND r.witness_id = %s
            """,
            (ns, witness_id),
        ).fetchone()
    assert ASK in prose and ASK not in stored
    assert why == "witness_sign"
    assert not (Path("/var/lib/lar-witness/head") / f"{ns}.json").exists()


def test_anchor_verifies_with_a_test_pubkey_and_export_includes_it(world):
    ns = _ns(world["url"])
    assert _opt(world, ns, "employment").status_code == 200
    first = _record(world, ns, "d_before", prose=True)
    assert first.status_code == 200 and first.json()["unanchored"] is True
    home = world["home"]
    pub = home / "anchor.pub"
    secret = home / "anchor.key"
    subprocess.run([_minisign(), "-G", "-p", str(pub), "-s", str(secret), "-W"], check=True, capture_output=True)
    env = os.environ.copy()
    env.update(
        {
            "LAR_WITNESS_HEAD_DIR": str(home / "head"),
            "LAR_WITNESS_ANCHORS": str(home / "anchors.jsonl"),
            "LAR_FLOOR_ANCHOR_KEY": str(secret),
            "LAR_FLOOR_MINISIGN": _minisign(),
            "LAR_WITNESS_ROOT": str(ROOT),
            "LAR_FLOOR_LIB": str(ROOT / "host/floor/libexec"),
            "LAR_FLOOR_ALERT_LOG": str(home / "alerts.jsonl"),
            "LAR_FLOOR_STATE_DIR": str(home / "state"),
        }
    )
    anchored = subprocess.run(["bash", str(ANCHOR)], check=False, capture_output=True, text=True, env=env)
    assert anchored.returncode == 0, anchored.stderr
    lines = [
        json.loads(line)
        for line in (home / "anchors.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("ns") == ns
    ]
    assert lines and lines[-1]["head_hash"] == first.json()["hash"]
    _verify_anchor(lines[-1], pub)
    nxt = _record(world, ns, "d_after")
    assert nxt.status_code == 200, nxt.text
    assert nxt.json()["unanchored"] is False
    assert nxt.json()["prev_hash"] == first.json()["hash"]

    owner_export = world["client"].post(
        "/lar/v1/witness/export",
        headers=_headers(world, ns),
        json={"range": {"from_seq": 1, "to_seq": 2}},
    )
    assert owner_export.status_code == 200, owner_export.text
    bundle = owner_export.json()
    assert bundle["anchors"][-1]["head_hash"] == first.json()["hash"]
    assert "minisign public key" in bundle["anchor_pub"]
    assert bundle["files"]["anchor.pub"] == bundle["anchor_pub"]
    assert bundle["signatures"][0]["unanchored"] is True
    assert bundle["signatures"][1]["unanchored"] is False
    assert ASK not in _envelopes(world["url"], ns)

    saved = pub.read_bytes()
    other_pub = home / "other.pub"
    other_key = home / "other.key"
    subprocess.run(
        [_minisign(), "-G", "-p", str(other_pub), "-s", str(other_key), "-W"],
        check=True,
        capture_output=True,
    )
    pub.write_bytes(other_pub.read_bytes())
    refused = _record(world, ns, "d_bad_anchor")
    assert refused.status_code == 409 and refused.json()["detail"] == "ANCHOR_UNVERIFIED"
    pub.write_bytes(saved)
    assert not (Path("/var/lib/lar-floor/witness/anchors.jsonl")).exists() or ns not in Path(
        "/var/lib/lar-floor/witness/anchors.jsonl"
    ).read_text(encoding="utf-8")


def _verify_anchor(row: dict, pub: Path) -> None:
    left, right = row["sig"].split("_", 1)
    payload = f"{row['ns']}|{row['seq']}|{row['head_hash']}|{row['ts']}".encode("ascii")
    minisig = (
        "untrusted comment: signature from minisign secret key\n"
        f"{left}\n"
        "trusted comment: lar-floor-anchor\n"
        f"{right}\n"
    )
    body = pub.parent / "check.txt"
    signature = pub.parent / "check.minisig"
    body.write_bytes(payload)
    signature.write_text(minisig, encoding="utf-8")
    verified = subprocess.run(
        [_minisign(), "-Vm", str(body), "-x", str(signature), "-p", str(pub)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert verified.returncode == 0, verified.stderr


def test_joint_namespace_stays_closed_until_every_member_opts_in(world):
    ns = _ns(world["url"], kind="joint", principals=["owner", "ada"])
    assert _opt(world, ns, "legal", sub="owner").json()["on"] is False
    refused = _record(world, ns, "d_joint", "legal")
    assert refused.status_code == 403 and refused.json()["detail"] == "JOINT_OPT_IN"
    assert _opt(world, ns, "legal", sub="ada").json()["on"] is True
    created = _record(world, ns, "d_joint", "legal")
    assert created.status_code == 200, created.text
    owner = world["client"].get(
        f"/lar/v1/witness/{created.json()['witness_id']}",
        headers=_headers(world, ns),
    )
    assert owner.status_code == 200
    outsider = world["client"].get(
        f"/lar/v1/witness/{created.json()['witness_id']}",
        headers=_headers(world, ns, sub="intruder"),
    )
    assert outsider.status_code == 403 and outsider.json()["detail"] == "NOT_OWNER"


def test_rls_hides_another_namespace(world):
    left = _ns(world["url"])
    right = _ns(world["url"])
    assert _opt(world, left, "housing").status_code == 200
    assert _record(world, left, "d_house", "housing").status_code == 200
    with psycopg.connect(world["url"]) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (right,))
            hidden = conn.execute("SELECT count(*) FROM lar.witness_records").fetchone()[0]
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (left,))
            visible = conn.execute("SELECT count(*) FROM lar.witness_records").fetchone()[0]
    assert hidden == 0
    assert visible == 1


def test_slice_keeps_its_boundary():
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = text.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in KEPT:
        assert name in copied
        assert (ROOT / "lar-core" / name).is_file()
    for name in ABSENT:
        assert name not in copied
        assert not (ROOT / "lar-core" / name).exists()
    app = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    chunk = app.split("def create_app", 1)[1][:500]
    assert "reset()" in chunk and chunk.find("reset()") < chunk.find("load_stages")
    router = (ROOT / "lar-core/routers/s13_witness.py").read_text(encoding="utf-8")
    routes = re.findall(r"@router\.(?:get|post)\(\s*\"([^\"]+)\"", router)
    assert routes
    assert all(path.startswith("/lar/v1/") and not path.endswith("/confirm") for path in routes)
    source = (ROOT / "lar-core/witness.py").read_text(encoding="utf-8")
    assert "import redis" not in source and "host/floor" not in source
    stage = (ROOT / "lar-core/stages/s13_witness.py").read_text(encoding="utf-8")
    assert '"slot": "witness_sign"' in stage
    assert '"owner": "S13.3"' in stage
    assert "canary" not in stage and "clearance" not in stage
    assert '"slot": "canary"' in (ROOT / "lar-core/stages/s9_canary.py").read_text(encoding="utf-8")
    assert '"slot": "clearance"' in (ROOT / "lar-core/stages/s11_clearance.py").read_text(encoding="utf-8")
    migrations = ROOT / "personal-assistant/lar/migrations"
    sql = (migrations / "026_witness.sql").read_text(encoding="utf-8")
    assert sql.count("ns text NOT NULL") == 2
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 2
    assert sql.count("USING (lar.ns_visible(ns))") == 2
    assert "CREATE FUNCTION" not in sql
    assert "DROP FUNCTION" not in (migrations / "026_witness.down.sql").read_text(encoding="utf-8")
    assert (migrations / "026_witness.sql").is_file()
    assert (migrations / "026_witness.down.sql").is_file()
    assert (migrations / "026_witness.manifest.yaml").is_file()
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    for prefix in ("/lar/", "/d/"):
        block = re.search(rf"location\s+{re.escape(prefix)}\s*\{{([^}}]*)\}}", nginx, re.DOTALL)
        assert block and "rewrite " not in block.group(1)
