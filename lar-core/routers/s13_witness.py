"""S13.3 witness routes.

Identity is only X-Lar-Identity. Opt-in and export need a direct iss=edge
token. A read by anyone else is denied. No route ends in /confirm.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from witness import WitnessError, WitnessStore

router = APIRouter()


class OptInBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str


class InfoItem(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    ref: str
    summary: str | None = None
    klass: str | None = Field(default=None, alias="class")
    sha256: str | None = None


class RecommendationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by: str | None = None
    text: str | None = None
    confidence: str | None = None
    ref: str | None = None


class ChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by: str | None = None
    text: str | None = None
    ref: str | None = None


class DissentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dissent_id: str
    raised: bool
    owner_choice: str | None = None


class RecordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: str
    category: str
    decided_at: str | None = None
    information_available: list[InfoItem] = Field(default_factory=list)
    recommendation: RecommendationBody | None = None
    dissent: list[DissentBody] = Field(default_factory=list)
    simulation_ref: str | None = None
    choice: ChoiceBody | None = None
    road_not_taken_refs: list[str] = Field(default_factory=list)


class RangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_seq: int
    to_seq: int


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    ids: list[str] | None = None
    span: RangeBody | None = Field(default=None, alias="range")


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> tuple[str, str, str]:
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
    payload = result.get("payload") or {}
    sub = str(payload.get("sub") or "")
    act = payload.get("act")
    if confirm and (iss != "edge" or act is not None):
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return str(result["ns"]), iss, sub


def _open(request: Request) -> tuple[WitnessStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    return WitnessStore(conn), conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        result = fn(store)
        conn.commit()
        return result
    except WitnessError as exc:
        conn.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.get("/lar/v1/witness/opt-in")
def get_opt_in(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.opt_state(ns, iss=iss, sub=sub))


@router.post("/lar/v1/witness/opt-in")
def post_opt_in(
    body: OptInBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.opt_in(ns, body.category, iss=iss, sub=sub))


@router.post("/lar/v1/witness")
def post_witness(
    body: RecordBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    payload = body.model_dump(by_alias=True)
    return _run(request, lambda store: store.record(ns, payload, iss=iss, sub=sub))


@router.post("/lar/v1/witness/export")
def post_export(
    body: ExportBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    span = body.span.model_dump() if body.span is not None else None
    return _run(
        request,
        lambda store: store.export(ns, iss=iss, sub=sub, ids=body.ids, span=span),
    )


@router.get("/lar/v1/witness/{witness_id}")
def get_witness(
    witness_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda store: store.get_record(ns, witness_id, iss=iss, sub=sub))
