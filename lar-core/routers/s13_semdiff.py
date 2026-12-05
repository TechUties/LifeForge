"""S13.4 semantic-diff routes.

Identity is only X-Lar-Identity. A missing token is 401. Each change stays
proposed until a direct iss=edge token posts /decision. Accepting a change
does not rewrite the draft. No route ends in a confirm suffix.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from semdiff import SemdiffError, SemdiffStore

router = APIRouter()


class MapItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str
    text: str


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str
    rev: int
    text: str
    requirements: list[MapItem] = Field(default_factory=list)
    edits: list[MapItem] = Field(default_factory=list)
    critiques: list[MapItem] = Field(default_factory=list)
    lessons: list[MapItem] = Field(default_factory=list)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str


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


def _open(request: Request) -> tuple[SemdiffStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    store = SemdiffStore(conn, llm=getattr(request.app.state, "semdiff_llm", None))
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except SemdiffError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


def _rows(items: list[MapItem]) -> list[dict[str, str]]:
    return [item.model_dump() for item in items]


@router.post("/lar/v1/drafts")
def post_draft(
    body: RevisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda store: store.revise(
            ns,
            body.draft_id,
            body.rev,
            body.text,
            requirements=_rows(body.requirements),
            edits=_rows(body.edits),
            critiques=_rows(body.critiques),
            lessons=_rows(body.lessons),
        ),
    )


@router.post("/lar/v1/drafts/{draft_id}/diffs/{diff_id}/changes/{change_id}/decision")
def post_change_decision(
    draft_id: str,
    diff_id: str,
    change_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda store: store.decide_change(
            ns, draft_id, diff_id, change_id, body.decision, iss=iss, act=act
        ),
    )


@router.post("/lar/v1/drafts/{draft_id}/final/decision")
def post_final(
    draft_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.finalize(ns, draft_id, body.decision, iss=iss, act=act))
