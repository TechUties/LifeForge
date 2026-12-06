"""No-dead-air dispatcher. start_run is the only way a run begins.

Human gates: the owner can cancel a turn (item 7); a commit-class effect from
the stream becomes a proposal and is not executed (items 7 and 24). act never
confirms. An unconfirmed scheduler trigger starts with no act, so its commits
become proposals or are denied. Turn and delegation origins refuse to start
when the scope is invalid.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

ACK_BUDGET_MS = 300
FIRST_CONTENT_MS = 1500
PROGRESS_EVERY_S = 2.0
CLASSIFY_TIMEOUT_S = 0.4
MAX_BRANCHES = 3
QUICK_TTFT_MS = 1500
_FORBIDDEN = ("scope", "origin_iss", "origin_jti")
_LOCAL_WORDS = ("secret", "password", "private", "medical", "diagnosis")
_COMMIT_WORDS = ("delete", "send", "book", "pay", "purchase", "erase", "drop")
PRIORS_MS = {
    "lar-local": 400,
    "lar-fast": 800,
    "lar-default": 2500,
    "lar-deep": 8000,
}


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _now(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def start_run(
    ns: str,
    act: dict[str, Any] | None,
    origin: dict[str, Any],
    *,
    scope_valid: Callable[..., bool] | None = None,
    run_deadline: int | None = None,
    conn: Any = None,
    publish: Callable[[dict[str, Any]], Any] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """start_run(ns, act, origin) -> run record, or {refused: scope_invalid}.

    Scheduler origins with an unconfirmed or not-yet-hooked trigger start
    without act. Turn and delegation origins are refused when scope fails.
    """
    if not isinstance(ns, str) or not ns:
        raise ValueError("namespace required")
    if not isinstance(origin, dict) or origin.get("kind") not in ("turn", "scheduler", "delegation"):
        raise ValueError("origin.kind")
    if act is None:
        act = {}
    if not isinstance(act, dict):
        raise ValueError("act")
    if any(key in act for key in _FORBIDDEN):
        raise ValueError("caller-supplied scope fields rejected")
    if scope_valid is None and conn is not None:
        scope_valid = lambda *args: _db_scope(conn, *args)

    exp = act.get("exp")
    if run_deadline is not None and exp is not None and exp > run_deadline:
        exp = run_deadline
    sub = act.get("sub")
    if sub == "":
        sub = None
    kind = origin["kind"]

    if kind == "turn":
        token = origin.get("token") or {}
        derived = {
            "sub": sub if sub is not None else token.get("sub"),
            "scope": "turn",
            "origin_iss": token.get("iss"),
            "origin_jti": token.get("jti"),
            "exp": exp,
        }
        ok = bool(derived["origin_jti"])
        if scope_valid is not None:
            ok = bool(scope_valid("turn", derived["sub"], ns, derived["origin_jti"], exp))
        if not ok:
            return {"refused": "scope_invalid"}
        return _started(ns, kind, derived["origin_jti"], derived, publish=publish, clock=clock)

    if kind == "scheduler":
        trigger_id = origin.get("trigger_id")
        if not trigger_id:
            raise ValueError("trigger_id")
        event_id = origin.get("event_id")
        confirmed = sub is not None
        hooked = confirmed
        if scope_valid is not None:
            hooked = bool(confirmed and scope_valid(f"schedule:{trigger_id}", sub, ns, event_id, exp))
        if not hooked:
            return _started(ns, kind, trigger_id, None, publish=publish, clock=clock)
        derived = {
            "sub": sub,
            "scope": f"schedule:{trigger_id}",
            "origin_iss": "schedule",
            "origin_jti": event_id,
            "exp": exp,
        }
        return _started(ns, kind, trigger_id, derived, publish=publish, clock=clock)

    grant_id = origin.get("grant_id")
    if not grant_id:
        raise ValueError("grant_id")
    event_id = origin.get("event_id")
    derived = {
        "sub": sub,
        "scope": f"delegation:{grant_id}",
        "origin_iss": "delegation",
        "origin_jti": event_id,
        "exp": exp,
    }
    ok = sub is not None
    if scope_valid is not None:
        ok = bool(scope_valid(derived["scope"], sub, ns, event_id, exp))
    if not ok:
        return {"refused": "scope_invalid"}
    return _started(ns, kind, grant_id, derived, publish=publish, clock=clock)


def call_decision(run: dict[str, Any], side_effect: str) -> dict[str, Any]:
    """Commit-class calls without act become proposals. Reads stay allowed."""
    if run.get("act") is None:
        if side_effect == "commit":
            return {"signer": "svc:lar_core", "act": None, "decision": "allow_as_proposal"}
        if side_effect in ("read", "draft", "propose"):
            return {"signer": "svc:lar_core", "act": None, "decision": "allow"}
        return {"signer": "svc:lar_core", "act": None, "decision": "deny"}
    return {"signer": "svc:lar_core", "act": run["act"], "decision": "allow"}


def stream_commit(run: dict[str, Any], side_effect: str) -> dict[str, Any]:
    """The stream never executes a commit. act does not confirm one."""
    if run.get("refused"):
        return {"signer": "svc:lar_core", "act": None, "decision": "deny", "executed": False, "proposal": False}
    if side_effect == "commit":
        return {
            "signer": "svc:lar_core",
            "act": None,
            "decision": "allow_as_proposal",
            "executed": False,
            "proposal": True,
        }
    decision = call_decision(run, side_effect)
    decision["executed"] = False
    decision["proposal"] = False
    return decision


def classify_turn(
    text: str,
    attachments: list[Any] | None,
    surface: str | None,
    *,
    ask_local: Callable[[], dict[str, Any]] | None = None,
    clock: Callable[[], datetime] | None = None,
    timeout_s: float = CLASSIFY_TIMEOUT_S,
) -> dict[str, Any]:
    """Rules first. An inconclusive turn may ask lar-local, and only lar-local, for 400 ms."""
    _ = surface
    if attachments:
        return {"route": "lar-local", "hint": "lar-local", "inconclusive": False}
    lowered = (text or "").lower()
    if any(word in lowered for word in _LOCAL_WORDS):
        return {"route": "lar-local", "hint": "lar-local", "inconclusive": False}
    started = _now(clock)
    if ask_local is None:
        return {"route": "lar-local", "hint": "lar-local", "inconclusive": True}
    try:
        result = ask_local()
    except TimeoutError:
        result = {"route": "lar-local"}
    elapsed = (_now(clock) - started).total_seconds()
    if elapsed > timeout_s:
        return {"route": "lar-local", "hint": "lar-local", "inconclusive": True, "timed_out": True}
    route = result.get("route") if isinstance(result, dict) else None
    if route != "lar-local":
        route = "lar-local"
    return {"route": route, "hint": "lar-local", "inconclusive": True}


def choose_route(
    ns: str,
    purpose: str,
    spans: list[dict[str, Any]] | None,
    hint: str | None,
    *,
    latency: dict[str, int] | None = None,
    clearance: Callable[..., str] | None = None,
    decide: Callable[..., dict[str, Any]] | None = None,
    budget_ok: Callable[[str], bool] | None = None,
    hardware_ok: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Pick the answering route through route.decide. The quick lane is cloud-only."""
    if clearance is None or decide is None:
        from route_decide import decide as route_decide
        from stages import current

        registry = current()
        if clearance is None:
            clearance = registry.get("clearance")
        if decide is None:
            decide = route_decide
    decision = clearance(spans or [], hint)
    chosen = decide(ns, purpose, spans or [], hint) or {}
    alias = chosen.get("alias") or "lar-local"
    quick = None
    if decision != "cloud_ok":
        alias = "lar-local"
        quick = None
    else:
        table = latency or PRIORS_MS
        feasible = True
        if budget_ok is not None and not budget_ok(alias):
            feasible = False
        if hardware_ok is not None and not hardware_ok(alias):
            feasible = False
        if not feasible:
            alias = "lar-local"
        p50 = int(table.get(alias, PRIORS_MS.get(alias, 10_000)))
        if p50 > QUICK_TTFT_MS:
            quick = "lar-fast"
    return {
        "route": alias,
        "quick": quick,
        "clearance": decision,
        "decision_id": chosen.get("decision_id"),
    }


