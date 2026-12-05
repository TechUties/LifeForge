"""S11.3 onboarding routes. Credentials, confirm, and sync require iss=edge."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import secrets as lar_secrets
from onboard_source import AttemptVault, Machine, OnboardError, fixture_portal

router = APIRouter()


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    utterance: str
    template: str | None = None


class CredentialBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    host: str
    username: str = ""
    secret: str = ""


class ProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tier: str
    default_class: str | None = None
    tools: list[str] = Field(default_factory=list)
    schedule_poll: str = "PT6H"


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> dict[str, Any]:
    if not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = getattr(request.app.state, "verifier", None)
    if verifier is None:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core", confirm=confirm)
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if result.get("iss") not in {"edge", "owui"}:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return result


def _default_registry() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant" / "lar" / "registry"
        if candidate.is_dir():
            return candidate
    raise HTTPException(status_code=503, detail="registry_unavailable")


def _machine(request: Request) -> tuple[Machine, Any]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    vault = getattr(request.app.state, "onboard_vault", None)
    if vault is None:
        vault = AttemptVault()
        request.app.state.onboard_vault = vault
    registry = getattr(request.app.state, "onboard_registry", None) or _default_registry()
    runner = getattr(request.app.state, "onboard_runner", None) or fixture_portal
    conn = psycopg.connect(url)
    return Machine(conn, kek, registry_root=Path(registry), vault=vault, runner=runner), conn


def _run(request: Request, fn: Any) -> Any:
    try:
        machine, conn = _machine(request)
    except HTTPException:
        raise
    try:
        return fn(machine)
    except OnboardError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    finally:
        conn.close()


def _sub(result: dict[str, Any]) -> str:
    payload = result.get("payload") or {}
    return str(payload.get("sub") or "")


@router.post("/lar/v1/onboard/source")
def http_request(
    body: RequestBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda machine: machine.request(
            str(result["ns"]),
            body.utterance,
            principal=_sub(result),
            iss=str(result["iss"]),
            template=body.template,
        ),
    )


@router.post("/lar/v1/onboard/source/{onboarding_id}/credentials")
def http_credentials(
    onboarding_id: str,
    body: CredentialBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda machine: machine.submit_credentials(
            str(result["ns"]),
            onboarding_id,
            body.model_dump(),
            iss=str(result["iss"]),
        ),
    )


@router.post("/lar/v1/onboard/source/{onboarding_id}/sandbox")
def http_sandbox(
    onboarding_id: str,
    request: Request,
    body: EmptyBody | None = None,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    del body
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda machine: machine.sandbox(str(result["ns"]), onboarding_id, iss=str(result["iss"])))


@router.post("/lar/v1/onboard/source/{onboarding_id}/propose")
def http_propose(
    onboarding_id: str,
    body: ProposeBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(
        request,
        lambda machine: machine.propose(
            str(result["ns"]),
            onboarding_id,
            tier=body.tier,
            iss=str(result["iss"]),
            principal=_sub(result),
            default_class=body.default_class,
            tools=body.tools,
            schedule_poll=body.schedule_poll,
        ),
    )


@router.post("/lar/v1/onboard/source/{onboarding_id}/store")
def http_confirm(
    onboarding_id: str,
    request: Request,
    body: EmptyBody | None = None,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    del body
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda machine: machine.confirm(
            str(result["ns"]),
            onboarding_id,
            iss=str(result["iss"]),
            principal=_sub(result),
        ),
    )


@router.post("/lar/v1/onboard/source/{onboarding_id}/reject")
def http_reject(
    onboarding_id: str,
    request: Request,
    body: EmptyBody | None = None,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    del body
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda machine: machine.reject(
            str(result["ns"]),
            onboarding_id,
            iss=str(result["iss"]),
            principal=_sub(result),
        ),
    )


@router.post("/lar/v1/onboard/source/{onboarding_id}/sync")
def http_sync(
    onboarding_id: str,
    request: Request,
    body: EmptyBody | None = None,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    del body
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda machine: machine.start_sync(str(result["ns"]), onboarding_id, iss=str(result["iss"])))


@router.get("/lar/v1/onboard/source/{onboarding_id}")
def http_get(
    onboarding_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    result = _caller(request, x_lar_identity, x_lar_ns, confirm=False)
    return _run(request, lambda machine: machine.get(str(result["ns"]), onboarding_id, clearance="personal"))
