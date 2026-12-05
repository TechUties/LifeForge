"""S13.2 rhythm routes.

Identity is only X-Lar-Identity. A missing token is 401. Paint and the
monthly card stay proposed until a direct iss=edge token posts /decision.
act cannot confirm. No route ends in /confirm.
"""
import os
from datetime import datetime
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from rhythm import RhythmError, RhythmStore, parse_time

router = APIRouter()


class ObservationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    kind: str
    value: float
    observed_at: str | None = None


class PaintCell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dow: int
    hour: int
    focus_score: float


class PaintBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cells: list[PaintCell] = Field(min_length=1)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    version: int | None = None


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> tuple[str, str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(
        token,
        ns_header=ns_header,
        audience="lar_core",
        confirm=confirm,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    iss = str(result.get("iss") or "")
    act = (result.get("payload") or {}).get("act")
    if confirm and (iss != "edge" or act is not None):
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return str(result["ns"]), iss, act


def _open(request: Request) -> tuple[RhythmStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    store = RhythmStore(conn, clock=getattr(request.app.state, "rhythm_clock", None))
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except RhythmError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


def _when(raw: str | None, request: Request) -> datetime:
    if raw:
        return parse_time(raw)
    clock = getattr(request.app.state, "rhythm_clock", None)
    if clock is not None:
        return clock()
    return datetime.now().astimezone()


@router.get("/lar/v1/rhythm/grid")
def get_grid(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.grid(ns))


@router.get("/lar/v1/rhythm/feeds")
def get_feeds(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.feeds(ns))


@router.post("/lar/v1/rhythm/observations")
def post_observation(
    body: ObservationBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    try:
        moment = _when(body.observed_at, request)
    except RhythmError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return _run(
        request,
        lambda store: store.observe(ns, body.kind, body.value, moment, source=body.source),
    )


@router.post("/lar/v1/rhythm/paint")
def post_paint(
    body: PaintBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    cells = [item.model_dump() for item in body.cells]
    return _run(request, lambda store: store.paint(ns, cells))


@router.post("/lar/v1/rhythm/paint/decision")
def post_paint_decision(
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    if body.version is None:
        raise HTTPException(status_code=400, detail="bad_version")
    return _run(
        request,
        lambda store: store.decide_paint(ns, int(body.version), body.decision, iss=iss, act=act),
    )


@router.post("/lar/v1/rhythm/suggestions")
def post_suggestion(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.suggest(ns))


@router.post("/lar/v1/rhythm/suggestions/{suggestion_id}/decision")
def post_suggestion_decision(
    suggestion_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda store: store.decide_suggestion(ns, suggestion_id, body.decision, iss=iss, act=act),
    )