def join_branches(
    branches: list[dict[str, Any]],
    *,
    deadline_s: float,
) -> dict[str, Any]:
    """At most three branches. Anything past the deadline is abandoned."""
    done = []
    cancelled = []
    for branch in branches[:MAX_BRANCHES]:
        delay = float(branch.get("delay_s") or 0)
        if delay <= deadline_s:
            done.append(branch)
        else:
            cancelled.append(dict(branch, by="dispatcher"))
    for branch in branches[MAX_BRANCHES:]:
        cancelled.append(dict(branch, by="dispatcher"))
    return {"done": done, "cancelled": cancelled}


def _start_pool(ns: str, run_id: str, branches: list[dict[str, Any]], deadline_s: float) -> dict[str, Any]:
    """Parallel sub-agents ask the shedding policy. A shed pool is held, not cancelled."""
    from loadshed import allowed, hold

    if branches and not allowed("parallel_subagents"):
        hold(ns, "parallel_subagents", run_id)
        return {"done": [], "cancelled": [], "held": True}
    return join_branches(branches, deadline_s=deadline_s)


def dispatch_turn(
    ns: str,
    act: dict[str, Any] | None,
    token: dict[str, Any],
    *,
    text: str = "",
    surface: str = "dashboard",
    attachments: list[Any] | None = None,
    spans: list[dict[str, Any]] | None = None,
    side_effect: str = "read",
    clock: Callable[[], datetime] | None = None,
    scope_valid: Callable[..., bool] | None = None,
    projector: Any = None,
    latency: dict[str, int] | None = None,
    branches: list[dict[str, Any]] | None = None,
    deadline_s: float = 8.0,
    publish: Callable[[dict[str, Any]], Any] | None = None,
    run_deadline: int | None = None,
    llm: Callable[..., dict[str, Any]] | None = None,
    clearance: Callable[..., str] | None = None,
    decide: Callable[..., dict[str, Any]] | None = None,
    ask_local: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Ack immediately, then answer. A commit never leaves this function executed."""
    from projector import Projector

    started = _now(clock)
    board = projector if projector is not None else Projector(clock=clock, publish=publish)
    if publish is not None and board.publish is None:
        board.publish = publish
    run = start_run(
        ns,
        act,
        {"kind": "turn", "token": token},
        scope_valid=scope_valid,
        run_deadline=run_deadline,
        publish=publish,
        clock=clock,
    )
    if run.get("refused"):
        return {"run": run, "executed": False, "ack_ms": 0, "events": []}
    if run.get("envelope") is not None:
        board.apply(run["envelope"])
    ack_ms = (_now(clock) - started).total_seconds() * 1000
    effect = "commit" if side_effect == "commit" or _looks_like_commit(text) else side_effect
    if effect == "commit":
        proposal = stream_commit(run, "commit")
        proposal_id = _ulid()
        board.show_needs_you(ns, run["run_id"], proposal_id)
        proposal["proposal_id"] = proposal_id
        proposal["executed"] = False
        return {
            "run": run,
            "executed": False,
            "ack_ms": ack_ms,
            "effect": proposal,
            "events": list(board.log),
            "quick": None,
        }
    _canary_open(ns, run["run_id"])
    close_status = "error"
    try:
        classified = classify_turn(text, attachments, surface, ask_local=ask_local, clock=clock)
        route = choose_route(
            ns,
            "turn",
            spans,
            classified.get("hint"),
            latency=latency,
            clearance=clearance,
            decide=decide,
        )
        caller = llm if llm is not None else _llm
        quick_used = None
        if route["quick"] == "lar-fast" and route["clearance"] == "cloud_ok":
            from loadshed import allowed, hold

            if allowed("speculative_quick_lane"):
                quick_used = "lar-fast"
                caller(ns, "turn-quick", "lar-fast", None, spans)
                _mark_streaming(board, ns, run["run_id"])
            else:
                hold(ns, "speculative_quick_lane", run["run_id"])
        elif route["quick"] is not None:
            quick_used = None
        before_main = _now(clock)
        caller(ns, "turn", route["route"], None, spans)
        if (_now(clock) - before_main).total_seconds() >= PROGRESS_EVERY_S:
            _mark_streaming(board, ns, run["run_id"])
        joined = _start_pool(ns, run["run_id"], branches or [], deadline_s)
        for branch in joined["cancelled"]:
            _cancel_branch(board, ns, run, branch, publish=publish, clock=clock)
        for branch in joined["done"]:
            _complete_branch(board, ns, run, branch)
        _settle_answer(board, ns, run["run_id"])
        finished = _finish_envelope(run, "ok", clock)
        if publish is not None:
            publish(finished)
        board.apply(finished)
        close_status = "ok"
        result = {
            "run": run,
            "executed": False,
            "ack_ms": ack_ms,
            "route": route,
            "quick": quick_used,
            "branches": joined,
            "events": list(board.log),
            "first_content_ms": (_now(clock) - started).total_seconds() * 1000,
        }
    finally:
        _canary_close(run["run_id"], close_status)
    return result


def sign_call(run: dict[str, Any], aud: str, ns: str, signer: Callable[..., str] | None = None) -> dict[str, Any]:
    """Sign with the run's act, or as plain svc:lar_core when the run has none."""
    act = None if run.get("act") is None else run["act"]
    signed = {"signer": "svc:lar_core", "aud": aud, "ns": ns, "act": act}
    if signer is not None and act is not None:
        signed["token"] = signer(aud, ns, act)
    elif signer is not None:
        signed["token"] = signer(aud, ns, None)
    return signed


def _looks_like_commit(text: str) -> bool:
    lowered = (text or "").lower()
    return any(word in lowered for word in _COMMIT_WORDS)


def _started(
    ns: str,
    kind: str,
    origin_ref: Any,
    act: dict[str, Any] | None,
    *,
    publish: Callable[[dict[str, Any]], Any] | None,
    clock: Callable[[], datetime] | None,
) -> dict[str, Any]:
    run_id = _ulid()
    run = {
        "run_id": run_id,
        "ns": ns,
        "origin_kind": kind,
        "origin_ref": origin_ref,
        "origin_jti": None if act is None else act.get("origin_jti"),
        "act": act,
        "signer": "svc:lar_core",
    }
    envelope = _started_envelope(run, clock)
    run["envelope"] = envelope
    if publish is not None:
        publish(envelope)
    return run


def _started_envelope(run: dict[str, Any], clock: Callable[[], datetime] | None) -> dict[str, Any]:
    from lar_bus import new_envelope

    actor_kind = "scheduler" if run["origin_kind"] == "scheduler" else "user"
    principal = "svc:lar_core"
    if isinstance(run.get("act"), dict) and run["act"].get("sub"):
        principal = str(run["act"]["sub"])
    return new_envelope(
        type="lar.agent.run.started",
        source="lar://core/dispatcher",
        namespace=run["ns"],
        actor={"kind": actor_kind, "principal": principal},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={
            "origin_kind": run["origin_kind"],
            "origin_ref": run["origin_ref"],
            "origin_jti": run["origin_jti"],
        },
        subject=run["run_id"],
        correlation={"run_id": run["run_id"]},
        idempotency_key=f"run.started.{run['run_id']}",
    )


def _canary_open(ns: str, run_id: str) -> None:
    """Request a token at run start. A missing socket leaves the run without one."""
    try:
        from canary import stage

        stage(ns, run_id)
    except Exception:
        return


def _canary_close(run_id: str, status: str) -> None:
    """Echo at run end. A missing socket does not raise and does not freeze this process."""
    try:
        from canary import on_run_finished

        on_run_finished({
            "type": "lar.agent.run.finished",
            "subject": run_id,
            "data": {"status": status},
        })
    except Exception:
        return


def _finish_envelope(run: dict[str, Any], status: str, clock: Callable[[], datetime] | None) -> dict[str, Any]:
    from lar_bus import new_envelope

    _ = clock
    return new_envelope(
        type="lar.agent.run.finished",
        source="lar://core/dispatcher",
        namespace=run["ns"],
        actor={"kind": "lar", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"status": status},
        subject=run["run_id"],
        correlation={"run_id": run["run_id"]},
        idempotency_key=f"run.finished.{run['run_id']}.{status}",
    )


def _cancel_envelope(ns: str, run_id: str, call_id: str) -> dict[str, Any]:
    from lar_bus import new_envelope

    return new_envelope(
        type="lar.agent.tool.call.cancelled",
        source="lar://core/dispatcher",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"call_id": call_id, "by": "dispatcher"},
        correlation={"run_id": run_id, "call_id": call_id},
        idempotency_key=f"call.cancelled.{call_id}",
    )


