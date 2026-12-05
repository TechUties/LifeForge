"""S6.1 activity log, failure classes, and confidence. No live stack."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fakeredis import FakeRedis
from fastapi.testclient import TestClient
from ulid import ULID

import lar_bus
from activity import FAILURE_CLASSES, WHY_SENTENCE, ActivityLog, sentence_for
from app import create_app
from calibrate import MIN_OUTCOMES, fit, persist, predict, run_weekly
from confidence import force_sentence, policy_hook, raw_score, signal, tool_verified_signal
from identity import IdentityVerifier, sign_token
from projector import FAILURE_SENTENCE

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "mcp-gateway"
NS = "sebastian"


def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    lar_bus._SCHEMA_CACHE = None


def _uid() -> str:
    return str(ULID())


def _envelope(event_type: str, data: dict, *, ns: str = NS, call_id: str | None = None, trust: dict | None = None) -> dict:
    correlation = {"call_id": call_id} if call_id else None
    envelope = lar_bus.new_envelope(
        type=event_type,
        source="lar://gateway/test",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted", "tags": []},
        data=data,
        correlation=correlation,
    )
    if trust is not None:
        envelope["trust"] = trust
    return envelope


def _failed(failure: str, *, code: str | None = None, retryable: bool = False, extra: dict | None = None) -> dict:
    call_id = _uid()
    data = {
        "call_id": call_id,
        "failure_class": failure,
        "retryable": retryable,
        "code": code or failure.lower(),
    }
    if extra:
        data.update(extra)
    return _envelope("lar.agent.tool.call.failed", data, call_id=call_id)


def _token(private, *, iss: str, ns: str = NS, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": iss if iss.startswith("svc:") or iss == "owui" else "owner",
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": _uid(),
    }
    if iss == "owui":
        payload["sub"] = "owui:owner"
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def test_failure_enum_matches_the_frozen_schema():
    schema = json.loads((ROOT / "personal-assistant/lar/schemas/failure_class.json").read_text(encoding="utf-8"))
    assert tuple(schema["enum"]) == FAILURE_CLASSES
    assert FAILURE_CLASSES[0] == "POLICY_DENIED"
    assert FAILURE_CLASSES[-1] == "UNKNOWN"
    assert len(FAILURE_CLASSES) == 18


def test_policy_denied_fixture_has_a_plain_why_and_stays_content_free(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    log = ActivityLog()
    envelope = _failed("POLICY_DENIED", code="policy_denied")
    envelope["data"]["arguments"] = {"note": "Sebastian said the password is swordfish"}
    envelope["budget"] = {"route": "lar-default", "cost_eur": 0.002}
    view = log.apply(envelope)
    assert view is not None
    assert view["failure_class"] == "POLICY_DENIED"
    assert view["why"] == "Policy denied that action."
    assert view["outcome"] == "failed"
    assert view["retryable"] is False
    assert view["route"] == "lar-default"
    stored = log.rows[view["activity_id"]]
    assert stored["why"] == "policy_denied"
    assert " " not in stored["why"]
    blob = json.dumps(stored)
    assert "Sebastian" not in blob
    assert "swordfish" not in blob
    assert "password" not in blob
    assert log.audit and log.audit[-1]["type"] == "lar.ui.thread.appended"
    assert log.audit[-1]["data"] == {}
    assert log.audit[-1]["namespace"] == NS
    lar_bus.validate_envelope(log.audit[-1])
    assert "Policy denied" not in json.dumps(log.audit[-1])


def test_every_failure_class_maps_and_unknown_names_do_not(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    log = ActivityLog()
    for name in FAILURE_CLASSES:
        view = log.apply(_failed(name))
        assert view["failure_class"] == name
        assert view["why"] == sentence_for(name.lower())
        assert name.lower() in WHY_SENTENCE
        assert FAILURE_SENTENCE[name] == WHY_SENTENCE[name.lower()]
    invented = _failed("POLICY_DENIED")
    invented["data"]["failure_class"] = "MADE_UP"
    invented["data"]["code"] = "made_up"
    view = log.apply(invented)
    assert view["failure_class"] == "UNKNOWN"
    kill = _failed("POLICY_DENIED", code="execution_kill_switch_active", retryable=False)
    view = log.apply(kill)
    assert view["failure_class"] == "POLICY_DENIED"
    assert view["why"] == "Kill switch on."
    assert log.rows[view["activity_id"]]["why"] == "kill_switch_on"


def test_redact_paths_drop_the_named_field(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    call_id = _uid()
    envelope = _envelope(
        "lar.agent.tool.call.failed",
        {
            "call_id": call_id,
            "failure_class": "INPUT_INVALID",
            "retryable": False,
            "code": "input_invalid",
            "tool": "tasks_create",
            "arguments_hash": "sha256:" + "ab" * 32,
        },
        call_id=call_id,
    )
    envelope["privacy"]["redact_paths"] = ["action", "target"]
    log = ActivityLog()
    view = log.apply(envelope)
    assert view["action"] is None
    assert view["target"] is None
    assert view["failure_class"] == "INPUT_INVALID"


def test_xack_waits_until_the_row_is_accepted(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    redis = FakeRedis()
    acked = []
    redis.xack = lambda *args, **kwargs: acked.append(args)
    log = ActivityLog()
    with pytest.raises(ValueError):
        log.handle(redis, "1-0", {"type": "lar.agent.tool.call.failed", "data": {}})
    assert acked == []
    view = log.handle(redis, "2-0", _failed("TIMEOUT", retryable=True))
    assert view["failure_class"] == "TIMEOUT"
    assert acked


def test_band_thresholds_and_abstain_does_not_grant_authority():
    assert signal([{"kind": "tool_verified", "value": 1, "weight": 1}])["band"] == "high"
    assert signal([{"kind": "tool_verified", "value": 0.85, "weight": 1}])["band"] == "high"
    assert signal([{"kind": "tool_verified", "value": 0.6, "weight": 1}])["band"] == "medium"
    assert signal([{"kind": "tool_verified", "value": 0.35, "weight": 1}])["band"] == "low"
    assert signal([{"kind": "tool_verified", "value": 0.349, "weight": 1}])["band"] == "abstain"
    high = signal([{"kind": "tool_verified", "value": 1, "weight": 1}], routine=True)
    assert high["show"] == "hidden"
    assert high["abstain"] is False
    medium = signal([{"kind": "memory_authority", "value": 0.7, "weight": 1}])
    assert medium["show"] == "badge"
    low = signal([{"kind": "consistency", "value": 0.4, "weight": 1}])
    assert low["show"] == "sentence"
    external = signal([{"kind": "tool_verified", "value": 1, "weight": 1}], external=True, routine=False)
    assert external["show"] == "sentence"
    capped = signal([{"kind": "model_selfreport", "value": 1, "weight": 0.9}])
    assert capped["basis"][0]["weight"] == 0.15
    assert raw_score([{"kind": "model_selfreport", "value": 1, "weight": 0.9}]) == pytest.approx(0.15)
    assert capped["band"] == "abstain"
    saturated = signal([{"kind": "source_count", "value": 6, "weight": 1}])
    assert saturated["basis"][0]["value"] == 1
    verified = tool_verified_signal(True)
    missed = tool_verified_signal(False)
    assert verified["basis"] == [{"kind": "tool_verified", "value": 1.0, "weight": 1.0}]
    assert missed["basis"][0]["value"] == 0.0
    assert policy_hook(missed) == "needs_confirmation"
    assert policy_hook(capped) == "needs_confirmation"
    assert policy_hook(verified) == "unchanged"
    assert policy_hook(high) != "allow"
    shown = force_sentence(verified)
    assert shown["show"] == "sentence"
    assert shown["value"] == verified["value"]
    assert "decision" not in shown
    assert "authority" not in shown


def test_calibration_is_identity_below_fifty_and_does_not_raise_authority(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    few = [(0.2, 0.0)] * 49
    early = fit("draft_reply", few, today="2026-12-05")
    assert early["n_outcomes"] == 49
    assert early["calibration_model"] == "identity"
    assert predict(early, 0.2) == pytest.approx(0.2)
    assert early["raises_authority"] is False
    assert "allow" not in early
    many = [(0.2, 0.0)] * 25 + [(0.8, 1.0)] * 25
    assert len(many) == MIN_OUTCOMES
    fitted = fit("draft_reply", many, today="2026-12-05")
    assert fitted["calibration_model"].startswith("isotonic.draft_reply.")
    assert predict(fitted, 0.2) == pytest.approx(0.0)
    assert predict(fitted, 0.8) == pytest.approx(1.0)
    assert fitted["raises_authority"] is False
    assert 0 <= fitted["brier"] <= 1
    assert 0 <= fitted["ece"] <= 1
    weekly = run_weekly(NS, {"draft_reply": many}, today="2026-12-05")
    assert weekly["raises_authority"] is False
    assert weekly["event"]["type"] == "lar.trust.calibration.updated"
    assert weekly["event"]["data"] == {}
    assert weekly["event"]["namespace"] == NS
    lar_bus.validate_envelope(weekly["event"])
    with pytest.raises(ValueError):
        run_weekly("", {"draft_reply": many})


def test_gateway_mapping_table(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    sys.path.insert(0, str(GATEWAY))
    import lar_failure
    import lar_gate

    lar_failure.install(lar_gate, httpx)
    cases = [
        ("TENANT_RATE_LIMIT_EXCEEDED", "RATE_LIMITED", True, "tenant_rate_limit_exceeded"),
        ("TENANT_DAILY_WRITE_LIMIT_EXCEEDED", "RATE_LIMITED", True, "tenant_daily_write_limit_exceeded"),
        ("CIRCUIT_OPEN", "TOOL_UNAVAILABLE", True, "circuit_open"),
        ("APPROVAL_REQUIRED", "NEEDS_CONFIRMATION", False, "approval_required"),
        ("WORKFLOW_NOT_ALLOWLISTED", "POLICY_DENIED", False, "workflow_not_allowlisted"),
        ("BUCKET_NOT_ALLOWED", "POLICY_DENIED", False, "bucket_not_allowed"),
        ("EXECUTION_KILL_SWITCH_ACTIVE", "POLICY_DENIED", True, "execution_kill_switch_active"),
    ]
    events = []
    lar_gate.gate.publisher = events.append
    try:
        for code, failure, retryable, token in cases:
            expected_retry = False if code == "EXECUTION_KILL_SWITCH_ACTIVE" else retryable
            mapped = lar_failure.map_gateway_failure(code, "PROVIDER_ERROR", retryable)
            assert mapped == (failure, expected_retry, token)
            call_id = _uid()
            token_ctx = lar_gate._current.set({
                "done": False,
                "call_id": call_id,
                "ns": NS,
                "actor_payload": None,
            })
            try:
                lar_gate.gate.finish_err(code, "PROVIDER_ERROR", retryable=retryable)
            finally:
                lar_gate._current.reset(token_ctx)
            data = events[-1]["data"]
            assert data["failure_class"] == failure
            assert data["code"] == token
            assert data["retryable"] is expected_retry
            assert data["call_id"] == call_id
            lar_bus.validate_envelope(events[-1])
            assert " " not in data["code"]
        timeout = lar_failure.map_gateway_failure(httpx.ReadTimeout("slow"), "UNKNOWN", False)
        assert timeout[0] == "TIMEOUT"
        assert timeout[1] is True
        other = lar_failure.map_gateway_failure("n8n API error: a person's note", "PROVIDER_ERROR", True)
        assert other == ("UNKNOWN", True, "unknown")
        kept = lar_failure.map_gateway_failure("supervisor", "TOOL_UNAVAILABLE", True)
        assert kept[0] == "TOOL_UNAVAILABLE"
        assert kept[2] == "supervisor"
        lar_failure._timeout_seen.set(True)
        token_ctx = lar_gate._current.set({"done": False, "call_id": _uid(), "ns": NS, "actor_payload": None})
        try:
            lar_gate.gate.finish_err("runtime", "UNKNOWN", retryable=True)
        finally:
            lar_gate._current.reset(token_ctx)
        assert events[-1]["data"]["failure_class"] == "TIMEOUT"
        assert events[-1]["data"]["code"] == "httpx_timeout"
    finally:
        lar_gate.gate.publisher = None
        while str(GATEWAY) in sys.path:
            sys.path.remove(str(GATEWAY))


def test_activity_route_requires_identity_and_sentence_force_is_display_only(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key(), "owui": owui.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    log = ActivityLog()
    envelope = _failed("POLICY_DENIED")
    envelope["trust"] = tool_verified_signal(True)
    log.apply(envelope)
    app.state.activity = log
    client = TestClient(app)
    assert client.get("/lar/v1/activity").status_code == 401
    assert client.get("/lar/v1/activity", headers={"X-Lar-NS": NS}).status_code == 401
    acted = _token(edge, iss="edge", act={"scope": "turn", "sub": "owner", "origin_jti": _uid(), "exp": int(time.time()) + 30})
    assert client.get("/lar/v1/activity", headers={"X-Lar-Identity": acted, "X-Lar-NS": NS}).status_code == 401
    assert client.post("/lar/v1/activity/confirm").status_code == 404
    paths = set(app.openapi()["paths"])
    assert "/lar/v1/activity" in paths
    assert not any(path.startswith("/lar/v1/activity") and path.endswith("/confirm") for path in paths)
    def edge_headers() -> dict[str, str]:
        return {"X-Lar-Identity": _token(edge, iss="edge"), "X-Lar-NS": NS}

    body = client.get("/lar/v1/activity", headers=edge_headers()).json()
    assert body["raises_authority"] is False
    assert body["activity"][0]["failure_class"] == "POLICY_DENIED"
    assert body["activity"][0]["why"] == "Policy denied that action."
    assert body["activity"][0]["confidence"]["show"] == "hidden"
    forced = client.get("/lar/v1/activity?force_sentence=1", headers=edge_headers()).json()
    assert forced["activity"][0]["confidence"]["show"] == "sentence"
    assert forced["activity"][0]["confidence"]["value"] == body["activity"][0]["confidence"]["value"]
    assert forced["raises_authority"] is False
    quiet = client.get(
        "/lar/v1/activity?force_sentence=1",
        headers={"X-Lar-Identity": _token(owui, iss="owui"), "X-Lar-NS": NS},
    ).json()
    assert quiet["activity"][0]["confidence"]["show"] == "hidden"
    filtered = client.get("/lar/v1/activity?failure_class=TIMEOUT", headers=edge_headers())
    assert filtered.status_code == 200
    assert filtered.json()["activity"] == []
    assert client.get("/lar/v1/activity?failure_class=NOT_A_CLASS", headers=edge_headers()).status_code == 400


def test_supervisor_signal_keeps_the_graph_and_uses_tool_verified():
    text = (ROOT / "langgraph-supervisor/app.py").read_text(encoding="utf-8")
    assert 'workflow.add_edge("toolInvocation", "executionVerification")' in text
    assert 'workflow.add_edge("executionVerification", "resultNormalization")' in text
    assert "lar.trust.confidence.signalled" in text
    assert '"kind": "tool_verified"' in text
    assert "def _lar_s6_signal" in text
    start = text.index("def node_execution_verification")
    end = text.index("def node_result_normalization")
    node = text[start:end]
    assert node.count("_lar_s6_signal(state)") == 2


def test_migration_and_secret_audit_insert(bus_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    mig = ROOT / "personal-assistant/lar/migrations/007_trust.sql"
    with psycopg.connect(bus_pg) as conn:
        conn.execute(mig.read_text(encoding="utf-8"))
        conn.commit()
        secret_id = _uid()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
            conn.execute(
                "INSERT INTO lar.activity (ns, secret_id, kind) VALUES (%s, %s, 'secret.get')",
                (NS, secret_id),
            )
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", ("other-ns",))
            hidden = conn.execute("SELECT secret_id FROM lar.activity WHERE secret_id = %s", (secret_id,)).fetchall()
        assert hidden == []
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
            seen = conn.execute("SELECT kind FROM lar.activity WHERE secret_id = %s", (secret_id,)).fetchall()
        assert seen == [("secret.get",)]
        weekly = run_weekly(NS, {"draft_reply": [(0.4, 1.0)] * 10})
        record = {key: value for key, value in weekly["records"][0].items() if key != "predict"}
        persist(conn, NS, weekly["records"][0])
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (NS,))
            stored = conn.execute(
                "SELECT calibration_model, n_outcomes FROM lar.calibration WHERE ns = %s",
                (NS,),
            ).fetchone()
        assert stored[0] == "identity"
        assert stored[1] == 10
        assert record["raises_authority"] is False


def test_activity_copy_and_dashboard_region():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    for name in ("classify.py", "redact.py", "memory.py", "stages", "routers", "activity.py", "confidence.py", "calibrate.py"):
        assert name in dockerfile
    page = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    start = page.index("<!-- >>> lar:S6 -->")
    end = page.index("<!-- <<< lar:S6 -->", start)
    region = page[start:end]
    assert "/lar/v1/activity" in region
    assert "failure_class" in region
    assert "POLICY_DENIED" in region
    assert "@keyframes" not in region
    assert "lar-live" in region
