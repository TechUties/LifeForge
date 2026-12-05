"""S11.6 physical document routes. A missing identity is 401.

An artifact and its dates stay proposed until POST /lar/v1/artifacts/{id}/accept
with a direct iss=edge token. act does not confirm. That route does not end in
/confirm: the only such route remains POST /lar/v1/triggers/{id}/confirm.
Another namespace is 401. A missing lar-docs bucket raises one needs_you card
and stores nothing. Annotations stay eager because this module is loaded by path.
"""
import base64
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from artifacts import ArtifactError, ArtifactStore, HttpTika, ObjectStore, bucket_from_env
from namespaces import NamespaceError, authenticate
import secrets as lar_secrets

router = APIRouter()


class IngestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str | None = None
    title: str | None = None
    physical_location: str | None = None
    ciphertext_b64: str | None = None
    nonce_b64: str | None = None
    key_b64: str | None = None
    dates: dict[str, Any] | None = None


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool = False) -> dict[str, Any]:
    try:
        found = authenticate(request.app.state.verifier, token, ns_header, confirm=confirm)
    except NamespaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if confirm and (found.get("iss") != "edge" or (found.get("payload") or {}).get("act") is not None):
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return found


def _objects(request: Request) -> ObjectStore:
    store = getattr(request.app.state, "artifact_objects", None)
    if store is None:
        store = bucket_from_env()
        request.app.state.artifact_objects = store
    return store


def _tika(request: Request) -> Any:
    client = getattr(request.app.state, "artifact_tika", None)
    if client is None:
        client = HttpTika()
        request.app.state.artifact_tika = client
    return client


def _open(request: Request) -> tuple[ArtifactStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    clock = getattr(request.app.state, "artifact_clock", None)
    scheduler = getattr(request.app.state, "artifact_scheduler", None)
    if scheduler is None:
        scheduler = getattr(request.app.state, "scheduler", None)
    store = ArtifactStore(
        conn,
        _objects(request),
        kek,
        tika=_tika(request),
        clock=clock,
        scheduler=scheduler,
    )
    return store, conn


def _run(request: Request, fn) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


def _decode(value: str | None, code: str) -> bytes | None:
    if value is None:
        return None
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=code) from exc


@router.get("/lar/v1/artifacts/status")
def artifact_status(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)

    def _status(store: ArtifactStore) -> dict[str, Any]:
        if store.objects.bucket_ready():
            return {"enabled": True, "stored": False}
        return store.disabled_card(found["ns"])

    return _run(request, _status)


@router.post("/lar/v1/artifacts")
def post_artifact(
    body: IngestBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(
        request,
        lambda store: store.ingest(
            found["ns"],
            kind=body.kind,
            title=body.title,
            physical_location=body.physical_location,
            ciphertext=_decode(body.ciphertext_b64, "bad_ciphertext"),
            nonce=_decode(body.nonce_b64, "bad_nonce"),
            key=_decode(body.key_b64, "bad_key"),
            dates=body.dates,
        ),
    )


@router.get("/lar/v1/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    found = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.get(found["ns"], artifact_id))


@router.post("/lar/v1/artifacts/{artifact_id}/accept")
def accept_artifact(
    artifact_id: str,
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
            artifact_id,
            iss=str(found.get("iss") or ""),
            principal=str(found.get("principal") or ""),
            act=payload.get("act"),
        ),
    )
