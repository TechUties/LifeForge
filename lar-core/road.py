"""The road not taken (item 68).

Settled questions get re-litigated when nobody remembers why an option lost.
A journal of seriously considered alternatives, with the reason each lost and
the condition that would reopen it, lets the owner move on and come back only
when the world actually changes.

An entry exists only when the owner flags it or confirms a Lar proposal.
Nothing is inferred silently. Read and erase belong to the namespace owner
and require iss=edge. act never confirms. Erasure is a hard delete of the
row, its per-entry key, the search point, and the object versions, plus the
content-free tombstone lar.road.erased. That is the documented exception to
supersession. Journal text stays in the table and never rides on an event.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg
from ulid import ULID

import secrets as lar_secrets
from lar_bus import new_envelope, publish
from memory import MemoryIndex
from namespaces import memory_collection
from projector import _insert_body, _read_body, _upsert_card

CLASSES = frozenset({"public", "personal", "sensitive", "secret"})
SOURCES = frozenset({"memory", "calendar", "watchlist"})
FLAGGED = frozenset({"owner", "lar"})
CARD_ACTIONS = ("Dismiss", "Snooze", "Reopen")
BACKUP_NOTE = (
    "key backups expire after 7 days; erasure reaches restic backups within 7 days"
)
RECORDED_KEYS = frozenset({"entry_id", "decision_id", "status", "flagged_by", "class", "confirmed_at"})
PROPOSED_KEYS = frozenset({"proposal_id", "status", "flagged_by", "class"})
REOPEN_KEYS = frozenset({"entry_id", "card_id", "trigger_id", "status"})
ERASED_KEYS = frozenset({"entry_id", "erased_at", "by"})
_FORBIDDEN = frozenset({
    "alternative",
    "why_it_lost",
    "considered_seriously_because",
    "expr",
    "content",
    "text",
    "body",
    "sentence",
    "title",
    "summary",
})
_DECISION = re.compile(r"^d_[0-9A-HJKMNP-TV-Z]{26}$")
_ENTRY = re.compile(r"^rn_[0-9A-HJKMNP-TV-Z]{26}$")
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_WITNESS = re.compile(r"^wr_[0-9A-HJKMNP-TV-Z]{26}$")
_DISSENT = re.compile(r"^ds_[0-9A-HJKMNP-TV-Z]{26}$")
_SIM = re.compile(r"^(sim_)?[0-9A-HJKMNP-TV-Z]{26}$")
_FACT = re.compile(r"memory\.fact\('([a-z0-9_.:-]{1,128})'\)")
_DATE = re.compile(r"date\s*>=\s*'(\d{4}-\d{2}-\d{2})'")
_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?)?$")
_ENTRY_SQL = """
SELECT entry_id, ns, decision_id, key_id, content_ct, content_nonce, watch_source,
       fact_key, watch_ref, check_every, reopen_on, flagged_by, class, confirmed_at,
       witness_id, dissent_id, simulation_id, trigger_id, card_id, card_state,
       snooze_until, fired_at, successor_decision_id, reminded, pending, object_key, created_at
