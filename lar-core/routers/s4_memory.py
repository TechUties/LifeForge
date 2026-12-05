"""S4.1 memory routes. Callers are the gateway's svc:mcp_gateway token.

Person and standing-decision commits stay proposals. act does not confirm.
Annotations stay eager: this module is loaded by file path, and postponed
annotations leave the body models unresolved.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from memory import MemoryIndex, MemoryStoreError, Store
import secrets as lar_secrets

router = APIRouter()


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    route_privacy: str = "local_only"
    k: int = 5


class WriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str | None = None
    kind: str | None = None
    authority: str = "owner_stated"
    lineage_id: str | None = None
    id: str | None = None
    content_trust: str = "trusted"
    privacy_class: str = "local_only"
    sensitivity: str = "personal"
    scope: str = "owner"
    subject_refs: list[str] = Field(default_factory=list)
    structured: dict[str, Any] = Field(default_factory=dict)
    source: dict[str, Any] | None = None
    confidence: float | None = None
    supersession_reason: str | None = None
    reason: str | None = None
    decay_half_life_days: int | None = None


class RetractBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lineage_id: str


def _caller(request: Request, token: str | None, ns_header: str | None) -> str:
    if not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if result.get("iss") != "svc:mcp_gateway":
        raise HTTPException(status_code=401, detail="WRONG_ISSUER")
    return str(result["ns"])


def _store(request: Request) -> tuple[Store, psycopg.Connection]:
    index = getattr(request.app.state, "memory_index", None)
    if index is None:
        if os.environ.get("LAR_QDRANT_FAKE") == "1":
            index = _fake_index(request)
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
    return Store(conn, index, kek, clock=clock, embed_fn=embed), conn


def _fake_index(request: Request) -> MemoryIndex:
    index = getattr(request.app.state, "memory_index", None)
    if index is None:
        index = MemoryIndex()
        request.app.state.memory_index = index
    return index


def _run(request: Request, ns: str, fn: Any) -> Any:
    try:
        store, conn = _store(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/memory/search")
def search_memory(
    body: SearchBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    hits = _run(request, ns, lambda store: store.search(ns, body.query, body.route_privacy, body.k))
    return {"hits": hits}


@router.post("/lar/v1/memory/propose")
def propose_memory(
    body: WriteBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, ns, lambda store: store.propose(ns, body.model_dump()))


@router.post("/lar/v1/memory/commit")
def commit_memory(
    body: WriteBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, ns, lambda store: store.commit(ns, body.model_dump()))


@router.post("/lar/v1/memory/retract")
def retract_memory(
    body: RetractBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, ns, lambda store: store.retract(ns, body.lineage_id))


@router.get("/lar/v1/memory/{lineage_id}/history")
def memory_history(
    lineage_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    versions = _run(request, ns, lambda store: store.history(ns, lineage_id))
    return {"versions": versions}
