"""S13.8 road-not-taken routes.

Identity is only X-Lar-Identity. Read and erase need iss=edge and the
namespace owner. act never confirms. The only route that ends in /confirm
is the scheduler trigger confirm.
"""
import os
from typing import Any

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from psycopg.pq import TransactionStatus
from pydantic import BaseModel, ConfigDict, Field

from memory import MemoryIndex
from road import RoadError, RoadStore, VersionStore, _parse_time
import secrets as lar_secrets

router = APIRouter()


class WatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    check: str = "P7D"
    ref: str | None = None


class TriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    expr: str
    watch: WatchBody
    fact: str | None = None
    date: str | None = None


class LinksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    witness: str | None = None
    dissent: str | None = None
    simulation: str | None = None


class FlagBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    decision_id: str
    alternative: str
    why_it_lost: str
    considered_seriously_because: str
    reopen_trigger: TriggerBody
    flagged_by: str
    links: LinksBody | None = None
    entry_class: str = Field(default="personal", alias="class")


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str


class RemindBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: str


class CheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    now: str | None = None
    memory_facts: list[str] = Field(default_factory=list)
    watchlist_ids: list[str] = Field(default_factory=list)


class ConversationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: str | None = None
    options: list[str] = Field(default_factory=list)


def _caller(request: Request, token: str | None, ns_header: str | None, *, confirm: bool) -> tuple[str, str, Any, str]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    result = request.app.state.verifier.verify(
        token,
        ns_header=ns_header,
        audience="lar_core",
        confirm=confirm,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    payload = result.get("payload") or {}
    return str(result["ns"]), str(result.get("iss") or ""), payload.get("act"), str(payload.get("sub") or "")


def _index(request: Request) -> MemoryIndex:
    index = getattr(request.app.state, "road_index", None)
    if index is None:
        index = MemoryIndex()
        request.app.state.road_index = index
    return index


def _objects(request: Request) -> VersionStore:
    store = getattr(request.app.state, "road_objects", None)
    if store is None:
        store = VersionStore()
        request.app.state.road_objects = store
    return store


def _open(request: Request) -> tuple[RoadStore, psycopg.Connection]:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        raise HTTPException(status_code=503, detail="database_unavailable")
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError as exc:
        raise HTTPException(status_code=503, detail="kek_unavailable") from exc
    conn = psycopg.connect(url)
    clock = getattr(request.app.state, "road_clock", None)
    store = RoadStore(conn, kek, _index(request), _objects(request), clock=clock)
    return store, conn


def _settle(conn: psycopg.Connection, *, commit: bool) -> None:
    # A principal lookup starts a transaction before the write block, so that
    # block is a savepoint. Commit the surrounding transaction on success.
    if conn.info.transaction_status == TransactionStatus.IDLE:
        return
    if commit:
        conn.commit()
    else:
        conn.rollback()


def _run(request: Request, fn: Any) -> Any:
    try:
        store, conn = _open(request)
    except HTTPException:
        raise
    try:
        result = fn(store)
    except RoadError as exc:
        _settle(conn, commit=False)
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except Exception:
        _settle(conn, commit=False)
        raise
    else:
        _settle(conn, commit=True)
        return result
    finally:
        conn.close()


def _flag_fields(body: FlagBody) -> dict[str, Any]:
    trigger = body.reopen_trigger
    watch: dict[str, Any] = {"source": trigger.watch.source, "check": trigger.watch.check}
    if trigger.watch.ref:
        watch["ref"] = trigger.watch.ref
    fields: dict[str, Any] = {
        "decision_id": body.decision_id,
        "alternative": body.alternative,
        "why_it_lost": body.why_it_lost,
        "considered_seriously_because": body.considered_seriously_because,
        "flagged_by": body.flagged_by,
        "class": body.entry_class,
        "reopen_trigger": {
            "kind": trigger.kind,
            "expr": trigger.expr,
            "watch": watch,
        },
    }
    if trigger.fact:
        fields["reopen_trigger"]["fact"] = trigger.fact
    if trigger.date:
        fields["reopen_trigger"]["date"] = trigger.date
    if body.links is not None:
        fields["links"] = body.links.model_dump()
    return fields


@router.post("/lar/v1/road/flags")
def post_flag(
    body: FlagBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=body.flagged_by == "owner")
    return _run(request, lambda store: store.flag(ns, _flag_fields(body), iss=iss, sub=sub, act=act))


@router.get("/lar/v1/road/proposals/{proposal_id}")
def get_proposal(
    proposal_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.read_proposal(ns, proposal_id, iss=iss, sub=sub, act=act))


@router.post("/lar/v1/road/proposals/{proposal_id}/decision")
def post_proposal_decision(
    proposal_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda store: store.decide_proposal(ns, proposal_id, body.decision, iss=iss, sub=sub, act=act),
    )


@router.get("/lar/v1/road/entries/{entry_id}")
def get_entry(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.read_entry(ns, entry_id, iss=iss, sub=sub, act=act))


@router.post("/lar/v1/road/entries/{entry_id}/erase")
def post_erase(
    entry_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.erase(ns, entry_id, iss=iss, sub=sub, act=act))


@router.post("/lar/v1/road/entries/{entry_id}/decision")
def post_entry_decision(
    entry_id: str,
    body: DecisionBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(
        request,
        lambda store: store.decide_card(ns, entry_id, body.decision, iss=iss, sub=sub, act=act),
    )


@router.post("/lar/v1/road/triggers/{trigger_id}/confirm")
def post_trigger_confirm(
    trigger_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.confirm_trigger(ns, trigger_id, iss=iss, sub=sub, act=act))


@router.post("/lar/v1/road/reminders")
def post_reminder(
    body: RemindBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.remind(ns, body.decision_id, iss=iss, sub=sub, act=act))


@router.post("/lar/v1/road/watches/check")
def post_check(
    body: CheckBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)

    def run(store: RoadStore) -> dict[str, Any]:
        return store.check(
            ns,
            iss=iss,
            sub=sub,
            act=act,
            now=None if body.now is None else _parse_time(body.now, store.now()),
            memory_facts=body.memory_facts,
            watchlist_ids=body.watchlist_ids,
        )

    return _run(request, run)


@router.post("/lar/v1/road/conversations")
def post_conversation(
    body: ConversationBody,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ns, iss, act, sub = _caller(request, x_lar_identity, x_lar_ns, confirm=True)
    return _run(request, lambda store: store.observe(ns, iss=iss, sub=sub, act=act))