FROM lar.road_not_taken
"""
_ENTRY_FIELDS = (
    "entry_id", "ns", "decision_id", "key_id", "content_ct", "content_nonce", "watch_source",
    "fact_key", "watch_ref", "check_every", "reopen_on", "flagged_by", "class", "confirmed_at",
    "witness_id", "dissent_id", "simulation_id", "trigger_id", "card_id", "card_state",
    "snooze_until", "fired_at", "successor_decision_id", "reminded", "pending", "object_key",
    "created_at",
)


class RoadError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class VersionStore:
    """In-process object versions. Tests use this. Live object storage is never called."""

    def __init__(self) -> None:
        self.versions: dict[str, list[bytes]] = {}

    def put(self, key: str, body: bytes) -> int:
        bucket = self.versions.setdefault(key, [])
        bucket.append(bytes(body))
        return len(bucket)

    def delete_versions(self, key: str) -> int:
        return len(self.versions.pop(key, []))

    def list_versions(self, key: str) -> list[bytes]:
        return list(self.versions.get(key, []))


_BOUND_INDEX: MemoryIndex | None = None
_BOUND_OBJECTS: VersionStore | None = None


def bind_stores(index: MemoryIndex, objects: VersionStore) -> None:
    global _BOUND_INDEX, _BOUND_OBJECTS
    _BOUND_INDEX = index
    _BOUND_OBJECTS = objects


def _index() -> MemoryIndex:
    global _BOUND_INDEX
    if _BOUND_INDEX is None:
        _BOUND_INDEX = MemoryIndex()
    return _BOUND_INDEX


def _objects() -> VersionStore:
    global _BOUND_OBJECTS
    if _BOUND_OBJECTS is None:
        _BOUND_OBJECTS = VersionStore()
    return _BOUND_OBJECTS


def _ulid() -> str:
    return str(ULID())


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_time(text: str | None, fallback: datetime) -> datetime:
    if not text:
        return fallback
    raw = text.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(raw)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _duration(text: str) -> timedelta:
    match = _DURATION.fullmatch(text or "")
    if not match or (match.group(1) is None and match.group(2) is None):
        raise RoadError("bad_watch")
    days = int(match.group(1) or 0)
    hours = int(match.group(2) or 0)
    if days == 0 and hours == 0:
        raise RoadError("bad_watch")
    return timedelta(days=days, hours=hours)


def _vector(entry_id: str) -> list[float]:
    raw = entry_id.encode("utf-8")
    return [((raw[index % len(raw)] / 255.0) * 2) - 1 for index in range(8)]


def _links(body: dict[str, Any] | None) -> dict[str, str | None]:
    raw = body or {}
    witness = raw.get("witness")
    dissent = raw.get("dissent")
    simulation = raw.get("simulation")
    if witness is not None and not _WITNESS.fullmatch(str(witness)):
        raise RoadError("bad_link")
    if dissent is not None and not _DISSENT.fullmatch(str(dissent)):
        raise RoadError("bad_link")
    if simulation is not None and not _SIM.fullmatch(str(simulation)):
        raise RoadError("bad_link")
    return {
        "witness": None if witness is None else str(witness),
        "dissent": None if dissent is None else str(dissent),
        "simulation": None if simulation is None else str(simulation),
    }


def parse_trigger(trigger: dict[str, Any]) -> dict[str, Any]:
    if str(trigger.get("kind") or "") != "condition":
        raise RoadError("bad_watch")
    watch = trigger.get("watch") or {}
    if not isinstance(watch, dict):
        raise RoadError("bad_watch")
    source = str(watch.get("source") or "")
    check = str(watch.get("check") or "P7D")
    _duration(check)
    expr = str(trigger.get("expr") or "")
    if not expr.strip():
        raise RoadError("bad_watch")
    fact = ""
    reopen_on: date | None = None
    ref = ""
    if source == "memory":
        kind = "memory"
    elif source == "calendar":
        kind = "calendar"
    elif source.startswith("watchlist:"):
        kind = "watchlist"
        ref = source.split(":", 1)[1].strip()
    elif source == "watchlist":
        kind = "watchlist"
        ref = str(watch.get("ref") or "").strip()
    else:
        raise RoadError("bad_watch")
    found = _FACT.search(expr)
    if found:
        fact = found.group(1)
    dated = _DATE.search(expr)
    if dated:
        reopen_on = date.fromisoformat(dated.group(1))
    if trigger.get("fact"):
        fact = str(trigger["fact"])
    if trigger.get("date"):
        reopen_on = date.fromisoformat(str(trigger["date"]))
    if kind == "memory" and not fact:
        raise RoadError("bad_watch")
    if kind == "calendar" and reopen_on is None:
        raise RoadError("bad_watch")
    if kind == "watchlist" and not ref:
        raise RoadError("bad_watch")
    if kind not in SOURCES:
        raise RoadError("bad_watch")
    return {
        "watch_source": kind,
        "fact_key": fact,
        "watch_ref": ref,
        "check_every": check,
        "reopen_on": reopen_on,
        "expr": expr,
    }


def _journal(fields: dict[str, Any], parsed: dict[str, Any]) -> dict[str, str]:
    alternative = str(fields.get("alternative") or "").strip()
    why = str(fields.get("why_it_lost") or "").strip()
    because = str(fields.get("considered_seriously_because") or "").strip()
    if not alternative or not why or not because:
        raise RoadError("bad_entry")
    return {
        "alternative": alternative,
        "why_it_lost": why,
        "considered_seriously_because": because,
        "expr": parsed["expr"],
    }


def _public_links(row: dict[str, Any]) -> dict[str, str]:
    links = {}
    if row.get("witness_id"):
        links["witness"] = row["witness_id"]
    if row.get("dissent_id"):
        links["dissent"] = row["dissent_id"]
    if row.get("simulation_id"):
        links["simulation"] = row["simulation_id"]
    return links


def _sentence(journal: dict[str, str]) -> str:
    return (
        f"Six months ago you rejected {journal['alternative']} because {journal['why_it_lost']}. "
        "The trigger condition now holds."
    )


def _entry(row: tuple[Any, ...]) -> dict[str, Any]:
    mapped = dict(zip(_ENTRY_FIELDS, row, strict=True))
    pending = mapped["pending"]
    if isinstance(pending, str):
        pending = json.loads(pending)
    mapped["pending"] = list(pending or [])
    mapped["confirmed_at"] = _aware(mapped["confirmed_at"])
    mapped["snooze_until"] = _aware(mapped["snooze_until"])
    mapped["fired_at"] = _aware(mapped["fired_at"])
    mapped["created_at"] = _aware(mapped["created_at"])
    return mapped


class RoadStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        kek: bytes,
        index: MemoryIndex,
        objects: VersionStore,
        *,
        clock: Any = None,
    ) -> None:
        self.conn = conn
        self.kek = kek
        self.index = index
        self.objects = objects
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        bind_stores(index, objects)

    def now(self) -> datetime:
        moment = self.clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def flag(
        self,
        ns: str,
        fields: dict[str, Any],
        *,
        iss: str,
        sub: str,
        act: Any,
    ) -> dict[str, Any]:
        flagged = str(fields.get("flagged_by") or "")
        if flagged not in FLAGGED:
            raise RoadError("bad_entry")
        if flagged == "owner":
            self._edge_owner(ns, iss, sub, act)
        else:
            self._namespace(ns)
        parsed = parse_trigger(dict(fields.get("reopen_trigger") or {}))
        journal = _journal(fields, parsed)
        decision_id = str(fields.get("decision_id") or "")
        if not _DECISION.fullmatch(decision_id):
            raise RoadError("bad_entry")
        sensitivity = str(fields.get("class") or "personal")
        if sensitivity not in CLASSES:
            raise RoadError("bad_entry")
        links = _links(fields.get("links"))
        if flagged == "lar":
            return self._propose(ns, decision_id, sensitivity, parsed, journal, links)
        return self._record(ns, decision_id, sensitivity, "owner", parsed, journal, links, proposal_id=None)

    def read_proposal(self, ns: str, proposal_id: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if not _ULID.fullmatch(proposal_id):
            raise RoadError("not_found", 404)
        with self.conn.transaction():
            self._assume(ns)
            row = self._proposal(ns, proposal_id)
        if row is None:
            raise RoadError("not_found", 404)
        if not bytes(row["content_ct"] or b""):
            return {"proposal_id": row["proposal_id"], "decision_id": row["decision_id"], "status": row["status"]}
        journal = self._open_proposal(ns, row)
        return self._proposal_view(row, journal)

    def decide_proposal(
        self,
        ns: str,
        proposal_id: str,
        decision: str,
        *,
        iss: str,
        sub: str,
        act: Any,
    ) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if decision not in {"confirm", "decline"}:
            raise RoadError("bad_decision")
        if not _ULID.fullmatch(proposal_id):
            raise RoadError("not_found", 404)
        with self.conn.transaction():
            self._assume(ns)
            row = self._proposal(ns, proposal_id, lock=True)
            if row is None or row["status"] != "proposed":
                raise RoadError("not_found", 404)
            journal = self._open_proposal(ns, row)
            if decision == "decline":
                self._delete_key(ns, row["key_id"])
                self._drop_card_body(ns, row["card_id"])
                self._settle_card(ns, row["card_id"], "cancelled", "road.declined", [])
                self.conn.execute(
                    "DELETE FROM lar.road_proposals WHERE ns = %s AND proposal_id = %s",
                    (ns, proposal_id),
                )
                return {"proposal_id": proposal_id, "status": "declined"}
            parsed = {
                "watch_source": row["watch_source"],
                "fact_key": row["fact_key"],
                "watch_ref": row["watch_ref"],
                "check_every": row["check_every"],
                "reopen_on": row["reopen_on"],
                "expr": journal["expr"],
            }
            links = {
                "witness": row["witness_id"],
                "dissent": row["dissent_id"],
                "simulation": row["simulation_id"],
            }
            recorded = self._record(
                ns,
                row["decision_id"],
                row["class"],
                "lar",
                parsed,
                journal,
                links,
                proposal_id=proposal_id,
                nested=True,
            )
            self._delete_key(ns, row["key_id"])
            self._drop_card_body(ns, row["card_id"])
            self._settle_card(ns, row["card_id"], "settled", "road.recorded", [])
            self.conn.execute(
                """
                UPDATE lar.road_proposals
                SET status = 'recorded', content_ct = %s, content_nonce = %s
                WHERE ns = %s AND proposal_id = %s
                """,
                (b"", b"", ns, proposal_id),
            )
        return recorded

    def read_entry(self, ns: str, entry_id: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if not _ENTRY.fullmatch(entry_id):
            return self._erased_or_missing(ns, entry_id)
        with self.conn.transaction():
            self._assume(ns)
            row = self._load(ns, entry_id)
            if row is None:
                return self._erased_view(ns, entry_id)
            journal = self._open_entry(ns, row)
        return self._entry_view(row, journal)

    def erase(self, ns: str, entry_id: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if not _ENTRY.fullmatch(entry_id):
            raise RoadError("not_found", 404)
        with self.conn.transaction():
            self._assume(ns)
            row = self._load(ns, entry_id, lock=True)
            if row is None:
                tomb = self._tombstone(ns, entry_id)
                if tomb is None:
                    raise RoadError("not_found", 404)
                exports = self._exports(ns, entry_id)
                return self._confirmation(entry_id, exports, tomb)
            exports = self._exports(ns, entry_id)
            journal = self._open_entry(ns, row)
            object_key = row["object_key"]
            point_id = row["entry_id"]
            collection = memory_collection(ns)
            moment = self.now()
            if row.get("card_id"):
                self._drop_card_body(ns, row["card_id"])
                self._settle_card(ns, row["card_id"], "cancelled", "road.erased", [])
            self._delete_key(ns, row["key_id"])
            self.conn.execute(
                "DELETE FROM lar.road_not_taken WHERE ns = %s AND entry_id = %s",
                (ns, entry_id),
            )
            self._disable_trigger(ns, row["trigger_id"])
            self._rewrite_activity(ns, entry_id)
            self._shred_tombstone(row["key_id"], entry_id, moment)
            self._emit(
                "lar.road.erased",
                ns,
                {"entry_id": entry_id, "erased_at": _stamp(moment), "by": sub},
                ERASED_KEYS,
                subject=entry_id,
                idempotency_key=f"erased.{entry_id}",
                sensitivity=row["class"],
                secrets=[journal["alternative"], journal["why_it_lost"], journal["considered_seriously_because"]],
            )
        self.index.delete(collection, point_id)
        self.objects.delete_versions(object_key)
        return self._confirmation(entry_id, exports, {"erased_at": _stamp(moment), "by": sub})

    def decide_card(
        self,
        ns: str,
        entry_id: str,
        decision: str,
        *,
        iss: str,
        sub: str,
        act: Any,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if decision not in {"dismiss", "snooze", "reopen"}:
            raise RoadError("bad_decision")
        moment = _aware(now) or self.now()
        with self.conn.transaction():
            self._assume(ns)
            row = self._load(ns, entry_id, lock=True)
            if row is None or row.get("card_state") not in {"open", "snoozed"}:
                raise RoadError("not_found", 404)
            if decision == "dismiss":
                self._settle_card(ns, row["card_id"], "cancelled", "road.dismissed", [])
                self.conn.execute(
                    """
                    UPDATE lar.road_not_taken
                    SET card_state = 'dismissed', snooze_until = NULL
                    WHERE ns = %s AND entry_id = %s
                    """,
                    (ns, entry_id),
                )
                return {"entry_id": entry_id, "card_id": row["card_id"], "decision": "dismiss"}
            if decision == "snooze":
                until = moment + _duration(row["check_every"])
                self.conn.execute(
                    """
                    UPDATE lar.road_not_taken
                    SET card_state = 'snoozed', snooze_until = %s
                    WHERE ns = %s AND entry_id = %s
                    """,
                    (until, ns, entry_id),
                )
                return {
                    "entry_id": entry_id,
                    "card_id": row["card_id"],
                    "decision": "snooze",
                    "snooze_until": _stamp(until),
                }
            successor = "d_" + _ulid()
            self._settle_card(ns, row["card_id"], "settled", "road.reopened", [])
            self.conn.execute(
                """
                UPDATE lar.road_not_taken
                SET card_state = 'reopened', successor_decision_id = %s, snooze_until = NULL
                WHERE ns = %s AND entry_id = %s
                """,
                (successor, ns, entry_id),
            )
        return {
            "entry_id": entry_id,
            "decision_id": successor,
            "linked_entry_id": entry_id,
            "decision": "reopen",
        }

    def confirm_trigger(self, ns: str, trigger_id: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if not _ULID.fullmatch(trigger_id):
            raise RoadError("not_found", 404)
        from scheduler import confirm_trigger

        try:
            confirmed = confirm_trigger(self.conn, ns, trigger_id, sub)
        except PermissionError as exc:
            raise RoadError("NS_OWNER", 403) from exc
        except LookupError as exc:
            raise RoadError("not_found", 404) from exc
        return {"id": confirmed["id"], "confirmed_by": confirmed["confirmed_by"], "enabled": confirmed["enabled"]}

    def remind(self, ns: str, decision_id: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        if not _DECISION.fullmatch(decision_id):
            raise RoadError("not_found", 404)
        with self.conn.transaction():
            self._assume(ns)
            rows = self.conn.execute(
                _ENTRY_SQL + " WHERE ns = %s AND decision_id = %s ORDER BY created_at DESC FOR UPDATE",
                (ns, decision_id),
            ).fetchall()
            if not rows:
                raise RoadError("not_found", 404)
            row = _entry(rows[0])
            if row["reminded"]:
                return {"entry_id": row["entry_id"], "shown": False, "already_shown": True}
            self.conn.execute(
                "UPDATE lar.road_not_taken SET reminded = true WHERE ns = %s AND decision_id = %s",
                (ns, decision_id),
            )
            if row["fired_at"] is not None:
                return {
                    "entry_id": row["entry_id"],
                    "shown": True,
                    "trigger_fired": True,
                    "card_id": row["card_id"],
                }
            journal = self._open_entry(ns, row)
        return {
            "entry_id": row["entry_id"],
            "shown": True,
            "trigger_fired": False,
            "confirmed_at": _stamp(row["confirmed_at"]),
            "alternative": journal["alternative"],
            "why_it_lost": journal["why_it_lost"],
        }

    def observe(self, ns: str, *, iss: str, sub: str, act: Any) -> dict[str, Any]:
        self._edge_owner(ns, iss, sub, act)
        with self.conn.transaction():
            self._assume(ns)
            count = self.conn.execute("SELECT count(*) FROM lar.road_not_taken").fetchone()[0]
        return {"created": False, "inferred": False, "entries": int(count)}

    def check(
        self,
        ns: str,
        *,
        iss: str | None,
        sub: str | None,
        act: Any,
        now: datetime | None = None,
        memory_facts: list[str] | None = None,
        watchlist_ids: list[str] | None = None,
        internal: bool = False,
    ) -> dict[str, Any]:
        if not internal:
            self._edge_owner(ns, str(iss or ""), str(sub or ""), act)
        moment = _aware(now) or self.now()
        cards = self._raise_due(
            ns,
            moment,
            list(memory_facts or []),
            list(watchlist_ids or []),
        )
        return {"cards": cards}

    def _raise_due(
        self,
        ns: str,
        moment: datetime,
        memory_facts: list[str],
        watchlist_ids: list[str],
    ) -> list[dict[str, Any]]:
        raised: list[dict[str, Any]] = []
        with self.conn.transaction():
            self._assume(ns)
            rows = self.conn.execute(
                _ENTRY_SQL + " WHERE ns = %s ORDER BY created_at FOR UPDATE",
                (ns,),
            ).fetchall()
            claims = self._claim_ids(ns)
            for raw in rows:
                row = _entry(raw)
                if not self._trigger_live(ns, row["trigger_id"]):
                    continue
                pending = list(row["pending"])
                if row["watch_source"] == "memory":
                    for fact in memory_facts:
                        if fact not in pending:
                            pending.append(fact)
                    if pending != list(row["pending"]):
                        self.conn.execute(
                            "UPDATE lar.road_not_taken SET pending = %s::jsonb WHERE ns = %s AND entry_id = %s",
                            (json.dumps(pending), ns, row["entry_id"]),
                        )
                        row["pending"] = pending
                if not self._condition(row, moment, set(watchlist_ids), claims):
                    continue
                if not self._card_due(row, moment):
                    continue
                journal = self._open_entry(ns, row)
                card = self._reopen_card(ns, row, journal, moment)
                raised.append(card)
        return raised

    def _record(
        self,
        ns: str,
        decision_id: str,
        sensitivity: str,
        flagged_by: str,
        parsed: dict[str, Any],
        journal: dict[str, str],
        links: dict[str, str | None],
        *,
        proposal_id: str | None,
        nested: bool = False,
    ) -> dict[str, Any]:
        entry_id = "rn_" + _ulid()
        key_id = _ulid()
        dek = os.urandom(32)
        nonce, ciphertext = lar_secrets.seal_with_key(
            json.dumps(journal, separators=(",", ":"), sort_keys=True).encode("utf-8"),
            dek,
            f"{ns}:{entry_id}".encode("utf-8"),
        )
        trigger_id = _ulid()
        object_key = f"kb-private/lar/road/{ns}/{entry_id}"
        moment = self.now()
        kind, spec = self._trigger_spec(parsed)

        def write() -> None:
            self._assume(ns)
            lar_secrets.put_shred_key(self.conn, ns, key_id, dek, self.kek)
            self._assume(ns)
            self.conn.execute(
                """
                INSERT INTO lar.road_not_taken (
                  entry_id, ns, decision_id, key_id, content_ct, content_nonce,
                  watch_source, fact_key, watch_ref, check_every, reopen_on,
                  flagged_by, class, confirmed_at, witness_id, dissent_id, simulation_id,
                  trigger_id, object_key
                ) VALUES (
                  %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s, %s,
                  %s, %s
                )
                """,
                (
                    entry_id, ns, decision_id, key_id, ciphertext, nonce,
                    parsed["watch_source"], parsed["fact_key"], parsed["watch_ref"],
                    parsed["check_every"], parsed["reopen_on"],
                    flagged_by, sensitivity, moment, links["witness"], links["dissent"],
                    links["simulation"], trigger_id, object_key,
                ),
            )
            self.conn.execute(
                """
                INSERT INTO lar.triggers (id, ns, kind, spec, enabled)
                VALUES (%s, %s, %s, %s::jsonb, true)
                """,
                (trigger_id, ns, kind, json.dumps(spec)),
            )
            self._emit(
                "lar.road.recorded",
                ns,
                {
                    "entry_id": entry_id,
                    "decision_id": decision_id,
                    "status": "recorded",
                    "flagged_by": flagged_by,
                    "class": sensitivity,
                    "confirmed_at": _stamp(moment),
                },
                RECORDED_KEYS,
                subject=entry_id,
                idempotency_key=f"recorded.{entry_id}",
                sensitivity=sensitivity,
                secrets=list(journal.values()),
            )

        if nested:
            write()
        else:
            with self.conn.transaction():
                write()
        self.index.upsert(
            memory_collection(ns),
            entry_id,
            _vector(entry_id),
            {"record_id": entry_id, "lineage_id": entry_id, "ns": ns},
        )
        self.objects.put(object_key, ciphertext)
        body = {
            "entry_id": entry_id,
            "decision_id": decision_id,
            "status": "recorded",
            "flagged_by": flagged_by,
            "trigger_id": trigger_id,
            "class": sensitivity,
            "links": {key: value for key, value in links.items() if value},
        }
        if proposal_id:
            body["proposal_id"] = proposal_id
        return body

    def _propose(
        self,
        ns: str,
        decision_id: str,
        sensitivity: str,
        parsed: dict[str, Any],
        journal: dict[str, str],
        links: dict[str, str | None],
    ) -> dict[str, Any]:
        proposal_id = _ulid()
        card_id = _ulid()
        body_id = _ulid()
        key_id = _ulid()
        dek = os.urandom(32)
        nonce, ciphertext = lar_secrets.seal_with_key(
            json.dumps(journal, separators=(",", ":"), sort_keys=True).encode("utf-8"),
            dek,
            f"{ns}:{proposal_id}".encode("utf-8"),
        )
        moment = self.now()
        with self.conn.transaction():
            self._assume(ns)
            lar_secrets.put_shred_key(self.conn, ns, key_id, dek, self.kek)
            self._assume(ns)
            self.conn.execute(
                """
                INSERT INTO lar.road_proposals (
                  proposal_id, ns, decision_id, key_id, content_ct, content_nonce,
                  watch_source, fact_key, watch_ref, check_every, reopen_on, class,
                  witness_id, dissent_id, simulation_id, card_id, status
                ) VALUES (
                  %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, 'proposed'
                )
                """,
                (
                    proposal_id, ns, decision_id, key_id, ciphertext, nonce,
                    parsed["watch_source"], parsed["fact_key"], parsed["watch_ref"],
                    parsed["check_every"], parsed["reopen_on"], sensitivity,
                    links["witness"], links["dissent"], links["simulation"], card_id,
                ),
            )
            _insert_body(self.conn, ns, body_id, card_id, json.dumps(journal, sort_keys=True).encode("utf-8"), self.kek)
            self._assume(ns)
            _upsert_card(self.conn, self._proposal_card(ns, card_id, proposal_id, body_id, moment))
            self._emit(
                "lar.ui.card.needs_you",
                ns,
                {"card_id": card_id, "kind": "proposal", "state": "needs_you"},
                frozenset({"card_id", "kind", "state"}),
                subject=card_id,
                idempotency_key=f"{card_id}.needs_you",
                sensitivity=sensitivity,
                secrets=list(journal.values()),
                ui={"card_id": card_id, "render": "log_only", "priority": "normal"},
            )
            self._emit(
                "lar.road.flag_proposed",
                ns,
                {"proposal_id": proposal_id, "status": "proposed", "flagged_by": "lar", "class": sensitivity},
                PROPOSED_KEYS,
                subject=proposal_id,
                idempotency_key=f"proposed.{proposal_id}",
                sensitivity=sensitivity,
                secrets=list(journal.values()),
            )
        return {"proposal_id": proposal_id, "status": "proposed", "card_id": card_id, "flagged_by": "lar"}

    def _reopen_card(self, ns: str, row: dict[str, Any], journal: dict[str, str], moment: datetime) -> dict[str, Any]:
        card_id = _ulid()
        body_id = _ulid()
        sentence = _sentence(journal)
        _insert_body(self.conn, ns, body_id, card_id, sentence.encode("utf-8"), self.kek)
        self._assume(ns)
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "notice",
                "state": "needs_you",
                "title_code": "road.reopen",
                "body_ref": f"lar://card_bodies/{body_id}",
                "actions": [
                    {"id": "dismiss", "label_code": "dismiss", "kind": "dismiss"},
                    {"id": "snooze", "label_code": "snooze", "kind": "edit"},
                    {"id": "reopen", "label_code": "reopen", "kind": "confirm"},
                ],
                "motion": "attention_once",
                "content_trust": "trusted",
                "updated_seq": 1,
                "updated_at": _stamp(moment),
            },
        )
        self.conn.execute(
            """
            UPDATE lar.road_not_taken
            SET card_id = %s, card_state = 'open', fired_at = %s, pending = '[]'::jsonb, snooze_until = NULL
            WHERE ns = %s AND entry_id = %s
            """,
            (card_id, moment, ns, row["entry_id"]),
        )
        self._emit(
            "lar.ui.card.needs_you",
            ns,
            {"card_id": card_id, "kind": "notice", "state": "needs_you"},
            frozenset({"card_id", "kind", "state"}),
            subject=card_id,
            idempotency_key=f"{card_id}.needs_you",
            sensitivity=row["class"],
            secrets=list(journal.values()) + [sentence],
            ui={"card_id": card_id, "render": "log_only", "priority": "normal"},
        )
        self._emit(
            "lar.road.reopen_triggered",
            ns,
            {
                "entry_id": row["entry_id"],
                "card_id": card_id,
                "trigger_id": row["trigger_id"],
                "status": "needs_you",
            },
            REOPEN_KEYS,
            subject=row["entry_id"],
            idempotency_key=f"reopen.{card_id}",
            sensitivity=row["class"],
            secrets=list(journal.values()) + [sentence],
        )
        return {
            "card_id": card_id,
            "entry_id": row["entry_id"],
            "state": "needs_you",
            "actions": list(CARD_ACTIONS),
            "sentence": sentence,
        }

    def _condition(
        self,
        row: dict[str, Any],
        moment: datetime,
        watchlist_ids: set[str],
        claims: set[str],
    ) -> bool:
        source = row["watch_source"]
        if source == "calendar":
            return row["reopen_on"] is not None and moment.date() >= row["reopen_on"]
        if source == "memory":
            return bool(row["fact_key"]) and row["fact_key"] in set(row["pending"])
        if source == "watchlist":
            return row["watch_ref"] in watchlist_ids or row["watch_ref"] in claims
        return False

    def _card_due(self, row: dict[str, Any], moment: datetime) -> bool:
        state = row.get("card_state")
        if state in {"dismissed", "reopened"}:
            return False
        snooze = row.get("snooze_until")
        if snooze is not None and snooze > moment:
            return False
        if state == "open" and row.get("fired_at") is not None:
            return False
        return True

    def _trigger_live(self, ns: str, trigger_id: str) -> bool:
        row = self.conn.execute(
            """
            SELECT confirmed_by, enabled
            FROM lar.triggers
            WHERE id = %s AND ns = %s
            """,
            (trigger_id, ns),
        ).fetchone()
        return row is not None and row[0] is not None and bool(row[1])

    def _trigger_spec(self, parsed: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if parsed["watch_source"] == "calendar" and parsed["reopen_on"] is not None:
            deadline = datetime(
                parsed["reopen_on"].year,
                parsed["reopen_on"].month,
                parsed["reopen_on"].day,
                tzinfo=timezone.utc,
            )
            return "deadline", {
                "deadline": deadline.isoformat(),
                "lead_time_h": 0,
                "task_kind": "check",
                "importance": 0.2,
            }
        pattern = "lar.memory.record.committed" if parsed["watch_source"] == "memory" else "lar.watch.claim_raised"
        return "event", {"pattern": pattern, "task_kind": "check", "importance": 0.2}

    def _proposal_card(self, ns: str, card_id: str, proposal_id: str, body_id: str, moment: datetime) -> dict[str, Any]:
        return {
            "card_id": card_id,
            "ns": ns,
            "run_id": None,
            "kind": "proposal",
            "state": "needs_you",
            "title_code": "road.flag_proposed",
            "body_ref": f"lar://card_bodies/{body_id}",
            "proposal_id": proposal_id,
            "actions": [
                {"id": "confirm", "label_code": "confirm", "kind": "confirm", "proposal_id": proposal_id},
                {"id": "dismiss", "label_code": "dismiss", "kind": "dismiss", "proposal_id": proposal_id},
            ],
            "motion": "attention_once",
            "content_trust": "trusted",
            "updated_seq": 1,
            "updated_at": _stamp(moment),
        }

    def _edge_owner(self, ns: str, iss: str, sub: str, act: Any) -> None:
        if iss != "edge" or act is not None:
            raise RoadError("CONFIRM_NEEDS_EDGE", 403)
        self._principal(ns, sub)

    def _principal(self, ns: str, sub: str) -> None:
        row = self.conn.execute(
            "SELECT principals FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
        if row is None or sub not in list(row[0] or []):
            raise RoadError("NS_OWNER", 403)

    def _namespace(self, ns: str) -> None:
        row = self.conn.execute("SELECT 1 FROM lar.namespaces WHERE ns = %s", (ns,)).fetchone()
        if row is None:
            raise RoadError("NS_OWNER", 403)

    def _assume(self, ns: str) -> None:
        row = self.conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if row:
            self.conn.execute("SET LOCAL ROLE lar_app")
        self.conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))

    def _load(self, ns: str, entry_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        sql = _ENTRY_SQL + " WHERE ns = %s AND entry_id = %s"
        if lock:
            sql += " FOR UPDATE"
        row = self.conn.execute(sql, (ns, entry_id)).fetchone()
        return None if row is None else _entry(row)

    def _proposal(self, ns: str, proposal_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        sql = """
            SELECT proposal_id, decision_id, key_id, content_ct, content_nonce, watch_source,
                   fact_key, watch_ref, check_every, reopen_on, class, witness_id, dissent_id,
                   simulation_id, card_id, status
            FROM lar.road_proposals
            WHERE ns = %s AND proposal_id = %s
        """
        if lock:
            sql += " FOR UPDATE"
        row = self.conn.execute(sql, (ns, proposal_id)).fetchone()
        if row is None:
            return None
        keys = (
            "proposal_id", "decision_id", "key_id", "content_ct", "content_nonce", "watch_source",
            "fact_key", "watch_ref", "check_every", "reopen_on", "class", "witness_id", "dissent_id",
            "simulation_id", "card_id", "status",
        )
        return dict(zip(keys, row, strict=True))

    def _open_entry(self, ns: str, row: dict[str, Any]) -> dict[str, str]:
        dek = lar_secrets.load_shred_key(self.conn, ns, row["key_id"], self.kek)
        self._assume(ns)
        raw = lar_secrets.open_with_key(
            bytes(row["content_ct"]),
            bytes(row["content_nonce"]),
            dek,
            f"{ns}:{row['entry_id']}".encode("utf-8"),
        )
        return json.loads(raw)

    def _open_proposal(self, ns: str, row: dict[str, Any]) -> dict[str, str]:
        dek = lar_secrets.load_shred_key(self.conn, ns, row["key_id"], self.kek)
        self._assume(ns)
        raw = lar_secrets.open_with_key(
            bytes(row["content_ct"]),
            bytes(row["content_nonce"]),
            dek,
            f"{ns}:{row['proposal_id']}".encode("utf-8"),
        )
        return json.loads(raw)

    def _delete_key(self, ns: str, key_id: str) -> None:
        self._assume(ns)
        self.conn.execute(
            "DELETE FROM lar.shred_keys WHERE id = %s AND ns = %s",
            (key_id, ns),
        )

    def _drop_card_body(self, ns: str, card_id: str | None) -> None:
        if not card_id:
            return
        self._assume(ns)
        self.conn.execute(
            "DELETE FROM lar.card_bodies WHERE ns = %s AND card_id = %s",
            (ns, card_id),
        )

    def _settle_card(self, ns: str, card_id: str | None, state: str, title: str, actions: list[dict[str, Any]]) -> None:
        if not card_id:
            return
        current = self.conn.execute(
            "SELECT card, updated_seq FROM lar.cards WHERE card_id = %s AND ns = %s",
            (card_id, ns),
        ).fetchone()
        seq = 1 if current is None else int(current[1]) + 1
        self._assume(ns)
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "notice",
                "state": state,
                "title_code": title,
                "actions": actions,
                "motion": "none",
                "content_trust": "trusted",
                "updated_seq": seq,
                "updated_at": _stamp(self.now()),
            },
        )

    def _disable_trigger(self, ns: str, trigger_id: str) -> None:
        self._assume(ns)
        self.conn.execute(
            "UPDATE lar.triggers SET enabled = false WHERE id = %s AND ns = %s",
            (trigger_id, ns),
        )

    def _rewrite_activity(self, ns: str, entry_id: str) -> None:
        if self.conn.execute("SELECT to_regclass('lar.activity')").fetchone()[0] is None:
            return
        self._assume(ns)
        self.conn.execute(
            """
            UPDATE lar.activity
            SET why = 'erased', outcome = 'cancelled'
            WHERE ns = %s AND target = %s
            """,
            (ns, entry_id),
        )

    def _shred_tombstone(self, key_id: str, entry_id: str, moment: datetime) -> None:
        if self.conn.execute("SELECT to_regclass('lar.shred_tombstones')").fetchone()[0] is None:
            return
        self.conn.execute("RESET ROLE")
        self.conn.execute(
            """
            INSERT INTO lar.shred_tombstones (key_id, record_ref, erased_at)
            VALUES (%s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            (key_id, entry_id, moment),
        )

    def _exports(self, ns: str, entry_id: str) -> list[dict[str, str]]:
        if self.conn.execute("SELECT to_regclass('lar.export_rows')").fetchone()[0] is None:
            return []
        self._assume(ns)
        rows = self.conn.execute(
            """
            SELECT kind, row_id
            FROM lar.export_rows
            WHERE kind = 'road' AND (row_id = %s OR body->>'entry_id' = %s OR body->>'id' = %s)
            ORDER BY row_id
            """,
            (entry_id, entry_id, entry_id),
        ).fetchall()
        return [{"kind": row[0], "row_id": row[1]} for row in rows]

    def _tombstone(self, ns: str, entry_id: str) -> dict[str, str] | None:
        rows = self.conn.execute(
            """
            SELECT envelope
            FROM lar.events
            WHERE ns = %s AND type = 'lar.road.erased'
            """,
            (ns,),
        ).fetchall()
        for (envelope,) in rows:
            if isinstance(envelope, str):
                envelope = json.loads(envelope)
            data = (envelope or {}).get("data") or {}
            if data.get("entry_id") == entry_id:
                return {"erased_at": str(data.get("erased_at") or ""), "by": str(data.get("by") or "")}
        return None

    def _erased_or_missing(self, ns: str, entry_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            self._assume(ns)
            return self._erased_view(ns, entry_id)

    def _erased_view(self, ns: str, entry_id: str) -> dict[str, Any]:
        tomb = self._tombstone(ns, entry_id)
        if tomb is None:
            raise RoadError("not_found", 404)
        return {
            "entry_id": entry_id,
            "status": "erased_by_owner",
            "erased_at": tomb["erased_at"],
            "by": tomb["by"],
        }

    def _confirmation(self, entry_id: str, exports: list[dict[str, str]], tomb: dict[str, str]) -> dict[str, Any]:
        return {
            "entry_id": entry_id,
            "erased": True,
            "status": "erased_by_owner",
            "erased_at": tomb.get("erased_at"),
            "by": tomb.get("by"),
            "exports": exports,
            "owner_copies_kept": True,
            "backup_note": BACKUP_NOTE,
        }

    def _claim_ids(self, ns: str) -> set[str]:
        if self.conn.execute("SELECT to_regclass('lar.watch_claims')").fetchone()[0] is None:
            return set()
        self._assume(ns)
        rows = self.conn.execute(
            """
            SELECT entry_id FROM lar.watch_claims
            WHERE status = 'triggered'
            """,
        ).fetchall()
        return {str(row[0]) for row in rows}

    def _entry_view(self, row: dict[str, Any], journal: dict[str, str]) -> dict[str, Any]:
        return {
            "entry_id": row["entry_id"],
            "ns": row["ns"],
            "decision_id": row["decision_id"],
            "alternative": journal["alternative"],
            "why_it_lost": journal["why_it_lost"],
            "considered_seriously_because": journal["considered_seriously_because"],
            "reopen_trigger": {
                "kind": "condition",
                "expr": journal["expr"],
                "watch": {
                    "source": _source_label(row),
                    "check": row["check_every"],
                },
            },
            "flagged_by": row["flagged_by"],
            "confirmed_at": _stamp(row["confirmed_at"]),
            "links": _public_links(row),
            "class": row["class"],
            "trigger_id": row["trigger_id"],
            "successor_decision_id": row["successor_decision_id"],
            "status": "recorded",
        }

    def _proposal_view(self, row: dict[str, Any], journal: dict[str, str]) -> dict[str, Any]:
        return {
            "proposal_id": row["proposal_id"],
            "decision_id": row["decision_id"],
            "status": row["status"],
            "alternative": journal["alternative"],
            "why_it_lost": journal["why_it_lost"],
            "considered_seriously_because": journal["considered_seriously_because"],
            "class": row["class"],
            "links": _public_links(row),
        }

    def _emit(
        self,
        event_type: str,
        ns: str,
        data: dict[str, Any],
        allowed: frozenset[str],
        *,
        subject: str,
        idempotency_key: str,
        sensitivity: str,
        secrets: list[str],
        ui: dict[str, Any] | None = None,
    ) -> None:
        if set(data) - allowed or set(data) & _FORBIDDEN:
            raise RoadError("event_has_content", 500)
        for value in data.values():
            if isinstance(value, str) and (" " in value or "\n" in value):
                raise RoadError("event_has_content", 500)
        blob = json.dumps(data, sort_keys=True)
        for secret in secrets:
            if secret and secret in blob:
                raise RoadError("event_has_content", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/road",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": sensitivity, "content_trust": "trusted"},
            data=data,
            subject=subject,
            idempotency_key=idempotency_key,
            ui=ui,
        )
        publish(envelope, conn=self.conn)


