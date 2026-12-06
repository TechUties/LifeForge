"""S5.5 self-improvement routes.

No identity is 401. merged_by_owner and owner reject need a direct iss=edge
token. An act token cannot record a merge. Nothing here ends in /confirm,
and nothing here merges.
"""

from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request

from selfimprove.loop import Loop, extra_occurrences
from selfimprove.patch import SelfImproveError
from selfimprove.propose import FakeVcs
from selfimprove.store import Store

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


def _loop(request: Request, conn: psycopg.Connection) -> Loop:
    publish = getattr(request.app.state, "selfimprove_publish", None)
    runner = getattr(request.app.state, "selfimprove_runner", None)
    vcs = getattr(request.app.state, "selfimprove_vcs", None)
    scorer = getattr(request.app.state, "selfimprove_scorer", None)
    return Loop(
        Store(conn),
        runner=runner,
        vcs=vcs if isinstance(vcs, FakeVcs) else FakeVcs(),
        publish=publish,
        scorer=scorer,
    )


def _run(request: Request, fn: Any) -> Any:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="TOOL_UNAVAILABLE")
    conn = psycopg.connect(url)
    try:
        try:
            return fn(_loop(request, conn))
        except SelfImproveError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from None
    finally:
        conn.close()


@router.post("/lar/v1/selfimprove/run")
async def post_run(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    origin = body.get("origin") if isinstance(body.get("origin"), dict) else None
    runner_name = body.get("runner") if isinstance(body.get("runner"), str) else "api"
    sample = body.get("sample") if isinstance(body.get("sample"), str) else ""
    eval_rows = body.get("eval_failures") if isinstance(body.get("eval_failures"), list) else []
    revert_rows = body.get("reverts") if isinstance(body.get("reverts"), list) else []
    ns = str(result["ns"])
    return _run(
        request,
        lambda loop: loop.run(
            ns,
            origin=origin,
            runner_name=runner_name,
            sample=sample,
            eval_failures=extra_occurrences(eval_rows, "eval"),
            reverts=extra_occurrences(revert_rows, "revert"),
        ),
    )


@router.post("/lar/v1/selfimprove/{case_id}/merged")
def post_merged(
    case_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    ns = str(result["ns"])
    iss = result.get("iss")
    return _run(request, lambda loop: loop.record_merged(ns, case_id, iss))


@router.post("/lar/v1/selfimprove/{case_id}/reject")
def post_reject(
    case_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    ns = str(result["ns"])
    iss = result.get("iss")
    return _run(request, lambda loop: loop.record_reject(ns, case_id, iss))
