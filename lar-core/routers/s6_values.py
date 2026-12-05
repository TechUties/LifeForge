"""S6.3 values and limits routes.

Identity is only X-Lar-Identity.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from limits import LimitsError, check_context, detect_mismatch
from values import ValuesBook, ValuesError, decide_write, run_weekly

router = APIRouter()


class AccessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    side_effect: str


class WriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    side_effect: str


class DriftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time_violations: int = 0
    time_opportunities: int = 0
    privacy_violations: int = 0
    privacy_opportunities: int = 0
    judgment_violations: int = 0
    judgment_opportunities: int = 0
    observation_kinds: list[str] = []
    force: bool = False


class CheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_type: str
    slots: dict[str, str] = {}
    sources: int = 0
    coverage: float = 1.0
    confidence: float = 0.8
    factual: bool | None = None
    question_ref: str | None = None


class MismatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lineage_id: str
    expected_code: str
    observed_code: str
    evidence: list[str] = []
    contradicts: bool = False
    statement: str | None = None
    record_ref: str | None = None
    observed_ref: str | None = None


def _caller(request: Request, token: str | None, ns_header: str | None) -> str:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return str(result["ns"])


def _book(request: Request) -> ValuesBook:
    existing = getattr(request.app.state, "values_book", None)
    if isinstance(existing, ValuesBook):
        return existing
    book = ValuesBook()
    book.startup()
    request.app.state.values_book = book
    request.app.state.values_read_only = book.read_only
    return book


def _public_event(event: dict[str, Any] | None) -> dict[str, Any] | None:
    if event is None:
        return None
    return {"type": event["type"], "specversion": event["specversion"], "data": event["data"], "id": event["id"]}


@router.get("/lar/v1/values/state")
def get_state(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    return _book(request).state()


@router.post("/lar/v1/values/reload")
def post_reload(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    book = _book(request)
    state = book.poll()
    state["event_types"] = [event["type"] for event in book.events]
    return state


@router.post("/lar/v1/values/access")
def post_access(
    body: AccessBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    decision = _book(request).access(body.side_effect)
    if decision["decision"] == "deny":
        raise HTTPException(status_code=403, detail=decision)
    return decision


@router.post("/lar/v1/values/write")
def post_write(
    body: WriteBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    book = _book(request)
    decision = decide_write(body.path, body.side_effect, root=book.root, values_file=book.path)
    if decision["decision"] == "deny":
        raise HTTPException(status_code=403, detail=decision)
    return decision


@router.post("/lar/v1/values/drift")
def post_drift(
    body: DriftBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    book = _book(request)
    if body.observation_kinds:
        source: Any = [{"kind": kind} for kind in body.observation_kinds]
    else:
        source = {
            "time": {"violations": body.time_violations, "opportunities": body.time_opportunities},
            "privacy": {"violations": body.privacy_violations, "opportunities": body.privacy_opportunities},
            "judgment": {"violations": body.judgment_violations, "opportunities": body.judgment_opportunities},
        }
    try:
        result = run_weekly(source, weights=book.weights(), ns=ns, clock=getattr(request.app.state, "drift_clock", None), force=body.force)
    except ValuesError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return {
        "drift": result.get("drift"),
        "skipped": result.get("skipped", False),
        "counts": result.get("counts"),
        "weights": result.get("weights"),
        "privacy_violation": result.get("privacy_violation"),
        "judgment_violation": result.get("judgment_violation"),
        "card": result.get("card"),
        "event": _public_event(result.get("event")),
    }


@router.post("/lar/v1/limits/check")
def post_check(
    body: CheckBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    try:
        result = check_context(body.model_dump(), ns=ns)
    except LimitsError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return {
        "insufficient": result["insufficient"],
        "outcome": result["outcome"],
        "missing": result["missing"],
        "what_would_help": result["what_would_help"],
        "band": result["band"],
        "card": result["card"],
        "activity": result["activity"],
        "event": _public_event(result["event"]),
    }


@router.post("/lar/v1/limits/mismatch")
def post_mismatch(
    body: MismatchBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns = _caller(request, x_lar_identity, x_lar_ns)
    record = {
        "lineage_id": body.lineage_id,
        "expected_code": body.expected_code,
        "statement": body.statement,
        "record_ref": body.record_ref,
    }
    observed = {
        "observed_code": body.observed_code,
        "evidence": body.evidence,
        "contradicts": body.contradicts,
        "observed_ref": body.observed_ref,
    }
    try:
        result = detect_mismatch(ns, record, observed, getattr(request.app.state, "limits_memory", None))
    except LimitsError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return {
        "mismatch": result["mismatch"],
        "proposal": result["proposal"],
        "card": result["card"],
        "message": result.get("message"),
        "event": _public_event(result["event"]),
    }
