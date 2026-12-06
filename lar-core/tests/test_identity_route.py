"""Identity, route/check placeholders, and llm.call fail-closed."""
from __future__ import annotations

import json
import time
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from identity import IdentityVerifier, sign_token
from llm import call
from route_check import check
from stages import get, install, load_stages
from stages.placeholders import WitnessUnavailable

ROOT = Path(__file__).resolve().parents[2]


def _keys() -> dict[str, tuple[Ed25519PrivateKey, object]]:
    names = ("edge", "owui", "svc:litellm", "svc:n8n", "svc:lar_core")
    out = {}
    for name in names:
        private = Ed25519PrivateKey.generate()
        out[name] = (private, private.public_key())
    return out


def _token(private, *, iss: str, ns: str = "sebastian", aud: str = "lar_core", ttl: int = 30, **extra) -> tuple[str, dict]:
    now = int(time.time())
    payload = {
        "sub": extra.pop("sub", iss if iss.startswith("svc:") else "owner"),
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": aud,
        "iat": now,
        "exp": now + ttl,
        "jti": extra.pop("jti", f"jti-{iss}-{now}-{ttl}"),
    }
    payload.update(extra)
    return sign_token(private, payload), payload


def _verifier(pairs, **kwargs) -> IdentityVerifier:
    return IdentityVerifier({name: pub for name, (_priv, pub) in pairs.items()}, **kwargs)


def test_identity_rejects_unsigned_forged_expired_and_replayed():
    pairs = _keys()
    verifier = _verifier(pairs)
    missing = verifier.verify(None, ns_header="sebastian", audience="lar_core")
    assert missing["status"] == 401 and missing["code"] == "NEEDS_IDENTITY"
    unsigned = verifier.verify("v1.not-a-token", ns_header="sebastian", audience="lar_core")
    assert unsigned["code"] == "UNSIGNED"
    token, _payload = _token(pairs["edge"][0], iss="edge")
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert verifier.verify(forged, ns_header="sebastian", audience="lar_core")["code"] == "FORGED"
    expired, _payload = _token(pairs["edge"][0], iss="edge", ttl=-5, jti="expired-jti")
    assert verifier.verify(expired, ns_header="sebastian", audience="lar_core")["code"] == "EXPIRED"
    long_lived, _payload = _token(pairs["edge"][0], iss="edge", ttl=120, jti="long-jti")
    assert verifier.verify(long_lived, ns_header="sebastian", audience="lar_core")["code"] == "EXPIRED"
    ok, _payload = _token(pairs["edge"][0], iss="edge", jti="once")
    assert verifier.verify(ok, ns_header="sebastian", audience="lar_core")["ok"]
    assert verifier.verify(ok, ns_header="sebastian", audience="lar_core")["code"] == "REPLAY"
    wrong_ns, _payload = _token(pairs["edge"][0], iss="edge", jti="ns")
    assert verifier.verify(wrong_ns, ns_header="other", audience="lar_core")["code"] == "NS_MISMATCH"
    mallory = sign_token(pairs["edge"][0], {**_token(pairs["edge"][0], iss="edge", jti="mallory")[1], "iss": "mallory"})
    assert verifier.verify(mallory, ns_header="sebastian", audience="lar_core")["code"] == "WRONG_ISSUER"
    human, _payload = _token(pairs["svc:n8n"][0], iss="svc:n8n", sub="owner", jti="human")
    assert verifier.verify(human, ns_header="sebastian", audience="lar_core")["code"] == "SVC_HUMAN_SUB"
    unbound, _payload = _token(pairs["svc:n8n"][0], iss="svc:n8n", jti="unbound")
    assert verifier.verify(unbound, ns_header="sebastian", audience="lar_core")["code"] == "UNBOUND_SERVICE"
    confirm, _payload = _token(pairs["owui"][0], iss="owui", jti="confirm")
    assert verifier.verify(confirm, ns_header="sebastian", audience="lar_core", confirm=True)["code"] == "CONFIRM_NEEDS_EDGE"
    edge_ok, _payload = _token(pairs["edge"][0], iss="edge", jti="confirm-edge")
    assert verifier.verify(edge_ok, ns_header="sebastian", audience="lar_core", confirm=True)["ok"]


def test_origin_jti_replay_is_postgres(bus_pg: str):
    pairs = _keys()
    def factory():
        return psycopg.connect(bus_pg)
    first = _verifier(pairs, conn_factory=factory)
    second = _verifier(pairs, conn_factory=factory)
    token, _payload = _token(pairs["edge"][0], iss="edge", jti="pg-replay-jti")
    assert first.verify(token, ns_header="sebastian", audience="lar_core")["ok"]
    assert second.verify(token, ns_header="sebastian", audience="lar_core")["code"] == "REPLAY"


def test_route_check_placeholders_and_stage_swap(tmp_path: Path):
    registry = load_stages()
    secret = check("sebastian", {"model": "lar-default", "spans": [{"class": "secret"}]}, registry)
    assert secret["model"] == "lar-local"
    assert secret["canary_token"] is None
    assert secret["local_slot"]
    public = check("sebastian", {"model": "lar-fast", "spans": [{"class": "public"}]}, load_stages())
    assert public["model"] == "lar-fast"
    assert public["redactions"] == []
    busy = load_stages()
    check("sebastian", {"model": "lar-local", "spans": [{"class": "secret"}]}, busy)
    with pytest.raises(Exception) as caught:
        check("sebastian", {"model": "lar-local", "spans": []}, busy)
    assert "busy" in str(caught.value).lower() or caught.typename == "LarBusy"
    (tmp_path / "s5_route_decide.py").write_text(
        "def impl(*_a, **_k):\n"
        "    return {'alias': 'lar-deep', 'decision_id': '01ARZ3NDEKTSV4RRFFQ69G5FAV', 'defer': False}\n"
        "STAGE = {'slot': 'routing', 'impl': impl, 'owner': 'S5.4'}\n",
        encoding="utf-8",
    )
    swapped = load_stages(tmp_path)
    routed = check("sebastian", {"model": "lar-local", "spans": [{"class": "public"}]}, swapped)
    assert routed["model"] == "lar-deep"
    source = (ROOT / "lar-core/route_check.py").read_text(encoding="utf-8")
    assert "lar-deep" not in source
    with pytest.raises(WitnessUnavailable):
        get("witness_sign")("sebastian", b"")


