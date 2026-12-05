"""S5.2 deep work routes.

No identity is 401. The deadline decision needs a direct iss=edge token whose sub
owns the namespace. An act token cannot decide. The job route is a hint.
"""
from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request

from deepwork import confirm_deadline, create_job, record_deadline, stop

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


def _connect() -> Any:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="TOOL_UNAVAILABLE")
    return psycopg.connect(url)


@router.post("/lar/v1/deepwork/deadlines")
def post_deadline(
    payload: dict[str, Any],
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    ns = str(result["ns"])
    try:
        urgency = float(payload.get("urgency") or 0)
    except (TypeError, ValueError):
        urgency = 0.0
    conn = _connect()
    try:
        try:
            body = record_deadline(conn, ns, str(payload.get("text") or ""), urgency=urgency)
        except ValueError:
            raise HTTPException(status_code=400, detail="INPUT_INVALID") from None
    finally:
        conn.close()
    body["deadline_hard"] = False
    return body


@router.post("/lar/v1/deepwork/deadlines/{task_id}/decision")
def post_deadline_confirm(
    task_id: str,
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
    conn = _connect()
    try:
        try:
            body = confirm_deadline(conn, ns, task_id, sub)
        except PermissionError:
            raise HTTPException(status_code=403, detail="NS_OWNER") from None
        except LookupError:
            raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    finally:
        conn.close()
    return body


@router.post("/lar/v1/deepwork/jobs")
def post_job(
    payload: dict[str, Any],
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    payload_claims = result.get("payload") or {}
    principal = str(payload_claims.get("sub") or "")
    ns = str(result["ns"])
    conn = _connect()
    try:
        try:
            body = create_job(conn, ns, principal, payload)
        except ValueError:
            raise HTTPException(status_code=400, detail="INPUT_INVALID") from None
    finally:
        conn.close()
    return body


@router.post("/lar/v1/deepwork/jobs/{job_id}/stop")
def post_stop(
    job_id: str,
    payload: dict[str, Any],
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    try:
        body = stop(job_id, payload.get("reason") or "owner")
    except LookupError:
        raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    return body