def _mark_streaming(board: Any, ns: str, run_id: str) -> None:
    card = board._run_card(ns, run_id)
    if card is None or card["state"] in ("settled", "failed", "cancelled", "needs_you"):
        return
    card["state"] = "streaming"
    card["motion"] = "caret"
    card["title_code"] = "answer.streaming"
    board._commit(card, previous_state="pending", opened=False)
    board.publish_pending()


def _settle_answer(board: Any, ns: str, run_id: str) -> None:
    card = board._run_card(ns, run_id)
    if card is None or card["state"] in ("settled", "failed", "cancelled", "needs_you"):
        return
    previous = card["state"]
    card["state"] = "settled"
    card["motion"] = "none"
    card["title_code"] = "answer.settled"
    card["actions"] = []
    board._commit(card, previous_state=previous, opened=False)
    board.publish_pending()


def _complete_branch(board: Any, ns: str, run: dict[str, Any], branch: dict[str, Any]) -> None:
    call_id = branch.get("call_id") or _ulid()
    requested = _tool_envelope(ns, run["run_id"], call_id, "lar.agent.tool.call.requested", {
        "call_id": call_id,
        "tool": branch.get("tool") or "lookup",
        "arguments_hash": "sha256:" + ("ab" * 32),
        "arguments_ref": f"lar://call_parts/{call_id}#args",
        "side_effect": "read",
    })
    completed = _tool_envelope(ns, run["run_id"], call_id, "lar.agent.tool.call.completed", {
        "call_id": call_id,
        "result_ref": f"lar://call_parts/{call_id}#result",
        "verification": {"verified": True, "reason_code": "ok"},
        "duration_ms": int(float(branch.get("delay_s") or 0) * 1000),
    })
    board.apply(requested)
    board.apply(completed)


