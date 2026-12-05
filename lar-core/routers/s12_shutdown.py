"""S12.1 shutdown and boot review.

Identity is the signed X-Lar-Identity token. Routes stop at review.
Commit-class work is not executed from here.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

import ritual

router = APIRouter()


class ShutdownBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = "host_shutdown"


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: str
    decision: str


def _caller(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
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
    if not result.get("ns"):
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


@router.post("/lar/v1/ops/shutdown")
def post_shutdown(
    body: ShutdownBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    if body.reason not in {"host_shutdown", "update", "oom"}:
        raise HTTPException(status_code=400, detail="INPUT_INVALID")
    try:
        packed = ritual.shutdown(reason=body.reason, ns=str(result["ns"]))
    except ValueError:
        raise HTTPException(status_code=400, detail="INPUT_INVALID") from None
    note = packed["note"]
    return {
        "id": note["id"],
        "reason": note["reason"],
        "clean": note["clean"],
        "scheduler_checkpoint_id": note.get("scheduler_checkpoint_id"),
        "executed": False,
    }


@router.get("/lar/v1/ops/boot")
def get_boot(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    _caller(request, x_lar_identity, x_lar_ns)
    review = ritual.boot()
    review["executed"] = False
    return review


@router.post("/lar/v1/ops/boot/review")
def post_review(
    body: ReviewBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns)
    try:
        flipped = ritual.flip(str(result["ns"]), body.thread_id, body.decision)
    except ValueError:
        raise HTTPException(status_code=400, detail="INPUT_INVALID") from None
    except LookupError:
        raise HTTPException(status_code=404, detail="NOT_FOUND") from None
    flipped["executed"] = False
    return flipped
