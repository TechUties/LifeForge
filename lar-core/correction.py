"""Real-time correction learning (item 61).

A correction is detected by pattern, then tagged with a local span. The new
value is applied to the conversation working context immediately. Pure
conversation is not held. A send or a memory commit that depends on the
value stays a proposal until a one-word confirmation.

Confirmation is a direct edge token with no act. It writes memory through
the existing supersede API: version n+1, authority owner_stated, source
type chat. The previous row becomes superseded. Nothing is deleted. A
revert writes another version. Old and new strings stay on the correction
row. Events and Redis never receive them.

Repeated corrections of one kind become a lesson candidate. That record
stays proposed until the existing S4.3 edge confirm. Personas, voice, and
lessons are not activated here.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish
from llm import call as llm_call
from memory import MemoryStoreError, Store
from persona import CONSISTENT, LESSON_TOOL

TARGET_KINDS = ("fact", "preference", "person", "instruction")
FIELDS = ("date", "name", "action", "value")
ACTIONS = ("send", "memory_commit")
EVENT_TYPES = (
    "lar.memory.correction.applied",
    "lar.memory.correction.confirmed",
    "lar.memory.correction.reverted",
)
EVENT_KEYS = (
    "correction_id",
    "ns",
    "turn_id",
    "target_kind",
    "record_id",
    "memory_record_id",
    "superseded_record_id",
)
GATED_MEMORY_KINDS = frozenset({"person", "standing_decision", "voice"})
_YES = frozenset({"yes", "yeah", "yep", "y", "ok", "okay", "correct", "right"})
_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_WEEKDAY = re.compile(
    r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE,
)
_ORDINAL = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\b", re.IGNORECASE)
_PREFER = re.compile(r"\b(prefer|rather|like|want)\b", re.IGNORECASE)
_NAME = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?$")
_NO_ITS = re.compile(
    r"^\s*no[,.]?\s+it(?:'s| is)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_RENAME = re.compile(
    r"^\s*not\s+([^,]+?)\s*,\s*(.+?)\s*$",
    re.IGNORECASE,
)
_DONT = re.compile(
    r"^\s*(do not|don't|dont)\s+(.+?)\s*$",
    re.IGNORECASE,
)
_COLUMNS = (
    "id",
    "ns",
    "turn_id",
    "conversation_id",
    "target_kind",
    "target_field",
    "target_record_id",
    "old_value",
    "new_value",
    "span_start",
    "span_end",
    "confirmed",
    "status",
    "memory_record_id",
    "memory_lineage_id",
    "superseded_record_id",
    "prior_statement",
    "prompt",
    "created_at",
)


class CorrectionError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class Detection:
    def __init__(
        self,
        *,
        old: str | None,
        new: str,
        kind: str,
        field: str,
        start: int,
        end: int,
        pattern: str,
    ) -> None:
        self.old = old
        self.new = new
        self.kind = kind
        self.field = field
        self.start = start
        self.end = end
        self.pattern = pattern


def one_word_yes(word: str) -> bool:
    """A confirmation is one word. A sentence is not a confirmation."""
    token = word.strip()
    if not token or any(ch.isspace() for ch in token):
        return False
    token = token.rstrip(".!?").casefold()
    return token in _YES


def confirmation_prompt(new_value: str) -> str:
    shown = " ".join(new_value.split()).rstrip(".!?")
    if shown:
        shown = shown[0].upper() + shown[1:]
    return f"{shown}, right?"


def tag_span(
    new: str,
    *,
    old: str | None,
    pattern: str,
    start: int,
    end: int,
) -> dict[str, Any]:
    """Deterministic span tag. No model, no network."""
    if pattern == "dont":
        kind, field = "instruction", "action"
    elif pattern == "rename" or (old and _NAME.match(old) and new and _NAME.match(new)):
        kind, field = "person", "name"
    elif _WEEKDAY.search(new) or _ORDINAL.search(new):
        kind, field = "fact", "date"
    elif _PREFER.search(new):
        kind, field = "preference", "value"
    else:
        kind, field = "fact", "value"
    if kind not in TARGET_KINDS or field not in FIELDS:
        raise CorrectionError("bad_span")
    return {"kind": kind, "field": field, "start": start, "end": end}


def detect(
    text: str,
    *,
    ns: str = "",
    llm: Callable[..., dict[str, Any]] | None = None,
    use_model: bool = False,
) -> Detection | None:
    """Pattern first. A model call is optional and never supplies the value.

    Fixtures leave use_model false. When a caller asks for a model, the call
    goes through llm.call (or the injected callable) and must stay on
    lar-local. The returned text is ignored.
    """
    found = _from_pattern(text)
    if found is None:
        return None
    if use_model:
        _local_model(ns, llm)
    return found


def working_overrides(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Context assembler. Reverted corrections drop out. Text stays off the bus."""
    overrides: list[dict[str, Any]] = []
    for row in rows:
        if row["status"] == "reverted":
            continue
        item: dict[str, Any] = {
            "correction_id": row["id"],
            "kind": row["target_kind"],
            "field": row["target_field"],
            "value": row["new_value"],
            "confirmed": bool(row["confirmed"]),
        }
        if row.get("target_record_id"):
            item["record_id"] = row["target_record_id"]
        overrides.append(item)
    return overrides


