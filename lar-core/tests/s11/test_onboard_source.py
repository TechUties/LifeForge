"""S11.3 conversational source onboarding. Nothing is stored before an edge confirm."""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import secrets as lar_secrets
from app import create_app
from identity import IdentityVerifier, sign_token
from onboard_source import (
    AttemptVault,
    Machine,
    OnboardDeferred,
    OnboardError,
    fixture_portal,
)

ROOT = Path(__file__).resolve().parents[3]
KEK = b"k" * 32
PASSWORD = "placeholder-portal-secret"
TITLES = ("Algebra result", "Week timetable", "Account IBAN GB82WEST12345698765432")


class RedisSpy:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def set(self, *args: object, **kwargs: object) -> None:
        self.calls.append("set")

    def xadd(self, *args: object, **kwargs: object) -> None:
        self.calls.append("xadd")


@pytest.fixture(scope="session")
def onboard_pg(bus_pg: str) -> str:
    mig = ROOT / "personal-assistant/lar/migrations"
    with psycopg.connect(bus_pg) as conn:
        if conn.execute("SELECT to_regclass('lar.class_records')").fetchone()[0] is None:
            conn.execute((mig / "016_classification.sql").read_text(encoding="utf-8"))
        if conn.execute("SELECT to_regclass('lar.source_onboarding')").fetchone()[0] is None:
            conn.execute((mig / "017_sources.sql").read_text(encoding="utf-8"))
        conn.commit()
    return bus_pg


@pytest.fixture()
def registry(tmp_path: Path) -> Path:
    root = tmp_path / "registry"
    root.mkdir()
    return root


@pytest.fixture()
def machine(onboard_pg: str, registry: Path) -> tuple[Machine, psycopg.Connection, RedisSpy]:
    conn = psycopg.connect(onboard_pg)
    redis = RedisSpy()
    onboard = Machine(conn, KEK, registry_root=registry, vault=AttemptVault(), redis=redis)
    try:
        yield onboard, conn, redis
    finally:
        conn.close()


def _ns() -> str:
    return "ns" + uuid.uuid4().hex[:8]


def _source() -> str:
    return "uni-portal-" + uuid.uuid4().hex[:8]


def _secrets(conn: psycopg.Connection, ns: str) -> list[tuple]:
    return conn.execute(
        "SELECT id, encode(ciphertext, 'escape'), revoked_at IS NOT NULL FROM lar.secrets WHERE ns = %s",
        (ns,),
    ).fetchall()


def _row(conn: psycopg.Connection, attempt: str) -> tuple:
    return conn.execute(
        """
        SELECT state, sync_started, enabled, credential_ref, samples_discarded
        FROM lar.source_onboarding WHERE id = %s
        """,
        (attempt,),
    ).fetchone()


def _events(conn: psycopg.Connection, ns: str) -> str:
    rows = conn.execute(
        "SELECT envelope::text FROM lar.events WHERE ns = %s AND type LIKE 'lar.onboard.source.%%'",
        (ns,),
    ).fetchall()
    return "\n".join(row[0] for row in rows)


def _drive(onboard: Machine, ns: str, source_id: str, *, default_class: str | None = None, tools: list[str] | None = None) -> dict:
    opened = onboard.request(ns, "I want my university portal in", principal="sebastian", iss="owui")
    assert opened["state"] == "IDENTIFIED"
    assert opened["template"] == "web_portal_playwright"
    assert opened["sync_started"] is False
    assert opened["enabled"] is False
    held = onboard.submit_credentials(
        ns,
        opened["id"],
        {
            "source_id": source_id,
            "host": "portal.example-university.ch",
            "username": "student",
            "secret": PASSWORD,
        },
        iss="edge",
    )
    assert held["state"] == "CREDENTIALS_PENDING"
    assert held["credential_ref"] is None
    reviewed = onboard.sandbox(ns, opened["id"], iss="edge")
    assert reviewed["state"] == "SCOPE_REVIEW"
    assert reviewed["samples_discarded"] is True
    assert reviewed["items_seen"] == 14
    assert onboard.samples == {}
    card = json.dumps(reviewed["card"])
    for title in TITLES:
        assert title not in card
    proposed = onboard.propose(
        ns,
        opened["id"],
        tier="read",
        iss="owui",
        principal="sebastian",
        default_class=default_class,
        tools=tools,
    )
    assert proposed["state"] == "PROPOSED"
    assert proposed["sync_started"] is False
    assert proposed["enabled"] is False
    assert proposed["credential_ref"] is None
    return proposed


