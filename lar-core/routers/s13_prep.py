"""S13.7 prep routes.

Identity is only X-Lar-Identity. A missing token is 401. Draft and confirm
need a direct iss=edge token. act cannot confirm. No route ends in a confirm
suffix. Lar does not attend the conversation.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from memory import MemoryIndex, MemoryStoreError, Store
from prep import PrepError, PrepStore
import secrets as lar_secrets

router = APIRouter()


class TypeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_type: str


class DetectBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    title: str
    description: str = ""
    when: str | None = None
    companions: list[str] = Field(default_factory=list, alias="with")
    owner_ask: bool = False
    event_type: str | None = None
    simulation_ref: str | None = None
    attend: bool = False
    speaks_as: str | None = None
    audience: str | None = None


class ProposalDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    speaks_as: str | None = None
    audience: str | None = None
    attend: bool = False
    route: str | None = None
    known: list[dict[str, Any]] = Field(default_factory=list)


class DossierDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str


class AnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str
    answer: str


class DebriefBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[AnswerBody]
    speaks_as: str | None = None
    audience: str | None = None
    attend: bool = False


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


def _index(request: Request) -> MemoryIndex:
    index = getattr(request.app.state, "memory_index", None)
    if index is None:
        if os.environ.get("LAR_QDRANT_FAKE") == "1":
            index = MemoryIndex()
            request.app.state.memory_index = index
        else:
            raise HTTPException(status_code=503, detail="qdrant_unavailable")
    return index


def _open(request: Request) -> tuple[PrepStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    memory = Store(conn, _index(request), kek)
    store = PrepStore(
        conn,
        memory,
        llm=getattr(request.app.state, "prep_llm", None),
        classify=getattr(request.app.state, "prep_classify", None),
    )
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except PrepError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/prep/types")
def post_type(
    body: TypeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.add_type(ns, body.event_type))


@router.post("/lar/v1/prep/detect")
def post_detect(
    body: DetectBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    action = "attend" if body.attend else None
    return _run(
        request,
        lambda store: store.detect(
            ns,
            body.title,
            body.description,
            when=body.when,
            companions=body.companions,
            owner_ask=body.owner_ask,
            event_type=body.event_type,
            simulation_ref=body.simulation_ref,
            action=action,
            speaks_as=body.speaks_as,
            audience=body.audience,
        ),
    )


@router.post("/lar/v1/prep/proposals/{proposal_id}/decision")
def post_proposal_decision(
    proposal_id: str,
    body: ProposalDecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    action = "attend" if body.attend else None
    return _run(
        request,
        lambda store: store.decide_proposal(
            ns,
            proposal_id,
            body.decision,
            iss=iss,
            act=act,
            speaks_as=body.speaks_as,
            audience=body.audience,
            action=action,
            route_hint=body.route,
            known=body.known,
        ),
    )


@router.post("/lar/v1/prep/dossiers/{dossier_id}/decision")
def post_dossier_decision(
    dossier_id: str,
    body: DossierDecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.confirm_dossier(ns, dossier_id, body.decision, iss=iss, act=act))


@router.post("/lar/v1/prep/dossiers/{dossier_id}/debrief")
def post_debrief(
    dossier_id: str,
    body: DebriefBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    action = "attend" if body.attend else None
    answers = [{"prompt": item.prompt, "answer": item.answer} for item in body.answers]
    return _run(
        request,
        lambda store: store.debrief(
            ns,
            dossier_id,
            answers,
            iss=iss,
            act=act,
            speaks_as=body.speaks_as,
            audience=body.audience,
            action=action,
        ),
    )


@router.get("/lar/v1/prep/dossiers/{dossier_id}")
def get_dossier(
    dossier_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _iss, _act = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.get(ns, dossier_id))
