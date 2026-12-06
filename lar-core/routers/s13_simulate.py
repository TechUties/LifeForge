"""S13.6 simulation routes.

Identity is only X-Lar-Identity. A missing token is 401. There is no confirm
route and no apply route. act cannot confirm a simulation, because nothing
here is confirmed into an action.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from simulate import SimError, SimStore

router = APIRouter()


class InputBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    ref: str
    sensitivity: str = Field(alias="class")
    text: str | None = None


class PlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    summary: str
    proposal_id: str | None = None
    impact: float | None = None


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: PlanBody
    inputs: list[InputBody] = Field(default_factory=list)
    horizon: str = "P12M"
    max_branches: int = 3
    owner_ask: bool = False
    route: str | None = None
    estimated_s: float = 1.0
    budget_s: float | None = None
    hard_deadline: bool = False
    job_id: str | None = None
    risk_tolerance: float | None = None
    impact_threshold: float | None = None


class NoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str


def _caller(request: Request, token: str | None, ns_header: str | None) -> str:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(
        token,
        ns_header=ns_header,
        audience="lar_core",
        confirm=False,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    return str(result["ns"])


def _open(request: Request) -> tuple[SimStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    conn = psycopg.connect(url)
    store = SimStore(
        conn,
        llm=getattr(request.app.state, "sim_llm", None),
        classify=getattr(request.app.state, "sim_classify", None),
    )
    return store, conn


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        return fn(store)
    except SimError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


def _inputs(body: RunBody) -> list[dict[str, Any]]:
    return [{"ref": item.ref, "class": item.sensitivity, "text": item.text} for item in body.inputs]


@router.post("/lar/v1/simulations")
def post_simulation(
    body: RunBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    plan = {
        "type": body.plan.type,
        "summary": body.plan.summary,
        "proposal_id": body.plan.proposal_id,
        "impact": body.plan.impact,
    }
    return _run(
        request,
        lambda store: store.run(
            ns,
            plan,
            _inputs(body),
            horizon=body.horizon,
            max_branches=body.max_branches,
            owner_ask=body.owner_ask,
            route_hint=body.route,
            estimated_s=body.estimated_s,
            budget_s=body.budget_s,
            hard_deadline=body.hard_deadline,
            job_id=body.job_id,
            risk_tolerance=body.risk_tolerance,
            impact_threshold=body.impact_threshold,
        ),
    )


@router.get("/lar/v1/simulations/{sim_id}")
def get_simulation(
    sim_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.get(ns, sim_id))


@router.post("/lar/v1/simulations/{sim_id}/dismiss")
def post_dismiss(
    sim_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.dismiss(ns, sim_id))


@router.post("/lar/v1/simulations/{sim_id}/notes")
def post_note(
    sim_id: str,
    body: NoteBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    return _run(request, lambda store: store.add_note(ns, sim_id, body.note))
