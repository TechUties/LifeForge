"""NS.1 namespace isolation, merges, re-auth, and the leak rule."""
from __future__ import annotations

import importlib.util
import json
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
from lar_migrate.discovery import discover_migrations, resolve_order
from namespaces import (
    authenticate,
    bind_namespace,
    contributor_tags,
    ensure_memory_collection,
    evaluate_session_leak,
    load_values,
    memory_collection,
    resolve_values_file,
    NamespaceError,
    router,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def ns_pg(bus_pg: str) -> str:
    sql = (ROOT / "personal-assistant/lar/migrations/001b_namespaces.sql").read_text(encoding="utf-8")
    with psycopg.connect(bus_pg) as conn:
        conn.execute(sql)
        conn.commit()
    return bus_pg


def _suffix() -> str:
    return uuid.uuid4().hex[:8]


def _keys() -> dict[str, tuple[Ed25519PrivateKey, object]]:
    out = {}
    for name in ("edge", "owui"):
        private = Ed25519PrivateKey.generate()
        out[name] = (private, private.public_key())
    return out


def _token(private, *, iss: str, sub: str, ns: str, jti: str, amr: list[str] | None = None, joint: list[str] | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "ns": ns,
        "joint": joint or [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": jti,
    }
    if amr is not None:
        payload["amr"] = amr
    return sign_token(private, payload)


def _verifier(pairs) -> IdentityVerifier:
    return IdentityVerifier({name: pub for name, (_priv, pub) in pairs.items()})


def _client(ns_pg: str, pairs, inbox: Path | None = None) -> TestClient:
    app = create_app(verifier=_verifier(pairs), publish=None, start_relay=False)
    app.include_router(router)
    app.state.ns_conn_factory = lambda: psycopg.connect(ns_pg)
    if inbox is not None:
        app.state.ns_inbox = str(inbox)
    return TestClient(app)


def _env(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("LAR_DATABASE_URL", url)
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    monkeypatch.delenv("LAR_FLOOR_INBOX", raising=False)
    lar_bus._SCHEMA_CACHE = None


def _insert_ns(conn, ns: str, kind: str, principals: list[str], status: str = "active") -> None:
    conn.execute(
        """
        INSERT INTO lar.namespaces (ns, kind, principals, settings)
        VALUES (%s, %s, %s, %s::jsonb)
        """,
        (ns, kind, principals, json.dumps({"status": status, "confirmed": principals})),
    )


def _checker():
    path = ROOT / "scripts/lar-overlay-check.py"
    spec = importlib.util.spec_from_file_location("lar_overlay_check", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_migration_follows_bus_and_does_not_replace_ns_visible():
    ordered = [item.id for item in resolve_order(discover_migrations(ROOT / "personal-assistant/lar/migrations"))]
    assert ordered.index("001b_namespaces") > ordered.index("001_bus")
    assert all(not item.startswith("002") or ordered.index("001b_namespaces") < ordered.index(item) for item in ordered)
    sql = (ROOT / "personal-assistant/lar/migrations/001b_namespaces.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/001b_namespaces.down.sql").read_text(encoding="utf-8")
    assert "USING (lar.ns_visible(ns))" in sql
    assert "CREATE FUNCTION" not in sql
    assert "CREATE OR REPLACE" not in sql
    assert "DROP ROLE" not in down
    assert "DROP FUNCTION" not in down


def test_values_alias_and_explicit_file(tmp_path: Path):
    assert resolve_values_file("sebastian", ROOT).name == "VALUES.md"
    assert "Your time" in load_values("sebastian", ROOT)
    with pytest.raises(NamespaceError) as missing:
        load_values("nobody", ROOT)
    assert missing.value.status == 404
    with pytest.raises(NamespaceError):
        load_values("../VALUES", ROOT)
    values = tmp_path / "personal-assistant/lar/values"
    values.mkdir(parents=True)
    (values / "anna.md").write_text("anna keeps her own gates\n", encoding="utf-8")
    assert "own gates" in load_values("anna", tmp_path)


def test_overlay_rejects_loosening(tmp_path: Path):
    checker = _checker()
    assert checker.check_tree(ROOT) == []
    loose = tmp_path / "policy.overlay.yaml"
    loose.write_text(
        yaml.safe_dump(
            {
                "defaults": {"decision": "allow"},
                "rules": [
                    {
                        "id": "external-or-irreversible",
                        "match": {"side_effect": "commit"},
                        "decision": "allow",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    errors = checker.check_overlay(loose, ROOT)
    assert errors
    assert any("loosens" in item for item in errors)


def test_collection_name_follows_the_signed_namespace():
    assert memory_collection("sebastian") == "lar_memory__sebastian"
    assert memory_collection("joint:household") == "lar_memory__joint_household"

    class Fake:
        def __init__(self) -> None:
            self.names = []

        def create_collection(self, collection_name: str) -> None:
            self.names.append(collection_name)

    fake = Fake()
    assert ensure_memory_collection("sebastian", client=fake) == "lar_memory__sebastian"
    assert ensure_memory_collection("sebastian", joints=["joint:household"], requested="joint:household", client=fake) == "lar_memory__joint_household"
    with pytest.raises(NamespaceError) as denied:
        ensure_memory_collection("sebastian", requested="anna", client=fake)
    assert denied.value.status == 403
    assert fake.names == ["lar_memory__sebastian", "lar_memory__joint_household"]


def test_contributor_tags_mark_the_joint_editor():
    stamped = contributor_tags({"id": "rec-1", "contributors": ["sebastian"]}, "anna", joint=True)
    assert stamped["contributors"] == ["sebastian", "anna"]
    assert stamped["last_editor"] == "anna"
    plain = contributor_tags({"id": "rec-1"}, "anna", joint=False)
    assert "contributors" not in plain


def test_unsigned_forwarded_header_is_not_an_identity():
    pairs = _keys()
    verifier = _verifier(pairs)
    with pytest.raises(NamespaceError) as missing:
        authenticate(verifier, None, "anna", forwarded={"X-OpenWebUI-User": "anna"})
    assert missing.value.status == 401
    token = _token(pairs["owui"][0], iss="owui", sub="anna", ns="anna", jti="owui-anna")
    mapped = authenticate(verifier, token, "anna", forwarded={"X-OpenWebUI-User": "mallory"})
    assert mapped["principal"] == "anna"
    assert mapped["ns"] == "anna"
    assert mapped["iss"] == "owui"
    with pytest.raises(NamespaceError) as mismatch:
        authenticate(verifier, token, "sebastian")
    assert mismatch.value.code == "REPLAY" or mismatch.value.code == "NS_MISMATCH"


def test_namespace_a_cannot_read_namespace_b(ns_pg: str):
    suffix = _suffix()
    ns_a, ns_b = f"a{suffix}", f"b{suffix}"
    joint = f"joint:j{suffix}"
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, ns_a, "person", ["person-a"])
        _insert_ns(conn, ns_b, "person", ["person-b"])
        _insert_ns(conn, joint, "joint", ["person-a"])
        conn.execute(
            """
            INSERT INTO lar.ns_sessions (id, ns, device_id, principal, started_at, auth_method)
            VALUES (%s, %s, %s, 'person-a', now(), 'reauth')
            """,
            (f"sa{suffix}", ns_a, f"da{suffix}"),
        )
        conn.execute(
            """
            INSERT INTO lar.ns_sessions (id, ns, device_id, principal, started_at, auth_method)
            VALUES (%s, %s, %s, 'person-b', now(), 'reauth')
            """,
            (f"sb{suffix}", ns_b, f"db{suffix}"),
        )
        conn.execute(
            """
            INSERT INTO lar.ns_sessions (id, ns, device_id, principal, started_at, auth_method)
            VALUES (%s, %s, %s, 'person-a', now(), 'reauth')
            """,
            (f"sj{suffix}", joint, f"dj{suffix}"),
        )
        conn.commit()

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
            conn.execute("SELECT set_config('lar.ns_joint', '', true)")
            seen = [row[0] for row in conn.execute("SELECT ns FROM lar.ns_sessions ORDER BY ns").fetchall()]
        assert seen == [ns_a]

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_worker")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
            conn.execute("SELECT set_config('lar.ns_joint', %s, true)", (joint,))
            visible = {row[0] for row in conn.execute("SELECT ns FROM lar.ns_sessions").fetchall()}
        assert visible == {ns_a, joint}
        assert ns_b not in visible

        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
                conn.execute(
                    """
                    INSERT INTO lar.ns_sessions (id, ns, principal, started_at, auth_method)
                    VALUES (%s, %s, 'person-a', now(), 'reauth')
                    """,
                    (f"bad{suffix}", ns_b),
                )

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_backup")
            both = conn.execute(
                "SELECT count(*) FROM lar.ns_sessions WHERE ns IN (%s, %s)",
                (ns_a, ns_b),
            ).fetchone()
        assert both[0] == 2
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_backup")
                conn.execute(
                    """
                    INSERT INTO lar.ns_sessions (id, ns, principal, started_at)
                    VALUES (%s, %s, 'person-a', now())
                    """,
                    (f"bak{suffix}", ns_a),
                )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_relay")
                conn.execute("SELECT count(*) FROM lar.ns_sessions")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_relay")
                conn.execute("SELECT count(*) FROM lar.namespaces")
        owner = conn.execute(
            "SELECT tableowner FROM pg_tables WHERE schemaname = 'lar' AND tablename = 'ns_sessions'"
        ).fetchone()
        bypass = conn.execute(
            "SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = 'lar_backup'"
        ).fetchone()
        assert owner[0] == "lar_migrate"
        assert bypass[0] is True and bypass[1] is False


def test_joint_setting_comes_from_the_table_not_the_token(ns_pg: str):
    suffix = _suffix()
    person = f"p{suffix}"
    home = f"joint:h{suffix}"
    pairs = _keys()
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, person, "person", [f"who{suffix}"])
        _insert_ns(conn, home, "joint", [f"who{suffix}"])
        conn.commit()
        token = _token(
            pairs["edge"][0],
            iss="edge",
            sub=f"who{suffix}",
            ns=person,
            jti=f"joint-{suffix}",
            joint=["joint:evil"],
        )
        identity = authenticate(_verifier(pairs), token, person)
        with conn.transaction():
            joints = bind_namespace(conn, identity)
            current = conn.execute(
                "SELECT current_setting('lar.ns', true), current_setting('lar.ns_joint', true)"
            ).fetchone()
        assert joints == [home]
        assert current[0] == person
        assert current[1] == home
        assert "joint:evil" not in current[1]


def test_owui_whoami_ignores_forwarded_header(ns_pg: str):
    suffix = _suffix()
    ns = f"w{suffix}"
    principal = f"anna{suffix}"
    pairs = _keys()
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, ns, "person", [principal])
        conn.commit()
    client = _client(ns_pg, pairs)
    missing = client.get("/lar/v1/ns/whoami", headers={"X-OpenWebUI-User": principal, "X-Lar-NS": ns})
    assert missing.status_code == 401
    token = _token(pairs["owui"][0], iss="owui", sub=principal, ns=ns, jti=f"who-{suffix}")
    found = client.get(
        "/lar/v1/ns/whoami",
        headers={"X-Lar-Identity": token, "X-Lar-NS": ns, "X-OpenWebUI-User": "mallory"},
    )
    assert found.status_code == 200
    body = found.json()
    assert body["principal"] == principal
    assert body["ns"] == ns
    assert body["is_ns_owner"] is True
    wrong = _token(pairs["owui"][0], iss="owui", sub=principal, ns=ns, jti=f"who-wrong-{suffix}")
    denied = client.get("/lar/v1/ns/whoami", headers={"X-Lar-Identity": wrong, "X-Lar-NS": f"other{suffix}"})
    assert denied.status_code == 401


def test_create_and_join_need_every_person(ns_pg: str):
    suffix = _suffix()
    person = f"c{suffix}"
    joint = f"joint:c{suffix}"
    pairs = _keys()
    client = _client(ns_pg, pairs)
    seb = f"seb{suffix}"
    anna = f"anna{suffix}"
    lone = _token(pairs["edge"][0], iss="edge", sub=seb, ns=person, jti=f"create-{suffix}")
    created = client.post(
        "/lar/v1/ns",
        json={"ns": person, "kind": "person", "principals": [seb]},
        headers={"X-Lar-Identity": lone, "X-Lar-NS": person},
    )
    assert created.status_code == 200
    assert created.json()["status"] == "active"
    unsigned = client.post(
        "/lar/v1/ns",
        json={"ns": f"x{suffix}", "kind": "person", "principals": [seb]},
        headers={"X-OpenWebUI-User": seb},
    )
    assert unsigned.status_code == 401
    owui = _token(pairs["owui"][0], iss="owui", sub=seb, ns=person, jti=f"owui-create-{suffix}")
    refused = client.post(
        "/lar/v1/ns",
        json={"ns": f"y{suffix}", "kind": "person", "principals": [seb]},
        headers={"X-Lar-Identity": owui, "X-Lar-NS": person},
    )
    assert refused.status_code == 403
    propose = _token(pairs["edge"][0], iss="edge", sub=seb, ns=person, jti=f"joint-create-{suffix}")
    pending = client.post(
        "/lar/v1/ns",
        json={"ns": joint, "kind": "joint", "principals": [seb, anna]},
        headers={"X-Lar-Identity": propose, "X-Lar-NS": person},
    )
    assert pending.status_code == 200
    assert pending.json()["status"] == "proposed"
    anna_ns = f"d{suffix}"
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, anna_ns, "person", [anna])
        conn.commit()
    anna_token = _token(pairs["edge"][0], iss="edge", sub=anna, ns=anna_ns, jti=f"joint-confirm-{suffix}")
    confirmed = client.post(
        "/lar/v1/ns/confirm",
        json={"ns": joint},
        headers={"X-Lar-Identity": anna_token, "X-Lar-NS": anna_ns},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    extra = f"eve{suffix}"
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, f"e{suffix}", "person", [extra])
        conn.commit()
    eve = _token(pairs["edge"][0], iss="edge", sub=extra, ns=f"e{suffix}", jti=f"join-{suffix}")
    waiting = client.post(
        "/lar/v1/ns/join",
        json={"ns": joint},
        headers={"X-Lar-Identity": eve, "X-Lar-NS": f"e{suffix}"},
    )
    assert waiting.status_code == 200
    assert waiting.json()["joined"] is False
    seb_again = _token(pairs["edge"][0], iss="edge", sub=seb, ns=person, jti=f"join-seb-{suffix}")
    still = client.post(
        "/lar/v1/ns/join",
        json={"ns": joint, "principal": extra},
        headers={"X-Lar-Identity": seb_again, "X-Lar-NS": person},
    )
    assert still.json()["joined"] is False
    anna_again = _token(pairs["edge"][0], iss="edge", sub=anna, ns=anna_ns, jti=f"join-anna-{suffix}")
    opened = client.post(
        "/lar/v1/ns/join",
        json={"ns": joint, "principal": extra},
        headers={"X-Lar-Identity": anna_again, "X-Lar-NS": anna_ns},
    )
    assert opened.status_code == 200
    assert opened.json()["joined"] is True


def test_merge_needs_every_party_and_switch_requires_reauth(ns_pg: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _env(monkeypatch, ns_pg)
    suffix = _suffix()
    left, right = f"m{suffix}", f"n{suffix}"
    joint = f"joint:m{suffix}"
    seb, anna, eve = f"seb{suffix}", f"anna{suffix}", f"eve{suffix}"
    pairs = _keys()
    inbox = tmp_path / "inbox"
    client = _client(ns_pg, pairs, inbox)
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, left, "person", [seb])
        _insert_ns(conn, right, "person", [anna])
        _insert_ns(conn, joint, "joint", [seb, anna])
        _insert_ns(conn, f"v{suffix}", "person", [eve])
        conn.commit()

    def headers(private_iss: str, sub: str, ns: str, jti: str, amr: list[str] | None = None) -> dict[str, str]:
        token = _token(pairs[private_iss][0], iss=private_iss, sub=sub, ns=ns, jti=jti, amr=amr)
        return {"X-Lar-Identity": token, "X-Lar-NS": ns}

    proposed = client.post(
        "/lar/v1/ns/merge-proposals",
        json={"from_ns": left, "to_ns": joint, "record_ids": [f"rec-{suffix}", "rec-2"], "reason": "please share the lease text"},
        headers=headers("edge", seb, left, f"merge-{suffix}"),
    )
    assert proposed.status_code == 200
    body = proposed.json()
    assert body["executed"] is False
    assert body["status"] == "partial"
    proposal_id = body["proposal_id"]
    with psycopg.connect(ns_pg) as conn:
        stored = conn.execute(
            "SELECT envelope::text FROM lar.events WHERE type = 'lar.ns.merge_proposed' AND ns = %s",
            (left,),
        ).fetchall()
    assert stored
    raw = " ".join(row[0] for row in stored)
    assert "please share the lease text" not in raw
    assert "reason_sha256" in raw
    outsider = client.post(
        f"/lar/v1/ns/merge-proposals/{proposal_id}/confirm",
        headers=headers("edge", eve, f"v{suffix}", f"outsider-{suffix}"),
    )
    assert outsider.status_code == 404
    owui = client.post(
        f"/lar/v1/ns/merge-proposals/{proposal_id}/confirm",
        headers=headers("owui", anna, right, f"owui-merge-{suffix}"),
    )
    assert owui.status_code == 403
    finished = client.post(
        f"/lar/v1/ns/merge-proposals/{proposal_id}/confirm",
        headers=headers("edge", anna, right, f"anna-merge-{suffix}"),
    )
    assert finished.status_code == 200
    assert finished.json()["executed"] is True
    assert set(finished.json()["confirmed"]) == {seb, anna}

    device = f"dev-{suffix}"
    challenged = client.post(
        "/lar/v1/ns/switch",
        json={"target_principal": anna, "device_id": device},
        headers=headers("edge", seb, left, f"switch-ask-{suffix}"),
    )
    assert challenged.status_code == 200
    challenge = challenged.json()
    assert challenge["switched"] is False
    assert challenge["logout"] is False
    assert challenge["challenge"]["oidc"]["prompt"] == "login"
    assert "passkey" in challenge["challenge"]["methods"]
    with psycopg.connect(ns_pg) as conn:
        before = conn.execute("SELECT count(*) FROM lar.ns_sessions WHERE device_id = %s", (device,)).fetchone()
    assert before[0] == 0
    for index, principal, ns in ((1, anna, right), (2, seb, left), (3, anna, right)):
        early = client.post(
            "/lar/v1/ns/switch",
            json={"target_principal": principal, "device_id": device},
            headers=headers("edge", principal, ns, f"switch-{index}-{suffix}", amr=["login"]),
        )
        assert early.status_code == 200
        assert early.json()["switched"] is True
        assert early.json()["suspicious"] is False
    tripped = client.post(
        "/lar/v1/ns/switch",
        json={"target_principal": seb, "device_id": device},
        headers=headers("edge", seb, left, f"switch-4-{suffix}", amr=["passkey"]),
    )
    assert tripped.status_code == 200
    assert tripped.json()["switched"] is True
    assert tripped.json()["suspicious"] is True
    assert tripped.json()["cache_clear"] is True
    spool = list(inbox.glob("*.json"))
    assert len(spool) == 1
    record = json.loads(spool[0].read_text(encoding="utf-8"))
    assert record["kind"] == "lar.ns.session.suspicious"
    assert record["severity"] == "alert"
    assert record["switch_count"] > 3
    assert "freeze" not in spool[0].read_text(encoding="utf-8")
    sessions = client.get("/lar/v1/ns/sessions", headers=headers("edge", seb, left, f"sessions-{suffix}"))
    assert sessions.status_code == 200
    assert all(item["ns"] != right for item in sessions.json()["sessions"])


def test_merge_expires_and_overlap_fires(ns_pg: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _env(monkeypatch, ns_pg)
    suffix = _suffix()
    left, right = f"q{suffix}", f"r{suffix}"
    seb, anna = f"seb{suffix}", f"anna{suffix}"
    pairs = _keys()
    with psycopg.connect(ns_pg) as conn:
        _insert_ns(conn, left, "person", [seb])
        _insert_ns(conn, right, "person", [anna])
        conn.commit()
        from namespaces import propose_merge, confirm_merge

        old = datetime.now(timezone.utc) - timedelta(days=8)
        seb_token = _token(pairs["edge"][0], iss="edge", sub=seb, ns=left, jti=f"old-{suffix}")
        identity = authenticate(_verifier(pairs), seb_token, left)
        proposed = propose_merge(
            conn,
            {**identity, "iss": "edge"},
            {"from_ns": left, "to_ns": right, "record_ids": [f"id-{suffix}"], "reason": "old note"},
            at=old,
        )
        anna_token = _token(pairs["edge"][0], iss="edge", sub=anna, ns=right, jti=f"old-anna-{suffix}")
        anna_identity = authenticate(_verifier(pairs), anna_token, right)
        with pytest.raises(NamespaceError) as expired:
            confirm_merge(conn, {**anna_identity, "iss": "edge"}, proposed["proposal_id"], now=datetime.now(timezone.utc))
        assert expired.value.status == 410
        device = f"overlap-{suffix}"
        moment = datetime.now(timezone.utc)
        for principal, ns, sid in ((seb, left, "1"), (anna, right, "2")):
            conn.execute(
                """
                INSERT INTO lar.ns_sessions (id, ns, device_id, principal, started_at, auth_method)
                VALUES (%s, %s, %s, %s, %s, 'reauth')
                """,
                (f"{sid}{suffix}", ns, device, principal, moment),
            )
        conn.commit()
        leak = evaluate_session_leak(
            conn,
            device_id=device,
            namespace=left,
            principal=seb,
            now=moment,
            inbox=tmp_path / "overlap",
        )
        assert leak["fired"] is True
        assert leak["overlap"] is True
        assert leak["spool"]