def test_llm_call_uses_clearance_and_keeps_secret_local():
    install(load_stages())
    public = call("sebastian", "chat", "lar-default", [{"role": "user", "content": "weather"}], [{"class": "public"}])
    assert public["clearance_decision"] == "cloud_ok"
    assert public["route"] == "lar-default"
    assert public["text"] is None
    secret = call("sebastian", "chat", "lar-default", [{"role": "user", "content": "secret text"}], [{"class": "secret"}])
    assert secret["clearance_decision"] == "block"
    assert secret["route"] == "lar-local"
    assert secret["text"] is None
    assert "secret text" not in json.dumps(secret)


def test_http_route_and_bus(monkeypatch: pytest.MonkeyPatch):
    pairs = _keys()
    published: list[dict] = []

    def capture(envelope: dict) -> dict:
        published.append(envelope)
        return {"event_id": envelope["id"], "inserted": True}

    app = create_app(
        verifier=_verifier(pairs, bindings={"svc:n8n": {"ns": "sebastian"}}),
        bindings={"svc:n8n": {"ns": "sebastian"}},
        publish=capture,
        start_relay=False,
    )
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert client.get("/lar/health").json()["status"] == "ok"
    stages = client.get("/lar/v1/health/stages").json()["slots"]
    assert {item["slot"] for item in stages} == {"clearance", "routing", "local_queue", "canary", "witness_sign"}
    by_slot = {item["slot"]: item for item in stages}
    assert by_slot["clearance"]["placeholder"] is False
    assert by_slot["clearance"]["impl_module"] == "stages.s11_clearance"
    assert by_slot["canary"]["placeholder"] is False
    assert by_slot["canary"]["impl_module"] == "stages.s9_canary"
    assert by_slot["witness_sign"]["placeholder"] is False
    assert by_slot["witness_sign"]["impl_module"] == "stages.s13_witness"
    assert by_slot["routing"]["placeholder"] is False
    assert by_slot["routing"]["impl_module"] == "stages.s5_route_decide"
    assert by_slot["local_queue"]["placeholder"] is False
    assert by_slot["local_queue"]["impl_module"] == "stages.s5_local_queue"
    assert all(
        by_slot[slot]["placeholder"]
        for slot in by_slot
        if slot not in {"clearance", "canary", "witness_sign", "routing", "local_queue"}
    )
    assert client.post("/lar/v1/route/check", json={"model": "lar-fast", "spans": [{"class": "public"}]}).status_code == 401
    litellm, _payload = _token(pairs["svc:litellm"][0], iss="svc:litellm", jti="lite-1")
    headers = {"X-Lar-Identity": litellm, "X-Lar-NS": "sebastian"}
    allowed = client.post(
        "/lar/v1/route/check",
        json={"model": "lar-fast", "spans": [{"class": "public"}], "owui_user": "owner", "messages_digest": "abc"},
        headers=headers,
    )
    assert allowed.status_code == 200
    assert allowed.json()["model"] == "lar-fast"
    litellm_local, _payload = _token(pairs["svc:litellm"][0], iss="svc:litellm", jti="lite-2")
    local = client.post(
        "/lar/v1/route/check",
        json={"model": "lar-fast", "spans": [{"class": "secret"}]},
        headers={"X-Lar-Identity": litellm_local, "X-Lar-NS": "sebastian"},
    )
    assert local.status_code == 200
    assert local.json()["model"] == "lar-local"
    n8n_denied, _payload = _token(pairs["svc:n8n"][0], iss="svc:n8n", jti="n8n-denied")
    denied_app = create_app(verifier=_verifier(pairs), bindings={}, publish=capture, start_relay=False)
    denied = TestClient(denied_app).post(
        "/bus/v1/events",
        json={"namespace": "sebastian"},
        headers={"X-Lar-Identity": n8n_denied, "X-Lar-NS": "sebastian"},
    )
    assert denied.status_code == 403
    n8n_ok, _payload = _token(pairs["svc:n8n"][0], iss="svc:n8n", jti="n8n-ok")
    sample = {
        "specversion": "lar.1",
        "id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "type": "lar.ops.stage.loaded",
        "source": "lar://n8n/hook",
        "time": "2026-01-01T00:00:00Z",
        "namespace": "sebastian",
        "actor": {"kind": "system", "principal": "svc:n8n"},
        "privacy": {"class": "local_only", "content_trust": "trusted"},
        "data": {
            "slot": "clearance",
            "impl_module": "stages.placeholders",
            "sha256": "sha256:" + ("cd" * 32),
        },
    }
    accepted = client.post(
        "/bus/v1/events",
        json=sample,
        headers={"X-Lar-Identity": n8n_ok, "X-Lar-NS": "sebastian"},
    )
    assert accepted.status_code == 200
    assert published[-1]["privacy"]["content_trust"] == "untrusted"
    assert published[-1]["id"] == sample["id"]
    _ = monkeypatch
