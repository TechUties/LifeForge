"""S3.1 stream, cards, dispatcher, and reduced-motion lint. No network."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fakeredis import FakeRedis
from fastapi.testclient import TestClient
from ulid import ULID

import lar_bus
from app import create_app
from attention_queue import AttentionQueue
from dispatcher import (
    ACK_BUDGET_MS,
    choose_route,
    classify_turn,
    dispatch_turn,
    start_run,
    stream_commit,
)
from identity import IdentityVerifier, sign_token
from projector import (
    FAILURE_SENTENCE,
    Projector,
    heartbeat_frame,
    lint_reduced_motion,
    replay_since_postgres,
    sse_frames,
    stored_card,
)

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = {
    "content",
    "text",
    "title",
    "body",
    "message",
    "preview",
    "statement",
    "transcript",
    "summary",
    "body_md",
}


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    lar_bus._SCHEMA_CACHE = None


def _uid() -> str:
    return str(ULID())


def _envelope(event_type: str, data: dict, *, ns: str = "sebastian", run_id: str | None = None, call_id: str | None = None) -> dict:
    correlation = {}
    if run_id:
        correlation["run_id"] = run_id
    if call_id:
        correlation["call_id"] = call_id
    return lar_bus.new_envelope(
        type=event_type,
        source="lar://gateway/test",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted"},
        data=data,
        correlation=correlation or None,
    )


def _walk(value, *, allow: set[str] | None = None) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if allow is None or key not in allow:
                assert key not in FORBIDDEN, key
            _walk(item, allow=allow)
    elif isinstance(value, list):
        for item in value:
            _walk(item, allow=allow)


def _token(private, *, iss: str, ns: str = "sebastian", jti: str | None = None, act: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": "owner" if not iss.startswith("svc:") else iss,
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": jti or _uid(),
    }
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def _verifier() -> tuple[IdentityVerifier, dict]:
    edge = Ed25519PrivateKey.generate()
    owui = Ed25519PrivateKey.generate()
    keys = {"edge": edge.public_key(), "owui": owui.public_key()}
    return IdentityVerifier(keys), {"edge": edge, "owui": owui}


@pytest.fixture(scope="module")
def cards_pg(bus_pg: str) -> str:
    mig = ROOT / "personal-assistant/lar/migrations"
    with psycopg.connect(bus_pg) as conn:
        for name in ("003_cards.sql", "003b_attention_queue.sql"):
            conn.execute((mig / name).read_text(encoding="utf-8"))
        conn.commit()
    return bus_pg


def test_projector_state_machine_and_failure_sentence_stays_off_the_bus(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    clock = Clock()
    board = Projector(clock=clock)
    run_id = _uid()
    call_id = _uid()
    proposal_id = _uid()
    steps = [
        ("lar.agent.tool.call.requested", {"call_id": call_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{call_id}#args", "side_effect": "read"}, "pending", "pulse"),
        ("lar.agent.tool.call.started", {"call_id": call_id, "steps_total": 2}, "streaming", "caret"),
        ("lar.agent.tool.call.progress", {"call_id": call_id, "step": 1, "steps_total": 2, "label_code": "reading_tasks"}, "streaming", "caret"),
        ("lar.agent.tool.call.partial", {"call_id": call_id, "part_index": 0, "mime": "text/plain", "data_ref": f"lar://call_parts/{call_id}#p0", "final_part": False}, "partial", "caret"),
        ("lar.agent.tool.call.completed", {"call_id": call_id, "result_ref": f"lar://call_parts/{call_id}#result", "verification": {"verified": True, "reason_code": "ok"}, "duration_ms": 10}, "settled", "none"),
    ]
    for event_type, data, state, motion in steps:
        events = board.apply(_envelope(event_type, data, run_id=run_id, call_id=call_id))
        assert events and events[-1]["data"]["state"] == state
        assert events[-1]["data"].keys() <= {"card_id", "kind", "state"}
        lar_bus.validate_envelope(events[-1])
        _walk(events[-1]["data"])
        card = board._call_card("sebastian", call_id)
        assert card["state"] == state and card["motion"] == motion
        _walk(stored_card(card))
    failed_id = _uid()
    failed = board.apply(_envelope(
        "lar.agent.tool.call.failed",
        {"call_id": failed_id, "failure_class": "POLICY_DENIED", "retryable": False, "code": "policy_denied"},
        run_id=run_id,
        call_id=failed_id,
    ))
    board.apply(_envelope(
        "lar.agent.tool.call.requested",
        {"call_id": failed_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{failed_id}#args", "side_effect": "read"},
        run_id=run_id,
        call_id=failed_id,
    ))
    # requested after failed is ignored once terminal; open the failure on a fresh call
    fresh = _uid()
    board.apply(_envelope(
        "lar.agent.tool.call.requested",
        {"call_id": fresh, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{fresh}#args", "side_effect": "read"},
        run_id=run_id,
        call_id=fresh,
    ))
    failed = board.apply(_envelope(
        "lar.agent.tool.call.failed",
        {"call_id": fresh, "failure_class": "POLICY_DENIED", "retryable": False, "code": "policy_denied"},
        run_id=run_id,
        call_id=fresh,
    ))
    assert failed[-1]["data"]["state"] == "failed"
    assert "Policy" not in json.dumps(failed[-1]["data"])
    rendered = board.render(board._call_card("sebastian", fresh))
    assert rendered["body_md"] == FAILURE_SENTENCE["POLICY_DENIED"]
    assert rendered["motion"] == "none"
    started = clock()
    created = board.apply(_envelope("lar.agent.proposal.created", {"proposal_id": proposal_id, "status": "pending"}, run_id=run_id))
    assert (clock() - started).total_seconds() * 1000 <= ACK_BUDGET_MS
    assert created[-1]["type"] == "lar.ui.card.needs_you"
    card = board._proposal_card("sebastian", proposal_id)
    assert card["state"] == "needs_you" and card["motion"] == "attention_once"
    labels = {action["kind"] for action in card["actions"]}
    assert labels == {"confirm", "edit", "dismiss"}
    settled = board.apply(_envelope("lar.agent.proposal.executed", {"proposal_id": proposal_id, "status": "executed"}, run_id=run_id))
    assert settled[-1]["data"]["state"] == "settled"
    assert board._proposal_card("sebastian", proposal_id)["motion"] == "none"
    _ = failed


def test_partials_coalesce_to_ten_per_second():
    clock = Clock()
    board = Projector(clock=clock)
    call_id = _uid()
    run_id = _uid()
    board.apply(_envelope(
        "lar.agent.tool.call.requested",
        {"call_id": call_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{call_id}#args", "side_effect": "read"},
        run_id=run_id,
        call_id=call_id,
    ))
    emitted = []
    for index in range(15):
        emitted.extend(board.apply(_envelope(
            "lar.agent.tool.call.partial",
            {"call_id": call_id, "part_index": index, "mime": "text/plain", "data_ref": f"lar://call_parts/{call_id}#p{index}", "final_part": False},
            run_id=run_id,
            call_id=call_id,
        )))
    assert len(emitted) == 1
    clock.advance(0.1)
    emitted.extend(board.apply(_envelope(
        "lar.agent.tool.call.partial",
        {"call_id": call_id, "part_index": 15, "mime": "text/plain", "data_ref": f"lar://call_parts/{call_id}#p15", "final_part": True},
        run_id=run_id,
        call_id=call_id,
    )))
    assert len(emitted) == 2
    assert len(board._call_card("sebastian", call_id)["part_refs"]) == 16


def test_replay_since_and_last_event_id():
    board = Projector(clock=Clock())
    run_id = _uid()
    board.apply(_envelope("lar.agent.run.started", {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()}, run_id=run_id))
    call_id = _uid()
    board.apply(_envelope(
        "lar.agent.tool.call.requested",
        {"call_id": call_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{call_id}#args", "side_effect": "read"},
        run_id=run_id,
        call_id=call_id,
    ))
    first, second = [event["id"] for event in board.log if event["type"].startswith("lar.ui.card.")]
    missed = sse_frames(board, "sebastian", first, heartbeats=0)
    assert len(missed) == 1
    assert f"id: {second}" in missed[0]
    assert first not in missed[0]
    assert heartbeat_frame().startswith(": heartbeat")


def test_every_branch_reaches_a_terminal_card():
    clock = Clock()
    token = {"iss": "edge", "sub": "owner", "jti": _uid()}
    branches = [
        {"tool": "lookup", "delay_s": 0, "call_id": _uid()},
        {"tool": "lookup", "delay_s": 0, "call_id": _uid()},
        {"tool": "lookup", "delay_s": 30, "call_id": _uid()},
        {"tool": "lookup", "delay_s": 0, "call_id": _uid()},
    ]
    published = []
    board = Projector(clock=clock)
    result = dispatch_turn(
        "sebastian",
        {"sub": "owner", "exp": 100},
        token,
        text="list tasks",
        clock=clock,
        scope_valid=lambda *args: True,
        projector=board,
        publish=published.append,
        branches=branches,
        deadline_s=1,
        llm=lambda *args, **kwargs: {"route": "lar-local"},
        clearance=lambda *args, **kwargs: "local_only",
        decide=lambda *args, **kwargs: {"alias": "lar-local", "decision_id": _uid()},
    )
    assert result["executed"] is False
    assert result["ack_ms"] <= ACK_BUDGET_MS
    assert result["quick"] is None
    tool_cards = [card for card in board.cards.values() if card["kind"] == "tool"]
    assert len(tool_cards) == 4
    assert {card["state"] for card in tool_cards} <= {"settled", "cancelled"}
    assert any(card["state"] == "cancelled" for card in tool_cards)
    answer = board._run_card("sebastian", result["run"]["run_id"])
    assert answer["state"] == "settled"
    assert any(event["type"] == "lar.agent.tool.call.cancelled" and event["data"]["by"] == "dispatcher" for event in published)


def test_stream_cannot_commit_without_a_proposal():
    clock = Clock()
    board = Projector(clock=clock)
    published = []
    token = {"iss": "edge", "sub": "owner", "jti": _uid()}
    result = dispatch_turn(
        "sebastian",
        {"sub": "owner", "exp": 100},
        token,
        text="delete the overdue task",
        clock=clock,
        scope_valid=lambda *args: True,
        projector=board,
        publish=published.append,
        llm=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("commit must not call a model")),
        clearance=lambda *args, **kwargs: "local_only",
        decide=lambda *args, **kwargs: {"alias": "lar-local"},
    )
    assert result["executed"] is False
    assert result["effect"]["decision"] == "allow_as_proposal"
    assert result["effect"]["executed"] is False
    assert result["effect"]["act"] is None
    types = [event["type"] for event in board.log]
    assert "lar.ui.card.needs_you" in types
    assert "lar.agent.proposal.executed" not in types
    assert "lar.agent.tool.call.completed" not in types
    card = board._run_card("sebastian", result["run"]["run_id"])
    assert card["state"] == "needs_you"
    scheduled = start_run(
        "sebastian",
        {"sub": None, "exp": 100},
        {"kind": "scheduler", "trigger_id": "unconfirmed", "event_id": _uid()},
        scope_valid=lambda *args: False,
    )
    assert scheduled["act"] is None
    effect = stream_commit(scheduled, "commit")
    assert effect["decision"] == "allow_as_proposal"
    assert effect["executed"] is False
    with_act = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "turn", "token": token},
        scope_valid=lambda *args: True,
    )
    forced = stream_commit(with_act, "commit")
    assert forced["executed"] is False
    assert forced["decision"] == "allow_as_proposal"
    assert forced["act"] is None


def test_start_run_kinds_match_the_corrected_contract():
    token = {"iss": "edge", "sub": "owner", "jti": _uid()}
    turn = start_run("sebastian", {"sub": "owner", "exp": 100}, {"kind": "turn", "token": token})
    assert turn["act"]["scope"] == "turn"
    assert turn["act"]["origin_iss"] == "edge"
    assert turn["act"]["origin_jti"] == token["jti"]
    assert turn["signer"] == "svc:lar_core"
    scheduled = start_run(
        "sebastian",
        {"sub": "owner", "exp": 50},
        {"kind": "scheduler", "trigger_id": "trig", "event_id": _uid()},
        scope_valid=lambda *args: True,
        run_deadline=40,
    )
    assert scheduled["act"]["scope"] == "schedule:trig"
    assert scheduled["act"]["origin_iss"] == "schedule"
    assert scheduled["act"]["exp"] == 40
    delegated = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "delegation", "grant_id": "grant", "event_id": _uid()},
        scope_valid=lambda *args: True,
    )
    assert delegated["act"]["scope"] == "delegation:grant"
    with pytest.raises(ValueError):
        start_run("sebastian", {"sub": "owner", "scope": "turn"}, {"kind": "turn", "token": token})
    refused = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "turn", "token": token},
        scope_valid=lambda *args: False,
    )
    assert refused == {"refused": "scope_invalid"}
    revoked = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "delegation", "grant_id": "gone", "event_id": _uid()},
        scope_valid=lambda *args: False,
    )
    assert revoked == {"refused": "scope_invalid"}
    bare = start_run(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"kind": "scheduler", "trigger_id": "new", "event_id": _uid()},
        scope_valid=lambda *args: False,
    )
    assert bare["act"] is None and "run_id" in bare


def test_quick_lane_is_not_chosen_when_clearance_refuses_cloud():
    def decide(ns, purpose, spans, hint):
        _ = ns, purpose, spans, hint
        return {"alias": "lar-fast", "decision_id": "decide-1"}

    refused = choose_route(
        "sebastian",
        "turn",
        [{"class": "secret"}],
        "lar-fast",
        clearance=lambda spans, dest: "local_only",
        decide=decide,
        latency={"lar-fast": 100, "lar-default": 9000},
    )
    assert refused["route"] == "lar-local"
    assert refused["quick"] is None
    allowed = choose_route(
        "sebastian",
        "turn",
        [{"class": "public"}],
        "lar-default",
        clearance=lambda spans, dest: "cloud_ok",
        decide=lambda *args: {"alias": "lar-default", "decision_id": "decide-2"},
        latency={"lar-default": 3000, "lar-fast": 200},
    )
    assert allowed["quick"] == "lar-fast"
    seen = []

    def llm(ns, purpose, hint, messages, spans):
        _ = ns, purpose, messages, spans
        seen.append(hint)
        return {"route": hint}

    clock = Clock()
    dispatch_turn(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"iss": "edge", "sub": "owner", "jti": _uid()},
        text="hello",
        clock=clock,
        scope_valid=lambda *args: True,
        llm=llm,
        clearance=lambda *args, **kwargs: "local_only",
        decide=decide,
        latency={"lar-fast": 100, "lar-default": 9000},
    )
    assert "lar-fast" not in seen


def test_classify_timeout_stays_on_lar_local():
    clock = Clock()

    def ask():
        clock.advance(0.5)
        return {"route": "lar-fast"}

    timed = classify_turn("what time is it", None, "dashboard", ask_local=ask, clock=clock)
    assert timed["route"] == "lar-local" and timed["timed_out"] is True
    local = classify_turn("my medical notes", None, "dashboard", ask_local=ask, clock=clock)
    assert local["route"] == "lar-local" and local["inconclusive"] is False
    attached = classify_turn("hello", ["file"], "dashboard", ask_local=ask, clock=clock)
    assert attached["route"] == "lar-local"


def test_progress_while_work_runs_and_ack_budget():
    clock = Clock()

    def llm(*args, **kwargs):
        clock.advance(2)
        return {"route": "lar-local"}

    board = Projector(clock=clock)
    result = dispatch_turn(
        "sebastian",
        {"sub": "owner", "exp": 100},
        {"iss": "edge", "sub": "owner", "jti": _uid()},
        text="hello",
        clock=clock,
        scope_valid=lambda *args: True,
        projector=board,
        llm=llm,
        clearance=lambda *args, **kwargs: "local_only",
        decide=lambda *args: {"alias": "lar-local", "decision_id": "d"},
    )
    assert result["ack_ms"] <= ACK_BUDGET_MS
    assert any(event["data"].get("state") == "streaming" for event in board.log if event["type"].startswith("lar.ui.card."))


def test_attention_override_else_idle():
    clock = Clock()
    queue = AttentionQueue(clock=clock)
    assert queue.state("sebastian")["state"] == "idle"
    assert queue.state("sebastian")["source"] == "inferred"
    assert queue.state("sebastian")["override"]["active"] is False
    item = queue.enqueue("sebastian", {"card_id": _uid(), "kind": "notice"}, None)
    assert item
    assert queue.state("sebastian")["queue_len"] == 1
    assert queue.release("sebastian") == 1
    assert queue.state("sebastian")["queue_len"] == 0
    queue.set_override("sebastian", "in-deep-work", set_by="owner")
    current = queue.state("sebastian")
    assert current["state"] == "in-deep-work"
    assert current["source"] == "manual"
    assert current["override"]["active"] is True
    with pytest.raises(ValueError):
        queue.enqueue("sebastian", {"text": "a note"})


def test_reduced_motion_lint_on_the_live_panel():
    text = (ROOT / "nginx/html/index.html").read_text(encoding="utf-8")
    start = text.index("<!-- >>> lar:S3 -->")
    end = text.index("<!-- <<< lar:S3 -->", start)
    assert lint_reduced_motion(text[start:end]) == []
    broken = ".pulse { animation: spin 1s infinite; } @keyframes spin { from { opacity: 0; } to { opacity: 1; } }"
    assert lint_reduced_motion(broken)


def test_answer_body_is_a_ref_and_disappears_when_shredded():
    board = Projector(clock=Clock())
    run_id = _uid()
    board.apply(_envelope("lar.agent.run.started", {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()}, run_id=run_id))
    card = board._run_card("sebastian", run_id)
    ref = board.note_body("sebastian", card["card_id"], b"UNIQUEBODYTEXT")
    assert ref.startswith("lar://card_bodies/")
    assert "UNIQUEBODYTEXT" not in json.dumps(stored_card(board.cards[card["card_id"]]))
    appended = [event for event in board.log if event["type"] == "lar.ui.thread.appended"]
    assert appended and appended[-1]["data"] == {}
    assert "UNIQUEBODYTEXT" not in json.dumps(appended[-1])
    assert board.render(card)["body_md"] == "UNIQUEBODYTEXT"
    board.shred_body("sebastian", ref)
    assert board.render(board.cards[card["card_id"]])["body_md"] == ""


def test_xack_waits_for_both_writes():
    redis = FakeRedis()
    call_id = _uid()
    envelope = _envelope(
        "lar.agent.tool.call.requested",
        {"call_id": call_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{call_id}#args", "side_effect": "read"},
        call_id=call_id,
    )
    acked = []

    def fail(event):
        _ = event
        raise RuntimeError("bus down")

    board = Projector(clock=Clock(), publish=fail)
    redis.xack = lambda *args, **kwargs: acked.append(args)
    with pytest.raises(RuntimeError):
        board.handle(redis, "1-0", envelope)
    assert acked == []
    seen = []
    board.publish = seen.append
    board.handle(redis, "1-0", envelope)
    assert acked and seen


def test_stream_requires_identity_and_replays(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    verifier, keys = _verifier()
    app = create_app(verifier=verifier, start_relay=False)
    board = Projector(clock=Clock())
    run_id = _uid()
    board.apply(_envelope("lar.agent.run.started", {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()}, run_id=run_id))
    call_id = _uid()
    board.apply(_envelope(
        "lar.agent.tool.call.requested",
        {"call_id": call_id, "tool": "tasks_list", "arguments_hash": "sha256:" + "ab" * 32, "arguments_ref": f"lar://call_parts/{call_id}#args", "side_effect": "read"},
        run_id=run_id,
        call_id=call_id,
    ))
    app.state.projector = board
    app.state.sse_heartbeats = 0
    client = TestClient(app)
    assert client.get("/lar/v1/stream").status_code == 401
    assert client.get("/lar/v1/cards").status_code == 401
    owui = _token(keys["owui"], iss="owui")
    assert client.get("/lar/v1/stream", headers={"X-Lar-Identity": owui, "X-Lar-NS": "sebastian"}).status_code == 403
    first = next(event["id"] for event in board.log if event["type"] == "lar.ui.card.opened")
    edge = _token(keys["edge"], iss="edge")
    replay = client.get(
        "/lar/v1/stream",
        headers={"X-Lar-Identity": edge, "X-Lar-NS": "sebastian", "Last-Event-ID": first},
    )
    assert replay.status_code == 200
    assert f"id: {first}" not in replay.text
    assert "event: card" in replay.text
    paths = set(app.openapi()["paths"])
    assert "/lar/v1/stream" in paths and "/lar/v1/cards" in paths
    confirm_paths = sorted(
        path
        for path in paths
        if path.startswith("/lar/v1/") and path.endswith("/confirm") and "/ns/" not in path
    )
    assert confirm_paths == [
        "/lar/v1/place/{place_id}/confirm",
        "/lar/v1/road/triggers/{trigger_id}/confirm",
        "/lar/v1/triggers/{trigger_id}/confirm",
    ]
    turn = client.post(
        "/lar/v1/turns",
        headers={"X-Lar-Identity": _token(keys["edge"], iss="edge"), "X-Lar-NS": "sebastian"},
        json={"text": "delete the task", "surface": "dashboard"},
    )
    assert turn.status_code == 200
    body = turn.json()
    assert body["executed"] is False
    assert body["card"]["state"] == "needs_you"


def test_real_scope_function_starts_unconfirmed_scheduler_and_refuses_bad_turns(cards_pg: str):
    with psycopg.connect(cards_pg) as conn:
        scheduled = start_run(
            "sebastian",
            {"sub": "owner", "exp": 1_900_000_000},
            {"kind": "scheduler", "trigger_id": "trig", "event_id": _uid()},
            conn=conn,
        )
        refused = start_run(
            "sebastian",
            {"sub": "owner", "exp": 1_900_000_000},
            {"kind": "turn", "token": {"iss": "edge", "sub": "owner", "jti": _uid()}},
            conn=conn,
        )
    assert scheduled["act"] is None and "run_id" in scheduled
    assert refused == {"refused": "scope_invalid"}


def test_cards_and_attention_are_namespace_scoped(cards_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    monkeypatch.setenv("LAR_DATABASE_URL", cards_pg)
    lar_bus._SCHEMA_CACHE = None
    kek = b"k" * 32
    with psycopg.connect(cards_pg) as conn:
        board = Projector(clock=Clock())
        run_id = _uid()
        board.apply(_envelope("lar.agent.run.started", {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()}, run_id=run_id))
        card = board._run_card("sebastian", run_id)
        ref = board.note_body("sebastian", card["card_id"], b"kept-local", kek=kek, conn=conn)
        board.persist_dirty(conn)
        assert board.resolve("sebastian", ref, conn=conn, kek=kek) == "kept-local"
        board.shred_body("sebastian", ref, conn=conn)
        assert board.resolve("sebastian", ref, conn=conn, kek=kek) is None
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden = conn.execute("SELECT card_id FROM lar.cards").fetchall()
        assert hidden == []
        queue = AttentionQueue(conn=conn, clock=Clock())
        queue.enqueue("sebastian", {"card_id": _uid()})
        queue.set_override("sebastian", "focused-on-task", set_by="owner")
        assert queue.state("sebastian")["state"] == "focused-on-task"
        assert queue.state("sebastian")["queue_len"] == 1
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            hidden_q = conn.execute("SELECT id FROM lar.attention_queue").fetchall()
        assert hidden_q == []


def test_postgres_replay_returns_events_after_the_cursor(cards_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    monkeypatch.setenv("LAR_DATABASE_URL", cards_pg)
    lar_bus._SCHEMA_CACHE = None
    board = Projector(clock=Clock(), publish=lar_bus.publish)
    first_run = _uid()
    first = board.apply(_envelope(
        "lar.agent.run.started",
        {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()},
        run_id=first_run,
    ))
    second_run = _uid()
    second = board.apply(_envelope(
        "lar.agent.run.started",
        {"origin_kind": "turn", "origin_ref": _uid(), "origin_jti": _uid()},
        run_id=second_run,
    ))
    with psycopg.connect(cards_pg) as conn:
        rows = replay_since_postgres(conn, "sebastian", first[0]["id"])
    ids = [row["id"] for row in rows]
    assert second[0]["id"] in ids
    assert first[0]["id"] not in ids
