"""S11.8 cold-start routes. A missing identity is 401.

The review card is the one human gate. POST /lar/v1/bootstrap/review confirms
it with a direct iss=edge token. act does not confirm. That route does not
end in /confirm. Interview answers stay on the memory row.
"""
from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from bootstrap import BootstrapError, BootstrapStore
from memory import MemoryStoreError
from namespaces import NamespaceError, authenticate
from onboard_source import OnboardError
from persona import PersonaError
import secrets as lar_secrets

router = APIRouter()


class RollbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outward_use: bool | None = None
    side_effect: str = "draft"


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool = False) -> dict[str, Any]:
    try:
        found = authenticate(request.app.state.verifier, token, ns_header, confirm=confirm)
    except NamespaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if confirm and (found.get("iss") != "edge" or (found.get("payload") or {}).get("act") is not None):
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return found


def _open(request: Request) -> tuple[BootstrapStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    return BootstrapStore(conn, kek), conn


def _run(request: Request, fn):
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except BootstrapError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    except (MemoryStoreError, OnboardError, PersonaError) as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


@router.post("/lar/v1/bootstrap/wizard")
def post_wizard(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.wizard(found["ns"]))


@router.post("/lar/v1/bootstrap/interview")
async def post_interview(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="bad_section") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="bad_section")
    return _run(
        request,
        lambda store: store.interview(
            found["ns"],
            body,
            iss=str(found.get("iss") or ""),
            principal=str(found.get("principal") or ""),
        ),
    )


@router.get("/lar/v1/bootstrap")
def get_bootstrap(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.current(found["ns"]))


@router.get("/lar/v1/bootstrap/review")
def get_review(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.review(found["ns"]))


@router.post("/lar/v1/bootstrap/review")
def post_review(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    payload = found.get("payload") or {}
    return _run(
        request,
        lambda store: store.confirm(
            found["ns"],
            iss=str(found.get("iss") or ""),
            act=payload.get("act"),
        ),
    )


@router.post("/lar/v1/bootstrap/rollback")
def post_rollback(
    body: RollbackIn,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    payload = found.get("payload") or {}
    return _run(
        request,
        lambda store: store.rollback(
            found["ns"],
            body.version,
            iss=str(found.get("iss") or ""),
            act=payload.get("act"),
        ),
    )


@router.post("/lar/v1/bootstrap/draft")
def post_draft(
    body: DraftIn,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    result = _run(
        request,
        lambda store: store.draft(
            found["ns"],
            outward_use=body.outward_use,
            side_effect=body.side_effect,
        ),
    )
    if result.get("decision") == "deny":
        raise HTTPException(status_code=403, detail=result)
    return result
