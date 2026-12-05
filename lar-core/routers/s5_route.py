"""POST /lar/v1/route. Identity is only X-Lar-Identity. No confirm route.

The owner pin and the recorded decision are the human gate for live routing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from route_policy import CatalogError, PolicyState, decide, startup_check

router = APIRouter()


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(
        token,
        ns_header=ns_header,
        audience="lar_core",
    )
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _now(request: Request) -> datetime:
    clock = getattr(request.app.state, "clock", None)
    if clock is None:
        return datetime.now(timezone.utc)
    return clock()


@router.post("/lar/v1/route")
def post_route(
    body: dict[str, Any],
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    ns = str(result["ns"])
    model_info = body.get("model_info")
    if model_info is None:
        model_info = getattr(request.app.state, "model_info", None)
    if model_info is not None:
        try:
            startup_check(model_info, body.get("priors"))
        except CatalogError as exc:
            raise HTTPException(status_code=503, detail="CATALOG") from exc
    state = getattr(request.app.state, "route_policy_state", None)
    if state is None:
        state = PolicyState()
        request.app.state.route_policy_state = state
    chosen = decide(
        ns,
        body.get("purpose") or body.get("task_type") or "chat",
        body.get("spans") or [],
        body.get("hint"),
        None,
        now=_now(request),
        initiator=body.get("initiator"),
        task_type=body.get("task_type"),
        privacy=body.get("privacy"),
        q_min=body.get("q_min"),
        urgency=body.get("urgency"),
        pacing_factor=body.get("pacing_factor"),
        remaining_eur=body.get("remaining_eur"),
        deadline_hard=body.get("deadline_hard"),
        time_left_ms=body.get("time_left_ms"),
        deadline_allows=body.get("deadline_allows"),
        l_budget_ms=body.get("l_budget_ms"),
        rhythm=body.get("rhythm"),
        last_activity=body.get("last_activity"),
        quiet=body.get("quiet"),
        model_info=model_info or {"data": []},
        priors=body.get("priors"),
        hardware=body.get("hardware"),
        posteriors=body.get("posteriors"),
        samples=body.get("samples"),
        q_means=body.get("q_means"),
        net_state=body.get("net_state"),
        pin=body.get("pin"),
        pins=body.get("pins"),
        state=state,
        quiet_spent=body.get("quiet_spent"),
        quiet_cap=body.get("quiet_cap"),
        request_id=body.get("request_id"),
        run_id=body.get("run_id"),
    )
    kept = getattr(request.app.state, "route_decisions", None)
    if kept is None:
        kept = []
        request.app.state.route_decisions = kept
    kept.append(chosen["record"])
    return {
        "decision_id": chosen["decision_id"],
        "alias": chosen["alias"],
        "chosen": chosen["chosen"],
        "defer": chosen["defer"],
        "refused": chosen["refused"],
        "redacted": chosen["redacted"],
        "warning": chosen["warning"],
        "blocked": False,
        "candidates": chosen["candidates"],
        "executor": chosen["executor"],
        "quiet": chosen["quiet"],
    }
