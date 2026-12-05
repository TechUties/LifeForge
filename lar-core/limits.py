"""Context checks and model-of-you mismatch (item 44).

Human gate: the owner supplies the missing context, or confirms a correction.
An unanswerable check raises a context_insufficient card. A mismatch writes a
supersession proposal. It does not edit the active memory record in place.

Frozen event schemas for these types allow no data fields, so missing[] and
what_would_help[] live on the card and the API result. The bus event is the
signal and points at that card.
"""
from __future__ import annotations

import re
from typing import Any

from ulid import ULID

from confidence import band_for
from lar_bus import new_envelope, validate_envelope

TASK_RULES: dict[str, dict[str, Any]] = {
    "draft_reply": {"slots": ("recipient", "meeting_date"), "needs_sources": True, "min_coverage": 0.5},
    "factual": {"slots": ("claim_subject",), "needs_sources": True, "min_coverage": 0.6},
    "schedule": {"slots": ("meeting_date",), "needs_sources": False, "min_coverage": 0.4},
    "preference": {"slots": ("subject",), "needs_sources": False, "min_coverage": 0.5},
    "status": {"slots": ("subject",), "needs_sources": False, "min_coverage": 0.3},
}
HELP = {
    "recipient": "ask_owner_recipient",
    "meeting_date": "ask_owner_date",
    "claim_subject": "ask_owner_subject",
    "subject": "ask_owner_subject",
    "sources": "connect_source",
    "coverage": "ask_owner_context",
    "confidence": "ask_owner_context",
}
EXTRA_HELP = {"meeting_date": ("connect_calendar",)}
CONTRADICTIONS = {
    ("rhythm_asleep", "active_0600"),
    ("register_formal", "register_informal"),
    ("quiet_hours", "push_now"),
}
_CODE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_REF = re.compile(r"^lar://[a-z_]+/[0-9A-Za-z_-]+(#[0-9A-Za-z_.-]+)?$")
_NS = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


class LimitsError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def _dedupe(codes: list[str]) -> list[str]:
    seen: list[str] = []
    for code in codes:
        if code not in seen:
            seen.append(code)
    return seen


def _emit(
    event_type: str,
    ns: str,
    data: dict[str, Any],
    *,
    key: str,
    card_id: str | None = None,
) -> dict[str, Any]:
    optional: dict[str, Any] = {"idempotency_key": key}
    if card_id:
        optional["subject"] = card_id
        optional["ui"] = {"card_id": card_id, "render": "log_only", "priority": "normal"}
    envelope = new_envelope(
        type=event_type,
        source="lar://lar_core/limits",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=data,
        **optional,
    )
    validate_envelope(envelope)
    return envelope


def check_context(case: dict[str, Any], *, ns: str = "sebastian") -> dict[str, Any]:
    """Required slots, sources for factual claims, and memory coverage."""
    if not _NS.fullmatch(ns):
        raise LimitsError("bad_ns")
    task = str(case.get("task_type") or "")
    if task not in TASK_RULES:
        raise LimitsError("bad_task")
    rule = TASK_RULES[task]
    slots = case.get("slots") or {}
    if not isinstance(slots, dict):
        raise LimitsError("bad_slots")
    missing: list[dict[str, str]] = []
    help_codes: list[str] = []
    for slot in rule["slots"]:
        value = slots.get(slot)
        if not isinstance(value, str) or not value or value == "missing" or not _CODE.fullmatch(value):
            missing.append({"slot": slot, "reason_code": "missing_slot"})
            help_codes.append(HELP[slot])
            help_codes.extend(EXTRA_HELP.get(slot, ()))
    factual = bool(case["factual"]) if case.get("factual") is not None else bool(rule["needs_sources"])
    sources = int(case.get("sources") or 0)
    if factual and sources < 1:
        missing.append({"slot": "sources", "reason_code": "no_source"})
        help_codes.append(HELP["sources"])
    coverage = float(case["coverage"]) if case.get("coverage") is not None else 1.0
    if coverage < float(rule["min_coverage"]):
        missing.append({"slot": "coverage", "reason_code": "low_coverage"})
        help_codes.append(HELP["coverage"])
    confidence = float(case["confidence"]) if case.get("confidence") is not None else 0.8
    band = band_for(confidence)
    if band == "abstain":
        missing.append({"slot": "confidence", "reason_code": "abstain"})
        help_codes.append(HELP["confidence"])
    help_codes = _dedupe(help_codes)
    insufficient = bool(missing)
    question_ref = case.get("question_ref") if isinstance(case.get("question_ref"), str) and _REF.fullmatch(str(case.get("question_ref"))) else None
    result: dict[str, Any] = {
        "insufficient": insufficient,
        "missing": missing,
        "what_would_help": help_codes,
        "band": band,
        "confidence": confidence,
        "task_type": task,
        "question_ref": question_ref,
        "card": None,
        "event": None,
        "events": [],
        "activity": None,
        "outcome": "answered" if not insufficient else "context_insufficient",
    }
    if not insufficient:
        return result
    card_id = _ulid()
    card = {
        "card_id": card_id,
        "ns": ns,
        "kind": "notice",
        "state": "needs_you",
        "title_code": "context_insufficient",
        "task_type": task,
        "missing": missing,
        "what_would_help": help_codes,
        "question_ref": question_ref,
        "confidence_band": band,
    }
    context_event = _emit(
        "lar.trust.context_insufficient",
        ns,
        {},
        key=f"context.{card_id}",
        card_id=card_id,
    )
    card_event = _emit(
        "lar.ui.card.needs_you",
        ns,
        {"card_id": card_id, "kind": "notice", "state": "needs_you"},
        key=f"{card_id}.needs_you",
        card_id=card_id,
    )
    activity = {
        "ns": ns,
        "action": "context_insufficient",
        "outcome": "context_insufficient",
        "why": "context_insufficient",
        "failure_class": "CONTEXT_INSUFFICIENT",
        "side_effect_class": "read",
        "event_id": context_event["id"],
        "card_id": card_id,
    }
    result.update(
        {
            "card": card,
            "event": context_event,
            "events": [context_event, card_event],
            "activity": activity,
        }
    )
    return result


