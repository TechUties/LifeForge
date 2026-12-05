"""S4.2 intake route. Callers are svc:mcp_gateway or an edge token.

act never confirms a sender or a quarantined item. No identity is 401.
The gateway call that wraps connector results is a later S2 hook; this
router does not change mcp-gateway.
Annotations stay eager: this module is loaded by file path.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from intake import IntakeError, Service
from memory import MemoryIndex, MemoryStoreError
import secrets as lar_secrets

router = APIRouter()


class SenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display: str = ""
    address: str = ""
    domain: str = ""
    principal_ref: str | None = None


class AuthBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spf: str | None = None
    dkim: str | None = None
    dmarc: str | None = None


class IntakeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: str
    received_at: str | None = None
    sender: SenderBody
    auth: AuthBody | None = None
    text: str
    thread_id: str | None = None
    message_id: str | None = None
    reply_to: str | None = None
    forwarded: bool = False
    event_at: str | None = None
    thread_known: bool = False


class TrustBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sender: SenderBody


def _caller(request: Request, token: str | None, ns_header: str | None, *, edge_only: bool = False) -> str:
    if not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    iss = result.get("iss")
    allowed = {"edge"} if edge_only else {"svc:mcp_gateway", "edge"}
    if iss not in allowed:
        raise HTTPException(status_code=401, detail="WRONG_ISSUER")
    if result.get("payload", {}).get("act") is not None:
        raise HTTPException(status_code=401, detail="ACT_DOES_NOT_CONFIRM")
    return str(result["ns"])


def _service(request: Request) -> tuple[Service, psycopg.Connection]:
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
    fixtures = getattr(request.app.state, "intake_fixtures", None)
    return Service(conn, index, kek, clock=clock, embed_fn=embed, fixtures=fixtures), conn


@router.post("/lar/v1/intake")
def post_intake(
    body: IntakeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    try:
        service, conn = _service(request)
    except HTTPException:
        raise
    try:
        return service.receive(ns, body.model_dump())
    except IntakeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/intake/trust")
def post_trust(
    body: TrustBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    """Owner edge only. Writes an owner_stated memory row and does not allow the sender by itself."""
    ns = _caller(request, x_lar_identity, x_lar_ns, edge_only=True)
    try:
        service, conn = _service(request)
    except HTTPException:
        raise
    try:
        return service.trust_sender(ns, body.sender.model_dump())
    except IntakeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except MemoryStoreError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()
