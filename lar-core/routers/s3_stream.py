"""SSE card stream and the turn intake. Auto-discovered; do not edit app.py.

The stream is a push surface for an identified principal. It never confirms a
proposal: act is rejected, owui is rejected, and a commit-class turn becomes
a needs_you card instead of an effect. Confirm, Edit, and Dismiss are posted
to the gateway by the dashboard.
"""
import time
from typing import Any, Iterator

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from dispatcher import dispatch_turn, user_cancel_run
from projector import Projector, heartbeat_frame, replay_since_postgres, sse_frames

router = APIRouter()
HEARTBEAT_S = 15


class TurnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = ""
    surface: str = "dashboard"
    attachments: list[str] = []
    spans: list[dict[str, Any]] = []
    side_effect: str = "read"


def _principal(request: Request) -> dict[str, Any]:
    token = request.headers.get("x-lar-identity")
    ns_header = request.headers.get("x-lar-ns")
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=False)
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    if result.get("iss") == "owui":
        raise HTTPException(status_code=403, detail="OWUI_CANNOT_CONFIRM")
    if (result.get("payload") or {}).get("act") is not None:
        raise HTTPException(status_code=403, detail="ACT_CANNOT_CONFIRM")
    return result


def _board(request: Request) -> Projector:
    existing = getattr(request.app.state, "projector", None)
    if isinstance(existing, Projector):
        return existing
    board = Projector()
    request.app.state.projector = board
    return board


def _scope(request: Request):
    verifier = request.app.state.verifier
    factory = getattr(verifier, "conn_factory", None)
    if factory is None:
        return None

    def check(scope: str, sub: Any, ns: str, origin_jti: Any, exp: Any) -> bool:
        from dispatcher import _db_scope

        conn = factory()
        try:
            return _db_scope(conn, scope, sub, ns, origin_jti, exp)
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()

    return check


@router.get("/lar/v1/stream")
def stream_cards(
    request: Request,
    since: str | None = None,
    surface: str | None = None,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    _ = surface
    principal = _principal(request)
    ns = str(principal["ns"])
    cursor = last_event_id or since
    board = _board(request)
    conn = getattr(request.app.state, "db_conn", None)
    frames = _replay_frames(board, ns, cursor, conn)

    def generate() -> Iterator[str]:
        yield from frames
        limit = getattr(request.app.state, "sse_heartbeats", None)
        if limit is None:
            while True:
                yield heartbeat_frame()
                time.sleep(HEARTBEAT_S)
        for _beat in range(int(limit)):
            yield heartbeat_frame()

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/lar/v1/cards")
def list_cards(request: Request, state: str | None = None) -> dict[str, Any]:
    principal = _principal(request)
    ns = str(principal["ns"])
    board = _board(request)
    cards = [board.render(card) for card in board.list_cards(ns, state)]
    return {"cards": cards}


@router.post("/lar/v1/turns")
def post_turn(body: TurnBody, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    from ritual import hold_turn

    held = hold_turn(str(principal["ns"]), body.text)
    if held is not None:
        return held
    ns = str(principal["ns"])
    payload = principal.get("payload") or {}
    token = {"iss": payload.get("iss"), "sub": payload.get("sub"), "jti": payload.get("jti")}
    board = _board(request)
    result = dispatch_turn(
        ns,
        {"sub": payload.get("sub"), "exp": payload.get("exp")},
        token,
        text=body.text,
        surface=body.surface,
        attachments=body.attachments,
        spans=body.spans,
        side_effect=body.side_effect if body.side_effect == "commit" else "read",
        projector=board,
        scope_valid=_scope(request),
    )
    if result.get("executed"):
        raise HTTPException(status_code=403, detail="STREAM_CANNOT_COMMIT")
    card = None
    if result.get("run") and result["run"].get("run_id"):
        found = board._run_card(ns, result["run"]["run_id"])
        if found is not None:
            card = board.render(found)
    return {
        "run_id": (result.get("run") or {}).get("run_id"),
        "refused": (result.get("run") or {}).get("refused"),
        "executed": False,
        "ack_ms": result.get("ack_ms"),
        "card": card,
        "effect": result.get("effect"),
    }


@router.post("/lar/v1/calls/{call_id}/cancel")
def cancel_call(call_id: str, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    board = _board(request)
    events = board.cancel_call(str(principal["ns"]), call_id)
    return {"executed": False, "cancelled": bool(events)}


@router.post("/lar/v1/runs/{run_id}/cancel")
def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    board = _board(request)
    result = user_cancel_run(str(principal["ns"]), run_id, projector=board)
    result["executed"] = False
    return {"executed": False, "cancelled": bool(result.get("events"))}


def _replay_frames(board: Projector, ns: str, since: str | None, conn: Any) -> list[str]:
    if since and conn is not None and not any(event.get("id") == since for event in board.log if event.get("namespace") == ns):
        envelopes = replay_since_postgres(conn, ns, since)
        frames = []
        for envelope in envelopes:
            card_id = (envelope.get("ui") or {}).get("card_id") or envelope.get("subject")
            card = board.cards.get(card_id) if isinstance(card_id, str) else None
            if card is None:
                continue
            from projector import format_sse

            frames.append(format_sse(envelope, board.render(card)))
        return frames
    return sse_frames(board, ns, since, heartbeats=0)
