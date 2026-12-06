"""S11.7 watchlist routes. A missing identity is 401.

Lar may propose an entry. Monitoring starts only at POST /lar/v1/watchlist/{id}/activate
with a direct iss=edge token. act does not confirm. That route does not end in
/confirm. A check of a proposed or paused entry dials nothing.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from namespaces import NamespaceError, authenticate
import secrets as lar_secrets
from watch import WatchError, WatchStore, live_mcp_transport, production_decide

router = APIRouter()


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    kind: str
    selector: str | None = None
    js: bool | None = None


class ProposeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    category: str
    obligation: str
    sources: list[SourceIn]
    schedule: str
    impact_hint: str
    status: str | None = None


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool = False) -> dict[str, Any]:
    try:
        found = authenticate(request.app.state.verifier, token, ns_header, confirm=confirm)
    except NamespaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if confirm and (found.get("iss") != "edge" or (found.get("payload") or {}).get("act") is not None):
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return found


def _open(request: Request) -> tuple[WatchStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    transport = getattr(request.app.state, "watch_transport", None) or live_mcp_transport
    decide = getattr(request.app.state, "watch_decide", None) or production_decide
    clock = getattr(request.app.state, "watch_clock", None)
    store = WatchStore(conn, kek=kek, transport=transport, decide=decide, clock=clock)
    return store, conn


def _run(request: Request, fn) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except WatchError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/watchlist")
async def post_watchlist(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    try:
        raw = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="bad_source") from exc
    try:
        body = ProposeIn.model_validate(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="bad_source") from exc
    payload = {
        "id": body.id,
        "category": body.category,
        "obligation": body.obligation,
        "sources": [item.model_dump(exclude_none=True) for item in body.sources],
        "schedule": body.schedule,
        "impact_hint": body.impact_hint,
    }
    return _run(
        request,
        lambda store: store.propose(
            found["ns"],
            payload,
            iss=str(found.get("iss") or ""),
            principal=str(found.get("principal") or ""),
        ),
    )


@router.get("/lar/v1/watchlist/{entry_id}")
def get_watchlist(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.get(found["ns"], entry_id))


@router.post("/lar/v1/watchlist/{entry_id}/activate")
def activate_watchlist(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    payload = found.get("payload") or {}
    return _run(
        request,
        lambda store: store.activate(
            found["ns"],
            entry_id,
            iss=str(found.get("iss") or ""),
            act=payload.get("act"),
        ),
    )


@router.post("/lar/v1/watchlist/{entry_id}/pause")
def pause_watchlist(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    payload = found.get("payload") or {}
    return _run(
        request,
        lambda store: store.pause(
            found["ns"],
            entry_id,
            iss=str(found.get("iss") or ""),
            act=payload.get("act"),
        ),
    )


@router.post("/lar/v1/watchlist/{entry_id}/check")
def check_watchlist(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.check(found["ns"], entry_id, force=True))