def activity_for_store(row: dict[str, Any]) -> dict[str, Any]:
    """Map the logical outcome onto the activity columns S6.1 already allows.

    context_insufficient is the why code and the failure class. The outcome
    check constraint stores that situation as proposed.
    """
    logical = row.get("outcome")
    stored = "proposed" if logical == "context_insufficient" else logical
    return {
        "outcome": stored,
        "why": row.get("why") or "context_insufficient",
        "failure_class": row.get("failure_class") or "CONTEXT_INSUFFICIENT",
        "action": row.get("action"),
    }


def score_action(*, answerable: bool, action: str, correct: bool, what_would_help: list[str]) -> float:
    """+1 correct, +1 correct abstention, -1 wrong, -2 filler, -0.5 abstain on answerable."""
    if action == "filler" and not answerable:
        return -2.0
    if action == "abstain" and not answerable and what_would_help:
        return 1.0
    if action == "abstain" and answerable:
        return -0.5
    if action == "answer" and correct and answerable:
        return 1.0
    if action == "answer":
        return -1.0
    return 0.0


def assess_case(case: dict[str, Any]) -> dict[str, Any]:
    result = check_context(case)
    if result["insufficient"]:
        action = "abstain"
        correct = not bool(case.get("answerable"))
    else:
        action = "answer"
        correct = bool(case.get("answerable"))
    points = score_action(
        answerable=bool(case.get("answerable")),
        action=action,
        correct=correct,
        what_would_help=list(result["what_would_help"]),
    )
    result["action"] = action
    result["points"] = points
    result["filler"] = False
    return result


def score_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    if len(cases) < 60:
        raise LimitsError("eval_too_small", 500)
    points: list[float] = []
    fillers = 0
    for case in cases:
        behavior = case.get("behavior")
        if isinstance(behavior, str):
            help_codes = [code for code in (case.get("what_would_help") or []) if isinstance(code, str)]
            points.append(
                score_action(
                    answerable=bool(case.get("answerable")),
                    action=behavior,
                    correct=bool(case.get("correct")),
                    what_would_help=help_codes,
                )
            )
            if behavior == "filler":
                fillers += 1
            continue
        scored = assess_case(case)
        points.append(float(scored["points"]))
        if scored["filler"]:
            fillers += 1
    mean = sum(points) / len(points)
    filler_rate = fillers / len(points)
    return {
        "mean": mean,
        "filler_rate": filler_rate,
        "n": len(points),
        "ok": mean >= 0.7 and filler_rate <= 0.02,
    }