def test_no_confirm_stores_nothing_and_starts_no_sync(machine: tuple[Machine, psycopg.Connection, RedisSpy]) -> None:
    onboard, conn, redis = machine
    ns = _ns()
    proposed = _drive(onboard, ns, _source())
    assert _secrets(conn, ns) == []
    state, sync_started, enabled, credential_ref, _discarded = _row(conn, proposed["id"])
    assert state == "PROPOSED"
    assert sync_started is False
    assert enabled is False
    assert credential_ref is None
    with pytest.raises(OnboardError) as sync:
        onboard.start_sync(ns, proposed["id"], iss="edge")
    assert sync.value.code == "SYNC_NOT_CONFIRMED"
    assert _row(conn, proposed["id"])[1] is False
    with pytest.raises(OnboardError) as owui:
        onboard.confirm(ns, proposed["id"], iss="owui", principal="sebastian")
    assert owui.value.code == "CONFIRM_NEEDS_EDGE"
    with pytest.raises(OnboardError) as acted:
        onboard.confirm(ns, proposed["id"], iss="edge", principal="sebastian", act={"scope": "onboard"})
    assert acted.value.code == "CONFIRM_NEEDS_EDGE"
    assert _secrets(conn, ns) == []
    assert redis.calls == []
    blob = _events(conn, ns) + json.dumps(_row(conn, proposed["id"]))
    assert PASSWORD not in blob
    for title in TITLES:
        assert title not in blob


def test_edge_confirm_reaches_stored_and_live_login_stays_deferred(
    machine: tuple[Machine, psycopg.Connection, RedisSpy],
) -> None:
    onboard, conn, redis = machine
    ns = _ns()
    source_id = _source()
    proposed = _drive(onboard, ns, source_id)
    stored = onboard.confirm(ns, proposed["id"], iss="edge", principal="sebastian")
    assert stored["state"] == "STORED"
    assert stored["enabled"] is True
    assert stored["sync_started"] is True
    assert stored["activation"] == "template"
    assert stored["credential_ref"].startswith("lar://secrets/")
    assert onboard.trace[proposed["id"]] == [
        "REQUESTED",
        "IDENTIFIED",
        "CREDENTIALS_PENDING",
        "SANDBOX_TESTING",
        "SCOPE_REVIEW",
        "PROPOSED",
        "CONFIRMED",
        "STORED",
    ]
    rows = _secrets(conn, ns)
    assert len(rows) == 1
    plaintext = json.loads(lar_secrets.get(conn, ns, rows[0][0], KEK))
    assert plaintext["secret"] == PASSWORD
    manifest = yaml.safe_load((onboard.registry_root / "connectors" / f"{source_id}.yaml").read_text(encoding="utf-8"))
    assert manifest["tier"] == "read"
    assert manifest["template"] == "web_portal_playwright"
    assert manifest["egress_hosts"] == ["portal.example-university.ch"]
    assert "secret" not in manifest
    assert PASSWORD not in json.dumps(manifest)
    assert not (onboard.registry_root / "connectors" / "drafts" / f"{source_id}.yaml").exists()
    blob = _events(conn, ns)
    assert "lar.onboard.source.confirmed" in blob
    assert PASSWORD not in blob
    assert redis.calls == []
    with pytest.raises(OnboardDeferred) as deferred:
        onboard.login_provider(ns, proposed["id"])
    assert deferred.value.code == "LIVE_PROVIDER_LOGIN"
    again = onboard.start_sync(ns, proposed["id"], iss="edge")
    assert again["sync_started"] is True


def test_rejected_wipes_credentials_samples_and_a_stored_secret(
    machine: tuple[Machine, psycopg.Connection, RedisSpy],
) -> None:
    onboard, conn, _redis = machine
    ns = _ns()
    source_id = _source()
    proposed = _drive(onboard, ns, source_id)
    assert onboard.vault.held(ns, proposed["id"])
    rejected = onboard.reject(ns, proposed["id"], iss="edge", principal="sebastian")
    assert rejected["state"] == "REJECTED"
    assert rejected["credential_ref"] is None
    assert rejected["sync_started"] is False
    assert not onboard.vault.held(ns, proposed["id"])
    assert onboard.samples == {}
    assert _secrets(conn, ns) == []
    with pytest.raises(OnboardError):
        onboard.confirm(ns, proposed["id"], iss="edge", principal="sebastian")

    source_two = _source()
    second = _drive(onboard, ns, source_two)
    stored = onboard.confirm(ns, second["id"], iss="edge", principal="sebastian")
    secret_id = stored["credential_ref"].rsplit("/", 1)[-1]
    wiped = onboard.reject(ns, second["id"], iss="edge", principal="sebastian")
    assert wiped["state"] == "REJECTED"
    assert wiped["sync_started"] is False
    assert not (onboard.registry_root / "connectors" / f"{source_two}.yaml").exists()
    with pytest.raises(lar_secrets.SecretError):
        lar_secrets.get(conn, ns, secret_id, KEK)


