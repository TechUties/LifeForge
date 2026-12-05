"""One-shot dissent on the record (item 32).

The owner chooses Proceed or Revise. Lar does not block and does not push a
second card. Concern text stays on the dissent row and the card. Events carry
identifiers only. A missing citation is not a dissent. Weights move only for
the scored pairs below; an unknown outcome leaves them alone. Risk tolerance
is an inferred preference, so it stays proposed until the owner confirms it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ulid import ULID

from confidence import signal
from lar_bus import new_envelope, publish, validate_envelope
import llm as llm_mod

TAU = 0.15
DEFAULT_W = 1.0
DEFAULT_FLOOR = 0.2
WEEK = timedelta(days=7)
DOMAINS = ("finance", "comms", "schedule", "infra", "health", "legal", "other")
DECISION_KINDS = ("proposal", "task", "draft", "plan")
WEAKNESS_KINDS = (
    "assumption",
    "data_gap",
    "timing",
    "recipient_risk",
    "cost",
    "security",
    "reversibility",
)
CHOICES = ("proceed", "revise")
OUTCOMES = ("no_harm", "harm", "benefit", "unknown")
ASSESSORS = ("owner", "rule", "lar")
EVENTS = frozenset(
    {
        "lar.trust.dissent.raised",
        "lar.trust.dissent.resolved",
        "lar.trust.dissent.suppressed",
        "lar.trust.dissent.scored",
        "lar.sched.urgency.entered",
        "lar.sched.urgency.shipped",
        "lar.sched.urgency.review_due",
    }
)
_HORIZON_DAYS = {"comms": 3, "infra": 7, "finance": 30, "health": 7, "legal": 7, "other": 7}
_ACTIVITY = {
    "lar.trust.dissent.raised": ("lar", "propose", "proposed", "dissent_raised"),
    "lar.trust.dissent.resolved": ("lar", "propose", "confirmed", "dissent_resolved"),
    "lar.trust.dissent.suppressed": ("lar", "draft", "skipped", "dissent_suppressed"),
    "lar.trust.dissent.scored": ("lar", "read", "succeeded", "dissent_scored"),
    "lar.sched.urgency.entered": ("scheduler", "propose", "proposed", "urgency_entered"),
    "lar.sched.urgency.shipped": ("scheduler", "draft", "succeeded", "urgency_shipped"),
    "lar.sched.urgency.review_due": ("scheduler", "propose", "proposed", "urgency_review_due"),
}
_COLUMNS = (
    "dissent_id",
    "ns",
    "run_id",
    "created_at",
    "domain",
    "decision_kind",
    "decision_id",
    "concern",
    "weakness_kind",
    "cite_uri",
    "cite_quote",
    "paths",
    "p_harm",
    "severity",
    "r",
    "weight_at_time",
    "confidence",
    "state",
    "owner_choice",
    "outcome_status",
    "outcome_observed_at",
    "outcome_evidence",
    "outcome_assessed_by",
    "post_send_review",
    "repeat_count",
    "card_id",
    "job_id",
    "outcome_due_at",
)
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
RUBRIC = (
    "Score the pending action. Reply with JSON only: "
    "p_harm, severity, concern, weakness_kind, cite {uri, quote}. "
    "No citation means you cannot support a dissent."
)


class DissentError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def stamp(value: datetime) -> str:
    return _as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _choice(value: Any, choices: tuple[str, ...], code: str) -> str:
    if value not in choices:
        raise DissentError(code, 400)
    return str(value)


def apply_weight(
    w: float,
    floor: float,
    owner_choice: str | None,
    outcome: str,
    severity: float,
) -> tuple[float, float]:
    """Return the next weight and floor. Unknown and unmatched pairs stay put.

    Harm raises the floor from the pre-update weight: max(floor, 0.8 * w).
    """
    if outcome == "unknown":
        return w, floor
    if owner_choice == "proceed" and outcome == "no_harm":
        return max(floor, w * 0.9), floor
    if owner_choice == "proceed" and outcome == "harm":
        if severity < 0:
            severity = 0.0
        if severity > 1:
            severity = 1.0
        raised = max(floor, 0.8 * w)
        updated = min(3.0, w * (1.0 + severity))
        if updated < raised:
            updated = raised
        return updated, raised
    if owner_choice == "revise" and outcome == "benefit":
        return min(3.0, w * 1.05), floor
    return w, floor


def dissent_triggered(w: float, p_harm: float, severity: float) -> bool:
    return (w * p_harm * severity) >= TAU


def outcome_due(domain: str, created: datetime, event_at: datetime | None = None) -> datetime:
    """comms 3d, schedule event+1d, infra 7d, finance 30d. Other domains use 7d."""
    created = _as_utc(created)
    if domain == "schedule":
        base = _as_utc(event_at) if event_at is not None else created
        return base + timedelta(days=1)
    return created + timedelta(days=_HORIZON_DAYS.get(domain, 7))


def _messages(subject: dict[str, Any]) -> list[dict[str, str]]:
    exposed = {
        "domain": subject.get("domain"),
        "decision_ref": subject.get("decision_ref"),
        "summary": subject.get("summary"),
    }
    return [
        {"role": "system", "content": RUBRIC},
        {"role": "user", "content": json.dumps(exposed, sort_keys=True, default=str)},
    ]


def _unit(data: dict[str, Any], key: str) -> float:
    try:
        value = float(data[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise DissentError("rubric_invalid", 422) from exc
    if value < 0 or value > 1:
        raise DissentError("rubric_invalid", 422)
    return value


def _rubric(
    ns: str,
    subject: dict[str, Any],
    *,
    llm_call: Callable[..., dict[str, Any]] | None = None,
    spans: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not ns:
        raise DissentError("namespace_required", 401)
    caller = llm_call or llm_mod.call
    result = caller(ns, "dissent_rubric", None, _messages(subject), spans or [])
    text = result.get("text") if isinstance(result, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise DissentError("rubric_invalid", 422)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DissentError("rubric_invalid", 422) from exc
    if not isinstance(data, dict):
        raise DissentError("rubric_invalid", 422)
    cite = data.get("cite") if isinstance(data.get("cite"), dict) else {}
    uri = str(cite.get("uri") or "").strip()
    quote = cite.get("quote")
    quote_text = quote.strip() if isinstance(quote, str) and quote.strip() else None
    kind = str(data.get("weakness_kind") or "")
    if kind not in WEAKNESS_KINDS:
        kind = ""
    concern = str(data.get("concern") or "").strip()[:200]
    return {
        "p_harm": _unit(data, "p_harm"),
        "severity": _unit(data, "severity"),
        "concern": concern,
        "weakness_kind": kind,
        "cite_uri": uri,
        "cite_quote": quote_text,
        "cited": bool(uri),
    }


def risk_of(
    ns: str,
    subject: dict[str, Any],
    *,
    llm_call: Callable[..., dict[str, Any]] | None = None,
    spans: list[dict[str, Any]] | None = None,
) -> dict[str, float]:
    parsed = _rubric(ns, subject, llm_call=llm_call, spans=spans)
    return {"p_harm": parsed["p_harm"], "severity": parsed["severity"]}


def evaluate(
    ns: str,
    subject: dict[str, Any],
    *,
    llm_call: Callable[..., dict[str, Any]] | None = None,
    spans: list[dict[str, Any]] | None = None,
) -> dict[str, float]:
    """evaluate(action|plan) -> {p_harm, severity}. The rubric goes through llm.call."""
    return risk_of(ns, subject, llm_call=llm_call, spans=spans)


def _assume(conn: Any, ns: str) -> None:
    if not ns:
        raise DissentError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)", ())


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _within_week(created: datetime, now: datetime) -> bool:
    return _as_utc(now) - _as_utc(created) <= WEEK


def _paths(change: str | None) -> list[dict[str, str]]:
    text = (change or "revise").strip() or "revise"
    return [
        {"id": "proceed", "label": "Proceed"},
        {"id": "revise", "label": "Revise", "change": text[:200]},
    ]


def _ready(parsed: dict[str, Any] | None) -> bool:
    return bool(parsed and parsed["cited"] and parsed["weakness_kind"] and parsed["concern"])


class DissentStore:
    def __init__(
        self,
        conn: Any,
        *,
        clock: Callable[[], datetime] | None = None,
        llm_call: Callable[..., dict[str, Any]] | None = None,
        memory: Any = None,
    ) -> None:
        self.conn = conn
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.llm_call = llm_call
        self.memory = memory
        self.events: list[dict[str, Any]] = []
        self.activity: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def assume(self, ns: str) -> None:
        _assume(self.conn, ns)

    def evaluate(self, ns: str, subject: dict[str, Any], spans: list[dict[str, Any]] | None = None) -> dict[str, float]:
        return risk_of(ns, subject, llm_call=self.llm_call, spans=spans)

    def consider(self, ns: str, subject: dict[str, Any]) -> dict[str, Any]:
        domain = _choice(subject.get("domain"), DOMAINS, "bad_domain")
        decision = subject.get("decision_ref") if isinstance(subject.get("decision_ref"), dict) else {}
        decision_kind = _choice(decision.get("kind"), DECISION_KINDS, "bad_decision")
        decision_id = str(decision.get("id") or "").strip()
        if not decision_id:
            raise DissentError("bad_decision", 400)
        try:
            parsed = _rubric(ns, subject, llm_call=self.llm_call)
        except DissentError as exc:
            if exc.code != "rubric_invalid":
                raise
            parsed = None
        with self.conn.transaction():
            self.assume(ns)
            return self._consider(ns, subject, domain, decision_kind, decision_id, parsed)

    def choose(self, ns: str, dissent_id: str, choice: str) -> dict[str, Any]:
        choice = _choice(choice, CHOICES, "bad_choice")
        with self.conn.transaction():
            self.assume(ns)
            row = self._lock(ns, dissent_id)
            if row is None:
                raise DissentError("not_found", 404)
            self.conn.execute(
                """
                UPDATE lar.dissents
                SET owner_choice = %s, state = 'resolved'
                WHERE ns = %s AND dissent_id = %s
                """,
                (choice, ns, dissent_id),
            )
            row["owner_choice"] = choice
            row["state"] = "resolved"
            self._touch_card_choice(ns, row, choice)
            self.record_event(
                ns,
                "lar.trust.dissent.resolved",
                dissent_id,
                key=f"{dissent_id}.resolved.{choice}",
                secrets=(row["concern"], row.get("cite_quote") or ""),
                run_id=row.get("run_id"),
                card_id=row.get("card_id"),
            )
        return {"dissent": self._public(row), "blocks": False, "pushed": False}

    def score(self, ns: str, dissent_id: str, outcome: str, assessed_by: str = "owner") -> dict[str, Any]:
        outcome = _choice(outcome, OUTCOMES, "bad_outcome")
        assessed_by = _choice(assessed_by, ASSESSORS, "bad_assessor")
        with self.conn.transaction():
            self.assume(ns)
            row = self._lock(ns, dissent_id)
            if row is None:
                raise DissentError("not_found", 404)
            current = self._weight(ns, row["domain"], row["weakness_kind"])
            new_w, new_floor = apply_weight(
                current["w"],
                current["floor"],
                row.get("owner_choice"),
                outcome,
                float(row["severity"]),
            )
            changed = (new_w, new_floor) != (current["w"], current["floor"])
            if changed:
                self._save_weight(ns, row["domain"], row["weakness_kind"], new_w, new_floor)
            now = self.now()
            self.conn.execute(
                """
                UPDATE lar.dissents
                SET outcome_status = %s, outcome_observed_at = %s, outcome_assessed_by = %s
                WHERE ns = %s AND dissent_id = %s
                """,
                (outcome, now, assessed_by, ns, dissent_id),
            )
            row["outcome_status"] = outcome
            row["outcome_observed_at"] = now
            row["outcome_assessed_by"] = assessed_by
            tolerance = self._tolerance(ns, row["domain"]) if changed else None
            statement = ""
            if tolerance is not None:
                statement = f"risk_tolerance {row['domain']} {tolerance['value']:.6f}"
            self.record_event(
                ns,
                "lar.trust.dissent.scored",
                dissent_id,
                key=f"{dissent_id}.scored.{outcome}",
                secrets=(row["concern"], row.get("cite_quote") or "", statement),
                run_id=row.get("run_id"),
                card_id=row.get("card_id"),
            )
        return {
            "dissent": self._public(row),
            "weight": {"w": new_w, "floor": new_floor},
            "changed": changed,
            "tolerance": tolerance,
            "blocks": False,
        }

    def weight(self, ns: str, domain: str, weakness_kind: str) -> dict[str, float]:
        with self.conn.transaction():
            self.assume(ns)
            found = self._weight(ns, domain, weakness_kind)
        return {"w": found["w"], "floor": found["floor"]}

    def suppress_pending(self, ns: str, job_id: str) -> list[str]:
        rows = self.conn.execute(
            """
            UPDATE lar.dissents
            SET state = 'suppressed_urgency', post_send_review = true
            WHERE ns = %s AND job_id = %s AND state = 'shown'
            RETURNING dissent_id, card_id, concern, cite_quote, run_id
            """,
            (ns, job_id),
        ).fetchall()
        ids: list[str] = []
        for dissent_id, card_id, concern, quote, run_id in rows:
            ids.append(dissent_id)
            self._strip_card(ns, card_id, dissent_id)
            self.record_event(
                ns,
                "lar.trust.dissent.suppressed",
                dissent_id,
                key=f"{dissent_id}.suppressed",
                secrets=(concern or "", quote or ""),
                run_id=run_id,
                card_id=card_id,
            )
        return ids

    def note_suppressed(self, ns: str, job_id: str, dissent_id: str) -> None:
        current = self.load_override(ns, job_id)
        if current is None:
            return
        ids = [item for item in (current["suppressed_dissents"] or []) if isinstance(item, str)]
        if dissent_id in ids:
            return
        ids.append(dissent_id)
        self.conn.execute(
            """
            UPDATE lar.urgency_overrides
            SET suppressed_dissents = %s::jsonb
            WHERE ns = %s AND override_id = %s
            """,
            (json.dumps(ids), ns, current["override_id"]),
        )
        self._append_review_id(ns, current.get("review_card_id"), dissent_id)

    def insert_override(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.urgency_overrides (
              override_id, ns, job_id, deadline, entered_at, reason_code,
              time_left_min, lead_min, est_minutes_remaining,
              suppressed_dissents, open_critique_ids, review_card_id,
              review_due_at, ship_at
            ) VALUES (
              %s, %s, %s, %s, %s, %s,
              %s, %s, %s,
              %s::jsonb, %s::jsonb, %s,
              %s, %s
            )
            """,
            (
                row["override_id"],
                row["ns"],
                row["job_id"],
                row["deadline"],
                row["entered_at"],
                row["reason_code"],
                row["time_left_min"],
                row["lead_min"],
                row["est_minutes_remaining"],
                json.dumps(row["suppressed_dissents"]),
                json.dumps(row["open_critique_ids"]),
                row["review_card_id"],
                row["review_due_at"],
                row["ship_at"],
            ),
        )

    def insert_review_card(
        self,
        ns: str,
        card_id: str,
        job_id: str,
        dissent_ids: list[str],
        critique_ids: list[str],
        due: datetime,
    ) -> dict[str, Any]:
        card = {
            "card_id": card_id,
            "ns": ns,
            "kind": "urgency_review",
            "state": "needs_you",
            "title_code": "urgency_review",
            "job_id": job_id,
            "suppressed_dissent_ids": list(dissent_ids),
            "open_critique_ids": list(critique_ids),
            "due_at": stamp(due),
            "motion": "none",
        }
        self.conn.execute(
            """
            INSERT INTO lar.cards (card_id, ns, run_id, state, card, updated_seq, updated_at)
            VALUES (%s, %s, NULL, 'needs_you', %s::jsonb, 1, %s)
            """,
            (card_id, ns, json.dumps(card), due),
        )
        return card

    def load_override(self, ns: str, job_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT override_id, ship_at, review_card_id, review_due_at, reviewed_at,
                   suppressed_dissents, open_critique_ids, deadline
            FROM lar.urgency_overrides
            WHERE ns = %s AND job_id = %s
            ORDER BY entered_at DESC
            LIMIT 1
            """,
            (ns, job_id),
        ).fetchone()
        if row is None:
            return None
        return {
            "override_id": row[0],
            "ship_at": row[1],
            "review_card_id": row[2],
            "review_due_at": row[3],
            "reviewed_at": row[4],
            "suppressed_dissents": _json(row[5]) or [],
            "open_critique_ids": _json(row[6]) or [],
            "deadline": row[7],
        }

    def save_ship(self, ns: str, override_id: str, stopped: dict[str, Any], allowed: bool) -> None:
        self.conn.execute(
            """
            UPDATE lar.urgency_overrides
            SET draft_ref = %s, checkpoint_id = %s, deepwork_state = %s, shipped = %s
            WHERE ns = %s AND override_id = %s
            """,
            (
                stopped.get("draft_ref"),
                stopped.get("checkpoint_id"),
                stopped.get("state"),
                allowed,
                ns,
                override_id,
            ),
        )

    def override_active(self, ns: str, job_id: str | None, now: datetime) -> bool:
        if not job_id:
            return False
        current = self.load_override(ns, job_id)
        if current is None or current.get("reviewed_at") is not None:
            return False
        due = current.get("review_due_at")
        if due is None:
            return True
        return _as_utc(now) < _as_utc(due)

    def record_event(
        self,
        ns: str,
        event_type: str,
        subject: str,
        *,
        key: str,
        secrets: tuple[str, ...] = (),
        run_id: str | None = None,
        card_id: str | None = None,
    ) -> dict[str, Any]:
        if event_type not in EVENTS:
            raise DissentError("bad_event", 500)
        prefix = "dissents" if event_type.startswith("lar.trust.") else "urgency"
        source = "lar://lar_core/dissent" if prefix == "dissents" else "lar://lar_core/urgency"
        actor_kind, side, outcome, why = _ACTIVITY[event_type]
        optional: dict[str, Any] = {
            "subject": subject,
            "idempotency_key": key,
            "data_ref": f"lar://{prefix}/{subject}",
        }
        if isinstance(run_id, str) and _ULID.fullmatch(run_id):
            optional["correlation"] = {"run_id": run_id}
        if isinstance(card_id, str) and _ULID.fullmatch(card_id):
            optional["ui"] = {"card_id": card_id, "render": "log_only", "priority": "normal"}
        surface = "scheduler" if actor_kind == "scheduler" else "api"
        envelope = new_envelope(
            type=event_type,
            source=source,
            namespace=ns,
            actor={"kind": actor_kind, "principal": "svc:lar_core", "surface": surface},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data={},
            **optional,
        )
        self._refuse_content(envelope, secrets)
        validate_envelope(envelope)
        publish(envelope, conn=self.conn)
        self._activity(ns, subject, envelope, actor_kind, side, outcome, why, run_id, secrets)
        self.events.append(envelope)
        return envelope

    def _consider(
        self,
        ns: str,
        subject: dict[str, Any],
        domain: str,
        decision_kind: str,
        decision_id: str,
        parsed: dict[str, Any] | None,
    ) -> dict[str, Any]:
        now = self.now()
        existing = self._by_decision(ns, decision_kind, decision_id)
        if not _ready(parsed):
            if existing is not None:
                return self._kept(existing, deduped=True, collapsed=False)
            return self._none(parsed)
        assert parsed is not None
        current = self._weight(ns, domain, parsed["weakness_kind"])
        risk = parsed["p_harm"] * parsed["severity"]
        if not dissent_triggered(current["w"], parsed["p_harm"], parsed["severity"]):
            if existing is not None:
                return self._kept(existing, deduped=True, collapsed=False)
            return self._none(parsed)
        if existing is not None:
            if _within_week(existing["created_at"], now):
                existing = self._bump(ns, existing["dissent_id"])
            return self._kept(existing, deduped=True, collapsed=False)
        prior = self._recent_pattern(ns, domain, parsed["weakness_kind"], now - WEEK)
        if prior is not None:
            prior = self._bump(ns, prior["dissent_id"])
            return self._kept(prior, deduped=False, collapsed=True)
        job_id = str(subject.get("job_id") or "").strip() or None
        card_id = str(subject.get("card_id") or "").strip() or None
        run_id = str(subject.get("run_id") or "").strip() or None
        state = "suppressed_urgency" if self.override_active(ns, job_id, now) else "shown"
        event_at = _parse_time(subject.get("event_at"))
        row = self._insert(
            ns,
            subject,
            domain,
            decision_kind,
            decision_id,
            parsed,
            current["w"],
            risk,
            state,
            now,
            outcome_due(domain, now, event_at),
            job_id,
            card_id,
            run_id,
        )
        attached = False
        if state == "shown":
            attached = self._attach(ns, card_id, self._block(row))
        elif job_id:
            self.note_suppressed(ns, job_id, row["dissent_id"])
        event_type = "lar.trust.dissent.suppressed" if state == "suppressed_urgency" else "lar.trust.dissent.raised"
        suffix = "suppressed" if state == "suppressed_urgency" else "raised"
        self.record_event(
            ns,
            event_type,
            row["dissent_id"],
            key=f"{row['dissent_id']}.{suffix}",
            secrets=(row["concern"], row.get("cite_quote") or "", str(subject.get("summary") or "")),
            run_id=run_id,
            card_id=card_id,
        )
        return {
            "dissent": self._public(row),
            "blocks": False,
            "pushed": False,
            "deduped": False,
            "collapsed": False,
            "attached": attached,
            "risk": {"p_harm": parsed["p_harm"], "severity": parsed["severity"], "r": risk},
        }

    def _insert(
        self,
        ns: str,
        subject: dict[str, Any],
        domain: str,
        decision_kind: str,
        decision_id: str,
        parsed: dict[str, Any],
        weight: float,
        risk: float,
        state: str,
        now: datetime,
        due: datetime,
        job_id: str | None,
        card_id: str | None,
        run_id: str | None,
    ) -> dict[str, Any]:
        dissent_id = str(ULID())
        paths = _paths(subject.get("revise_change") if isinstance(subject.get("revise_change"), str) else None)
        confidence = signal(
            [{"kind": "model_selfreport", "value": max(0.0, 1.0 - parsed["p_harm"]), "weight": 0.15}]
        )
        casts = ", ".join("%s::jsonb" if column in {"paths", "confidence"} else "%s" for column in _COLUMNS)
        self.conn.execute(
            f"""
            INSERT INTO lar.dissents (
              {", ".join(_COLUMNS)}
            ) VALUES (
              {casts}
            )
            """,
            (
                dissent_id,
                ns,
                run_id,
                now,
                domain,
                decision_kind,
                decision_id,
                parsed["concern"],
                parsed["weakness_kind"],
                parsed["cite_uri"],
                parsed["cite_quote"],
                json.dumps(paths),
                parsed["p_harm"],
                parsed["severity"],
                risk,
                weight,
                json.dumps(confidence),
                state,
                None,
                "pending",
                None,
                None,
                None,
                state == "suppressed_urgency",
                0,
                card_id,
                job_id,
                due,
            ),
        )
        stored = self._by_id(ns, dissent_id)
        if stored is None:
            raise DissentError("not_recorded", 500)
        return stored

    def _kept(self, row: dict[str, Any], *, deduped: bool, collapsed: bool) -> dict[str, Any]:
        return {
            "dissent": self._public(row),
            "blocks": False,
            "pushed": False,
            "deduped": deduped,
            "collapsed": collapsed,
            "attached": False,
        }

    def _none(self, parsed: dict[str, Any] | None) -> dict[str, Any]:
        risk = None
        if parsed is not None:
            risk = {
                "p_harm": parsed["p_harm"],
                "severity": parsed["severity"],
                "r": parsed["p_harm"] * parsed["severity"],
            }
        return {
            "dissent": None,
            "blocks": False,
            "pushed": False,
            "deduped": False,
            "collapsed": False,
            "attached": False,
            "risk": risk,
        }

    def _weight(self, ns: str, domain: str, weakness_kind: str) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT w, floor, tolerance_lineage_id
            FROM lar.dissent_weights
            WHERE ns = %s AND domain = %s AND weakness_kind = %s
            """,
            (ns, domain, weakness_kind),
        ).fetchone()
        if row is None:
            return {"w": DEFAULT_W, "floor": DEFAULT_FLOOR, "tolerance_lineage_id": None}
        return {"w": float(row[0]), "floor": float(row[1]), "tolerance_lineage_id": row[2]}

    def _save_weight(self, ns: str, domain: str, weakness_kind: str, w: float, floor: float) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.dissent_weights (ns, domain, weakness_kind, w, floor)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (ns, domain, weakness_kind)
            DO UPDATE SET w = EXCLUDED.w, floor = EXCLUDED.floor
            """,
            (ns, domain, weakness_kind, w, floor),
        )

    def _tolerance(self, ns: str, domain: str) -> dict[str, Any] | None:
        rows = self.conn.execute(
            "SELECT w FROM lar.dissent_weights WHERE ns = %s AND domain = %s",
            (ns, domain),
        ).fetchall()
        if not rows:
            return None
        mean = sum(float(row[0]) for row in rows) / len(rows)
        if mean <= 0:
            return None
        value = TAU / mean
        statement = f"risk_tolerance {domain} {value:.6f}"
        recorded = None
        if self.memory is not None:
            fields = {
                "kind": "preference",
                "authority": "inferred",
                "statement": statement,
                "structured": {"domain": domain, "tolerance": value, "tau": TAU, "mean_w": mean},
                "subject_refs": [f"domain-{domain}"],
                "sensitivity": "personal",
                "privacy_class": "local_only",
                "confidence": 0.6,
                "source": {"type": "owner"},
                "supersession_reason": "changed_in_world",
            }
            lineage = self._lineage(ns, domain)
            if lineage:
                recorded = self.memory.supersede(
                    ns,
                    lineage,
                    statement,
                    "changed_in_world",
                    "inferred",
                    kind="preference",
                    fields=fields,
                )
            else:
                recorded = self.memory.propose(ns, fields)
            if recorded.get("status") != "proposed":
                raise DissentError("preference_not_proposed", 409)
            self._save_lineage(ns, domain, str(recorded["lineage_id"]))
        return {
            "domain": domain,
            "value": value,
            "mean_w": mean,
            "status": "proposed",
            "version": None if recorded is None else recorded.get("version"),
            "lineage_id": None if recorded is None else recorded.get("lineage_id"),
            "recorded": recorded is not None,
        }

    def _lineage(self, ns: str, domain: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT tolerance_lineage_id
            FROM lar.dissent_weights
            WHERE ns = %s AND domain = %s AND tolerance_lineage_id IS NOT NULL
            LIMIT 1
            """,
            (ns, domain),
        ).fetchone()
        return str(row[0]) if row else None

    def _save_lineage(self, ns: str, domain: str, lineage_id: str) -> None:
        self.conn.execute(
            """
            UPDATE lar.dissent_weights
            SET tolerance_lineage_id = %s
            WHERE ns = %s AND domain = %s
            """,
            (lineage_id, ns, domain),
        )

    def _by_decision(self, ns: str, decision_kind: str, decision_id: str) -> dict[str, Any] | None:
        return self._fetch(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.dissents
            WHERE ns = %s AND decision_kind = %s AND decision_id = %s
            """,
            (ns, decision_kind, decision_id),
        )

    def _by_id(self, ns: str, dissent_id: str) -> dict[str, Any] | None:
        return self._fetch(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.dissents WHERE ns = %s AND dissent_id = %s",
            (ns, dissent_id),
        )

    def _lock(self, ns: str, dissent_id: str) -> dict[str, Any] | None:
        return self._fetch(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.dissents
            WHERE ns = %s AND dissent_id = %s
            FOR UPDATE
            """,
            (ns, dissent_id),
        )

    def _bump(self, ns: str, dissent_id: str) -> dict[str, Any]:
        self.conn.execute(
            """
            UPDATE lar.dissents
            SET repeat_count = repeat_count + 1
            WHERE ns = %s AND dissent_id = %s
            """,
            (ns, dissent_id),
        )
        row = self._by_id(ns, dissent_id)
        if row is None:
            raise DissentError("not_found", 404)
        return row

    def _recent_pattern(self, ns: str, domain: str, weakness_kind: str, since: datetime) -> dict[str, Any] | None:
        return self._fetch(
            f"""
            SELECT {", ".join(_COLUMNS)}
            FROM lar.dissents
            WHERE ns = %s AND domain = %s AND weakness_kind = %s AND created_at >= %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (ns, domain, weakness_kind, since),
        )

    def _fetch(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        row = self.conn.execute(sql, params).fetchone()
        if row is None:
            return None
        mapped = dict(zip(_COLUMNS, row))
        mapped["paths"] = _json(mapped["paths"])
        mapped["confidence"] = _json(mapped["confidence"])
        return mapped

    def _attach(self, ns: str, card_id: str | None, block: dict[str, Any]) -> bool:
        if not card_id:
            return False
        found = self.conn.execute(
            "SELECT card FROM lar.cards WHERE ns = %s AND card_id = %s",
            (ns, card_id),
        ).fetchone()
        if found is None:
            return False
        card = _json(found[0])
        card["dissent"] = block
        if card.get("motion") == "push":
            card["motion"] = "none"
        self.conn.execute(
            """
            UPDATE lar.cards
            SET card = %s::jsonb, updated_seq = updated_seq + 1, updated_at = %s
            WHERE ns = %s AND card_id = %s
            """,
            (json.dumps(card), self.now(), ns, card_id),
        )
        return True

    def _strip_card(self, ns: str, card_id: str | None, dissent_id: str) -> None:
        if not card_id:
            return
        found = self.conn.execute(
            "SELECT card FROM lar.cards WHERE ns = %s AND card_id = %s",
            (ns, card_id),
        ).fetchone()
        if found is None:
            return
        card = _json(found[0])
        block = card.get("dissent")
        if isinstance(block, dict) and block.get("dissent_id") == dissent_id:
            card.pop("dissent", None)
        ids = [item for item in card.get("suppressed_dissent_ids") or [] if isinstance(item, str)]
        if dissent_id not in ids:
            ids.append(dissent_id)
        card["suppressed_dissent_ids"] = ids
        self.conn.execute(
            """
            UPDATE lar.cards
            SET card = %s::jsonb, updated_seq = updated_seq + 1, updated_at = %s
            WHERE ns = %s AND card_id = %s
            """,
            (json.dumps(card), self.now(), ns, card_id),
        )

    def _append_review_id(self, ns: str, card_id: str | None, dissent_id: str) -> None:
        if not card_id:
            return
        found = self.conn.execute(
            "SELECT card FROM lar.cards WHERE ns = %s AND card_id = %s",
            (ns, card_id),
        ).fetchone()
        if found is None:
            return
        card = _json(found[0])
        ids = [item for item in card.get("suppressed_dissent_ids") or [] if isinstance(item, str)]
        if dissent_id not in ids:
            ids.append(dissent_id)
        card["suppressed_dissent_ids"] = ids
        self.conn.execute(
            """
            UPDATE lar.cards
            SET card = %s::jsonb, updated_seq = updated_seq + 1, updated_at = %s
            WHERE ns = %s AND card_id = %s
            """,
            (json.dumps(card), self.now(), ns, card_id),
        )

    def _touch_card_choice(self, ns: str, row: dict[str, Any], choice: str) -> None:
        card_id = row.get("card_id")
        if not card_id:
            return
        found = self.conn.execute(
            "SELECT card FROM lar.cards WHERE ns = %s AND card_id = %s",
            (ns, card_id),
        ).fetchone()
        if found is None:
            return
        card = _json(found[0])
        block = card.get("dissent")
        if not isinstance(block, dict) or block.get("dissent_id") != row["dissent_id"]:
            return
        block["state"] = "resolved"
        block["shown"] = False
        block["owner_choice"] = choice
        card["dissent"] = block
        self.conn.execute(
            """
            UPDATE lar.cards
            SET card = %s::jsonb, updated_seq = updated_seq + 1, updated_at = %s
            WHERE ns = %s AND card_id = %s
            """,
            (json.dumps(card), self.now(), ns, card_id),
        )

    def _activity(
        self,
        ns: str,
        subject: str,
        envelope: dict[str, Any],
        actor: str,
        side: str,
        outcome: str,
        why: str,
        run_id: str | None,
        secrets: tuple[str, ...],
    ) -> None:
        activity_id = str(ULID())
        moment = self.now()
        stored_run = run_id if isinstance(run_id, str) and _ULID.fullmatch(run_id) else None
        view = {
            "activity_id": activity_id,
            "ns": ns,
            "time": stamp(moment),
            "run_id": stored_run,
            "actor": actor,
            "action": envelope["type"],
            "target": subject,
            "side_effect_class": side,
            "outcome": outcome,
            "why": why,
            "event_id": envelope["id"],
        }
        self._refuse_content(view, secrets)
        self.conn.execute(
            """
            INSERT INTO lar.activity (
              activity_id, ns, time, run_id, actor, action, target, side_effect_class,
              outcome, why, undo, event_id
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s::jsonb, %s
            )
            """,
            (
                activity_id,
                ns,
                moment,
                stored_run,
                actor,
                envelope["type"],
                subject,
                side,
                outcome,
                why,
                json.dumps({"available": False}),
                envelope["id"],
            ),
        )
        self.activity.append(view)

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        due = row.get("outcome_due_at")
        return {
            "dissent_id": row["dissent_id"],
            "domain": row["domain"],
            "decision_ref": {"kind": row["decision_kind"], "id": row["decision_id"]},
            "concern": row["concern"],
            "weakness": {
                "kind": row["weakness_kind"],
                "cite": {"uri": row["cite_uri"], "quote": row.get("cite_quote")},
            },
            "paths": row["paths"],
            "risk": {"p_harm": float(row["p_harm"]), "severity": float(row["severity"]), "r": float(row["r"])},
            "weight_at_time": float(row["weight_at_time"]),
            "state": row["state"],
            "owner_choice": row.get("owner_choice"),
            "outcome": {"status": row["outcome_status"]},
            "repeat_count": int(row["repeat_count"]),
            "card_id": row.get("card_id"),
            "job_id": row.get("job_id"),
            "outcome_due_at": stamp(due) if isinstance(due, datetime) else None,
            "blocks": False,
        }

    def _block(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "dissent_id": row["dissent_id"],
            "concern": row["concern"],
            "weakness": {
                "kind": row["weakness_kind"],
                "cite": {"uri": row["cite_uri"], "quote": row.get("cite_quote")},
            },
            "paths": row["paths"],
            "state": row["state"],
            "shown": row["state"] == "shown",
        }

    def _refuse_content(self, payload: Any, secrets: tuple[str, ...]) -> None:
        blob = json.dumps(payload, sort_keys=True, default=str)
        if isinstance(payload, dict) and payload.get("data") not in (None, {}):
            if "data" in payload and payload["data"] != {}:
                raise DissentError("event_has_content", 500)
        for secret in secrets:
            if secret and len(secret) >= 8 and secret in blob:
                raise DissentError("event_has_content", 500)


def _parse_time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str):
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    raise DissentError("bad_time", 400)
