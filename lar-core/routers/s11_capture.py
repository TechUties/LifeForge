"""S11.4 capture routes. A missing identity is 401.

Promotion and any remember or send effect stay proposals. act does not
confirm them and does not write an active memory row. Live voice capture
is deferred. Annotations stay eager because this module is loaded by path.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from capture import CaptureError, CaptureStore, ObjectStore, bucket_from_env, reader_clearance
import secrets as lar_secrets

router = APIRouter()


class IntakeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = "text"
    text: str = ""
    object_b64: str | None = None
    transcript: str | None = None
    transcript_enabled: bool = False
    place_id: str | None = None
    place_granted: bool = False
    live: bool = False


class ReadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination: str = "lar-local"
    clearance: str | None = None


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = ""
    destination: str = "lar-local"
    clearance: str | None = None


class RelatedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str
    destination: str = "lar-local"
    clearance: str | None = None


class PromoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    destination: str = "lar-local"
    clearance: str | None = None


def _caller(request: Request, token: str | None, ns_header: str | None) -> tuple[str, str]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    iss = str(result.get("iss") or "")
    if iss not in {"edge", "owui", "svc:mcp_gateway"}:
        raise HTTPException(status_code=401, detail="WRONG_ISSUER")
    principal = str((result.get("payload") or {}).get("sub") or iss)
    return str(result["ns"]), principal


def _objects(request: Request) -> ObjectStore:
    store = getattr(request.app.state, "capture_objects", None)
    if store is None:
        store = bucket_from_env()
        request.app.state.capture_objects = store
    return store


def _open(request: Request) -> tuple[CaptureStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    index = getattr(request.app.state, "memory_index", None)
    clock = getattr(request.app.state, "capture_clock", None)
    embed = getattr(request.app.state, "capture_embed", None)
    store = CaptureStore(
        conn,
        _objects(request),
        kek,
        index=index,
        clock=clock,
        embed_fn=embed,
    )
    return store, conn


def _run(request: Request, fn) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except CaptureError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/capture")
def post_capture(
    body: IntakeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, principal = _caller(request, x_lar_identity, x_lar_ns)
    raw = None
    if body.object_b64:
        import base64

        try:
            raw = base64.b64decode(body.object_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="bad_object") from exc
    return _run(
        request,
        lambda store: store.intake(
            ns,
            body.kind,
            body.text,
            raw=raw,
            transcript=body.transcript,
            transcript_enabled=body.transcript_enabled,
            place_id=body.place_id,
            place_granted=body.place_granted,
            live=body.live,
            principal=principal,
        ),
    )


@router.post("/lar/v1/capture/search")
def search_captures(
    body: SearchBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)
    clearance, destination = reader_clearance(body.clearance, body.destination)
    return _run(request, lambda store: store.search(ns, body.query, clearance, destination))


@router.post("/lar/v1/capture/related")
def related_captures(
    body: RelatedBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)
    clearance, destination = reader_clearance(body.clearance, body.destination)
    return _run(request, lambda store: store.related(ns, body.task, clearance, destination))


@router.get("/lar/v1/capture/drafts")
def capture_drafts(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    destination: str = "lar-local",
    clearance: str | None = None,
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)
    reader, _dest = reader_clearance(clearance, destination)
    return _run(request, lambda store: store.drafts(ns, reader))


@router.get("/lar/v1/capture/status")
def capture_status(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)

    def _status(store: CaptureStore) -> dict[str, Any]:
        if store.objects.bucket_ready():
            return {"enabled": True, "stored": False}
        return store.disabled_card(ns)

    return _run(request, _status)


@router.post("/lar/v1/capture/{capture_id}/read")
def read_capture(
    capture_id: str,
    body: ReadBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)
    clearance, destination = reader_clearance(body.clearance, body.destination)
    return _run(request, lambda store: store.read(ns, capture_id, clearance, destination))


@router.post("/lar/v1/capture/{capture_id}/promote")
def promote_capture(
    capture_id: str,
    body: PromoteBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, principal = _caller(request, x_lar_identity, x_lar_ns)
    clearance, _destination = reader_clearance(body.clearance, body.destination)
    return _run(
        request,
        lambda store: store.promote(ns, capture_id, body.action, clearance=clearance, principal=principal),
    )


@router.delete("/lar/v1/capture/{capture_id}")
def delete_capture(
    capture_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, _principal = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.erase(ns, capture_id))
