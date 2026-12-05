"""S13.5 language routes.

Identity is only X-Lar-Identity. A missing token is 401. An owner override
stays proposed until a direct iss=edge token posts /decision. No route ends
in a confirm suffix.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from lang import LangError, LangStore

router = APIRouter()


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    person: str
    gloss: str
    fields: dict[str, str] = Field(default_factory=dict)
    audience: str | None = None
    register_vector: dict[str, float] | None = Field(default=None, alias="register")
    preferred_lang: str | None = None
    last_owner_sent_lang: str | None = None
    thread_lang: str | None = None


class OverrideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person: str
    lang: str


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


def _open(request: Request) -> tuple[LangStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    store = LangStore(conn, llm=getattr(request.app.state, "lang_llm", None))
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except LangError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/lang/drafts")
def post_draft(
    body: DraftBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda store: store.draft(
            ns,
            body.person,
            body.gloss,
            body.fields,
            audience=body.audience,
            register=body.register_vector,
            preferred_lang=body.preferred_lang,
            last_owner_sent_lang=body.last_owner_sent_lang,
            thread_lang=body.thread_lang,
        ),
    )


@router.post("/lar/v1/lang/drafts/{draft_id}/regenerate")
def post_regenerate(
    draft_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.regenerate(ns, draft_id))


@router.post("/lar/v1/lang/overrides")
def post_override(
    body: OverrideBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.propose_override(ns, body.person, body.lang))


@router.post("/lar/v1/lang/overrides/{override_id}/decision")
def post_override_decision(
    override_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda store: store.decide_override(ns, override_id, body.decision, iss=iss, act=act),
    )