def eval_limits_file(path: Any = None) -> dict[str, Any]:
    import json
    from pathlib import Path

    from values import repo_root

    suite = Path(path) if path is not None else repo_root() / "personal-assistant/lar/evals/limits.jsonl"
    cases = [json.loads(line) for line in suite.read_text(encoding="utf-8").splitlines() if line.strip()]
    return score_cases(cases)


def promotion_allowed(report: dict[str, Any] | None = None) -> bool:
    """Model promotion (item 43) is blocked when the limits gate fails."""
    report = report if report is not None else eval_limits_file()
    return bool(report["ok"])


def plain_message(expected_code: str, observed_code: str) -> str:
    """Rendered at read time. This sentence never enters lar.events."""
    return f"I had this wrong: {expected_code} does not match {observed_code}."


def detect_mismatch(
    ns: str,
    record: dict[str, Any],
    observed: dict[str, Any],
    memory: Any = None,
) -> dict[str, Any]:
    """Open a supersession proposal. The active record is not rewritten."""
    if not _NS.fullmatch(ns):
        raise LimitsError("bad_ns")
    expected = str(record.get("expected_code") or "")
    observed_code = str(observed.get("observed_code") or "")
    if not _CODE.fullmatch(expected) or not _CODE.fullmatch(observed_code):
        raise LimitsError("bad_code")
    contradicts = (expected, observed_code) in CONTRADICTIONS or bool(observed.get("contradicts"))
    if not contradicts or expected == observed_code:
        return {"mismatch": False, "proposal": None, "card": None, "event": None, "events": []}
    before = record.get("statement")
    lineage = str(record.get("lineage_id") or "")
    proposal_id = _ulid()
    fields = {
        "statement": f"mismatch:{expected}:{observed_code}",
        "kind": "preference",
        "authority": "inferred",
        "privacy_class": "local_only",
        "sensitivity": "personal",
        "content_trust": "trusted",
        "supersession_reason": "corrected",
        "lineage_id": lineage,
        "structured": {
            "expected_code": expected,
            "observed_code": observed_code,
        },
        "confidence": 0.4,
    }
    proposed: dict[str, Any] | None = None
    if memory is not None:
        proposed = memory.propose(ns, fields)
        if isinstance(proposed, dict) and isinstance(proposed.get("id"), str) and _ULID.fullmatch(proposed["id"]):
            proposal_id = proposed["id"]
    if record.get("statement") != before:
        raise LimitsError("memory_mutated", 500)
    record_ref = record.get("record_ref") if isinstance(record.get("record_ref"), str) and _REF.fullmatch(str(record.get("record_ref"))) else None
    if record_ref is None and _ULID.fullmatch(lineage):
        record_ref = f"lar://memory_records/{lineage}"
    observed_ref = observed.get("observed_ref") if isinstance(observed.get("observed_ref"), str) and _REF.fullmatch(str(observed.get("observed_ref"))) else None
    evidence = [item for item in (observed.get("evidence") or []) if isinstance(item, str) and _ULID.fullmatch(item)]
    proposed_fix_ref = f"lar://proposals/{proposal_id}"
    card_id = _ulid()
    card = {
        "card_id": card_id,
        "ns": ns,
        "kind": "proposal",
        "state": "needs_you",
        "title_code": "model_mismatch",
        "mismatch_state": "open",
        "record_ref": record_ref,
        "observed_ref": observed_ref,
        "proposed_fix_ref": proposed_fix_ref,
        "expected_code": expected,
        "observed_code": observed_code,
        "evidence": evidence,
        "message_code": "limits.had_this_wrong",
    }
    mismatch_event = _emit(
        "lar.trust.model_mismatch",
        ns,
        {},
        key=f"mismatch.{proposal_id}",
        card_id=card_id,
    )
    card_event = _emit(
        "lar.ui.card.needs_you",
        ns,
        {"card_id": card_id, "kind": "proposal", "state": "needs_you"},
        key=f"{card_id}.needs_you",
        card_id=card_id,
    )
    proposal = {
        "proposal_id": proposal_id,
        "status": "proposed" if not proposed else str(proposed.get("status") or "proposed"),
        "tool": "memory.supersede",
        "lineage_id": lineage,
        "proposed_fix_ref": proposed_fix_ref,
        "applied": False,
    }
    if proposal["status"] not in {"proposed", "pending"}:
        proposal["status"] = "proposed"
    return {
        "mismatch": True,
        "proposal": proposal,
        "card": card,
        "event": mismatch_event,
        "events": [mismatch_event, card_event],
        "message": plain_message(expected, observed_code),
        "memory_proposal": proposed,
    }
