"""Card projector. Bus events become cards; card text is rendered at read time.

Human gates: every running call has Cancel (item 6); needs_you cards carry
Confirm, Edit, and Dismiss (item 8); motion is presentation only (item 10).
Event data stays content-free. Title, body, and previews are not stored on
the bus or in Redis.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

STREAM_GROUP = "ui"
PARTIAL_MIN_S = 0.1
PROGRESS_MIN_S = 0.25
TERMINAL = frozenset({"settled", "failed", "cancelled"})
KINDS = frozenset({"answer", "tool", "proposal", "plan", "notice", "digest"})
STATES = frozenset({"pending", "streaming", "partial", "settled", "failed", "needs_you", "cancelled"})
MOTIONS = frozenset({"none", "pulse", "caret", "attention_once"})
CODE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
REF = re.compile(r"^lar://[a-z_]+/[0-9A-Za-z_-]+(#[0-9A-Za-z_.-]+)?$")
KEYFRAMES = re.compile(r"@keyframes\s+([A-Za-z0-9_-]+)")
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)

FAILURE_SENTENCE = {
    "POLICY_DENIED": "Policy denied that action.",
    "NEEDS_CONFIRMATION": "That action needs your confirmation.",
    "TOOL_UNAVAILABLE": "That tool is unavailable.",
    "TIMEOUT": "That call timed out.",
    "RATE_LIMITED": "That call was rate limited.",
    "BUDGET_EXHAUSTED": "The budget for that call is exhausted.",
    "PROVIDER_ERROR": "The provider returned an error.",
    "VERIFICATION_FAILED": "The result could not be verified.",
    "PRIVACY_BLOCKED": "Privacy rules blocked that call.",
    "INPUT_INVALID": "The input was not valid.",
    "PROMPT_INJECTION_SUSPECTED": "That call looked like prompt injection.",
    "PRIVILEGE_FORBIDDEN": "That privilege is forbidden.",
    "NETWORK_UNPROTECTED": "The network path is unprotected.",
    "MIGRATION_BLOCKED": "A migration check blocked that call.",
    "STORAGE_PRESSURE": "Storage pressure blocked that call.",
    "AUTHORSHIP_BOUNDARY": "The authorship boundary blocked that call.",
    "CONTEXT_INSUFFICIENT": "There is not enough context for that call.",
    "UNKNOWN": "That call failed.",
}

TITLES = {
    "answer.pending": "On it",
    "answer.streaming": "Answering",
    "answer.settled": "Answer",
    "answer.cancelled": "Cancelled",
    "tool.requested": "Working on a tool call",
    "tool.running": "Still working",
    "tool.partial": "Partial result",
    "tool.settled": "Finished",
    "tool.failed": "Could not finish",
    "tool.cancelled": "Cancelled",
    "proposal.needs_you": "Needs you",
    "proposal.settled": "Done",
    "delivery.sent": "Update",
    "delivery.deferred": "Held for later",
}

STORED_KEYS = (
    "card_id",
    "run_id",
    "thread_id",
    "kind",
    "state",
    "title_code",
    "body_ref",
    "fields",
    "progress",
    "artifacts",
    "actions",
    "part_refs",
    "failure_class",
    "proposal_id",
    "call_id",
    "motion",
    "sources",
    "content_trust",
    "updated_seq",
    "updated_at",
)


def lint_reduced_motion(region: str) -> list[str]:
    """Fail when the Live panel animates anything except .lar-motion-* classes."""
    errors: list[str] = []
    if "prefers-reduced-motion" not in region:
        errors.append("missing prefers-reduced-motion")
    if "animation: none" not in region and "animation:none" not in region:
        errors.append("reduced motion does not disable animation")
    for match in KEYFRAMES.finditer(region):
        name = match.group(1)
        if not name.startswith("lar-motion-"):
            errors.append(f"@keyframes {name} outside .lar-motion-*")
    for match in RULE.finditer(region):
        selector = match.group(1)
        body = match.group(2)
        if "@keyframes" in selector:
            continue
        if re.search(r"animation\s*:", body) and ".lar-motion-" not in selector:
            errors.append(f"animation outside .lar-motion-*: {selector.strip()[:80]}")
    return errors


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock_value(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _code(value: Any) -> str | None:
    if isinstance(value, str) and CODE.fullmatch(value):
        return value
    return None


def _ref(value: Any) -> str | None:
    if isinstance(value, str) and REF.fullmatch(value):
        return value
    return None


def stored_card(card: dict[str, Any]) -> dict[str, Any]:
    return {key: card.get(key) for key in STORED_KEYS}


class Projector:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.clock = clock
        self.publish = publish
        self.cards: dict[str, dict[str, Any]] = {}
        self.by_call: dict[tuple[str, str], str] = {}
        self.by_proposal: dict[tuple[str, str], str] = {}
        self.by_run: dict[tuple[str, str], str] = {}
        self.by_delivery: dict[tuple[str, str], str] = {}
        self.log: list[dict[str, Any]] = []
        self.bodies: dict[str, bytes] = {}
        self.shredded: set[str] = set()
        self._partial_at: dict[str, datetime] = {}
        self._progress_at: dict[str, datetime] = {}
        self.dirty: list[str] = []
        self._cursor = 0

    def now(self) -> datetime:
        return _clock_value(self.clock)

    def apply(self, envelope: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            return self._apply(envelope)
        finally:
            self.publish_pending()

    def publish_pending(self) -> list[dict[str, Any]]:
        pending = self.log[self._cursor :]
        if self.publish is None:
            return pending
        for event in pending:
            self.publish(event)
        self._cursor = len(self.log)
        return pending

    def _apply(self, envelope: dict[str, Any]) -> list[dict[str, Any]]:
        if not envelope.get("namespace"):
            raise ValueError("namespace required")
        event_type = str(envelope.get("type") or "")
        data = envelope.get("data") or {}
        if not isinstance(data, dict):
            return []
        ns = str(envelope["namespace"])
        if event_type == "lar.agent.run.started":
            return self._open_answer(ns, envelope)
        if event_type == "lar.agent.run.finished":
            return self._finish_answer(ns, envelope)
        if event_type.startswith("lar.agent.tool.call."):
            return self._tool(ns, envelope, event_type, data)
        if event_type.startswith("lar.agent.proposal."):
            return self._proposal(ns, envelope, event_type, data)
        if event_type.startswith("lar.sched.delivery."):
            return self._delivery(ns, envelope, event_type)
        return []

    def show_needs_you(self, ns: str, run_id: str, proposal_id: str) -> list[dict[str, Any]]:
        """A stream-side proposal. Confirm still happens on the gateway, not here."""
        card = self._run_card(ns, run_id) or self._new(ns, "proposal", run_id, None)
        previous = None if card["card_id"] not in self.cards else card["state"]
        opened = card["card_id"] not in self.cards
        card["kind"] = "proposal"
        card["proposal_id"] = proposal_id
        card["state"] = "needs_you"
        card["motion"] = "attention_once"
        card["title_code"] = "proposal.needs_you"
        card["actions"] = _proposal_actions(proposal_id)
        self.by_proposal[(ns, proposal_id)] = card["card_id"]
        self.by_run[(ns, run_id)] = card["card_id"]
        events = self._commit(card, previous_state=previous, opened=opened, event_type="lar.ui.card.needs_you")
        self.publish_pending()
        return events

    def note_body(self, ns: str, card_id: str, plaintext: bytes, *, kek: bytes | None = None, conn: Any = None) -> str:
        card = self.cards[card_id]
        if card["ns"] != ns:
            raise ValueError("namespace required")
        body_id = _ulid()
        ref = f"lar://card_bodies/{body_id}"
        if conn is not None and kek is not None:
            _insert_body(conn, ns, body_id, card_id, plaintext, kek)
        else:
            self.bodies[body_id] = plaintext
        card["body_ref"] = ref
        self._touch(card)
        self.dirty.append(card_id)
        event = self._envelope(
            "lar.ui.thread.appended",
            card,
            data={},
            data_ref=ref,
        )
        self._emit(event)
        self.publish_pending()
        return ref

    def shred_body(self, ns: str, ref: str, *, conn: Any = None) -> None:
        body_id = ref.rsplit("/", 1)[-1]
        if conn is not None:
            _shred_body(conn, ns, body_id)
        self.bodies.pop(body_id, None)
        self.shredded.add(body_id)
        for card in self.cards.values():
            if card.get("body_ref") == ref and card["ns"] == ns:
                card["body_ref"] = None

    def resolve(self, ns: str, ref: str | None, *, conn: Any = None, kek: bytes | None = None) -> str | None:
        if not ref or not ref.startswith("lar://card_bodies/"):
            return None
        body_id = ref.rsplit("/", 1)[-1]
        if body_id in self.shredded:
            return None
        if conn is not None and kek is not None:
            raw = _read_body(conn, ns, body_id, kek)
            if raw is None:
                return None
            return raw.decode("utf-8")
        raw = self.bodies.get(body_id)
        if raw is None:
            return None
        return raw.decode("utf-8")

    def render(self, card: dict[str, Any], *, conn: Any = None, kek: bytes | None = None) -> dict[str, Any]:
        title = TITLES.get(card.get("title_code") or "", "Update")
        body = ""
        if card.get("state") == "failed":
            body = FAILURE_SENTENCE.get(card.get("failure_class") or "", FAILURE_SENTENCE["UNKNOWN"])
        elif card.get("body_ref"):
            body = self.resolve(card["ns"], card.get("body_ref"), conn=conn, kek=kek) or ""
        progress = card.get("progress")
        rendered_progress = None
        if isinstance(progress, dict):
            label = str(progress.get("label_code") or "").replace("_", " ")
            rendered_progress = {
                "done": progress.get("done"),
                "total": progress.get("total"),
                "label": label,
            }
        fields = []
        for field in card.get("fields") or []:
            if not isinstance(field, dict):
                continue
            fields.append({
                "label": str(field.get("label_code") or "").replace("_", " "),
                "value": str(field.get("value_code") or ""),
            })
        actions = []
        for action in card.get("actions") or []:
            if not isinstance(action, dict):
                continue
            actions.append({
                "id": action.get("id"),
                "label": _action_label(action.get("kind")),
                "kind": action.get("kind"),
                "proposal_id": action.get("proposal_id"),
                "call_id": action.get("call_id"),
                "confirm_token_ref": action.get("confirm_token_ref"),
            })
        return {
            "card_id": card["card_id"],
            "run_id": card.get("run_id"),
            "thread_id": card.get("thread_id"),
            "kind": card["kind"],
            "state": card["state"],
            "title": title,
            "body_md": body,
            "fields": fields,
            "progress": rendered_progress,
            "artifacts": [
                {"kind": item.get("kind"), "uri": item.get("data_ref")}
                for item in (card.get("artifacts") or [])
                if isinstance(item, dict)
            ],
            "actions": actions,
            "sources": [
                {"title": "source", "uri": item.get("data_ref"), "trust": item.get("trust") or "untrusted"}
                for item in (card.get("sources") or [])
                if isinstance(item, dict)
            ],
            "motion": card.get("motion") or "none",
            "updated_seq": card.get("updated_seq"),
            "updated_at": card.get("updated_at"),
        }

    def list_cards(self, ns: str, state: str | None = None) -> list[dict[str, Any]]:
        rows = [card for card in self.cards.values() if card["ns"] == ns]
        if state:
            rows = [card for card in rows if card["state"] == state]
        rows.sort(key=lambda card: (card.get("updated_at") or "", card["card_id"]))
        return rows

    def replay(self, ns: str, since: str | None) -> list[dict[str, Any]]:
        rows = [event for event in self.log if event.get("namespace") == ns]
        if since:
            rows = [event for event in rows if str(event.get("id") or "") > since]
        return rows

    def handle(self, redis: Any, msg_id: str, envelope: dict[str, Any], *, conn: Any = None) -> list[dict[str, Any]]:
        """Fold one stream message. XACK only after the card write and the event write."""
        from lar_bus import STREAM

        saved = self.publish
        self.publish = None
        try:
            events = self.apply(envelope)
        finally:
            self.publish = saved
        if conn is not None:
            self.persist_dirty(conn)
        if saved is not None:
            for event in events:
                saved(event)
        self._cursor = len(self.log)
        redis.xack(STREAM, STREAM_GROUP, msg_id)
        return events

    def persist_dirty(self, conn: Any) -> None:
        seen: set[str] = set()
        for card_id in self.dirty:
            if card_id in seen or card_id not in self.cards:
                continue
            seen.add(card_id)
            _upsert_card(conn, self.cards[card_id])
        self.dirty.clear()

    def _tool(self, ns: str, envelope: dict[str, Any], event_type: str, data: dict[str, Any]) -> list[dict[str, Any]]:
        call_id = data.get("call_id")
        if not isinstance(call_id, str):
            return []
        correlation = envelope.get("correlation") or {}
        run_id = correlation.get("run_id")
        thread_id = correlation.get("thread_id")
        card = self._call_card(ns, call_id)
        opened = card is None
        if card is None:
            card = self._new(ns, "tool", run_id if isinstance(run_id, str) else None, thread_id)
            card["call_id"] = call_id
            self.by_call[(ns, call_id)] = card["card_id"]
        previous = None if opened else card["state"]
        name = event_type.rsplit(".", 1)[-1]
        if not opened and card["state"] in TERMINAL and name not in ("failed", "cancelled", "completed"):
            return []
        if name == "requested":
            card["state"] = "pending"
            card["motion"] = "pulse"
            card["title_code"] = "tool.requested"
            tool = _code(data.get("tool"))
            if tool:
                card["fields"] = [{"label_code": "tool", "value_code": tool}]
            card["actions"] = _cancel_actions(call_id)
            card["content_trust"] = "untrusted"
        elif name in ("started", "progress"):
            if card["state"] in TERMINAL:
                return []
            card["state"] = "streaming"
            card["motion"] = "caret"
            card["title_code"] = "tool.running"
            progress = _progress(data, card.get("progress"))
            card["progress"] = progress
            if name == "progress" and not self._due(self._progress_at, card["card_id"], PROGRESS_MIN_S):
                self._touch(card)
                self.dirty.append(card["card_id"])
                return []
            if name == "progress":
                self._progress_at[card["card_id"]] = self.now()
            card["actions"] = _cancel_actions(call_id)
        elif name == "partial":
            if card["state"] in TERMINAL:
                return []
            ref = _ref(data.get("data_ref"))
            if ref and ref not in card["part_refs"]:
                card["part_refs"].append(ref)
            card["state"] = "partial"
            card["motion"] = "caret"
            card["title_code"] = "tool.partial"
            card["content_trust"] = "untrusted"
            card["actions"] = _cancel_actions(call_id)
            if not self._due(self._partial_at, card["card_id"], PARTIAL_MIN_S):
                self._touch(card)
                self.dirty.append(card["card_id"])
                return []
            self._partial_at[card["card_id"]] = self.now()
        elif name == "artifact":
            ref = _ref(data.get("data_ref"))
            kind = data.get("kind") if data.get("kind") in ("table", "chart", "file", "draft", "proposal") else "file"
            if ref:
                card["artifacts"].append({"kind": kind, "data_ref": ref})
        elif name == "completed":
            card["state"] = "settled"
            card["motion"] = "none"
            card["title_code"] = "tool.settled"
            card["actions"] = []
            ref = _ref(data.get("result_ref"))
            if ref:
                card["sources"] = [{"data_ref": ref, "trust": "untrusted"}]
        elif name == "failed":
            card["state"] = "failed"
            card["motion"] = "none"
            card["title_code"] = "tool.failed"
            card["failure_class"] = data.get("failure_class") if data.get("failure_class") in FAILURE_SENTENCE else "UNKNOWN"
            card["actions"] = []
        elif name == "cancelled":
            card["state"] = "cancelled"
            card["motion"] = "none"
            card["title_code"] = "tool.cancelled"
            card["actions"] = []
        elif name == "decided":
            decision = data.get("decision")
            proposal_id = data.get("proposal_id")
            if decision in ("allow_as_proposal", "require_confirmation") and isinstance(proposal_id, str):
                card["kind"] = "proposal"
                card["proposal_id"] = proposal_id
                card["state"] = "needs_you"
                card["motion"] = "attention_once"
                card["title_code"] = "proposal.needs_you"
                card["actions"] = _proposal_actions(proposal_id)
                self.by_proposal[(ns, proposal_id)] = card["card_id"]
        else:
            return []
        return self._commit(card, previous_state=previous, opened=opened)

    def _proposal(self, ns: str, envelope: dict[str, Any], event_type: str, data: dict[str, Any]) -> list[dict[str, Any]]:
        proposal_id = data.get("proposal_id")
        if not isinstance(proposal_id, str):
            return []
        correlation = envelope.get("correlation") or {}
        call_id = correlation.get("call_id")
        card = self._proposal_card(ns, proposal_id)
        if card is None and isinstance(call_id, str):
            card = self._call_card(ns, call_id)
        opened = card is None
        if card is None:
            run_id = correlation.get("run_id")
            card = self._new(ns, "proposal", run_id if isinstance(run_id, str) else None, correlation.get("thread_id"))
        previous = None if opened else card["state"]
        card["kind"] = "proposal"
        card["proposal_id"] = proposal_id
        self.by_proposal[(ns, proposal_id)] = card["card_id"]
        name = event_type.rsplit(".", 1)[-1]
        if name == "created":
            card["state"] = "needs_you"
            card["motion"] = "attention_once"
            card["title_code"] = "proposal.needs_you"
            card["actions"] = _proposal_actions(proposal_id)
        elif name == "executed":
            card["state"] = "settled"
            card["motion"] = "none"
            card["title_code"] = "proposal.settled"
            card["actions"] = []
        elif name in ("rejected", "expired"):
            card["state"] = "cancelled"
            card["motion"] = "none"
            card["title_code"] = "tool.cancelled"
            card["actions"] = []
        elif name == "confirmed":
            return []
        else:
            return []
        return self._commit(card, previous_state=previous, opened=opened)

    def _delivery(self, ns: str, envelope: dict[str, Any], event_type: str) -> list[dict[str, Any]]:
        key = str(envelope.get("id") or "")
        if not key or (ns, key) in self.by_delivery:
            return []
        card = self._new(ns, "notice", None, None)
        self.by_delivery[(ns, key)] = card["card_id"]
        if event_type.endswith(".deferred"):
            card["state"] = "pending"
            card["motion"] = "pulse"
            card["title_code"] = "delivery.deferred"
        else:
            card["state"] = "settled"
            card["motion"] = "none"
            card["title_code"] = "delivery.sent"
        card["kind"] = "digest" if event_type.endswith(".sent") else "notice"
        return self._commit(card, previous_state=None, opened=True)

    def _open_answer(self, ns: str, envelope: dict[str, Any]) -> list[dict[str, Any]]:
        correlation = envelope.get("correlation") or {}
        run_id = correlation.get("run_id") or envelope.get("subject")
        if not isinstance(run_id, str):
            return []
        existing = self._run_card(ns, run_id)
        if existing is not None:
            return []
        card = self._new(ns, "answer", run_id, correlation.get("thread_id"))
        card["state"] = "pending"
        card["motion"] = "pulse"
        card["title_code"] = "answer.pending"
        card["actions"] = [{"id": "cancel", "label_code": "cancel", "kind": "cancel", "call_id": None, "proposal_id": None, "confirm_token_ref": None}]
        self.by_run[(ns, run_id)] = card["card_id"]
        return self._commit(card, previous_state=None, opened=True)

    def _finish_answer(self, ns: str, envelope: dict[str, Any]) -> list[dict[str, Any]]:
        correlation = envelope.get("correlation") or {}
        run_id = correlation.get("run_id")
        if not isinstance(run_id, str):
            return []
        card = self._run_card(ns, run_id)
        if card is None or card["state"] in TERMINAL or card["state"] == "needs_you":
            return []
        data = envelope.get("data") or {}
        previous = card["state"]
        if data.get("status") in ("error", "timeout", "aborted_shutdown"):
            card["state"] = "failed" if data.get("status") != "aborted_shutdown" else "cancelled"
            card["motion"] = "none"
            card["title_code"] = "answer.cancelled" if card["state"] == "cancelled" else "tool.failed"
            if card["state"] == "failed":
                card["failure_class"] = "UNKNOWN"
        else:
            card["state"] = "settled"
            card["motion"] = "none"
            card["title_code"] = "answer.settled"
        card["actions"] = []
        return self._commit(card, previous_state=previous, opened=False)

    def cancel_call(self, ns: str, call_id: str) -> list[dict[str, Any]]:
        card = self._call_card(ns, call_id)
        if card is None or card["state"] in TERMINAL:
            return []
        previous = card["state"]
        card["state"] = "cancelled"
        card["motion"] = "none"
        card["title_code"] = "tool.cancelled"
        card["actions"] = []
        events = self._commit(card, previous_state=previous, opened=False)
        self.publish_pending()
        return events

    def cancel_run(self, ns: str, run_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for card in list(self.cards.values()):
            if card["ns"] == ns and card.get("run_id") == run_id and card["state"] not in TERMINAL and card["state"] != "needs_you":
                previous = card["state"]
                card["state"] = "cancelled"
                card["motion"] = "none"
                card["title_code"] = "answer.cancelled" if card["kind"] == "answer" else "tool.cancelled"
                card["actions"] = []
                events.extend(self._commit(card, previous_state=previous, opened=False))
        self.publish_pending()
        return events

    def _call_card(self, ns: str, call_id: str) -> dict[str, Any] | None:
        card_id = self.by_call.get((ns, call_id))
        return self.cards.get(card_id) if card_id else None

    def _proposal_card(self, ns: str, proposal_id: str) -> dict[str, Any] | None:
        card_id = self.by_proposal.get((ns, proposal_id))
        return self.cards.get(card_id) if card_id else None

    def _run_card(self, ns: str, run_id: str) -> dict[str, Any] | None:
        card_id = self.by_run.get((ns, run_id))
        return self.cards.get(card_id) if card_id else None

    def _due(self, table: dict[str, datetime], card_id: str, minimum: float) -> bool:
        last = table.get(card_id)
        if last is None:
            return True
        return (self.now() - last).total_seconds() >= minimum

    def _new(self, ns: str, kind: str, run_id: str | None, thread_id: Any) -> dict[str, Any]:
        if kind not in KINDS:
            kind = "notice"
        return {
            "card_id": _ulid(),
            "ns": ns,
            "run_id": run_id,
            "thread_id": thread_id if isinstance(thread_id, str) else None,
            "kind": kind,
            "state": "pending",
            "title_code": "answer.pending",
            "body_ref": None,
            "fields": [],
            "progress": None,
            "artifacts": [],
            "actions": [],
            "part_refs": [],
            "failure_class": None,
            "proposal_id": None,
            "call_id": None,
            "motion": "pulse",
            "sources": [],
            "content_trust": "trusted",
            "updated_seq": 0,
            "updated_at": _stamp(self.now()),
        }

    def _touch(self, card: dict[str, Any]) -> None:
        card["updated_seq"] = int(card.get("updated_seq") or 0) + 1
        card["updated_at"] = _stamp(self.now())

    def _commit(
        self,
        card: dict[str, Any],
        *,
        previous_state: str | None,
        opened: bool,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        if card["state"] not in STATES:
            raise ValueError("card state")
        if card["motion"] not in MOTIONS:
            card["motion"] = "none"
        self._touch(card)
        self.cards[card["card_id"]] = card
        self.dirty.append(card["card_id"])
        chosen = event_type or _ui_type(previous_state, card["state"], opened)
        event = self._envelope(chosen, card, data={"card_id": card["card_id"], "kind": card["kind"], "state": card["state"]})
        self._emit(event)
        return [event]

    def _envelope(self, event_type: str, card: dict[str, Any], *, data: dict[str, Any], data_ref: str | None = None) -> dict[str, Any]:
        from lar_bus import new_envelope

        correlation: dict[str, Any] = {}
        if card.get("run_id"):
            correlation["run_id"] = card["run_id"]
        if card.get("call_id"):
            correlation["call_id"] = card["call_id"]
        if card.get("thread_id"):
            correlation["thread_id"] = card["thread_id"]
        return new_envelope(
            type=event_type,
            source="lar://core/projector",
            namespace=card["ns"],
            actor={"kind": "lar", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=card["card_id"],
            seq=int(card.get("updated_seq") or 1),
            correlation=correlation or None,
            idempotency_key=f"{card['card_id']}.{card.get('updated_seq')}.{event_type.rsplit('.', 1)[-1]}",
            data_ref=data_ref,
            ui={"card_id": card["card_id"], "render": "progressive", "priority": "normal"},
        )

    def _emit(self, event: dict[str, Any]) -> None:
        self.log.append(event)
        if self.publish is not None:
            self.publish(event)


def _ui_type(previous: str | None, state: str, opened: bool) -> str:
    if state == "needs_you" and (opened or previous != "needs_you"):
        return "lar.ui.card.needs_you"
    if opened:
        return "lar.ui.card.opened"
    if state in TERMINAL:
        return "lar.ui.card.settled"
    return "lar.ui.card.updated"


def _progress(data: dict[str, Any], current: Any) -> dict[str, Any]:
    base = current if isinstance(current, dict) else {"done": 0, "total": None, "label_code": "working"}
    done = data.get("step", base.get("done"))
    total = data.get("steps_total", base.get("total"))
    label = _code(data.get("label_code")) or base.get("label_code") or "working"
    return {"done": done if isinstance(done, int) else 0, "total": total if isinstance(total, int) else None, "label_code": label}


def _cancel_actions(call_id: str) -> list[dict[str, Any]]:
    return [{
        "id": "cancel",
        "label_code": "cancel",
        "kind": "cancel",
        "call_id": call_id,
        "proposal_id": None,
        "confirm_token_ref": None,
    }]


def _proposal_actions(proposal_id: str) -> list[dict[str, Any]]:
    ref = f"lar://proposals/{proposal_id}#nonce"
    return [
        {"id": "confirm", "label_code": "confirm", "kind": "confirm", "proposal_id": proposal_id, "call_id": None, "confirm_token_ref": ref},
        {"id": "edit", "label_code": "edit", "kind": "edit", "proposal_id": proposal_id, "call_id": None, "confirm_token_ref": None},
        {"id": "dismiss", "label_code": "dismiss", "kind": "dismiss", "proposal_id": proposal_id, "call_id": None, "confirm_token_ref": None},
    ]


def _action_label(kind: Any) -> str:
    return {"confirm": "Confirm", "edit": "Edit", "dismiss": "Dismiss", "cancel": "Cancel"}.get(str(kind or ""), "Action")


def _assume(conn: Any, namespace: str) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (namespace,))


def _upsert_card(conn: Any, card: dict[str, Any]) -> None:
    payload = json.dumps(stored_card(card), separators=(",", ":"), sort_keys=True)
    with conn.transaction():
        _assume(conn, card["ns"])
        conn.execute(
            """
            INSERT INTO lar.cards (card_id, ns, run_id, state, card, updated_seq, updated_at)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
            ON CONFLICT (card_id) DO UPDATE SET
              state = EXCLUDED.state,
              card = EXCLUDED.card,
              updated_seq = EXCLUDED.updated_seq,
              updated_at = EXCLUDED.updated_at
            """,
            (
                card["card_id"],
                card["ns"],
                card.get("run_id"),
                card["state"],
                payload,
                int(card.get("updated_seq") or 1),
                card.get("updated_at"),
            ),
        )


def _insert_body(conn: Any, ns: str, body_id: str, card_id: str, plaintext: bytes, kek: bytes) -> None:
    import os

    from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_KEYBYTES
    from secrets import _seal, _wrap_dek

    dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
    nonce, ciphertext = _seal(plaintext, dek, ns.encode("utf-8"))
    wrapped = _wrap_dek(dek, kek)
    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.card_bodies (body_id, ns, card_id, ciphertext, nonce, key_wrapped)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (body_id, ns, card_id, ciphertext, nonce, wrapped),
        )


def _read_body(conn: Any, ns: str, body_id: str, kek: bytes) -> bytes | None:
    from secrets import _open, _unwrap_dek

    with conn.transaction():
        _assume(conn, ns)
        row = conn.execute(
            """
            SELECT ciphertext, nonce, key_wrapped
            FROM lar.card_bodies
            WHERE body_id = %s AND ns = %s
            """,
            (body_id, ns),
        ).fetchone()
    if row is None:
        return None
    ciphertext, nonce, wrapped = row
    if not wrapped:
        return None
    dek = _unwrap_dek(bytes(wrapped), kek)
    return _open(bytes(ciphertext), bytes(nonce), dek, ns.encode("utf-8"))


def _shred_body(conn: Any, ns: str, body_id: str) -> None:
    with conn.transaction():
        _assume(conn, ns)
        conn.execute(
            """
            UPDATE lar.card_bodies
            SET ciphertext = %s, nonce = %s, key_wrapped = %s
            WHERE body_id = %s AND ns = %s
            """,
            (b"", b"", b"", body_id, ns),
        )


def format_sse(event: dict[str, Any], rendered: dict[str, Any]) -> str:
    payload = json.dumps({"event_id": event["id"], "card": rendered}, separators=(",", ":"), sort_keys=True)
    return f"id: {event['id']}\nevent: card\ndata: {payload}\n\n"


def heartbeat_frame() -> str:
    return ": heartbeat\n\n"


def sse_frames(
    projector: Projector,
    ns: str,
    since: str | None,
    *,
    heartbeats: int | None = 0,
    conn: Any = None,
    kek: bytes | None = None,
) -> list[str]:
    frames = []
    for event in projector.replay(ns, since):
        card_id = (event.get("ui") or {}).get("card_id") or event.get("subject")
        card = projector.cards.get(card_id) if isinstance(card_id, str) else None
        if card is None or event["type"] == "lar.ui.thread.appended":
            continue
        frames.append(format_sse(event, projector.render(card, conn=conn, kek=kek)))
    if heartbeats:
        for _ in range(heartbeats):
            frames.append(heartbeat_frame())
    return frames


def replay_since_postgres(conn: Any, ns: str, since: str | None) -> list[dict[str, Any]]:
    """Replay card events from lar.events when the id is older than Redis retention."""
    with conn.transaction():
        _assume(conn, ns)
        if since:
            rows = conn.execute(
                """
                SELECT envelope
                FROM lar.events
                WHERE ns = %s
                  AND type LIKE 'lar.ui.card.%%'
                  AND id > %s
                ORDER BY time, id
                """,
                (ns, since),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT envelope
                FROM lar.events
                WHERE ns = %s AND type LIKE 'lar.ui.card.%%'
                ORDER BY time, id
                """,
                (ns,),
            ).fetchall()
    found = []
    for (envelope,) in rows:
        if isinstance(envelope, str):
            envelope = json.loads(envelope)
        found.append(envelope)
    return found
