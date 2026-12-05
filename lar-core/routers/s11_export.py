"""S11.5 export routes. Export and import need a direct iss=edge token.

act cannot confirm them. A missing identity is 401. The witness slot is not
implemented here: a signature failure writes no archive.
"""
import base64
import os
from pathlib import Path
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from export import ExportError, ExportService, PostgresCatalog
from namespaces import NamespaceError, validate_ns

router = APIRouter()


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archive_b64: str


def _caller(request: Request, token: str | None, ns_header: str | None) -> tuple[str, str]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=True)
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    try:
        ns = validate_ns(str(result["ns"]))
    except NamespaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    principal = str((result.get("payload") or {}).get("sub") or "owner")
    return ns, principal


def _service(request: Request) -> tuple[ExportService, Any]:
    catalog = getattr(request.app.state, "export_catalog", None)
    conn = None
    if catalog is None:
        url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
        if not url:
            raise HTTPException(status_code=503, detail="database_unavailable")
        conn = psycopg.connect(url)
        catalog = PostgresCatalog(conn)
    directory = getattr(request.app.state, "export_dir", None) or os.environ.get("LAR_EXPORT_DIR")
    recipient = getattr(request.app.state, "export_recipient", None) or os.environ.get("LAR_EXPORT_RECIPIENT")
    identity = getattr(request.app.state, "export_identity", None) or os.environ.get("LAR_EXPORT_IDENTITY")
    if not directory:
        if conn is not None:
            conn.close()
        raise HTTPException(status_code=503, detail="export_dir_unavailable")
    if not recipient or not identity:
        if conn is not None:
            conn.close()
        raise HTTPException(status_code=503, detail="EXPORT_RECIPIENT_UNAVAILABLE")
    service = ExportService(
        catalog,
        Path(directory),
        str(recipient),
        str(identity),
        signer=getattr(request.app.state, "export_signer", None),
        verifier=getattr(request.app.state, "export_verifier", None),
        clock=getattr(request.app.state, "export_clock", None),
        version=getattr(request.app.state, "export_version", None),
        publish=getattr(request.app.state, "export_publish", None),
    )
    return service, conn


def _run(request: Request, fn):
    try:
        service, conn = _service(request)
    except HTTPException:
        raise
    try:
        return fn(service)
    except ExportError as exc:
        detail: dict[str, Any] = {"code": exc.code}
        if exc.card is not None:
            detail["card"] = exc.card
        raise HTTPException(status_code=exc.status, detail=detail) from exc
    finally:
        if conn is not None:
            conn.close()


@router.post("/lar/v1/export")
def post_export(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, principal = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda service: service.export(ns, principal))


@router.post("/lar/v1/export/import")
def post_import(
    body: ImportBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, principal = _caller(request, x_lar_identity, x_lar_ns)
    try:
        blob = base64.b64decode(body.archive_b64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="ARCHIVE_INVALID") from exc
    if not blob or len(blob) > 32_000_000:
        raise HTTPException(status_code=400, detail="ARCHIVE_INVALID")
    return _run(request, lambda service: service.import_bytes(ns, blob, principal))
