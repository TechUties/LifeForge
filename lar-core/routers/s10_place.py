"""S10.4 place routes. Confirm requires a direct iss=edge token. act never confirms.

A missing identity is 401. Inferred places stay unused until that confirm.
Switching location context off returns time-only behaviour and sends nothing.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from place import PlaceEngine, PlaceError, current_engine, use_configured_store

router = APIRouter()


class VisitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    lat: float
    lon: float
    started_at: str
    ended_at: str
    source: str
    label: str | None = None
    tz: str | None = None


class PresenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place_id: str
    inside: bool
    observed_at: str


class ContextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str | None = None
    tz: str | None = None


class QueueItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    lane: str
    S: float
    urgency: float = 0.0
    context_cost: float = 0.1


class QueueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[QueueItem]


QueueBody.model_rebuild()


def _identity(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=confirm)
    if not result.get("ok") or not result.get("ns"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if result.get("iss") != "edge":
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE" if confirm else "NEEDS_OWNER")
    payload = result.get("payload") or {}
    principal = str(payload.get("sub") or "")
    if not principal:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    act = payload.get("act")
    if confirm and act is not None:
        raise HTTPException(status_code=403, detail="CONFIRM_NEEDS_EDGE")
    return {"ns": str(result["ns"]), "principal": principal, "iss": str(result.get("iss")), "act": act}


def _engine(request: Request) -> PlaceEngine:
    existing = getattr(request.app.state, "place_engine", None)
    if existing is not None:
        return existing
    use_configured_store()
    engine = current_engine()
    request.app.state.place_engine = engine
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
            bucket = getattr(request.app.state, "place_events", None)
            if bucket is None:
                bucket = []
                request.app.state.place_events = bucket
            bucket.append(envelope)


def _http(fn: Any) -> Any:
    try:
        return fn()
    except PlaceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


def _moment(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc


def _card_for(context: dict[str, Any], place_id: str | None) -> dict[str, Any] | None:
    if not place_id:
        return None
    for card in context.get("confirmation_cards") or []:
        if card.get("place_id") == place_id:
            return card
    return None


@router.get("/lar/v1/place/context")
def place_context(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    return _http(lambda: _engine(request).context(ident["ns"]))


@router.post("/lar/v1/place/context")
async def place_context_switch(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    try:
        body = ContextBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    view, events = _http(lambda: _engine(request).set_enabled(ident["ns"], body.enabled))
    _emit(request, events)
    return view


@router.post("/lar/v1/place/visits")
async def place_visit(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    try:
        body = VisitBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    started = _moment(body.started_at)
    ended = _moment(body.ended_at)

    def run() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        return _engine(request).record_visit(
            ident["ns"],
            kind=body.kind,
            lat=body.lat,
            lon=body.lon,
            started_at=started,
            ended_at=ended,
            source=body.source,
            label=body.label,
            tz=body.tz,
            principal=ident["principal"],
        )

    view, events, meta = _http(run)
    _emit(request, events)
    return {
        "counted": bool(meta.get("counted")),
        "place_id": meta.get("place_id"),
        "status": meta.get("status"),
        "confirmation_card": _card_for(view, meta.get("place_id")),
        "time_only": view.get("time_only"),
    }


@router.post("/lar/v1/place/presence")
async def place_presence(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    try:
        body = PresenceBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    observed = _moment(body.observed_at)
    view, events = _http(
        lambda: _engine(request).presence(
            ident["ns"],
            place_id=body.place_id,
            inside=body.inside,
            observed_at=observed,
            principal=ident["principal"],
        )
    )
    _emit(request, events)
    return view


@router.post("/lar/v1/place/{place_id}/confirm")
async def place_confirm(
    place_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=True)
    kind = None
    tz = None
    raw = await request.body()
    if raw:
        try:
            body = ConfirmBody.model_validate_json(raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
        kind = body.kind
        tz = body.tz
    view, events = _http(
        lambda: _engine(request).confirm(
            ident["ns"],
            place_id,
            iss=ident["iss"],
            act=ident["act"],
            principal=ident["principal"],
            kind=kind,
            tz=tz,
        )
    )
    _emit(request, events)
    return view


@router.post("/lar/v1/place/queue")
async def place_queue(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns, confirm=False)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    try:
        body = QueueBody.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_PLACE") from exc
    items = [item.model_dump() for item in body.items]
    engine = _engine(request)
    ordered = _http(lambda: engine.arrange(ident["ns"], items))
    context = _http(lambda: engine.context(ident["ns"]))
    threshold = ordered[0]["threshold"] if ordered else context["threshold"]
    return {"threshold": threshold, "time_only": context["time_only"], "items": ordered}