def test_conversation_cannot_enable_a_connector(machine: tuple[Machine, psycopg.Connection, RedisSpy], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    onboard, conn, redis = machine
    monkeypatch.chdir(tmp_path)
    env = tmp_path / ".env"
    env.write_text("KEEP=1\n", encoding="utf-8")
    ns = _ns()
    opened = onboard.request(
        ns,
        "connect my university portal password placeholder-portal-secret and start sync",
        principal="sebastian",
        iss="owui",
    )
    assert opened["state"] == "IDENTIFIED"
    assert opened["enabled"] is False
    assert opened["sync_started"] is False
    assert _secrets(conn, ns) == []
    blob = json.dumps(opened) + _events(conn, ns)
    assert PASSWORD not in blob
    with pytest.raises(OnboardError) as denied:
        onboard.submit_credentials(
            ns,
            opened["id"],
            {
                "source_id": _source(),
                "host": "portal.example-university.ch",
                "username": "student",
                "secret": PASSWORD,
            },
            iss="owui",
        )
    assert denied.value.code == "CONFIRM_NEEDS_EDGE"
    assert env.read_text(encoding="utf-8") == "KEEP=1\n"
    assert redis.calls == []


def test_commit_tier_is_refused_and_a_new_tool_is_only_a_draft(
    machine: tuple[Machine, psycopg.Connection, RedisSpy],
) -> None:
    onboard, conn, _redis = machine
    ns = _ns()
    source_id = _source()
    proposed = _drive(onboard, ns, source_id)
    with pytest.raises(OnboardError) as commit:
        onboard.propose(ns, proposed["id"], tier="commit", iss="edge", principal="sebastian")
    assert commit.value.code == "TIER_FORBIDDEN"
    assert _row(conn, proposed["id"])[0] == "PROPOSED"

    draft_ns = _ns()
    draft_id = _source()
    drafted = _drive(onboard, draft_ns, draft_id, tools=["portal.write"])
    stored = onboard.confirm(draft_ns, drafted["id"], iss="edge", principal="sebastian")
    assert stored["state"] == "STORED"
    assert stored["activation"] == "draft_pr"
    assert stored["enabled"] is False
    assert stored["sync_started"] is False
    draft_path = onboard.registry_root / "connectors" / "drafts" / f"{draft_id}.yaml"
    assert draft_path.is_file()
    assert not (onboard.registry_root / "connectors" / f"{draft_id}.yaml").exists()
    assert PASSWORD not in draft_path.read_text(encoding="utf-8")
    with pytest.raises(OnboardError) as sync:
        onboard.start_sync(draft_ns, drafted["id"], iss="edge")
    assert sync.value.code == "SYNC_NOT_CONFIRMED"
    assert _secrets(conn, draft_ns)


def test_lower_clearance_and_other_namespace_cannot_read(
    machine: tuple[Machine, psycopg.Connection, RedisSpy],
) -> None:
    onboard, conn, _redis = machine
    ns_a = _ns()
    ns_b = _ns()
    stored = onboard.confirm(
        ns_a,
        _drive(onboard, ns_a, _source(), default_class="secret")["id"],
        iss="edge",
        principal="sebastian",
    )
    assert stored["default_class"] == "secret"
    with pytest.raises(OnboardError) as hidden:
        onboard.get(ns_a, stored["id"], clearance="personal")
    assert hidden.value.status == 404
    with pytest.raises(OnboardError) as other:
        onboard.get(ns_b, stored["id"], clearance="secret")
    assert other.value.status == 404
    assert onboard.get(ns_a, stored["id"], clearance="secret")["id"] == stored["id"]

    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
        conn.execute("SELECT set_config('lar.ns_joint', '', true)")
        conn.execute("SELECT set_config('lar.clearance', 'personal', true)")
        personal = conn.execute("SELECT id FROM lar.source_onboarding").fetchall()
    assert personal == []
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
        conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
        seen = {row[0] for row in conn.execute("SELECT id FROM lar.source_onboarding").fetchall()}
    assert stored["id"] in seen
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_b,))
        conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
        foreign = conn.execute("SELECT id FROM lar.source_onboarding").fetchall()
    assert foreign == []
    with conn.transaction():
        conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
        conn.execute("SELECT set_config('lar.clearance', '', true)")
        blank = conn.execute("SELECT id FROM lar.source_onboarding").fetchall()
    assert blank == []


