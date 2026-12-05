"""S5.1 budget read and trigger confirm.

No identity is 401. Confirm needs a direct iss=edge token whose sub owns the
namespace. An act token cannot confirm. Budget numbers come from fixture spend.
"""
from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request

from budget import load_budgets, read_ledger, view
from scheduler import confirm_trigger

router = APIRouter()


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool = False) -> dict[str, Any]:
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
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _rows(request: Request, ns: str) -> list[dict[str, Any]]:
    state_rows = getattr(request.app.state, "budget_rows", None)
    if state_rows is not None:
        return [row for row in state_rows if row.get("ns") in (None, ns)]
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return []
    conn = psycopg.connect(url)
    try:
        return read_ledger(conn, ns)
    finally:
        conn.close()


@router.get("/lar/v1/budget")
def get_budget(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    ns = str(result["ns"])
    snapshot = view(load_budgets(), _rows(request, ns), now=_now(request))
    return snapshot


@router.post("/lar/v1/triggers/{trigger_id}/confirm")
def confirm(
    trigger_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    if result.get("iss") != "edge":
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    payload = result.get("payload") or {}
    if payload.get("act") is not None:
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    sub = str(payload.get("sub") or "")
    ns = str(result["ns"])
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="TOOL_UNAVAILABLE")
    conn = psycopg.connect(url)
    try:
        try:
            body = confirm_trigger(conn, ns, trigger_id, sub)
        except PermissionError:
            raise HTTPException(status_code=403, detail="NS_OWNER") from None
        except LookupError:
            raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    finally:
        conn.close()
    return body


def _now(request: Request):
    from datetime import datetime, timezone

    clock = getattr(request.app.state, "clock", None)
    if clock is None:
        return datetime.now(timezone.utc)
    return clock()