def corrected_statement(current: str | None, old: str | None, new: str) -> str:
    if not current:
        return new
    if old:
        folded = current.casefold()
        needle = old.casefold()
        index = folded.find(needle)
        if index >= 0:
            return current[:index] + new + current[index + len(old):]
    return new


def _local_model(ns: str, llm: Callable[..., dict[str, Any]] | None) -> None:
    if not ns:
        raise CorrectionError("namespace_required", 401)
    caller = llm or llm_call
    result = caller(
        ns,
        "s13.correction",
        "lar-local",
        [{"role": "user", "content": "span"}],
        [{"class": "personal"}],
    )
    route = result.get("route")
    if route not in {None, "lar-local"}:
        raise CorrectionError("correction_route_forbidden", 403)
    _ = result.get("text")


def _clean_piece(raw: str) -> str:
    return raw.strip().rstrip(".!?").strip()


def _group_span(match: re.Match[str], group: int) -> tuple[str, int, int]:
    raw = match.group(group)
    value = _clean_piece(raw)
    start = match.start(group) + (len(raw) - len(raw.lstrip()))
    return value, start, start + len(value)


def _from_pattern(text: str) -> Detection | None:
    if not text or not text.strip():
        return None
    rename = _RENAME.match(text)
    if rename is not None:
        old, old_start, _old_end = _group_span(rename, 1)
        new, start, end = _group_span(rename, 2)
        if old and new:
            return _detection("rename", old, new, start, end)
    named = _NO_ITS.match(text)
    if named is not None:
        new, start, end = _group_span(named, 1)
        if new:
            return _detection("no_its", None, new, start, end)
    denied = _DONT.match(text)
    if denied is not None:
        phrase = _clean_piece(denied.group(0))
        if phrase:
            start = text.find(phrase)
            if start < 0:
                start = denied.start()
            return _detection("dont", None, phrase, start, start + len(phrase))
    return None


