"""S8.4 delivery links. Identity is only X-Lar-Identity. No confirm route."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from delivery import DeliveryService

router = APIRouter()


def _service(request: Request) -> DeliveryService:
    service = getattr(request.app.state, "delivery", None)
    if service is None:
        service = DeliveryService()
        request.app.state.delivery = service
    return service


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _identity(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any] | None:
    if not token or not ns_header:
        return None
    return request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")


def _map(exc: Exception) -> HTTPException:
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.post("/lar/v1/delivery/links")
def create_link(
    request: Request,
    body: dict[str, Any],
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    caller = _caller(request, x_lar_identity, x_lar_ns)
    try:
        return _service(request).create_link(body, ns=caller["ns"], principal=str(caller.get("payload", {}).get("sub") or "owner"))
    except (ValueError, PermissionError) as exc:
        raise _map(exc) from exc


@router.get("/d/{link_id}")
def open_link(
    request: Request,
    link_id: str,
    t: str | None = Query(default=None),
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> StreamingResponse:
    identity = _identity(request, x_lar_identity, x_lar_ns)
    result = _service(request).open(link_id, t, identity)
    if result.status != 200:
        raise HTTPException(status_code=result.status, detail=result.detail)

    def chunks():
        yield result.body

    return StreamingResponse(chunks(), media_type=result.content_type)


@router.post("/lar/v1/delivery/links/{link_id}/revoke")
def revoke_link(
    request: Request,
    link_id: str,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    try:
        return _service(request).revoke(link_id)
    except LookupError as exc:
        raise _map(exc) from exc


@router.post("/lar/v1/delivery/fallback")
def fallback(
    request: Request,
    body: dict[str, Any],
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    caller = _caller(request, x_lar_identity, x_lar_ns)
    try:
        return _service(request).prepare_fallback(body, ns=caller["ns"])
    except ValueError as exc:
        raise _map(exc) from exc
