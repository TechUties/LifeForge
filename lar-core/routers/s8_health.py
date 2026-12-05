"""S8.1 health reads. Identity is only X-Lar-Identity. No confirm route."""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Query, Request

from health import query_diagnoses, query_samples

router = APIRouter()


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="INPUT_INVALID") from exc


def _connect():
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return None
    return psycopg.connect(url)


@router.get("/lar/v1/health/samples")
def get_samples(
    request: Request,
    metric: str | None = None,
    labels: str | None = None,
    start: str | None = Query(default=None, alias="from"),
    end: str | None = Query(default=None, alias="to"),
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    parsed: dict[str, Any] | None = None
    if labels:
        try:
            parsed = json.loads(labels)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="INPUT_INVALID") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=400, detail="INPUT_INVALID")
    conn = _connect()
    if conn is None:
        return {"samples": []}
    try:
        rows = query_samples(
            conn,
            metric=metric or None,
            labels=parsed,
            start=_parse_time(start),
            end=_parse_time(end),
        )
    finally:
        conn.close()
    return {"samples": rows}


@router.get("/lar/v1/health/diagnoses")
def get_diagnoses(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    conn = _connect()
    if conn is None:
        return {"diagnoses": []}
    try:
        rows = query_diagnoses(conn)
    finally:
        conn.close()
    return {"diagnoses": rows}
