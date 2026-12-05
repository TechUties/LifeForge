"""S13.1 correction routes.

Identity is only X-Lar-Identity. A missing token is 401. Confirm and revert
need a direct edge token. act cannot confirm. The gateway may report a turn
and may propose a dependent action. It cannot confirm one.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from correction import CorrectionError, CorrectionStore
from memory import MemoryIndex, MemoryStoreError, Store
import secrets as lar_secrets

router = APIRouter()


class TurnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: str
    conversation_id: str
    text: str
    record_id: str | None = None
    field: str | None = None


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correction_id: str
    action: str


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correction_id: str
    word: str


class RevertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correction_id: str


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
    if confirm:
        if iss != "edge" or act is not None:
            raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    elif iss not in {"edge", "owui", "svc:mcp_gateway"}:
        raise HTTPException(status_code=401, detail="WRONG_ISSUER")
    return str(result["ns"]), iss, act


def _index(request: Request) -> MemoryIndex:
    index = getattr(request.app.state, "memory_index", None)
    if index is None:
        if os.environ.get("LAR_QDRANT_FAKE") == "1":
            index = MemoryIndex()
            request.app.state.memory_index = index
        else:
            raise HTTPException(status_code=503, detail="qdrant_unavailable")
    return index


def _open(request: Request) -> tuple[CorrectionStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    clock = getattr(request.app.state, "memory_clock", None)
    embed = getattr(request.app.state, "memory_embed", None)
    memory = Store(conn, _index(request), kek, clock=clock, embed_fn=embed)
    store = CorrectionStore(
        conn,
        memory,
        clock=clock,
        llm=getattr(request.app.state, "correction_llm", None),
    )
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except CorrectionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/correction/turn")
def post_turn(
    body: TurnBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda store: store.observe(
            ns,
            body.turn_id,
            body.conversation_id,
            body.text,
            record_id=body.record_id,
            field=body.field,
        ),
    )


@router.get("/lar/v1/correction/context")
def get_context(
    conversation_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.context(ns, conversation_id))


@router.post("/lar/v1/correction/action")
def post_action(
    body: ActionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.request_action(ns, body.correction_id, body.action))


@router.post("/lar/v1/correction/decision")
def post_confirm(
    body: ConfirmBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.confirm(ns, body.correction_id, body.word, iss=iss, act=act))


@router.post("/lar/v1/correction/revert")
def post_revert(
    body: RevertBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.revert(ns, body.correction_id, iss=iss, act=act))
