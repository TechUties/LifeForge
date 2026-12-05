"""S10.2 environment routes. A missing identity is 401.

The captive probe is a generate_204. A body or any other status is a
captive portal. Signals and overrides never echo SSID or DHCP text.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from envprofile import Engine, EnvError, current_engine, use_configured_store

router = APIRouter()
use_configured_store()


class OverrideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str
    ttl_h: int | None = None


class SignalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str
    kind: str
    value: str
    observed_at: str | None = None


def _identity(request: Request, token: str | None, ns_header: str | None) -> dict[str, str]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok") or not result.get("ns"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if result.get("iss") != "edge":
        raise HTTPException(status_code=403, detail="NEEDS_OWNER")
    payload = result.get("payload") or {}
    principal = str(payload.get("sub") or "")
    if not principal:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return {"ns": str(result["ns"]), "principal": principal}


def _engine(request: Request) -> Engine:
    existing = getattr(request.app.state, "env_engine", None)
    if existing is not None:
        return existing
    return current_engine()


def _emit(request: Request, envelopes: list[dict[str, Any]]) -> None:
    sender = getattr(request.app.state, "publish", None)
    for envelope in envelopes:
        if sender is not None:
            sender(envelope)
            continue
        try:
            from lar_bus import publish

            publish(envelope)
        except Exception:
            bucket = getattr(request.app.state, "env_events", None)
            if bucket is None:
                bucket = []
                request.app.state.env_events = bucket
            bucket.append(envelope)


def _http(fn: Any) -> Any:
    try:
        return fn()
    except EnvError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


async def _body(request: Request, model: type[OverrideBody] | type[SignalBody]) -> Any:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_SIGNAL") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="BAD_SIGNAL")
    try:
        return model.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_SIGNAL") from exc


def _observed(value: str | None) -> None:
    if value is None:
        return
    text = value.replace("Z", "+00:00")
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="BAD_SIGNAL") from exc


@router.get("/lar/v1/env/probe", status_code=204)
def env_probe(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> Response:
    _identity(request, x_lar_identity, x_lar_ns)
    return Response(status_code=204)


@router.get("/lar/v1/env")
def env_get(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    return _http(lambda: _engine(request).view(ident["ns"]))


@router.post("/lar/v1/env/override")
async def env_override(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    body = await _body(request, OverrideBody)
    view, events = _http(lambda: _engine(request).override(ident["ns"], body.profile, body.ttl_h, ident["principal"]))
    _emit(request, events)
    return view


@router.post("/lar/v1/env/signal")
async def env_signal(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    body = await _body(request, SignalBody)
    if not body.device_id.strip() or len(body.device_id) > 128 or len(body.value) > 512:
        raise HTTPException(status_code=400, detail="BAD_SIGNAL")
    _observed(body.observed_at)
    view, events = _http(
        lambda: _engine(request).signal(ident["ns"], body.device_id, body.kind, body.value, ident["principal"])
    )
    _emit(request, events)
    allowed = set(_engine(request).config.profiles) | {"present", "absent", "true", "false", "passive"}
    if body.value not in allowed and body.value in json.dumps(view):
        raise HTTPException(status_code=500, detail="CONTENT_IN_EVENT")
    return view