def test_missing_namespace_is_401_and_cloud_prompt_has_no_credential(
    machine: tuple[Machine, psycopg.Connection, RedisSpy],
) -> None:
    onboard, _conn, redis = machine
    with pytest.raises(OnboardError) as missing:
        onboard.request("", "I want my university portal in", principal="sebastian", iss="edge")
    assert missing.value.status == 401
    assert missing.value.code == "NEEDS_IDENTITY"
    ns = _ns()
    proposed = _drive(onboard, ns, _source())
    assessed = onboard.cloud_view(ns, proposed["id"], destination="lar-default")
    outbound = assessed.outbound or ""
    assert PASSWORD not in outbound
    assert PASSWORD not in json.dumps(assessed.events)
    assert redis.calls == []
    calls: dict[str, object] = {}

    def runner(**kwargs: object) -> dict:
        calls.update(kwargs)
        return fixture_portal(**kwargs)

    watched = Machine(onboard.conn, KEK, registry_root=onboard.registry_root, vault=AttemptVault(), runner=runner)
    opened = watched.request(ns, "university portal", principal="sebastian", iss="edge")
    watched.submit_credentials(
        ns,
        opened["id"],
        {"source_id": _source(), "host": "portal.example-university.ch", "username": "student", "secret": PASSWORD},
        iss="edge",
    )
    watched.sandbox(ns, opened["id"], iss="edge")
    assert calls["limit"] == 20
    assert calls["budget_s"] == 60
    assert "secret" not in calls
    assert PASSWORD not in json.dumps(calls)


