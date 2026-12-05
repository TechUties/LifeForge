"""S10.3 location routes. A missing identity is 401.

The phone pushes a fix. There is no route that asks for one, and no route
that reads a track. Revoke stops later stores. Coordinates stay out of events.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from location import LocationEngine, LocationError, current_engine, use_configured_store

router = APIRouter()
use_configured_store()


class GrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str


class FixBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str
    lat: float
    lon: float
    accuracy_m: float
    source: str
    observed_at: str
    reason: str
    place_id: str | None = None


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


def _engine(request: Request) -> LocationEngine:
    existing = getattr(request.app.state, "location_engine", None)
    if existing is not None:
        return existing
    engine = current_engine()
    request.app.state.location_engine = engine
    return engine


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
            bucket = getattr(request.app.state, "location_events", None)
            if bucket is None:
                bucket = []
                request.app.state.location_events = bucket
            bucket.append(envelope)


def _http(fn: Any) -> Any:
    try:
        return fn()
    except LocationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


def _observed(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="BAD_LOCATION") from exc


def _guard_coords(body: FixBody, view: dict[str, Any], events: list[dict[str, Any]]) -> None:
    blob = json.dumps({"view": view, "events": events}, sort_keys=True, default=str)
    for secret in (format(body.lat, ".6f"), format(body.lon, ".6f")):
        if len(secret) >= 6 and secret in blob:
            raise HTTPException(status_code=500, detail="CONTENT_IN_EVENT")
    for envelope in events:
        if str(envelope.get("type") or "").startswith("lar.ctx.location."):
            data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
            if set(data) != {"place_id", "staleness_s"}:
                raise HTTPException(status_code=500, detail="CONTENT_IN_EVENT")


@router.post("/lar/v1/location/grant")
async def location_grant(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_LOCATION") from exc
    try:
        body = GrantBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_LOCATION") from exc
    view, events = _http(lambda: _engine(request).grant(ident["ns"], body.device_id, ident["principal"]))
    _emit(request, events)
    return view


@router.delete("/lar/v1/location/grant/{device}")
def location_revoke(
    device: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> Response:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    _view, events = _http(lambda: _engine(request).revoke(ident["ns"], device, ident["principal"]))
    _emit(request, events)
    return Response(status_code=204)


@router.post("/lar/v1/location")
async def location_store(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_LOCATION") from exc
    try:
        body = FixBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_LOCATION") from exc
    observed = _observed(body.observed_at)
    view, events = _http(
        lambda: _engine(request).store_fix(
            ident["ns"],
            ident["principal"],
            device_id=body.device_id,
            lat=body.lat,
            lon=body.lon,
            accuracy_m=body.accuracy_m,
            source=body.source,
            observed_at=observed,
            reason=body.reason,
            place_id=body.place_id,
        )
    )
    _guard_coords(body, view, events)
    _emit(request, events)
    return {"place_id": view.get("place_id"), "env_profile": view.get("env_profile")}
