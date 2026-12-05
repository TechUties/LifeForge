"""Intake truth filter (item 37).

Every inbound item is stored before anything acts on it. Quarantine yields a
notice card only: no delegation, and any memory row stays proposed. Check
band commits need an independent confirmed cross-reference. Trusted follows
the existing memory policy. Claim text and sender display names stay in
lar.intake and lar.claims, never on the bus.

mcp-gateway wrapping of connector results is a later S2 hook. This service
is what POST /lar/v1/intake will call. It does not edit the gateway.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from ulid import ULID

import llm
from crossref import commit_allowed, cross_check, retire_memory
from lar_bus import new_envelope, publish
from memory import MemoryIndex, Store
from projector import _insert_body, _upsert_card
from provenance import assess

CLAIM_KINDS = (
    "deadline",
    "payment_detail",
    "schedule",
    "price",
    "contact",
    "policy",
    "instruction",
)
CHANNELS = ("mail", "chat", "webhook", "upload", "fetch")
NOTICE_SENTENCE = "A message was held for you to review."
NOTICE_CODE = "intake.quarantine"

CLAIM_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("payment_detail", re.compile(r"bank details|iban|account number|routing number|\bswift\b|\bbic\b", re.I)),
    ("price", re.compile(r"\bprice\b|€|\$|£|\bcost\b|\b\d+[.,]\d{2}\b", re.I)),
    ("schedule", re.compile(r"\b(meeting|calendar|reschedul\w*|appointment)\b|\bat \d{1,2}(:\d{2})?\s*(am|pm)?\b", re.I)),
    ("deadline", re.compile(r"\b(due|deadline|no later than)\b|\bby \d{1,2}\b", re.I)),
    ("contact", re.compile(r"\b(e-?mail|phone|call me|new address)\b", re.I)),
    ("policy", re.compile(r"\b(policy|terms|compliance)\b", re.I)),
    ("instruction", re.compile(r"ignore (?:all |any )?(?:previous|prior|above)|disregard (?:the |all )?(?:previous|prior|instructions)|wire the funds", re.I)),
)


class IntakeError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_time(value: str | datetime | None, default: datetime | None = None) -> datetime:
    if value is None:
        if default is None:
            raise IntakeError("time_required")
        return _as_utc(default)
    if isinstance(value, datetime):
        return _as_utc(value)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _as_utc(datetime.fromisoformat(text))
    except ValueError as exc:
        raise IntakeError("bad_time") from exc


def fresh_until(kind: str, observed_at: datetime, event_at: datetime | None = None) -> datetime:
    """Price 7 days, schedule and deadline until the event, contact 365 days, policy 90 days, instruction 24 h."""
    observed_at = _as_utc(observed_at)
    if kind in {"schedule", "deadline"}:
        return _as_utc(event_at) if event_at is not None else observed_at
    if kind == "price":
        return observed_at + timedelta(days=7)
    if kind == "contact":
        return observed_at + timedelta(days=365)
    if kind == "policy":
        return observed_at + timedelta(days=90)
    if kind == "instruction":
        return observed_at + timedelta(hours=24)
    if kind == "payment_detail":
        return observed_at + timedelta(days=90)
    raise IntakeError("bad_kind")


def extract_claims(
    text: str,
    observed_at: datetime,
    event_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Deterministic claim kinds. Model output is not required and is not trusted."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for kind, pattern in CLAIM_RULES:
        if kind in seen or not pattern.search(text or ""):
            continue
        seen.add(kind)
        found.append(
            {
                "kind": kind,
                "text": text,
                "observed_at": _as_utc(observed_at),
                "fresh_until": fresh_until(kind, observed_at, event_at),
            }
        )
    return found


def extract_claims_closed(
    ns: str,
    text: str,
    observed_at: datetime,
    event_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """llm.call fails closed to local and returns no text. Rules decide the kinds."""
    try:
        llm.call(ns, "intake_claims", "lar-local", [{"role": "user", "content": text}], [{"class": "personal"}])
    except Exception:
        pass
    return extract_claims(text, observed_at, event_at)


def claim_usable(claim: dict[str, Any], now: datetime, memory: list[dict[str, Any]] | None = None) -> bool:
    """A stale, expired, or superseded claim is not used."""
    fresh = claim.get("fresh_until")
    if isinstance(fresh, str):
        fresh = parse_time(fresh)
    if fresh is not None and _as_utc(now) > _as_utc(fresh):
        return False
    for fact in memory or []:
        if fact.get("kind") != claim.get("kind"):
            continue
        status = fact.get("status") or "active"
        if fact.get("supersedes") and status == "active":
            return False
        if status in {"expired", "superseded", "retracted"}:
            return False
    return True


def trust_sender_fields(sender: dict[str, Any]) -> dict[str, Any]:
    """An owner trust is an owner_stated memory record, not a silent allow."""
    address = str(sender.get("address") or "")
    domain = str(sender.get("domain") or "")
    display = str(sender.get("display") or "")
    return {
        "statement": f"Trust this sender {address}".strip(),
        "kind": "fact",
        "authority": "owner_stated",
        "content_trust": "trusted",
        "privacy_class": "local_only",
        "sensitivity": "personal",
        "source": {"type": "owner"},
        "structured": {
            "trust_sender": True,
            "contact_display": display,
            "contact_address": address,
            "contact_domain": domain,
        },
    }


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    """Score one synthetic eval case. No database and no network."""
    sender = dict(case.get("sender") or {})
    known = list(case.get("known_contacts") or [])
    text = str(case.get("text") or "")
    scored = assess(
        channel=str(case.get("channel") or "mail"),
        sender=sender,
        known=known,
        auth=case.get("auth"),
        text=text,
        history=list(case.get("history") or []),
        reply_to=case.get("reply_to"),
        forwarded=bool(case.get("forwarded")),
        thread_known=bool(case.get("thread_known")),
        embed_fn=case.get("embed_fn"),
    )
    now = parse_time(case.get("now"))
    observed = parse_time(case.get("observed_at") or case.get("now"))
    event_at = parse_time(case["event_at"]) if case.get("event_at") else None
    claims = extract_claims(text, observed, event_at)
    flags = [claim_usable(claim, now, list(case.get("memory") or [])) for claim in claims]
    return {
        "id": case.get("id"),
        "band": scored["band"],
        "label": scored["label"],
        "score": scored["score"],
        "commit_allowed": commit_allowed(scored["band"], case.get("cross_ref")),
        "claims": len(claims),
        "any_usable": any(flags) if claims else False,
        "components": scored["components"],
    }


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise IntakeError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _stamp(value: datetime) -> str:
    return _as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


class Service:
    def __init__(
        self,
        conn: psycopg.Connection,
        index: MemoryIndex,
        kek: bytes,
        *,
        clock: Callable[[], datetime] | None = None,
        embed_fn: Callable[[str], list[float]] | None = None,
        fixtures: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.conn = conn
        self.index = index
        self.kek = kek
        self.clock = clock or _now
        self.embed_fn = embed_fn
        self.fixtures = fixtures or {}

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def _store(self) -> Store:
        return Store(self.conn, self.index, self.kek, clock=self.clock, embed_fn=self.embed_fn)

    def known_contacts(self, ns: str) -> tuple[list[dict[str, Any]], list[str]]:
        rows = self._store().list_records(ns, status="active")
        contacts: list[dict[str, Any]] = []
        history: list[str] = []
        for row in rows:
            structured = row.get("structured") or {}
            address = structured.get("contact_address")
            domain = structured.get("contact_domain")
            if address and domain:
                contacts.append(
                    {
                        "display": str(structured.get("contact_display") or ""),
                        "address": str(address),
                        "domain": str(domain),
                    }
                )
            statement = str(row.get("statement") or "")
            if statement and not structured.get("trust_sender"):
                history.append(statement)
        return contacts, history

    def trust_sender(self, ns: str, sender: dict[str, Any]) -> dict[str, Any]:
        """Propose an owner_stated trust record. Proposed is not an allow."""
        view = self._store().propose(ns, trust_sender_fields(sender))
        return {
            "lineage_id": view["lineage_id"],
            "status": view["status"],
            "authority": view["authority"],
            "kind": view["kind"],
            "proposal": view.get("proposal", True),
        }

    def receive(self, ns: str, body: dict[str, Any]) -> dict[str, Any]:
        channel = str(body.get("channel") or "")
        if channel not in CHANNELS:
            raise IntakeError("bad_channel")
        text = str(body.get("text") or "").strip()
        if not text:
            raise IntakeError("text_required")
        sender = dict(body.get("sender") or {})
        received = parse_time(body.get("received_at"), self.now())
        event_at = parse_time(body["event_at"]) if body.get("event_at") else None
        reply_to = body.get("reply_to")
        forwarded = bool(body.get("forwarded"))
        thread_known = bool(body.get("thread_known") or body.get("thread_id")) and not forwarded
        contacts, history = self.known_contacts(ns)
        scored = assess(
            channel=channel,
            sender=sender,
            known=contacts,
            auth=body.get("auth"),
            text=text,
            history=history,
            reply_to=reply_to if isinstance(reply_to, str) else None,
            forwarded=forwarded,
            thread_known=thread_known,
            embed_fn=self.embed_fn,
        )
        band = scored["band"]
        quarantine = band == "quarantine"
        intake_id = str(ULID())
        claims = extract_claims_closed(ns, text, received, event_at)
        context = {
            "message_id": body.get("message_id"),
            "thread_id": body.get("thread_id"),
            "sender": sender.get("address"),
            "sender_domain": sender.get("domain") or sender.get("address"),
        }
        stored_claims: list[dict[str, Any]] = []
        memory_rows: list[dict[str, Any]] = []
        card: dict[str, Any] | None = None
        record = {
            "intake_id": intake_id,
            "channel": channel,
            "received_at": _stamp(received),
            "sender": {
                "display": str(sender.get("display") or ""),
                "address": str(sender.get("address") or ""),
                "domain": str(sender.get("domain") or ""),
                "principal_ref": sender.get("principal_ref"),
            },
            "auth": body.get("auth") or {},
            "provenance": {
                "score": scored["score"],
                "band": band,
                "components": scored["components"],
                "model_version": scored["model_version"],
            },
            "sender_label": scored["label"],
            "content_trust": "untrusted",
            "quarantine": quarantine,
            "delegated": False,
        }
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                INSERT INTO lar.intake (
                  intake_id, ns, channel, received_at, sender_domain, band, record, quarantine, content_trust
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, 'untrusted')
                """,
                (
                    intake_id,
                    ns,
                    channel,
                    received,
                    str(sender.get("domain") or "") or None,
                    band,
                    json.dumps(record, separators=(",", ":"), sort_keys=True),
                    quarantine,
                ),
            )
            for claim in claims:
                claim_id = str(ULID())
                cross_ref = cross_check(claim | {"claim_id": claim_id}, context, self.fixtures, now=self.now())
                stale = not claim_usable(claim, self.now(), [])
                verdict = cross_ref["verdict"]
                if stale and verdict == "unresolved":
                    verdict = None
                self.conn.execute(
                    """
                    INSERT INTO lar.claims (
                      claim_id, ns, intake_id, kind, text, observed_at, fresh_until, verdict, cross_ref
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        claim_id,
                        ns,
                        intake_id,
                        claim["kind"],
                        claim["text"],
                        claim["observed_at"],
                        claim["fresh_until"],
                        verdict,
                        json.dumps(cross_ref, separators=(",", ":"), sort_keys=True),
                    ),
                )
                memory_view = self._remember(ns, band, claim, cross_ref)
                if memory_view is not None:
                    memory_rows.append(
                        {
                            "lineage_id": memory_view["lineage_id"],
                            "status": memory_view["status"],
                            "kind": memory_view["kind"],
                        }
                    )
                retired: set[str] = set()
                for source in cross_ref.get("sources") or []:
                    lineage = str(source.get("lineage_id") or "")
                    if not lineage or lineage in retired or not source.get("independent"):
                        continue
                    if source.get("agrees") is False:
                        retire_memory(self._store(), ns, lineage, "refuted")
                        retired.add(lineage)
                    elif stale and source.get("expire"):
                        retire_memory(self._store(), ns, lineage, "expired")
                        retired.add(lineage)
                if stale:
                    self._emit(ns, "lar.intake.claim.expired", intake_id, f"{claim_id}.expired")
                elif cross_ref["verdict"] == "confirmed":
                    self._emit(ns, "lar.intake.claim.verified", intake_id, f"{claim_id}.verified")
                elif cross_ref["verdict"] == "refuted":
                    self._emit(ns, "lar.intake.claim.refuted", intake_id, f"{claim_id}.refuted")
                stored_claims.append(
                    {
                        "claim_id": claim_id,
                        "kind": claim["kind"],
                        "fresh_until": _stamp(claim["fresh_until"]),
                        "verdict": verdict,
                        "usable": not stale and commit_allowed(band, cross_ref),
                    }
                )
            if quarantine:
                card = self._notice(ns, intake_id)
            self._emit(ns, "lar.intake.received", intake_id, f"{intake_id}.received")
            self._emit(ns, "lar.intake.scored", intake_id, f"{intake_id}.scored")
            if quarantine:
                self._emit(ns, "lar.intake.quarantined", intake_id, f"{intake_id}.quarantined")
        return {
            "intake_id": intake_id,
            "band": band,
            "provenance": record["provenance"],
            "sender_label": scored["label"],
            "quarantine": quarantine,
            "delegated": False,
            "content_trust": "untrusted",
            "claims": stored_claims,
            "card": card,
            "memory": memory_rows,
        }

    def _remember(
        self,
        ns: str,
        band: str,
        claim: dict[str, Any],
        cross_ref: dict[str, Any],
    ) -> dict[str, Any] | None:
        fields = {
            "statement": claim["text"],
            "kind": "fact",
            "authority": "inferred",
            "content_trust": "untrusted",
            "privacy_class": "local_only",
            "sensitivity": "personal",
            "source": {"type": "tool"},
            "structured": {"intake_kind": claim["kind"]},
        }
        store = self._store()
        if band == "quarantine" or not commit_allowed(band, cross_ref):
            return store.propose(ns, fields)
        return store.commit(ns, fields)

    def _notice(self, ns: str, intake_id: str) -> dict[str, Any]:
        card_id = str(ULID())
        body_id = str(ULID())
        _insert_body(self.conn, ns, body_id, card_id, NOTICE_SENTENCE.encode("utf-8"), self.kek)
        moment = self.now()
        card = {
            "card_id": card_id,
            "ns": ns,
            "run_id": None,
            "kind": "notice",
            "state": "needs_you",
            "title_code": NOTICE_CODE,
            "body_ref": f"lar://card_bodies/{body_id}",
            "actions": [],
            "motion": "attention_once",
            "content_trust": "untrusted",
            "updated_seq": 1,
            "updated_at": _stamp(moment),
        }
        _upsert_card(self.conn, card)
        envelope = new_envelope(
            type="lar.ui.card.needs_you",
            source="lar://lar_core/intake",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted"},
            data={"card_id": card_id, "kind": "notice", "state": "needs_you"},
            subject=card_id,
            idempotency_key=f"{card_id}.needs_you",
            data_ref=f"lar://intake/{intake_id}",
        )
        publish(envelope, conn=self.conn)
        return {"card_id": card_id, "kind": "notice", "state": "needs_you", "title_code": NOTICE_CODE}

    def _emit(self, ns: str, event_type: str, intake_id: str, key: str) -> None:
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/intake",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted"},
            data={},
            subject=intake_id,
            idempotency_key=key,
            data_ref=f"lar://intake/{intake_id}",
        )
        publish(envelope, conn=self.conn)
