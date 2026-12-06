"""S10.5 attention routes. Override requires a direct iss=edge token.

act never sets the override. A missing identity is 401. The attention
service and this override stay core under load shedding.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from attention import Attention, AttentionError

router = APIRouter()
CORE_CLASSES = ("attention", "attention_override")


class OverrideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str
    ttl_min: int


def _identity(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=confirm)
    if not result.get("ok") or not result.get("ns"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if confirm and result.get("iss") != "edge":
        raise HTTPException(status_code=403, detail="NEEDS_OWNER")
    payload = result.get("payload") or {}
    principal = str(payload.get("sub") or "")
    if not principal:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    if confirm and payload.get("act") is not None:
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return {"ns": str(result["ns"]), "principal": principal, "iss": str(result.get("iss")), "act": payload.get("act")}


def _engine(request: Request) -> Attention:
    existing = getattr(request.app.state, "attention", None)
    if not isinstance(existing, Attention):
        existing = Attention()
        request.app.state.attention = existing
    place = getattr(request.app.state, "place_engine", None)
    if place is not None:
        existing.place_engine = place
    return existing


def _http(fn: Any) -> Any:
    try:
        return fn()
    except AttentionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.get("/lar/v1/attention")
def attention_state(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    return _http(lambda: _engine(request).public_state(ident["ns"]))


@router.get("/lar/v1/attention/stream")
def attention_stream(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> StreamingResponse:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    payload = _http(lambda: _engine(request).public_state(ident["ns"]))

    def chunks() -> Any:
        yield "event: attention\ndata: " + json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n\n"

    return StreamingResponse(
        chunks(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.put("/lar/v1/attention/override")
def attention_override(
    request: Request,
    body: OverrideBody,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    return _http(lambda: _engine(request).override(ident["ns"], body.state, body.ttl_min, set_by=ident["principal"]))


@router.get("/lar/v1/attention/queue")
def attention_queue_lines(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    return _http(lambda: _engine(request).open_lines(ident["ns"]))