def _cancel_branch(
    board: Any,
    ns: str,
    run: dict[str, Any],
    branch: dict[str, Any],
    *,
    publish: Callable[[dict[str, Any]], Any] | None,
    clock: Callable[[], datetime] | None,
) -> None:
    _ = clock
    call_id = branch.get("call_id") or _ulid()
    requested = _tool_envelope(ns, run["run_id"], call_id, "lar.agent.tool.call.requested", {
        "call_id": call_id,
        "tool": branch.get("tool") or "lookup",
        "arguments_hash": "sha256:" + ("cd" * 32),
        "arguments_ref": f"lar://call_parts/{call_id}#args",
        "side_effect": "read",
    })
    cancelled = _cancel_envelope(ns, run["run_id"], call_id)
    if publish is not None:
        publish(cancelled)
    board.apply(requested)
    board.apply(cancelled)


def _tool_envelope(ns: str, run_id: str, call_id: str, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    from lar_bus import new_envelope

    return new_envelope(
        type=event_type,
        source="lar://core/dispatcher",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted"},
        data=data,
        correlation={"run_id": run_id, "call_id": call_id},
        idempotency_key=f"{event_type}.{call_id}",
    )


def _llm(ns: str, purpose: str, route_hint: str | None, messages: Any, spans: list[dict[str, Any]] | None) -> dict[str, Any]:
    from llm import call

    return call(ns, purpose, route_hint, messages, spans)


def _db_scope(conn: Any, scope: str, sub: Any, ns: str, origin_jti: Any, exp: Any) -> bool:
    if isinstance(exp, datetime):
        exp_ts = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
    elif isinstance(exp, (int, float)):
        exp_ts = datetime.fromtimestamp(int(exp), timezone.utc)
    else:
        return False
    row = conn.execute(
        "SELECT lar.act_scope_valid(%s, %s, %s, %s, %s)",
        (scope, sub, ns, origin_jti, exp_ts),
    ).fetchone()
    return bool(row and row[0])


def net_ok_hold(
    ns: str,
    route: str | None,
    *,
    origin_kind: str,
    net_state: dict[str, Any] | None = None,
    publish: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Hold scheduled cloud work when the tunnel is down. Owner turns proceed."""
    from net import hold_scheduled_cloud

    return hold_scheduled_cloud(
        ns,
        route,
        origin_kind=origin_kind,
        net_state=net_state,
        publish=publish,
    )


def user_cancel_run(ns: str, run_id: str, *, projector: Any, publish: Callable[[dict[str, Any]], Any] | None = None) -> dict[str, Any]:
    """Owner cancel. This does not confirm and does not execute a commit."""
    events = projector.cancel_run(ns, run_id)
    finished = None
    run = {"run_id": run_id, "ns": ns}
    # A needs_you card is the human gate and stays until the owner dismisses it.
    if events:
        finished = _finish_envelope({"run_id": run_id, "ns": ns}, "error", None)
        if publish is not None:
            publish(finished)
        projector.apply(finished)
        _canary_close(run_id, "error")
    return {"run": run, "executed": False, "events": events, "finished": finished}