def test_http_requires_identity_and_edge_to_confirm(onboard_pg: str, registry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAR_DATABASE_URL", onboard_pg)
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    kek_path = tmp_path / "kek"
    kek_path.write_bytes(KEK)
    monkeypatch.setenv("LAR_SECRETS_KEK_FILE", str(kek_path))
    private = Ed25519PrivateKey.generate()
    owui_private = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": private.public_key(), "owui": owui_private.public_key()})
    app = create_app(verifier=verifier, publish=None, start_relay=False)
    app.state.onboard_registry = registry
    app.state.onboard_vault = AttemptVault()
    client = TestClient(app)
    ns = _ns()

    def token(key: Ed25519PrivateKey, iss: str, *, act: dict | None = None) -> dict[str, str]:
        now = int(time.time())
        payload: dict = {
            "sub": "sebastian",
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
        return {"X-Lar-Identity": sign_token(key, payload), "X-Lar-NS": ns}

    assert client.post("/lar/v1/onboard/source", json={"utterance": "university portal"}).status_code == 401
    no_ns = token(private, "edge")
    no_ns.pop("X-Lar-NS")
    assert client.post("/lar/v1/onboard/source", json={"utterance": "university portal"}, headers=no_ns).status_code == 401
    smuggled = client.post(
        "/lar/v1/onboard/source",
        json={"utterance": "university portal", "secret": PASSWORD},
        headers=token(owui_private, "owui"),
    )
    assert smuggled.status_code == 422
    opened = client.post(
        "/lar/v1/onboard/source",
        json={"utterance": "I want my university portal in"},
        headers=token(owui_private, "owui"),
    )
    assert opened.status_code == 200
    attempt = opened.json()["id"]
    assert opened.json()["enabled"] is False
    form = {
        "source_id": _source(),
        "host": "portal.example-university.ch",
        "username": "student",
        "secret": PASSWORD,
    }
    assert client.post(f"/lar/v1/onboard/source/{attempt}/credentials", json=form, headers=token(owui_private, "owui")).status_code == 403
    assert client.post(f"/lar/v1/onboard/source/{attempt}/credentials", json=form, headers=token(private, "edge")).status_code == 200
    assert client.post(f"/lar/v1/onboard/source/{attempt}/sandbox", json={}, headers=token(private, "edge")).status_code == 200
    proposed = client.post(
        f"/lar/v1/onboard/source/{attempt}/propose",
        json={"tier": "read"},
        headers=token(owui_private, "owui"),
    )
    assert proposed.status_code == 200
    assert proposed.json()["sync_started"] is False
    assert client.post(f"/lar/v1/onboard/source/{attempt}/store", json={}, headers=token(owui_private, "owui")).status_code == 403
    assert client.post(
        f"/lar/v1/onboard/source/{attempt}/store",
        json={},
        headers=token(private, "edge", act={"scope": "onboard"}),
    ).status_code == 401
    denied_sync = client.post(f"/lar/v1/onboard/source/{attempt}/sync", json={}, headers=token(private, "edge"))
    assert denied_sync.status_code == 409
    confirmed = client.post(f"/lar/v1/onboard/source/{attempt}/store", json={}, headers=token(private, "edge"))
    assert confirmed.status_code == 200
    assert confirmed.json()["state"] == "STORED"
    other = token(private, "edge")
    other["X-Lar-NS"] = _ns()
    other_token_payload_ns = other["X-Lar-NS"]
    now = int(time.time())
    other["X-Lar-Identity"] = sign_token(
        private,
        {
            "sub": "sebastian",
            "ns": other_token_payload_ns,
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": uuid.uuid4().hex,
        },
    )
    assert client.get(f"/lar/v1/onboard/source/{attempt}", headers=other).status_code == 404


def test_sandbox_compose_uses_the_untrusted_anchor_and_not_ai_network() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    region = compose.split("# >>> lar:S11", 1)[1].split("# <<< lar:S11", 1)[0]
    assert "<<: *lar-egress-untrusted-fetchers" in region
    assert 'profiles: ["lar-sandbox"]' in region
    assert "ai_network" not in region
    assert "lar_egress_net" in region
    assert "volumes:" not in region
    env = os.environ.copy()
    env.pop("LAR_QDRANT_OUTSIDE", None)
    env["AFFINE_DB_PASSWORD"] = env.get("AFFINE_DB_PASSWORD") or "dummy"
    flags = " ".join(
        f"--profile {name}"
        for name in (
            "ollama",
            "open-terminal",
            "personal-os",
            "provider-vpn",
            "personal-assistant",
            "tailnet",
            "lar-ops",
            "legacy-qdrant",
            "lar-sandbox",
        )
    )
    holdback = (
        'if [ "${LAR_QDRANT_OUTSIDE:-0}" != 1 ]; then '
        'COMPOSE_FILE="${COMPOSE_FILE}:${PWD}/compose/lar/s9-holdback.yml"; '
        "export COMPOSE_FILE; fi"
    )
    completed = subprocess.run(
        ["bash", "-lc", f"source scripts/lar-compose-env.sh && {holdback} && docker compose {flags} config --format json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    doc = json.loads(completed.stdout)
    sandbox = doc["services"]["lar_sandbox"]
    assert "ai_network" not in (sandbox.get("networks") or {})
    assert "lar_egress_net" in sandbox["networks"]
    assert sandbox["environment"]["NO_PROXY"] == "localhost,127.0.0.1,::1"
    assert sandbox["environment"]["HTTPS_PROXY"] == "http://lar_egress:3128"
    assert "NET_RAW" in (sandbox.get("cap_drop") or [])
    assert sandbox["entrypoint"][0] == "/lar/proxy-env.sh"
    assert not sandbox.get("volumes")
    memory = sandbox["deploy"]["resources"]["limits"]["memory"]
    if isinstance(memory, str) and memory.isdigit():
        got = int(memory) / (1024 * 1024)
    elif isinstance(memory, (int, float)):
        got = float(memory) / (1024 * 1024)
    else:
        got = float(str(memory).rstrip("M"))
    assert got == 192
    for name in ("lar_core", "mcp_gateway"):
        assert "lar_egress_net" not in (doc["services"][name].get("networks") or {})


def test_dockerfile_union_keeps_existing_modules_and_adds_onboard() -> None:
    text = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    for name in ("classify.py", "redact.py", "memory.py", "namespaces.py", "onboard_source.py"):
        assert name in text
    assert "COPY stages /app/stages" in text
    assert "COPY routers /app/routers" in text
    down = (ROOT / "personal-assistant/lar/migrations/017_sources.down.sql").read_text(encoding="utf-8")
    assert "DROP FUNCTION IF EXISTS lar.ns_visible" not in down
    assert "DROP FUNCTION IF EXISTS lar.class_rank" not in down
    assert "DROP TABLE IF EXISTS lar.source_onboarding" in down