def _source_label(row: dict[str, Any]) -> str:
    if row["watch_source"] == "watchlist":
        return "watchlist:" + row["watch_ref"]
    return str(row["watch_source"])


def scan_due(moment: datetime | None = None) -> list[dict[str, Any]]:
    """Scheduler hook. serve() is unchanged; tick already calls watch_check."""
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    if not url:
        return []
    try:
        kek = lar_secrets.load_kek()
    except lar_secrets.SecretError:
        return []
    when = moment or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        with psycopg.connect(url) as conn:
            with conn.transaction():
                conn.execute("RESET ROLE")
                if conn.execute("SELECT to_regclass('lar.road_not_taken')").fetchone()[0] is None:
                    return []
                names = conn.execute("SELECT DISTINCT ns FROM lar.road_not_taken").fetchall()
            store = RoadStore(conn, kek, _index(), _objects())
            found: list[dict[str, Any]] = []
            for (ns,) in names:
                found.extend(
                    store.check(str(ns), iss=None, sub=None, act=None, now=when, internal=True)["cards"]
                )
            return found
    except psycopg.Error:
        return []


def attach_scheduler(scheduler: Any) -> None:
    """Chain after the watch hook. Does not replace Scheduler.serve or watch.py."""
    previous = getattr(scheduler, "watch_check", None)

    def _check(moment: datetime) -> None:
        if previous is not None:
            previous(moment)
        try:
            scan_due(moment)
        except Exception as exc:
            errors = getattr(scheduler, "road_errors", None)
            if not isinstance(errors, list):
                errors = []
                scheduler.road_errors = errors
            errors.append(type(exc).__name__)

    scheduler.watch_check = _check


def read_card_body(conn: psycopg.Connection, ns: str, body_id: str, kek: bytes) -> bytes | None:
    return _read_body(conn, ns, body_id, kek)