def _detection(pattern: str, old: str | None, new: str, start: int, end: int) -> Detection:
    if len(new) > 500 or (old and len(old) > 500):
        raise CorrectionError("bad_correction")
    tagged = tag_span(new, old=old, pattern=pattern, start=start, end=end)
    return Detection(
        old=old,
        new=new,
        kind=tagged["kind"],
        field=tagged["field"],
        start=int(tagged["start"]),
        end=int(tagged["end"]),
        pattern=pattern,
    )


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise CorrectionError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _check_token(value: str, code: str) -> str:
    if not value or not _TOKEN.fullmatch(value):
        raise CorrectionError(code)
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class CorrectionStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        memory: Store,
        *,
        clock: Callable[[], datetime] | None = None,
        llm: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.conn = conn
        self.memory = memory
        self.clock = clock or _now
        self.llm = llm

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def observe(
        self,
        ns: str,
        turn_id: str,
        conversation_id: str,
        text: str,
        *,
        record_id: str | None = None,
        field: str | None = None,
    ) -> dict[str, Any]:
        """Detect, store the row, and apply overrides. Does not write memory."""
        _check_token(turn_id, "bad_turn")
        _check_token(conversation_id, "bad_conversation")
        if record_id:
            _check_token(record_id, "bad_record")
        if field is not None and field not in FIELDS:
            raise CorrectionError("bad_field")
        detected = detect(text, ns=ns, llm=self.llm, use_model=False)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = None
            if detected is not None:
                row = self._by_turn(ns, turn_id)
                if row is None:
                    row = self._insert(ns, turn_id, conversation_id, detected, record_id, field)
                    self._emit("applied", row, record_id=row.get("target_record_id"))
            context = self.context(ns, conversation_id, own_transaction=False)
        if row is None and detected is not None:
            row = self._by_turn_read(ns, turn_id)
        body = dict(context)
        body["detected"] = detected is not None
        body["held"] = False
        if row is not None:
            body["correction_id"] = row["id"]
            body["confirmed"] = bool(row["confirmed"])
            body["prompt"] = row["prompt"]
            body["target"] = {
                "kind": row["target_kind"],
                "field": row["target_field"],
                "record_id": row.get("target_record_id"),
            }
        else:
            body["correction_id"] = None
            body["confirmed"] = False
            body["prompt"] = None
            body["target"] = None
        return body

    def context(self, ns: str, conversation_id: str, *, own_transaction: bool = True) -> dict[str, Any]:
        _check_token(conversation_id, "bad_conversation")

        def load() -> dict[str, Any]:
            rows = self._conversation(ns, conversation_id)
            return {
                "conversation_id": conversation_id,
                "overrides": working_overrides(rows),
                "held": False,
            }

        if not own_transaction:
            return load()
        with self.conn.transaction():
            _assume(self.conn, ns)
            return load()

    def request_action(self, ns: str, correction_id: str, action: str) -> dict[str, Any]:
        """Dependent send or memory commit. Unconfirmed actions are not run."""
        _check_token(correction_id, "bad_correction")
        if action not in ACTIONS:
            raise CorrectionError("bad_action")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._by_id(ns, correction_id)
            if row is None:
                raise CorrectionError("not_found", 404)
            if row["status"] != "confirmed" or not row["confirmed"]:
                proposal_id = self._pending_action(ns, correction_id, action)
                if proposal_id is None:
                    proposal_id = self._proposal(ns, correction_id, action)
                return {
                    "correction_id": correction_id,
                    "action": action,
                    "proposal": True,
                    "ran": False,
                    "gate": "confirm",
                    "proposal_id": proposal_id,
                    "prompt": row["prompt"],
                }
        return {
            "correction_id": correction_id,
            "action": action,
            "proposal": False,
            "ran": True,
            "gate": None,
            "memory_record_id": row["memory_record_id"],
            "memory_lineage_id": row["memory_lineage_id"],
        }

    def confirm(self, ns: str, correction_id: str, word: str, *, iss: str, act: Any) -> dict[str, Any]:
        self._require_edge(iss, act)
        _check_token(correction_id, "bad_correction")
        if not one_word_yes(word):
            raise CorrectionError("confirm_needs_one_word", 400)
        lesson = None
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._lock(ns, correction_id)
            if row is None:
                raise CorrectionError("not_found", 404)
            if row["status"] != "applied" or row["confirmed"]:
                raise CorrectionError("correction_closed", 409)
            view, prior = self._persist(ns, row)
            self.conn.execute(
                """
                UPDATE lar.corrections
                SET confirmed = true,
                    status = 'confirmed',
                    memory_record_id = %s,
                    memory_lineage_id = %s,
                    superseded_record_id = %s,
                    prior_statement = %s
                WHERE id = %s AND ns = %s
                """,
                (
                    view["id"],
                    view["lineage_id"],
                    view.get("supersedes"),
                    prior,
                    correction_id,
                    ns,
                ),
            )
            stored = self._by_id(ns, correction_id)
            if stored is None:
                raise CorrectionError("not_found", 404)
            self._emit(
                "confirmed",
                stored,
                record_id=stored.get("target_record_id") or view.get("supersedes"),
                memory_record_id=view["id"],
                superseded_record_id=view.get("supersedes"),
            )
            lesson = self._maybe_lesson(ns, stored["target_kind"])
            context = self.context(ns, stored["conversation_id"], own_transaction=False)
        return {
            "correction_id": correction_id,
            "confirmed": True,
            "status": "confirmed",
            "memory_record_id": view["id"],
            "memory_lineage_id": view["lineage_id"],
            "superseded_record_id": view.get("supersedes"),
            "version": view["version"],
            "memory_status": view["status"],
            "authority": view["authority"],
            "overrides": context["overrides"],
            "held": False,
            "lesson": lesson,
        }

    def revert(self, ns: str, correction_id: str, *, iss: str, act: Any) -> dict[str, Any]:
        """Another version through supersession. The correction row stays."""
        self._require_edge(iss, act)
        _check_token(correction_id, "bad_correction")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._lock(ns, correction_id)
            if row is None:
                raise CorrectionError("not_found", 404)
            if row["status"] == "reverted":
                raise CorrectionError("correction_closed", 409)
            if row["status"] != "confirmed" or not row["memory_lineage_id"]:
                raise CorrectionError("not_confirmed", 409)
            restore = row.get("prior_statement") or row.get("old_value")
            if not restore:
                current = self._lineage_active(ns, row["memory_lineage_id"])
                restore = current["statement"] if current else row["new_value"]
            kind = self._memory_kind(row["target_kind"], self._lineage_active(ns, row["memory_lineage_id"]))
            view = self.memory.supersede(
                ns,
                row["memory_lineage_id"],
                restore,
                "corrected",
                "owner_stated",
                kind=kind,
                fields=self._memory_fields(row, kind),
            )
            self.conn.execute(
                """
                UPDATE lar.corrections
                SET status = 'reverted',
                    confirmed = false,
                    memory_record_id = %s
                WHERE id = %s AND ns = %s
                """,
                (view["id"], correction_id, ns),
            )
            stored = self._by_id(ns, correction_id)
            if stored is None:
                raise CorrectionError("not_found", 404)
            self._emit(
                "reverted",
                stored,
                record_id=stored.get("target_record_id"),
                memory_record_id=view["id"],
                superseded_record_id=view.get("supersedes"),
            )
            context = self.context(ns, stored["conversation_id"], own_transaction=False)
        return {
            "correction_id": correction_id,
            "status": "reverted",
            "deleted": False,
            "memory_record_id": view["id"],
            "memory_lineage_id": view["lineage_id"],
            "version": view["version"],
            "memory_status": view["status"],
            "overrides": context["overrides"],
        }

    def _persist(self, ns: str, row: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        existing = self._existing_memory(ns, row)
        if existing and existing["kind"] in GATED_MEMORY_KINDS:
            proposed = self.memory.propose(ns, self._proposed_fields(row, existing))
            return proposed, existing["statement"]
        kind = self._memory_kind(row["target_kind"], existing)
        fields = self._memory_fields(row, kind)
        if existing:
            statement = corrected_statement(existing["statement"], row.get("old_value"), row["new_value"])
            view = self.memory.supersede(
                ns,
                existing["lineage_id"],
                statement,
                "corrected",
                "owner_stated",
                kind=kind,
                fields=fields,
            )
            return view, existing["statement"]
        proposed = self.memory.propose(ns, {**fields, "statement": row["new_value"]})
        view = self.memory.supersede(
            ns,
            proposed["lineage_id"],
            row["new_value"],
            "corrected",
            "owner_stated",
            kind=kind,
            fields=fields,
        )
        return view, None

    def _proposed_fields(self, row: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
        """A persona, voice, or standing decision stays proposed."""
        statement = corrected_statement(existing["statement"], row.get("old_value"), row["new_value"])
        return {
            "lineage_id": existing["lineage_id"],
            "statement": statement,
            "kind": existing["kind"],
            "authority": "owner_stated",
            "source": {"type": "chat"},
            "privacy_class": existing.get("privacy_class") or "local_only",
            "sensitivity": existing.get("sensitivity") or "personal",
            "content_trust": "trusted",
            "supersession_reason": "corrected",
            "subject_refs": list(existing.get("subject_refs") or []) + [f"correction:{row['id']}"],
            "structured": {"field": row["target_field"], "target_kind": row["target_kind"]},
        }

    def _memory_kind(self, target_kind: str, existing: dict[str, Any] | None) -> str:
        if existing and existing["kind"] in {"fact", "preference"}:
            return existing["kind"]
        if target_kind in {"preference", "instruction"}:
            return "preference"
        return "fact"

    def _memory_fields(self, row: dict[str, Any], kind: str) -> dict[str, Any]:
        return {
            "kind": kind,
            "authority": "owner_stated",
            "source": {"type": "chat"},
            "privacy_class": "local_only",
            "sensitivity": "personal",
            "content_trust": "trusted",
            "supersession_reason": "corrected",
            "subject_refs": [f"correction:{row['id']}"],
            "structured": {"field": row["target_field"], "target_kind": row["target_kind"]},
        }

    def _existing_memory(self, ns: str, row: dict[str, Any]) -> dict[str, Any] | None:
        if row.get("target_record_id"):
            found = self._by_ref(ns, row["target_record_id"])
            if found is None:
                raise CorrectionError("not_found", 404)
            return found
        old = row.get("old_value")
        if not old:
            return None
        kinds = ["fact", "preference"]
        if row["target_kind"] == "person":
            kinds = ["person", "fact"]
        needle = old.casefold()
        for kind in kinds:
            for item in self.memory.list_records(ns, kind=kind, status="active"):
                if needle in str(item.get("statement") or "").casefold():
                    return item
        return None

    def _by_ref(self, ns: str, record_id: str) -> dict[str, Any] | None:
        versions = self._history(ns, record_id)
        if not versions:
            for item in self.memory.list_records(ns):
                if item["id"] == record_id:
                    versions = self._history(ns, item["lineage_id"])
                    break
        if not versions:
            return None
        for item in reversed(versions):
            if item["status"] == "active":
                return item
        return versions[-1]

    def _lineage_active(self, ns: str, lineage_id: str) -> dict[str, Any] | None:
        versions = self._history(ns, lineage_id)
        for item in reversed(versions):
            if item["status"] == "active":
                return item
        return versions[-1] if versions else None

    def _history(self, ns: str, lineage_id: str) -> list[dict[str, Any]]:
        try:
            return self.memory.history(ns, lineage_id)
        except MemoryStoreError as exc:
            if exc.code != "not_found":
                raise CorrectionError(exc.code, exc.status) from exc
            return []

    def _maybe_lesson(self, ns: str, target_kind: str) -> dict[str, Any] | None:
        if target_kind not in TARGET_KINDS:
            return None
        count = self.conn.execute(
            """
            SELECT count(*) FROM lar.corrections
            WHERE ns = %s AND target_kind = %s AND status = 'confirmed'
            """,
            (ns, target_kind),
        ).fetchone()
        if count is None or int(count[0]) < CONSISTENT:
            return None
        ref = f"lesson:correction:{target_kind}"
        prior = self.memory.list_records(ns, subject_ref=ref)
        if prior:
            latest = prior[-1]
            return {
                "proposal": True,
                "status": latest["status"],
                "record_id": latest["id"],
                "lineage_id": latest["lineage_id"],
                "proposal_id": self._pending_lesson(ns, latest["lineage_id"]),
            }
        view = self.memory.propose(
            ns,
            {
                "statement": f"Repeated {target_kind} corrections follow the owner's corrected value",
                "kind": "preference",
                "authority": "inferred",
                "source": {"type": "chat"},
                "privacy_class": "local_only",
                "sensitivity": "personal",
                "content_trust": "trusted",
                "subject_refs": [ref],
                "structured": {"lesson": True, "target_kind": target_kind},
            },
        )
        proposal_id = self._proposal_lesson(ns, view["lineage_id"], view["id"], target_kind)
        return {
            "proposal": True,
            "status": view["status"],
            "record_id": view["id"],
            "lineage_id": view["lineage_id"],
            "proposal_id": proposal_id,
        }

    def _insert(
        self,
        ns: str,
        turn_id: str,
        conversation_id: str,
        detected: Detection,
        record_id: str | None,
        field: str | None,
    ) -> dict[str, Any]:
        correction_id = str(ULID())
        kind = detected.kind
        chosen_field = field or detected.field
        prompt = confirmation_prompt(detected.new)
        self.conn.execute(
            """
            INSERT INTO lar.corrections (
              id, ns, turn_id, conversation_id, target_kind, target_field, target_record_id,
              old_value, new_value, span_start, span_end, confirmed, status, prompt
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, false, 'applied', %s
            )
            """,
            (
                correction_id,
                ns,
                turn_id,
                conversation_id,
                kind,
                chosen_field,
                record_id,
                detected.old,
                detected.new,
                detected.start,
                detected.end,
                prompt,
            ),
        )
        stored = self._by_id(ns, correction_id)
        if stored is None:
            raise CorrectionError("not_found", 404)
        return stored

    def _proposal(self, ns: str, correction_id: str, action: str) -> str:
        proposal_id = str(ULID())
        arguments = {"correction_id": correction_id, "action": action}
        payload = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        expires = self.now() + timedelta(days=7)
        self.conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, 'correction.dependent', %s::jsonb, %s, 'correction', 'owner',
              'draft', false, true, 'pending', %s
            )
            """,
            (proposal_id, ns, payload, digest, expires),
        )
        return proposal_id

    def _pending_action(self, ns: str, correction_id: str, action: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT id FROM lar.proposals
            WHERE ns = %s AND tool = 'correction.dependent' AND status = 'pending'
              AND arguments->>'correction_id' = %s
              AND arguments->>'action' = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (ns, correction_id, action),
        ).fetchone()
        return str(row[0]) if row else None

    def _proposal_lesson(self, ns: str, lineage_id: str, record_id: str, target_kind: str) -> str:
        proposal_id = str(ULID())
        arguments = {
            "lineage_id": lineage_id,
            "record_id": record_id,
            "target_kind": target_kind,
        }
        payload = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        expires = self.now() + timedelta(days=7)
        self.conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, %s, %s::jsonb, %s, %s, 'owner',
              'draft', false, true, 'pending', %s
            )
            """,
            (proposal_id, ns, LESSON_TOOL, payload, digest, LESSON_TOOL, expires),
        )
        return proposal_id

    def _pending_lesson(self, ns: str, lineage_id: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT id FROM lar.proposals
            WHERE ns = %s AND tool = %s AND status = 'pending'
              AND arguments->>'lineage_id' = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (ns, LESSON_TOOL, lineage_id),
        ).fetchone()
        return str(row[0]) if row else None

    def _emit(self, suffix: str, row: dict[str, Any], **ids: Any) -> None:
        event_type = f"lar.memory.correction.{suffix}"
        if event_type not in EVENT_TYPES:
            raise CorrectionError("bad_event", 500)
        data: dict[str, Any] = {
            "correction_id": row["id"],
            "ns": row["ns"],
            "turn_id": row["turn_id"],
            "target_kind": row["target_kind"],
        }
        for key in ("record_id", "memory_record_id", "superseded_record_id"):
            value = ids.get(key)
            if value:
                data[key] = str(value)
        if set(data) - set(EVENT_KEYS):
            raise CorrectionError("event_has_content", 500)
        if data["target_kind"] not in TARGET_KINDS:
            raise CorrectionError("event_has_content", 500)
        blob = json.dumps(data, sort_keys=True)
        for secret in (row.get("old_value"), row.get("new_value"), row.get("prior_statement"), row.get("prompt")):
            if secret and str(secret) in blob:
                raise CorrectionError("event_has_content", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/correction",
            namespace=row["ns"],
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "chat"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=row["id"],
            idempotency_key=f"{row['id']}.{suffix}",
        )
        publish(envelope, conn=self.conn)

    def _conversation(self, ns: str, conversation_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.corrections
            WHERE ns = %s AND conversation_id = %s
            ORDER BY created_at, id
            """,
            (ns, conversation_id),
        ).fetchall()
        return [self._mapping(row) for row in rows]

    def _by_turn(self, ns: str, turn_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.corrections
            WHERE ns = %s AND turn_id = %s
            """,
            (ns, turn_id),
        ).fetchone()
        return self._mapping(row) if row else None

    def _by_turn_read(self, ns: str, turn_id: str) -> dict[str, Any] | None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            return self._by_turn(ns, turn_id)

    def _by_id(self, ns: str, correction_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.corrections
            WHERE ns = %s AND id = %s
            """,
            (ns, correction_id),
        ).fetchone()
        return self._mapping(row) if row else None

    def _lock(self, ns: str, correction_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.corrections
            WHERE ns = %s AND id = %s
            FOR UPDATE
            """,
            (ns, correction_id),
        ).fetchone()
        return self._mapping(row) if row else None

    def _mapping(self, row: tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(_COLUMNS, row, strict=True))

    def _require_edge(self, iss: str, act: Any) -> None:
        if iss != "edge" or act is not None:
            raise CorrectionError("CONFIRM_NEEDS_EDGE", 403)
