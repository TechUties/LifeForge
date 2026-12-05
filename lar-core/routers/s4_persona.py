"""S4.3 persona, identity, and voice routes.

The gateway may propose. Only an edge token with no act confirms. act and
owui cannot confirm. A missing identity is 401. Namespace is required.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from memory import MemoryIndex, MemoryStoreError, Store
from persona import Persona, PersonaError
import secrets as lar_secrets

router = APIRouter()


class EditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_id: str
    artifact: dict[str, Any]
    diff_ops: list[dict[str, Any]]
    recipient: str = ""
    purpose: str = "update"
    surface: str = "dashboard"
    before: str = ""
    after: str = ""
    lessons: list[dict[str, Any]] | None = None


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    decision: str = "confirm"


class RevertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lineage_id: str


class ComposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient: str = ""
    purpose: str = "update"
    route_privacy: str = "local_only"


class EdgeBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    to_principal: str
    relation: str
    strength: float
    persona_register: dict[str, Any] = Field(default_factory=dict, alias="register")
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    authority: str = "owner_stated"
    from_principal: str = "owner"
    lineage_id: str | None = None
    sent_text: str = ""


class SentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[dict[str, Any]]


class LinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    principal_id: str
    tailnet_login: str | None = None
    pocket_id_sub: str | None = None
    owui_user_id: str | None = None
    ntfy_topic: str | None = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    devices: dict[str, Any] | None = None


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    value: str


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> str:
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
    if confirm:
        if result.get("iss") != "edge":
            raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    elif result.get("iss") != "svc:mcp_gateway":
        raise HTTPException(status_code=401, detail="WRONG_ISSUER")
    return str(result["ns"])


def _open(request: Request) -> tuple[Persona, psycopg.Connection]:
    index = getattr(request.app.state, "memory_index", None)
    if index is None:
        if os.environ.get("LAR_QDRANT_FAKE") == "1":
            index = MemoryIndex()
            request.app.state.memory_index = index
        else:
            raise HTTPException(status_code=503, detail="qdrant_unavailable")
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
    store = Store(conn, index, kek, clock=clock, embed_fn=embed)
    persona = Persona(
        conn,
        store,
        clock=clock,
        llm=getattr(request.app.state, "persona_llm", None),
    )
    return persona, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        persona, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(persona)
    except PersonaError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/persona/edits")
def learn_edit(
    body: EditBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.learn_edit(ns, body.model_dump()))


@router.post("/lar/v1/persona/decision")
def confirm_proposal(
    body: ConfirmBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    if body.decision not in {"confirm", "reject"}:
        raise HTTPException(status_code=400, detail="bad_decision")
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda persona: persona.confirm(ns, body.proposal_id, accept=body.decision == "confirm"),
    )


@router.post("/lar/v1/persona/revert")
def revert_lesson(
    body: RevertBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda persona: persona.revert_lesson(ns, body.lineage_id))


@router.post("/lar/v1/persona/compose")
def compose_persona(
    body: ComposeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda persona: persona.compose(ns, body.recipient, body.purpose, body.route_privacy),
    )


@router.post("/lar/v1/persona/edges")
def propose_edge(
    body: EdgeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    payload = body.model_dump(by_alias=True)
    return _run(request, lambda persona: persona.propose_edge(ns, payload))


@router.get("/lar/v1/persona/relationship")
def get_relationship(
    to_principal: str,
    request: Request,
    route_privacy: str = "local_only",
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.relationship(ns, to_principal, route_privacy))


@router.post("/lar/v1/persona/voice/opt-in")
def opt_in_voice(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.opt_in_voice(ns))


@router.post("/lar/v1/persona/voice/sent")
def ingest_sent(
    body: SentBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.ingest_sent(ns, body.messages))


@router.get("/lar/v1/persona/voice")
def get_voice(
    request: Request,
    route_privacy: str = "local_only",
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.voice(ns, route_privacy))


@router.post("/lar/v1/identity/link")
def link_identity(
    body: LinkBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.link_identity(ns, body.model_dump()))


@router.post("/lar/v1/identity/resolve")
def resolve_identity(
    body: ResolveBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda persona: persona.resolve(ns, body.kind, body.value))
