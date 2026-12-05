"""Item 27: ungated edit is a proposal, identity and namespace are required."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from jsonschema.validators import RefResolver

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-runner"))

from app import create_app  # noqa: E402
from identity_token import sign_token  # noqa: E402
from ids import new_id  # noqa: E402
from policy import build_argv, clear_workspace, default_executor, load_yaml  # noqa: E402

PROVIDERS = ROOT / "personal-assistant/lar/providers.yaml"
RUNNERS = ROOT / "personal-assistant/lar/runners.yaml"
SCHEMAS = ROOT / "personal-assistant/lar/schemas"
NS = "sebastian"
PROMPT = "UNIQUE_PROMPT_SENTINEL"


def _store():
    store = {}
    for path in SCHEMAS.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "$id" in data:
            store[data["$id"]] = data
    return store


def _assert_content_free(events: list[dict], sse: list[dict]) -> None:
    blob = json.dumps({"bus": events, "sse": sse})
    assert PROMPT not in blob
    store = _store()
    envelope = store["lar://schemas/envelope/1"]
    resolver = RefResolver.from_schema(envelope, store=store)
    for event in events:
        Draft202012Validator(envelope, resolver=resolver).validate(event)
        data_schema = store[event["data_schema"]]
        Draft202012Validator(data_schema, resolver=resolver).validate(event["data"])
        assert event["namespace"] == NS
        assert "prompt" not in event["data"]
        assert "text" not in event["data"]


def _token(priv, iss: str, sub: str, *, act=None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "ns": NS,
        "joint": [],
        "iss": iss,
        "aud": "agent_runner",
        "iat": now,
        "exp": now + 30,
        "jti": new_id(),
    }
    if act is not None:
        payload["act"] = act
    return sign_token(priv, payload)


def _world(ephemeral: bool = True):
    tmp = Path(tempfile.mkdtemp())
    ws = tmp / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("print(1)\n", encoding="utf-8")
    (ws / ".env").write_text("TOKEN=nope\n", encoding="utf-8")
    secret_dir = ws / "secrets"
    secret_dir.mkdir()
    (secret_dir / "key.txt").write_text("nope\n", encoding="utf-8")
    (ws / "notes.sensitive").write_text("private\n", encoding="utf-8")
    outside = tmp / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (ws / "escape").symlink_to(outside)
    base = load_yaml(RUNNERS)
    doc = {
        "version": 1,
        "runners": base["runners"],
        "workspaces": [{"id": "ws", "path": str(ws), "ephemeral": ephemeral}],
        "larignore": base["larignore"],
        "sensitive_globs": base["sensitive_globs"],
    }
    runners = tmp / "runners.yaml"
    runners.write_text(yaml.safe_dump(doc), encoding="utf-8")
    edge = Ed25519PrivateKey.generate()
    svc = Ed25519PrivateKey.generate()
    calls: list[dict] = []

    def executor(**kwargs):
        calls.append(kwargs)
        return {"spawned": True}

    app = create_app(
        keys={"edge": edge.public_key(), "svc:lar_core": svc.public_key()},
        runners_path=runners,
        providers_path=PROVIDERS,
        executor=executor,
    )
    return {
        "client": TestClient(app),
        "edge": edge,
        "svc": svc,
        "calls": calls,
        "ws": ws,
        "doc": doc,
        "app": app,
    }


def _headers(tok: str) -> dict[str, str]:
    return {"X-Lar-Identity": tok, "X-Lar-NS": NS}


def _body(**extra):
    body = {
        "runner": "claude_code",
        "workspace": "ws",
        "mode": "read_only",
        "prompt": PROMPT,
        "idempotency_key": "job-" + new_id()[:8],
        "timeout_s": 30,
    }
    body.update(extra)
    return body


def test_committed_allowlist_is_one_ephemeral_workspace():
    doc = load_yaml(RUNNERS)
    assert [item["path"] for item in doc["workspaces"]] == ["/srv/lar/agent-scratch"]
    assert doc["workspaces"][0]["ephemeral"] is True
    denied = {"/", "/home", "/home/srv/tu-vm", "/home/srv/lar-worktrees", "/srv/lar"}
    assert denied.isdisjoint(item["path"] for item in doc["workspaces"])
    for name in ("claude_code", "cursor_agent"):
        assert doc["runners"][name]["allowed_triggers"] == ["owner"]
        assert "--dangerously-skip-permissions" not in (doc["runners"][name].get("read_only_flags") or [])
        assert "--force" not in (doc["runners"][name].get("read_only_flags") or [])


def test_missing_identity_is_401_and_does_not_run():
    world = _world()
    response = world["client"].post("/v1/runs", json=_body())
    assert response.status_code == 401
    assert response.json()["code"] == "NEEDS_IDENTITY"
    assert response.json()["executed"] is False
    assert world["calls"] == []


def test_namespace_required():
    world = _world()
    tok = _token(world["edge"], "edge", "sebastian")
    missing = world["client"].post("/v1/runs", json=_body(), headers={"X-Lar-Identity": tok})
    assert missing.status_code == 401
    assert missing.json()["code"] == "NS_MISMATCH"
    mismatch = world["client"].post(
        "/v1/runs",
        json=_body(),
        headers={"X-Lar-Identity": _token(world["edge"], "edge", "sebastian"), "X-Lar-NS": "other"},
    )
    assert mismatch.status_code == 401
    assert mismatch.json()["code"] == "NS_MISMATCH"
    assert world["calls"] == []


def test_ungated_edit_becomes_a_proposal_and_does_not_run():
    world = _world()
    os.environ["LAR_GATE_MODE"] = "shadow"
    try:
        response = world["client"].post(
            "/v1/runs",
            json=_body(mode="edit", confirmed=True, proposal_id="01ARZ3NDEKTSV4RRFFQ69G5FAV"),
            headers=_headers(_token(world["edge"], "edge", "sebastian")),
        )
    finally:
        os.environ.pop("LAR_GATE_MODE", None)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "proposal"
    assert body["executed"] is False
    assert body["proposal_status"] == "pending"
    assert PROMPT not in json.dumps(body)
    assert world["calls"] == []
    record = world["app"].state.runs[body["run_id"]]
    assert record.executed is False
    assert record.argv is None
    _assert_content_free(record.bus, record.sse)
    assert record.bus[0]["type"] == "lar.agent.proposal.created"
    assert record.bus[0]["data"] == {"proposal_id": body["proposal_id"], "status": "pending"}


def test_unconfirmed_scheduler_edit_is_not_executed():
    world = _world()
    response = world["client"].post(
        "/v1/runs",
        json=_body(mode="edit", origin={"kind": "scheduler", "ref": "schedule:unconfirmed"}),
        headers=_headers(_token(world["svc"], "svc:lar_core", "svc:lar_core")),
    )
    assert response.status_code == 202
    assert response.json()["executed"] is False
    assert response.json()["status"] == "proposal"
    assert world["calls"] == []
    record = world["app"].state.runs[response.json()["run_id"]]
    _assert_content_free(record.bus, record.sse)


def test_act_claim_does_not_confirm_an_edit():
    world = _world()
    tok = _token(
        world["svc"],
        "svc:lar_core",
        "svc:lar_core",
        act={"sub": "sebastian", "scope": "turn:01ARZ3NDEKTSV4RRFFQ69G5FAV", "exp": int(time.time()) + 30},
    )
    response = world["client"].post("/v1/runs", json=_body(mode="edit"), headers=_headers(tok))
    assert response.status_code == 202
    assert response.json()["status"] == "proposal"
    assert response.json()["executed"] is False
    assert world["calls"] == []


def test_scheduler_read_only_is_denied():
    world = _world()
    response = world["client"].post(
        "/v1/runs",
        json=_body(origin={"kind": "scheduler"}),
        headers=_headers(_token(world["svc"], "svc:lar_core", "svc:lar_core")),
    )
    assert response.status_code == 403
    assert response.json()["code"] == "NOT_OWNER"
    assert world["calls"] == []


def test_owner_read_only_builds_argv_without_dangerous_flags():
    world = _world()
    (world["ws"] / ".env").unlink()
    (world["ws"] / "secrets" / "key.txt").unlink()
    (world["ws"] / "secrets").rmdir()
    (world["ws"] / "notes.sensitive").unlink()
    (world["ws"] / "escape").unlink()
    response = world["client"].post(
        "/v1/runs",
        json=_body(runner="cursor_agent"),
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert response.status_code == 202
    assert response.json()["executed"] is True
    assert len(world["calls"]) == 1
    argv = world["calls"][0]["argv"]
    assert argv[0] == "agent"
    for flag in ("--dangerously-skip-permissions", "--force", "--yolo"):
        assert flag not in argv
    record = world["app"].state.runs[response.json()["run_id"]]
    _assert_content_free(record.bus, record.sse)
    assert record.bus[0]["type"] == "lar.agent.run.started"
    assert record.bus[0]["data"]["origin_kind"] == "turn"


def test_secrets_and_outside_files_are_excluded():
    world = _world()
    doc = world["doc"]
    workspace = doc["workspaces"][0]
    clearance = clear_workspace(doc, workspace, [".env", "notes.sensitive"])
    assert ".env" in clearance.secrets
    assert ".env" not in clearance.readable
    assert "secrets/key.txt" not in clearance.readable
    assert "escape" in clearance.outside
    assert "escape" not in clearance.readable
    assert "notes.sensitive" in clearance.readable
    assert "main.py" in clearance.readable
    response = world["client"].post(
        "/v1/runs",
        json=_body(include_sensitive=[".env", "notes.sensitive"]),
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert response.status_code == 202
    assert response.json()["executed"] is False
    assert ".env" in response.json()["secrets"]
    assert world["calls"] == []


def test_workspace_outside_the_allowlist_is_denied():
    world = _world()
    response = world["client"].post(
        "/v1/runs",
        json=_body(workspace="/etc"),
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert response.status_code == 403
    assert response.json()["code"] == "WORKSPACE_DENIED"
    assert world["calls"] == []


def test_default_executor_never_spawns():
    assert default_executor(argv=["claude", "-p"], readable=[], cwd="/", excluded_present=False) == {
        "spawned": False,
        "reason": "live_deferred",
    }


def test_argv_refuses_ungated_edit_and_keeps_force_off_persistent_workspaces():
    cfg = load_yaml(RUNNERS)["runners"]["claude_code"]
    try:
        build_argv(cfg, PROMPT, "edit", ephemeral=True, confirmed=False)
    except PermissionError as exc:
        assert "COMMIT_UNCONFIRMED" in str(exc)
    else:
        raise AssertionError("edit without confirmation built an argv")
    read_only = build_argv(cfg, PROMPT, "read_only", ephemeral=True, confirmed=False)
    assert "--dangerously-skip-permissions" not in read_only
    persistent = build_argv(cfg, PROMPT, "edit", ephemeral=False, confirmed=True)
    assert "--dangerously-skip-permissions" not in persistent
    ephemeral = build_argv(cfg, PROMPT, "edit", ephemeral=True, confirmed=True)
    assert "--dangerously-skip-permissions" in ephemeral


def test_cancel_and_idempotency():
    world = _world()
    (world["ws"] / ".env").unlink()
    (world["ws"] / "secrets" / "key.txt").unlink()
    (world["ws"] / "secrets").rmdir()
    (world["ws"] / "notes.sensitive").unlink()
    (world["ws"] / "escape").unlink()
    key = "same-key"
    headers = _headers(_token(world["edge"], "edge", "sebastian"))
    first = world["client"].post("/v1/runs", json=_body(idempotency_key=key), headers=headers)
    assert first.status_code == 202
    again = world["client"].post(
        "/v1/runs",
        json=_body(idempotency_key=key),
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert again.status_code == 202
    assert again.json()["run_id"] == first.json()["run_id"]
    assert len(world["calls"]) == 1
    conflict = world["client"].post(
        "/v1/runs",
        json=_body(idempotency_key=key, prompt="other"),
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert conflict.status_code == 409
    cancelled = world["client"].post(
        f"/v1/runs/{first.json()['run_id']}/cancel",
        headers=_headers(_token(world["edge"], "edge", "sebastian")),
    )
    assert cancelled.status_code == 202
    assert cancelled.json()["executed"] is False
