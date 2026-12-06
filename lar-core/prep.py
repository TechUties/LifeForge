"""High-stakes conversation prep (item 63).

Why this exists: a hard conversation goes better when the owner can see what
is known, what is missing, and where they will walk away, before they walk
in. Detection only proposes a card. The dossier stays a draft until a direct
iss=edge token confirms it. Lar never attends, joins, records, or speaks in
the conversation. The authorship boundary still denies owner voice in a
shared audience. The debrief happens only when the owner asks, and its
answers become proposed memory records.

The review-folder path is a reference. This module does not create a bucket.
A simulation_ref is an id only. Medical dossiers are sensitive and stay on a
local route or are redacted.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish
from llm import call as llm_call

BUILTIN_TYPES = frozenset({
    "interview",
    "salary_negotiation",
    "medical_appointment",
    "contract_negotiation",
})
CLASSES = frozenset({"public", "personal", "sensitive", "secret"})
LOCAL = "lar-local"
DEBRIEF_PROMPTS = (
    "What was offered?",
    "What surprised you?",
    "What did you concede?",
    "Next step and date?",
)
EVENT_TYPES = frozenset({
    "lar.prep.dossier_drafted",
    "lar.prep.dossier_confirmed",
    "lar.prep.debrief_recorded",
})
_TYPE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_REF = re.compile(r"^[a-z][a-z0-9_]*:[A-Za-z0-9_.:@+-]{1,64}$")
_ROUTE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_NS = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_KEYWORDS = (
    ("medical_appointment", ("doctor", "clinic", "hospital", "medical", "physician")),
    ("salary_negotiation", ("salary", "compensation", "pay review", "raise")),
    ("contract_negotiation", ("contract", "term sheet")),
    ("interview", ("interview",)),
)
_QUESTIONS = {
    "interview": [{"q": "What example will you use?", "suggested_answer_points": ["one recent result", "the constraint"]}],
    "salary_negotiation": [{"q": "What are your expectations?", "suggested_answer_points": ["anchor on scope", "name a range"]}],
    "medical_appointment": [{"q": "What do you want from the visit?", "suggested_answer_points": ["the question", "the constraint"]}],
    "contract_negotiation": [{"q": "Which term is the walk-away?", "suggested_answer_points": ["name the term", "name the fallback"]}],
}


class PrepError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def authorship_denies(speaks_as: str | None, audience: str | None) -> bool:
    """The authorship boundary denies owner voice in a shared or public audience."""
    return speaks_as == "owner" and audience in {"shared", "public"}


def refuse_presence(action: str | None, speaks_as: str | None, audience: str | None) -> None:
    """Lar does not attend, join, record, or speak. Owner voice in a shared audience is denied."""
    if action in {"attend", "join", "record", "speak"}:
        raise PrepError("lar_does_not_attend", 403)
    if authorship_denies(speaks_as, audience):
        raise PrepError("AUTHORSHIP_BOUNDARY", 403)


def dossier_class(event_type: str) -> str:
    if event_type == "medical_appointment":
        return "sensitive"
    return "personal"


def folder_ref(ns: str, event_id: str) -> str:
    """A review-folder reference. Nothing is created in a bucket."""
    if not _NS.fullmatch(ns or "") or not _ULID.fullmatch(event_id or ""):
        raise PrepError("bad_folder")
    return f"kb-private/lar/prep/{ns}/{event_id}/"


def detect_event_type(title: str, description: str, owner_types: list[str], *, owner_ask: bool, requested: str | None) -> str | None:
    if owner_ask and requested:
        if not _TYPE.fullmatch(requested):
            raise PrepError("bad_event_type")
        if requested not in BUILTIN_TYPES and requested not in owner_types:
            raise PrepError("unknown_event_type")
        return requested
    blob = f"{title}\n{description}".lower()
    for event_type, words in _KEYWORDS:
        if any(word in blob for word in words):
            return event_type
    for custom in owner_types:
        phrase = custom.replace("_", " ")
        if phrase and phrase in blob:
            return custom
    if owner_ask and requested is None:
        raise PrepError("bad_event_type")
    return None


def plan_prep_route(
    event_type: str,
    texts: list[str],
    hint: str | None,
    classify_fn: Callable[..., str],
) -> dict[str, Any]:
    """Medical dossiers are sensitive: local, or redacted before any other route."""
    kind = dossier_class(event_type)
    spans = [{"span_id": "s1", "class": kind, "detector": "given", "confidence": 1.0}]
    route_hint = hint if hint and _ROUTE.fullmatch(hint) else LOCAL
    try:
        decision = str(classify_fn(spans, route_hint))
    except Exception:
        decision = "block"
    redacted = False
    if kind == "sensitive" and decision in {"redact", "cloud_ok"} and route_hint != LOCAL:
        route = route_hint
        redacted = True
        messages = [{"role": "user", "content": json.dumps({"class": kind, "event_type": event_type}, sort_keys=True)}]
    else:
        route = LOCAL if kind == "sensitive" or decision != "cloud_ok" or route_hint == LOCAL else route_hint
        payload: dict[str, Any] = {"class": kind, "event_type": event_type}
        if route == LOCAL:
            payload["notes"] = texts
        messages = [{"role": "user", "content": json.dumps(payload, sort_keys=True)}]
    if route != LOCAL and _leaks(messages, texts):
        raise PrepError("sensitive_on_cloud", 403)
    return {"route": route, "messages": messages, "spans": spans, "redacted": redacted, "class": kind, "decision": decision}


def invoke_prep(
    ns: str,
    planned: dict[str, Any],
    llm_fn: Callable[..., dict[str, Any]],
    texts: list[str],
) -> str:
    result = llm_fn(ns, "prep.dossier", planned["route"], planned["messages"], planned["spans"]) or {}
    route = str(result.get("route") or planned["route"])
    if not _ROUTE.fullmatch(route):
        route = LOCAL
    if planned["class"] == "sensitive" and route != LOCAL:
        if not planned["redacted"] or _leaks(planned["messages"], texts):
            raise PrepError("sensitive_on_cloud", 403)
    return route


def _leaks(messages: Any, texts: list[str]) -> bool:
    blob = json.dumps(messages, sort_keys=True)
    return any(text and len(text) >= 4 and text in blob for text in texts)


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise PrepError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _obj(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _when(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise PrepError("bad_when") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _refs(values: list[str] | None) -> list[str]:
    cleaned = []
    for item in values or []:
        ref = str(item)
        if not _REF.fullmatch(ref):
            raise PrepError("bad_ref")
        cleaned.append(ref)
    return cleaned


def _sim_ref(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not _ULID.fullmatch(str(value)):
        raise PrepError("bad_simulation_ref")
    return str(value)


class PrepStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        memory: Any = None,
        *,
        llm: Callable[..., dict[str, Any]] | None = None,
        classify: Callable[..., str] | None = None,
    ) -> None:
        self.conn = conn
        self.memory = memory
        self.llm = llm or llm_call
        self.classify = classify or _default_classify

    def add_type(self, ns: str, event_type: str) -> dict[str, Any]:
        if not _TYPE.fullmatch(event_type or "") or event_type in BUILTIN_TYPES:
            raise PrepError("bad_event_type")
        with self.conn.transaction():
            _assume(self.conn, ns)
            existing = self.conn.execute(
                "SELECT id FROM lar.prep_types WHERE ns = %s AND event_type = %s",
                (ns, event_type),
            ).fetchone()
            if existing:
                return {"id": existing[0], "event_type": event_type, "created": False}
            type_id = _ulid()
            self.conn.execute(
                "INSERT INTO lar.prep_types (id, ns, event_type) VALUES (%s, %s, %s)",
                (type_id, ns, event_type),
            )
            return {"id": type_id, "event_type": event_type, "created": True}

    def detect(
        self,
        ns: str,
        title: str,
        description: str = "",
        *,
        when: str | None = None,
        companions: list[str] | None = None,
        owner_ask: bool = False,
        event_type: str | None = None,
        simulation_ref: str | None = None,
        action: str | None = None,
        speaks_as: str | None = None,
        audience: str | None = None,
    ) -> dict[str, Any]:
        refuse_presence(action, speaks_as, audience)
        heading = " ".join(str(title or "").split())
        detail = " ".join(str(description or "").split())
        if not heading:
            raise PrepError("bad_title")
        moment = _when(when)
        people = _refs(companions)
        sim = _sim_ref(simulation_ref)
        with self.conn.transaction():
            _assume(self.conn, ns)
            owner_types = self._types(ns)
            matched = detect_event_type(
                heading,
                detail,
                owner_types,
                owner_ask=owner_ask,
                requested=event_type,
            )
            if matched is None:
                return {"matched": False, "card": None, "drafted": False}
            proposal_id = _ulid()
            event_ref = _ulid()
            card = {
                "type": "prep_proposal",
                "prompt": "Prepare for this?",
                "event_type": matched,
                "drafted": False,
                "actions": [
                    {"id": "prepare", "label": "Prepare for this?"},
                    {"id": "dismiss", "label": "Dismiss"},
                ],
            }
            self.conn.execute(
                """
                INSERT INTO lar.prep_proposals (
                  id, ns, event_type, event_ref, title, description, when_at, with_refs,
                  simulation_ref, status, card
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, 'proposed', %s::jsonb
                )
                """,
                (
                    proposal_id,
                    ns,
                    matched,
                    event_ref,
                    heading,
                    detail,
                    moment,
                    json.dumps(people),
                    sim,
                    json.dumps(card),
                ),
            )
            return {
                "matched": True,
                "proposal_id": proposal_id,
                "event_type": matched,
                "drafted": False,
                "card": card,
                "dossier_id": None,
            }

    def decide_proposal(
        self,
        ns: str,
        proposal_id: str,
        decision: str,
        *,
        iss: str,
        act: Any,
        speaks_as: str | None = None,
        audience: str | None = None,
        action: str | None = None,
        route_hint: str | None = None,
        known: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._edge(iss, act)
        refuse_presence(action, speaks_as, audience)
        if decision not in {"accept", "decline"}:
            raise PrepError("bad_decision")
        if not _ULID.fullmatch(proposal_id or ""):
            raise PrepError("not_found", 404)
        if route_hint is not None and not _ROUTE.fullmatch(route_hint):
            raise PrepError("bad_route")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._proposal(ns, proposal_id, lock=True)
            if row is None:
                raise PrepError("not_found", 404)
            if row["status"] == "drafted":
                existing = self._dossier_by_proposal(ns, proposal_id)
                if existing is None:
                    raise PrepError("not_found", 404)
                return _dossier_public(existing)
            if row["status"] == "declined":
                return {"proposal_id": proposal_id, "status": "declined", "drafted": False, "dossier_id": None}
            if decision == "decline":
                self.conn.execute(
                    "UPDATE lar.prep_proposals SET status = 'declined' WHERE ns = %s AND id = %s",
                    (ns, proposal_id),
                )
                return {"proposal_id": proposal_id, "status": "declined", "drafted": False, "dossier_id": None}
            texts = [row["title"], row["description"]]
            planned = plan_prep_route(row["event_type"], texts, route_hint, self.classify)
            route = invoke_prep(ns, planned, self.llm, texts)
            dossier_id = _ulid()
            path = folder_ref(ns, dossier_id)
            claims = _claims(known)
            questions = _QUESTIONS.get(row["event_type"]) or [
                {"q": "What do you need before this conversation?", "suggested_answer_points": ["the goal", "the limit"]},
            ]
            self.conn.execute(
                """
                INSERT INTO lar.prep_dossiers (
                  id, ns, proposal_id, event_type, event_ref, when_at, with_refs,
                  known, unknown, likely_questions, positions, risks, simulation_ref,
                  debrief_prompt, class, status, route, folder_ref
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s::jsonb,
                  %s::jsonb, %s::jsonb, %s::jsonb, '[]'::jsonb, %s::jsonb, %s,
                  %s::jsonb, %s, 'draft', %s, %s
                )
                """,
                (
                    dossier_id,
                    ns,
                    proposal_id,
                    row["event_type"],
                    row["event_ref"],
                    row["when_at"],
                    json.dumps(row["with_refs"]),
                    json.dumps(claims),
                    json.dumps([{"question": "What is still missing?", "how_to_learn": "ask directly"}]),
                    json.dumps(questions),
                    json.dumps(["the terms can move under time pressure"]),
                    row["simulation_ref"],
                    json.dumps(list(DEBRIEF_PROMPTS)),
                    planned["class"],
                    route,
                    path,
                ),
            )
            self.conn.execute(
                "UPDATE lar.prep_proposals SET status = 'drafted' WHERE ns = %s AND id = %s",
                (ns, proposal_id),
            )
            stored = self._dossier(ns, dossier_id)
            if stored is None:
                raise PrepError("not_recorded", 500)
            self._emit("lar.prep.dossier_drafted", ns, stored, texts)
            return _dossier_public(stored)

    def confirm_dossier(self, ns: str, dossier_id: str, decision: str, *, iss: str, act: Any) -> dict[str, Any]:
        self._edge(iss, act)
        if decision != "confirm":
            raise PrepError("bad_decision")
        if not _ULID.fullmatch(dossier_id or ""):
            raise PrepError("not_found", 404)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._dossier(ns, dossier_id, lock=True)
            if row is None:
                raise PrepError("not_found", 404)
            if row["status"] == "confirmed":
                return _dossier_public(row)
            self.conn.execute(
                "UPDATE lar.prep_dossiers SET status = 'confirmed' WHERE ns = %s AND id = %s AND status = 'draft'",
                (ns, dossier_id),
            )
            stored = self._dossier(ns, dossier_id)
            if stored is None or stored["status"] != "confirmed":
                raise PrepError("not_confirmed", 409)
            self._emit("lar.prep.dossier_confirmed", ns, stored, _dossier_secrets(stored))
            return _dossier_public(stored)

    def debrief(
        self,
        ns: str,
        dossier_id: str,
        answers: list[dict[str, Any]],
        *,
        iss: str,
        act: Any,
        speaks_as: str | None = None,
        audience: str | None = None,
        action: str | None = None,
    ) -> dict[str, Any]:
        """Owner-initiated. Answers become proposed memory, never active memory."""
        self._edge(iss, act)
        refuse_presence(action, speaks_as, audience)
        if not _ULID.fullmatch(dossier_id or ""):
            raise PrepError("not_found", 404)
        cleaned = _answers(answers)
        if not cleaned:
            raise PrepError("empty_debrief")
        if self.memory is None:
            raise PrepError("memory_unavailable", 503)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._dossier(ns, dossier_id)
            if row is None:
                raise PrepError("not_found", 404)
            memory_ids = []
            for item in cleaned:
                proposed = self.memory.propose(
                    ns,
                    {
                        "kind": "fact",
                        "authority": "owner_stated",
                        "statement": item["answer"],
                        "structured": {"dossier_id": dossier_id, "prompt": item["prompt"]},
                        "subject_refs": [f"prep:{dossier_id}"],
                        "sensitivity": row["class"],
                        "privacy_class": "local_only",
                        "confidence": 0.7,
                        "source": {"type": "owner"},
                        "supersession_reason": "corrected",
                    },
                )
                if proposed.get("status") != "proposed":
                    raise PrepError("memory_not_proposed", 500)
                memory_ids.append(str(proposed["id"]))
            debrief_id = _ulid()
            self.conn.execute(
                """
                INSERT INTO lar.prep_debriefs (id, ns, dossier_id, answers, memory_ids)
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
                """,
                (debrief_id, ns, dossier_id, json.dumps(cleaned), json.dumps(memory_ids)),
            )
            secrets = [item["answer"] for item in cleaned] + _dossier_secrets(row)
            self._emit(
                "lar.prep.debrief_recorded",
                ns,
                row,
                secrets,
                extra={"debrief_id": debrief_id, "memory_count": len(memory_ids), "memory_status": "proposed"},
            )
            return {
                "debrief_id": debrief_id,
                "dossier_id": dossier_id,
                "memory_ids": memory_ids,
                "memory_status": "proposed",
                "answers": cleaned,
            }

    def get(self, ns: str, dossier_id: str) -> dict[str, Any]:
        if not _ULID.fullmatch(dossier_id or ""):
            raise PrepError("not_found", 404)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._dossier(ns, dossier_id)
            if row is None:
                raise PrepError("not_found", 404)
            return _dossier_public(row)

    def _types(self, ns: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT event_type FROM lar.prep_types WHERE ns = %s ORDER BY event_type",
            (ns,),
        ).fetchall()
        return [row[0] for row in rows]

    def _proposal(self, ns: str, proposal_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        sql = """
            SELECT id, event_type, event_ref, title, description, when_at, with_refs,
                   simulation_ref, status
            FROM lar.prep_proposals
            WHERE ns = %s AND id = %s
        """
        if lock:
            sql += " FOR UPDATE"
        row = self.conn.execute(sql, (ns, proposal_id)).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "event_type": row[1],
            "event_ref": row[2],
            "title": row[3],
            "description": row[4],
            "when_at": row[5],
            "with_refs": _obj(row[6]) or [],
            "simulation_ref": row[7],
            "status": row[8],
        }

    def _dossier(self, ns: str, dossier_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        sql = """
            SELECT id, proposal_id, event_type, event_ref, when_at, with_refs, known, unknown,
                   likely_questions, positions, risks, simulation_ref, debrief_prompt, class,
                   status, route, folder_ref
            FROM lar.prep_dossiers
            WHERE ns = %s AND id = %s
        """
        if lock:
            sql += " FOR UPDATE"
        row = self.conn.execute(sql, (ns, dossier_id)).fetchone()
        return None if row is None else _dossier_row(row)

    def _dossier_by_proposal(self, ns: str, proposal_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, proposal_id, event_type, event_ref, when_at, with_refs, known, unknown,
                   likely_questions, positions, risks, simulation_ref, debrief_prompt, class,
                   status, route, folder_ref
            FROM lar.prep_dossiers
            WHERE ns = %s AND proposal_id = %s
            """,
            (ns, proposal_id),
        ).fetchone()
        return None if row is None else _dossier_row(row)

    def _edge(self, iss: str, act: Any) -> None:
        if iss != "edge" or act is not None:
            raise PrepError("CONFIRM_NEEDS_EDGE", 403)

    def _emit(
        self,
        event_type: str,
        ns: str,
        row: dict[str, Any],
        secrets: list[str],
        extra: dict[str, Any] | None = None,
    ) -> None:
        if event_type not in EVENT_TYPES:
            raise PrepError("bad_event", 500)
        data: dict[str, Any] = {
            "dossier_id": row["id"],
            "event_type": row["event_type"] if _TYPE.fullmatch(row["event_type"]) else "owner_defined",
            "status": "proposed" if event_type.endswith("debrief_recorded") else row["status"],
            "class": row["class"],
            "route": row["route"] if _ROUTE.fullmatch(str(row["route"])) else LOCAL,
        }
        if row.get("simulation_ref") and _ULID.fullmatch(str(row["simulation_ref"])):
            data["simulation_ref"] = row["simulation_ref"]
        for key, value in (extra or {}).items():
            data[key] = value
        self._refuse(data, secrets)
        suffix = event_type.rsplit(".", 1)[-1]
        key = extra.get("debrief_id") if extra and extra.get("debrief_id") else row["id"]
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/prep",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": row["class"], "content_trust": "trusted"},
            data=data,
            subject=row["id"],
            idempotency_key=f"{key}.{suffix}",
        )
        publish(envelope, conn=self.conn)

    def _refuse(self, payload: dict[str, Any], secrets: list[str]) -> None:
        allowed = BUILTIN_TYPES | CLASSES | {"draft", "confirmed", "proposed", "owner_defined", LOCAL}
        for value in payload.values():
            if isinstance(value, bool):
                raise PrepError("event_has_content", 500)
            if isinstance(value, int) and not isinstance(value, bool):
                continue
            if isinstance(value, str) and (value in allowed or _ULID.fullmatch(value) or _TYPE.fullmatch(value) or _ROUTE.fullmatch(value)):
                continue
            raise PrepError("event_has_content", 500)
        blob = json.dumps(payload, sort_keys=True)
        for secret in secrets:
            if secret and len(secret) >= 4 and secret in blob:
                raise PrepError("event_has_content", 500)


