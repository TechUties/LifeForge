"""S6.1 activity read. No identity is 401. There is no confirm route.

The owner reviews every row (item 23). force_sentence is an edge display
override (item 25) and does not change a tool's authority. act and owui
cannot confirm from here.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request

from activity import FAILURE_CLASSES, OUTCOMES, ActivityLog, query_postgres

router = APIRouter()


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


@router.get("/lar/v1/activity")
def list_activity(
    request: Request,
    outcome: str | None = None,
    failure_class: str | None = None,
    since: str | None = None,
    force_sentence: int = 0,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    if outcome is not None and outcome not in OUTCOMES:
        raise HTTPException(status_code=400, detail="INPUT_INVALID")
    if failure_class is not None and failure_class not in FAILURE_CLASSES:
        raise HTTPException(status_code=400, detail="INPUT_INVALID")
    ns = str(result["ns"])
    display = bool(force_sentence) and result.get("iss") == "edge"
    log = getattr(request.app.state, "activity", None)
    if isinstance(log, ActivityLog):
        rows = log.query(
            ns,
            outcome=outcome,
            failure_class=failure_class,
            since=since,
            force_sentence_display=display,
        )
        return {"activity": rows, "raises_authority": False}
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return {"activity": [], "raises_authority": False}
    conn = psycopg.connect(url)
    try:
        rows = query_postgres(
            conn,
            ns,
            outcome=outcome,
            failure_class=failure_class,
            since=since,
            force_sentence_display=display,
        )
    finally:
        conn.close()
    return {"activity": rows, "raises_authority": False}
