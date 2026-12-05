"""S6.2 dissent and urgency routes.

Identity is only X-Lar-Identity. A missing token is 401. Concern text is
returned on the dissent payload for the existing card. It is not written to
lar.events. Shipping calls the gate and does not skip it.
"""
from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from dissent import DissentError, DissentStore
from urgency import Urgency, UrgencyError

router = APIRouter()


class EvaluateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str
    decision_kind: str
    decision_id: str
    summary: str
    card_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    revise_change: str | None = None
    event_at: str | None = None


class ChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dissent_id: str
    choice: str


class OutcomeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dissent_id: str
    status: str


class EnterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    deadline: str
    deadline_hard: bool
    owner_confirmed: bool = False
    confirmed_by: str | None = None
    time_left: float
    lead_min: float
    est_minutes_remaining: float
    open_critique_ids: list[str] = []


class ShipBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str


def _caller(request: Request, token: str | None, ns_header: str | None) -> str:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return str(result["ns"])


def _open(request: Request) -> tuple[DissentStore, Any]:
    existing = getattr(request.app.state, "dissent_store", None)
    if isinstance(existing, DissentStore):
        return existing, None
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    store = DissentStore(
        conn,
        llm_call=getattr(request.app.state, "dissent_llm", None),
        memory=getattr(request.app.state, "dissent_memory", None),
        clock=getattr(request.app.state, "dissent_clock", None),
    )
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, owned = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store, Urgency(store))
    except DissentError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except UrgencyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        if owned is not None:
            owned.close()


@router.post("/lar/v1/dissent/evaluate")
def post_evaluate(
    body: EvaluateBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    subject = {
        "domain": body.domain,
        "decision_ref": {"kind": body.decision_kind, "id": body.decision_id},
        "summary": body.summary,
        "card_id": body.card_id,
        "job_id": body.job_id,
        "run_id": body.run_id,
        "revise_change": body.revise_change,
        "event_at": body.event_at,
    }
    return _run(request, lambda store, _urgency: store.consider(ns, subject))


@router.post("/lar/v1/dissent/choice")
def post_choice(
    body: ChoiceBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store, _urgency: store.choose(ns, body.dissent_id, body.choice))


@router.post("/lar/v1/dissent/outcome")
def post_outcome(
    body: OutcomeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store, _urgency: store.score(ns, body.dissent_id, body.status))


@router.post("/lar/v1/urgency/enter")
def post_enter(
    body: EnterBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    job = body.model_dump()
    return _run(request, lambda _store, urgency: _json_ready(urgency.enter(ns, job)))


@router.post("/lar/v1/urgency/ship")
def post_ship(
    body: ShipBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    gate = getattr(request.app.state, "urgency_gate", None)
    return _run(request, lambda _store, urgency: _json_ready(urgency.ship(ns, body.job_id, gate)))


def _json_ready(payload: dict[str, Any]) -> dict[str, Any]:
    ready: dict[str, Any] = {}
    for key, value in payload.items():
        if hasattr(value, "isoformat") and not isinstance(value, str):
            ready[key] = value.isoformat()
        else:
            ready[key] = value
    gate = ready.get("gate")
    if isinstance(gate, dict):
        ready["gate"] = {key: gate[key] for key in ("decision", "tool") if key in gate}
    return ready