def _claims(known: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    cleaned = []
    for item in known or []:
        if not isinstance(item, dict):
            raise PrepError("bad_claim")
        claim = " ".join(str(item.get("claim") or "").split())
        source = str(item.get("source") or "")
        if not claim or not _REF.fullmatch(source):
            raise PrepError("bad_claim")
        try:
            confidence = float(item.get("confidence", 0.5))
        except (TypeError, ValueError) as exc:
            raise PrepError("bad_claim") from exc
        if not 0 <= confidence <= 1:
            raise PrepError("bad_claim")
        cleaned.append({"claim": claim[:400], "source": source, "confidence": confidence})
    return cleaned


def _answers(answers: list[dict[str, Any]]) -> list[dict[str, str]]:
    cleaned = []
    for item in answers:
        if not isinstance(item, dict):
            raise PrepError("bad_answer")
        prompt = " ".join(str(item.get("prompt") or "").split())
        answer = " ".join(str(item.get("answer") or "").split())
        if not prompt or not answer:
            continue
        if len(answer) > 1000:
            raise PrepError("bad_answer")
        cleaned.append({"prompt": prompt[:200], "answer": answer})
    return cleaned


def _dossier_row(row: tuple) -> dict[str, Any]:
    when = row[4]
    return {
        "id": row[0],
        "proposal_id": row[1],
        "event_type": row[2],
        "event_ref": row[3],
        "when_at": when,
        "with_refs": _obj(row[5]) or [],
        "known": _obj(row[6]) or [],
        "unknown": _obj(row[7]) or [],
        "likely_questions": _obj(row[8]) or [],
        "positions": _obj(row[9]) or [],
        "risks": _obj(row[10]) or [],
        "simulation_ref": row[11],
        "debrief_prompt": _obj(row[12]) or [],
        "class": row[13],
        "status": row[14],
        "route": row[15],
        "folder_ref": row[16],
    }


def _dossier_secrets(row: dict[str, Any]) -> list[str]:
    secrets = []
    for claim in row.get("known") or []:
        if isinstance(claim, dict) and claim.get("claim"):
            secrets.append(str(claim["claim"]))
    return secrets


def _stamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dossier_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "dossier_id": row["id"],
        "proposal_id": row["proposal_id"],
        "event": {
            "type": row["event_type"],
            "when": _stamp(row["when_at"]),
            "with": row["with_refs"],
        },
        "known": row["known"],
        "unknown": row["unknown"],
        "likely_questions": row["likely_questions"],
        "positions": row["positions"],
        "risks": row["risks"],
        "simulation_ref": row["simulation_ref"],
        "debrief_prompt": row["debrief_prompt"],
        "class": row["class"],
        "status": row["status"],
        "route": row["route"],
        "folder_ref": row["folder_ref"],
        "drafted": True,
        "applied": False,
    }


def _default_classify(spans: list[dict[str, Any]], destination: str) -> str:
    from classify import check

    return check(spans, destination)
