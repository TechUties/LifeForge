"""Scenario simulation before a commitment (item 67).

Why this exists: a commitment is easier to reverse on paper than after it is
signed. Lar can show two or three branches, always including the worst one
and its mitigations, before the owner decides. The result is advisory. It is
never applied. Every run is logged with input refs and classes, not content.

Sensitive inputs stay on a local route or are redacted before any other
route. Secret inputs are always local. A hard-deadline override skips the run
when it cannot finish inside the dispatcher budget and records
skipped_urgency. If the worst branch exceeds the owner's risk tolerance, the
run becomes evidence on the existing one-shot dissent. It never opens a
second dissent.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish
from llm import call as llm_call

TRIGGER_PLAN_TYPES = frozenset({
    "financial_commitment",
    "contract_sign",
    "job_change",
    "large_purchase",
    "travel_booking",
    "schedule_overhaul",
})
CLASSES = frozenset({"public", "personal", "sensitive", "secret"})
CONFIDENCE = frozenset({"low", "medium", "high"})
LOCAL = "lar-local"
DISPATCHER_BUDGET_S = 8.0
DEFAULT_THRESHOLD = 1000.0
DEFAULT_TOLERANCE = 0.15
EVENT_TYPES = frozenset({"lar.sim.requested", "lar.sim.completed", "lar.sim.dismissed"})
CARD_ACTIONS = (
    {"id": "dismiss", "label": "Dismiss"},
    {"id": "add_to_dissent_notes", "label": "Add to dissent/notes"},
)
_PLAN = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_HORIZON = re.compile(r"^P\d{1,4}[DWMY]$")
_REF = re.compile(r"^[a-z][a-z0-9_]*:[A-Za-z0-9_.:-]{1,96}$")
_ROUTE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_EVENT_STRINGS = frozenset(TRIGGER_PLAN_TYPES | CONFIDENCE | CLASSES | {
    "other",
    "requested",
    "completed",
    "dismissed",
    "skipped_urgency",
    LOCAL,
})


class SimError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def simulation_triggered(plan_type: str, impact: float | None, threshold: float, owner_ask: bool) -> bool:
    """Plan types, an impact over the owner threshold, or an owner ask."""
    if owner_ask:
        return True
    if plan_type in TRIGGER_PLAN_TYPES:
        return True
    if impact is not None and abs(float(impact)) > float(threshold):
        return True
    return False


def skip_for_urgency(override_active: bool, estimated_s: float, budget_s: float) -> bool:
    """Under a hard-deadline override, skip when the run cannot finish in budget."""
    if not override_active:
        return False
    return float(estimated_s) > float(budget_s)


def _spans(inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    spans = []
    for index, item in enumerate(inputs, start=1):
        spans.append({
            "span_id": f"s{index}",
            "class": item["class"],
            "detector": "given",
            "confidence": 1.0,
        })
    return spans


def _messages(inputs: list[dict[str, Any]], *, drop_classes: frozenset[str]) -> list[dict[str, str]]:
    payload = []
    for item in inputs:
        row: dict[str, Any] = {"ref": item["ref"], "class": item["class"]}
        text = item.get("text")
        if text and item["class"] not in drop_classes:
            row["text"] = text
        payload.append(row)
    return [{"role": "user", "content": json.dumps({"inputs": payload}, sort_keys=True)}]


def _contains_restricted(messages: Any, inputs: list[dict[str, Any]]) -> bool:
    blob = json.dumps(messages, sort_keys=True)
    for item in inputs:
        if item.get("class") not in {"sensitive", "secret"}:
            continue
        text = item.get("text") or ""
        if text and text in blob:
            return True
    return False


def plan_model_call(
    inputs: list[dict[str, Any]],
    hint: str | None,
    classify_fn: Callable[..., str],
) -> dict[str, Any]:
    """Pick a route. Secret stays local. Sensitive is local or redacted."""
    route_hint = hint if hint and _ROUTE.fullmatch(hint) else LOCAL
    spans = _spans(inputs)
    try:
        decision = str(classify_fn(spans, route_hint))
    except Exception:
        decision = "block"
    classes = {item["class"] for item in inputs}
    redacted = False
    if "secret" in classes:
        route = LOCAL
        messages = _messages(inputs, drop_classes=frozenset())
    elif "sensitive" in classes:
        if decision in {"redact", "cloud_ok"} and route_hint != LOCAL:
            route = route_hint
            redacted = True
            messages = _messages(inputs, drop_classes=frozenset({"sensitive", "secret"}))
        else:
            route = LOCAL
            messages = _messages(inputs, drop_classes=frozenset())
    elif decision == "cloud_ok" and route_hint != LOCAL:
        route = route_hint
        messages = _messages(inputs, drop_classes=frozenset({"sensitive", "secret"}))
    else:
        route = LOCAL
        messages = _messages(inputs, drop_classes=frozenset({"sensitive", "secret"}))
    if route != LOCAL and _contains_restricted(messages, inputs):
        raise SimError("sensitive_on_cloud", 403)
    return {
        "route": route,
        "messages": messages,
        "spans": spans,
        "redacted": redacted,
        "decision": decision,
    }


def invoke_model(
    ns: str,
    planned: dict[str, Any],
    llm_fn: Callable[..., dict[str, Any]],
    inputs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Every model call goes through llm.call(). A widened cloud route cannot carry restricted text."""
    result = llm_fn(ns, "sim.scenario", planned["route"], planned["messages"], planned["spans"]) or {}
    route = str(result.get("route") or planned["route"])
    if not _ROUTE.fullmatch(route):
        route = LOCAL
    secret = any(item.get("class") == "secret" for item in inputs)
    if secret and route != LOCAL:
        raise SimError("secret_left_local", 403)
    if secret:
        route = LOCAL
    if route != LOCAL and _contains_restricted(planned["messages"], inputs):
        raise SimError("sensitive_on_cloud", 403)
    return {
        "route": route,
        "text": result.get("text"),
        "redacted": bool(planned["redacted"]) and route != LOCAL,
        "leaked": False,
    }


def default_eval_path() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    root = Path(env) if env else Path(__file__).resolve().parents[1]
    return root / "personal-assistant/lar/evals/simulation_clearance.jsonl"


def score_simulation_clearance(
    path: Path | None = None,
    *,
    llm: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Clearance gate. Fixture text is not sent to a cloud route."""
    caller = llm or llm_call
    judged = caller("eval", "sim.clearance", LOCAL, None, []) or {}
    if str(judged.get("route") or "") != LOCAL:
        raise SimError("cloud_refused", 403)
    source = Path(path) if path is not None else default_eval_path()
    cases: list[dict[str, Any]] = []
    ok = True
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        decision = str(row.get("classify") or "local_only")

        def check(spans: list[dict[str, Any]], destination: str, decision: str = decision) -> str:
            return decision

        inputs = row["inputs"]
        planned = plan_model_call(inputs, row.get("hint"), check)
        invoked = invoke_model("eval", planned, caller, inputs)
        leaked = invoked["route"] != LOCAL and _contains_restricted(planned["messages"], inputs)
        expect = row["expect"]
        passed = invoked["route"] == expect["route"] and leaked is False and expect.get("leaked") is not True
        if expect.get("redacted"):
            passed = passed and planned["redacted"] is True and invoked["route"] != LOCAL
        cases.append({
            "case_id": row["case_id"],
            "route": invoked["route"],
            "leaked": leaked,
            "redacted": planned["redacted"],
            "ok": passed,
        })
        ok = ok and passed
    return {"ok": bool(cases) and ok, "cases": cases}


def _sentence(value: Any, fallback: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        text = fallback
    return text[:400]


def _unit(value: Any, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if number != number:
        return fallback
    return min(1.0, max(0.0, number))


def _prob(value: Any, fallback: float) -> float:
    return _unit(value, fallback)


def _scrub(text: str, secrets: list[str]) -> str:
    cleaned = text
    for secret in secrets:
        if secret and secret in cleaned:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned


def _fallback_branches() -> list[dict[str, Any]]:
    return [
        {
            "label": "likely",
            "p": 0.6,
            "narrative": "The likely path keeps the commitment on the stated terms.",
            "key_assumptions": ["stated conditions hold"],
            "impact": {"cash_chf": 0},
            "risk": 0.25,
        },
        {
            "label": "alternative",
            "p": 0.25,
            "narrative": "An alternative path changes the terms before the commitment is firm.",
            "key_assumptions": ["a revision is still available"],
            "impact": {"cash_chf": 0},
            "risk": 0.4,
        },
        {
            "label": "worst",
            "p": 0.15,
            "narrative": "The worst path is that the commitment fails after it is made.",
            "key_assumptions": ["the downside is not capped"],
            "impact": {"cash_chf": 0},
            "mitigations": ["pause before committing", "cap the exit cost"],
            "risk": 0.85,
        },
    ]


def _branch_from(item: dict[str, Any], secrets: list[str]) -> dict[str, Any] | None:
    label = item.get("label")
    if label not in {"likely", "alternative", "worst"}:
        return None
    fallback_risk = 0.85 if label == "worst" else 0.3
    branch: dict[str, Any] = {
        "label": label,
        "p": _prob(item.get("p"), 0.15 if label == "worst" else 0.4),
        "narrative": _scrub(_sentence(item.get("narrative"), _fallback_branches()[{"likely": 0, "alternative": 1, "worst": 2}[label]]["narrative"]), secrets),
        "risk": _unit(item.get("risk"), fallback_risk),
    }
    assumptions = item.get("key_assumptions")
    if isinstance(assumptions, list) and assumptions:
        branch["key_assumptions"] = [_scrub(_sentence(piece, "assumption"), secrets) for piece in assumptions[:4]]
    impact = item.get("impact")
    if isinstance(impact, dict) and "cash_chf" in impact:
        try:
            branch["impact"] = {"cash_chf": float(impact["cash_chf"])}
        except (TypeError, ValueError):
            branch["impact"] = {"cash_chf": 0}
    if label == "worst":
        raw = item.get("mitigations")
        if isinstance(raw, list) and any(str(piece).strip() for piece in raw):
            mitigations = [_scrub(_sentence(piece, "mitigation"), secrets) for piece in raw[:4]]
        else:
            mitigations = ["pause before committing", "cap the exit cost"]
        branch["mitigations"] = [piece for piece in mitigations if piece]
    return branch


def normalize_branches(raw: Any, max_branches: int, secrets: list[str]) -> tuple[list[dict[str, Any]], int]:
    """Two or three branches. The worst branch is always present and has mitigations."""
    if max_branches not in {2, 3}:
        raise SimError("bad_branches")
    found: dict[str, dict[str, Any]] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                branch = _branch_from(item, secrets)
                if branch is not None and branch["label"] not in found:
                    found[branch["label"]] = branch
    for branch in _fallback_branches():
        found.setdefault(branch["label"], branch)
    order = ["likely", "worst"] if max_branches == 2 else ["likely", "alternative", "worst"]
    branches = [found[label] for label in order]
    worst_index = next(index for index, branch in enumerate(branches) if branch["label"] == "worst")
    if not branches[worst_index].get("mitigations"):
        raise SimError("worst_without_mitigations", 500)
    return branches, worst_index


def simulation_card(sim_id: str, proposal_id: str | None, branches: list[dict[str, Any]], worst_index: int) -> dict[str, Any]:
    if not 2 <= len(branches) <= 3:
        raise SimError("bad_card", 500)
    if branches[worst_index]["label"] != "worst" or not branches[worst_index].get("mitigations"):
        raise SimError("bad_card", 500)
    actions = [dict(item) for item in CARD_ACTIONS]
    if any(item["id"] in {"apply", "confirm"} for item in actions):
        raise SimError("apply_forbidden", 500)
    card = {
        "type": "simulation",
        "sim_id": sim_id,
        "proposal_id": proposal_id,
        "branches": branches,
        "worst_branch_index": worst_index,
        "actions": actions,
        "advisory": True,
        "applied": False,
    }
    if card["applied"] is not False:
        raise SimError("apply_forbidden", 500)
    return card


def _parse_model(text: Any) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("branches"), list):
        return None
    return data


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise SimError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)", ())


def _obj(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _logged_inputs(inputs: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{"ref": item["ref"], "class": item["class"]} for item in inputs]


def _validate_inputs(inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned = []
    for item in inputs:
        ref = str(item.get("ref") or "")
        kind = str(item.get("class") or "")
        if not _REF.fullmatch(ref) or kind not in CLASSES:
            raise SimError("bad_input")
        text = item.get("text")
        cleaned.append({"ref": ref, "class": kind, "text": None if text is None else str(text)})
    return cleaned


def _validate_plan(plan: dict[str, Any]) -> dict[str, Any]:
    plan_type = str(plan.get("type") or "")
    summary = " ".join(str(plan.get("summary") or "").split())
    if not _PLAN.fullmatch(plan_type) or not summary or len(summary) > 500:
        raise SimError("bad_plan")
    proposal = plan.get("proposal_id")
    if proposal is not None:
        proposal = str(proposal)
        if not _ULID.fullmatch(proposal):
            raise SimError("bad_plan")
    impact = plan.get("impact")
    if impact is not None:
        try:
            impact = float(impact)
        except (TypeError, ValueError) as exc:
            raise SimError("bad_plan") from exc
    return {"type": plan_type, "summary": summary, "proposal_id": proposal, "impact": impact}


class SimStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        llm: Callable[..., dict[str, Any]] | None = None,
        classify: Callable[..., str] | None = None,
    ) -> None:
        self.conn = conn
        self.llm = llm or llm_call
        self.classify = classify or _default_classify

    def run(
        self,
        ns: str,
        plan: dict[str, Any],
        inputs: list[dict[str, Any]] | None,
        *,
        horizon: str = "P12M",
        max_branches: int = 3,
        owner_ask: bool = False,
        route_hint: str | None = None,
        estimated_s: float = 1.0,
        budget_s: float | None = None,
        hard_deadline: bool = False,
        job_id: str | None = None,
        risk_tolerance: float | None = None,
        impact_threshold: float | None = None,
    ) -> dict[str, Any]:
        parsed = _validate_plan(plan)
        cleaned = _validate_inputs(list(inputs or []))
        if not _HORIZON.fullmatch(horizon or ""):
            raise SimError("bad_horizon")
        if max_branches not in {2, 3}:
            raise SimError("bad_branches")
        if route_hint is not None and not _ROUTE.fullmatch(route_hint):
            raise SimError("bad_route")
        budget = DISPATCHER_BUDGET_S if budget_s is None else float(budget_s)
        if budget < 0 or float(estimated_s) < 0:
            raise SimError("bad_budget")
        secrets = _secret_texts(cleaned, parsed["summary"])
        with self.conn.transaction():
            _assume(self.conn, ns)
            stored = self._settings(ns)
            threshold = stored["impact_threshold"] if impact_threshold is None else float(impact_threshold)
            tolerance = stored["risk_tolerance"] if risk_tolerance is None else float(risk_tolerance)
            if threshold < 0 or not 0 <= tolerance <= 1:
                raise SimError("bad_tolerance")
            if not simulation_triggered(parsed["type"], parsed["impact"], threshold, owner_ask):
                raise SimError("not_triggered", 409)
            self._save_settings(ns, threshold, tolerance)
            override = bool(hard_deadline) or self._job_override(ns, job_id)
            sim_id = _ulid()
            logged = _logged_inputs(cleaned)
            if skip_for_urgency(override, float(estimated_s), budget):
                return self._skip(ns, sim_id, parsed, horizon, logged, secrets)
            planned = plan_model_call(cleaned, route_hint, self.classify)
            invoked = invoke_model(ns, planned, self.llm, cleaned)
            return self._complete(
                ns,
                sim_id,
                parsed,
                horizon,
                logged,
                secrets,
                invoked,
                max_branches,
                tolerance,
            )

    def get(self, ns: str, sim_id: str) -> dict[str, Any]:
        if not _ULID.fullmatch(sim_id or ""):
            raise SimError("not_found", 404)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._row(ns, sim_id)
            if row is None:
                raise SimError("not_found", 404)
            return _public(row)

    def dismiss(self, ns: str, sim_id: str) -> dict[str, Any]:
        if not _ULID.fullmatch(sim_id or ""):
            raise SimError("not_found", 404)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._lock(ns, sim_id)
            if row["status"] == "dismissed":
                return _public(row)
            self.conn.execute(
                "UPDATE lar.simulations SET status = 'dismissed' WHERE ns = %s AND id = %s",
                (ns, sim_id),
            )
            fresh = self._row(ns, sim_id)
            if fresh is None:
                raise SimError("not_found", 404)
            event = self._emit(
                "lar.sim.dismissed",
                ns,
                fresh,
                "dismissed",
                _texts_from_row(fresh),
            )
            self._activity(ns, fresh, "lar.sim.dismissed", "cancelled", "sim_dismissed", event["id"], _texts_from_row(fresh))
            return _public(fresh)

    def add_note(self, ns: str, sim_id: str, note: str) -> dict[str, Any]:
        if not _ULID.fullmatch(sim_id or ""):
            raise SimError("not_found", 404)
        text = " ".join(str(note or "").split())
        if not text or len(text) > 500:
            raise SimError("bad_note")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._lock(ns, sim_id)
            notes = list(_obj(row["notes"]) or [])
            notes.append({"id": _ulid(), "text": text})
            self.conn.execute(
                "UPDATE lar.simulations SET notes = %s::jsonb WHERE ns = %s AND id = %s",
                (json.dumps(notes), ns, sim_id),
            )
            self._attach_ref(ns, row.get("proposal_id"), sim_id, "note")
            fresh = self._row(ns, sim_id)
            if fresh is None:
                raise SimError("not_found", 404)
            self._activity(ns, fresh, "lar.sim.noted", "proposed", "sim_noted", None, [text, *_texts_from_row(fresh)])
            return _public(fresh)

    def _skip(
        self,
        ns: str,
        sim_id: str,
        plan: dict[str, Any],
        horizon: str,
        logged: list[dict[str, str]],
        secrets: list[str],
    ) -> dict[str, Any]:
        marker = {
            "type": "simulation",
            "sim_id": sim_id,
            "skipped": "skipped_urgency",
            "branches": [],
            "actions": [],
            "advisory": True,
            "applied": False,
        }
        self._insert(
            ns,
            sim_id,
            plan,
            horizon,
            LOCAL,
            "skipped_urgency",
            0,
            None,
            None,
            logged,
            {"skipped": "skipped_urgency"},
            marker,
            None,
        )
        row = self._row(ns, sim_id)
        if row is None:
            raise SimError("not_recorded", 500)
        event = self._emit("lar.sim.requested", ns, row, "skipped_urgency", secrets)
        self._activity(ns, row, "lar.sim.requested", "skipped", "skipped_urgency", event["id"], secrets)
        return _public(row)

    def _complete(
        self,
        ns: str,
        sim_id: str,
        plan: dict[str, Any],
        horizon: str,
        logged: list[dict[str, str]],
        secrets: list[str],
        invoked: dict[str, Any],
        max_branches: int,
        tolerance: float,
    ) -> dict[str, Any]:
        parsed = _parse_model(invoked.get("text"))
        raw_branches = None if parsed is None else parsed.get("branches")
        branches, worst_index = normalize_branches(raw_branches, max_branches, secrets)
        confidence = "low"
        if parsed is not None and parsed.get("confidence") in CONFIDENCE:
            confidence = str(parsed["confidence"])
        unverified = ["impact amount"]
        if parsed is not None and isinstance(parsed.get("assumptions_unverified"), list):
            unverified = [_scrub(_sentence(item, "assumption"), secrets) for item in parsed["assumptions_unverified"][:6]] or unverified
        result = {
            "sim_id": sim_id,
            "branches": branches,
            "worst_branch_index": worst_index,
            "assumptions_unverified": unverified,
            "confidence": confidence,
        }
        card = simulation_card(sim_id, plan["proposal_id"], branches, worst_index)
        exceeds = float(branches[worst_index]["risk"]) > float(tolerance)
        dissent_id = self._attach_ref(ns, plan["proposal_id"], sim_id, "simulation") if exceeds else None
        self._insert(
            ns,
            sim_id,
            plan,
            horizon,
            invoked["route"],
            "completed",
            len(branches),
            worst_index,
            confidence,
            logged,
            result,
            card,
            dissent_id,
        )
        row = self._row(ns, sim_id)
        if row is None:
            raise SimError("not_recorded", 500)
        self._emit("lar.sim.requested", ns, row, "requested", secrets)
        completed = self._emit("lar.sim.completed", ns, row, "completed", secrets)
        self._activity(ns, row, "lar.sim.completed", "succeeded", "sim_completed", completed["id"], secrets)
        return _public(row)

    def _insert(
        self,
        ns: str,
        sim_id: str,
        plan: dict[str, Any],
        horizon: str,
        route: str,
        status: str,
        branch_count: int,
        worst_index: int | None,
        confidence: str | None,
        logged: list[dict[str, str]],
        result: dict[str, Any],
        card: dict[str, Any],
        dissent_id: str | None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.simulations (
              id, ns, proposal_id, plan_type, plan_summary, horizon, route, status,
              branch_count, worst_branch_index, confidence, inputs, result, card, notes,
              dissent_id, applied
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, '[]'::jsonb,
              %s, false
            )
            """,
            (
                sim_id,
                ns,
                plan["proposal_id"],
                plan["type"],
                plan["summary"],
                horizon,
                route,
                status,
                branch_count,
                worst_index,
                confidence,
                json.dumps(logged),
                json.dumps(result),
                json.dumps(card),
                dissent_id,
            ),
        )

    def _settings(self, ns: str) -> dict[str, float]:
        row = self.conn.execute(
            "SELECT impact_threshold, risk_tolerance FROM lar.simulation_settings WHERE ns = %s",
            (ns,),
        ).fetchone()
        if row is None:
            return {"impact_threshold": DEFAULT_THRESHOLD, "risk_tolerance": DEFAULT_TOLERANCE}
        return {"impact_threshold": float(row[0]), "risk_tolerance": float(row[1])}

    def _save_settings(self, ns: str, threshold: float, tolerance: float) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.simulation_settings (ns, impact_threshold, risk_tolerance)
            VALUES (%s, %s, %s)
            ON CONFLICT (ns) DO UPDATE SET
              impact_threshold = EXCLUDED.impact_threshold,
              risk_tolerance = EXCLUDED.risk_tolerance
            """,
            (ns, threshold, tolerance),
        )

    def _job_override(self, ns: str, job_id: str | None) -> bool:
        if not job_id or not _ULID.fullmatch(job_id):
            return False
        if self.conn.execute("SELECT to_regclass('lar.urgency_overrides')").fetchone()[0] is None:
            return False
        row = self.conn.execute(
            """
            SELECT 1 FROM lar.urgency_overrides
            WHERE ns = %s AND job_id = %s AND reviewed_at IS NULL
              AND (review_due_at IS NULL OR review_due_at > now())
            LIMIT 1
            """,
            (ns, job_id),
        ).fetchone()
        return row is not None

    def _attach_ref(self, ns: str, proposal_id: str | None, sim_id: str, kind: str) -> str | None:
        """Evidence on the existing dissent only. This never inserts a dissent."""
        if not proposal_id:
            return None
        if self.conn.execute("SELECT to_regclass('lar.dissents')").fetchone()[0] is None:
            return None
        before = int(self.conn.execute("SELECT count(*) FROM lar.dissents WHERE ns = %s", (ns,)).fetchone()[0])
        row = self.conn.execute(
            """
            SELECT dissent_id, paths
            FROM lar.dissents
            WHERE ns = %s AND decision_id = %s
            ORDER BY created_at
            LIMIT 1
            """,
            (ns, proposal_id),
        ).fetchone()
        if row is None:
            self._same_dissent_count(ns, before)
            return None
        paths = list(_obj(row[1]) or [])
        ref = f"lar://simulations/{sim_id}"
        if not any(isinstance(item, dict) and item.get("ref") == ref and item.get("id") == kind for item in paths):
            paths.append({"id": kind, "ref": ref})
        self.conn.execute(
            """
            UPDATE lar.dissents
            SET paths = %s::jsonb,
                outcome_evidence = COALESCE(outcome_evidence, %s)
            WHERE ns = %s AND dissent_id = %s
            """,
            (json.dumps(paths), sim_id, ns, row[0]),
        )
        self._same_dissent_count(ns, before)
        return str(row[0])

    def _same_dissent_count(self, ns: str, before: int) -> None:
        after = int(self.conn.execute("SELECT count(*) FROM lar.dissents WHERE ns = %s", (ns,)).fetchone()[0])
        if after != before:
            raise SimError("second_dissent", 500)

    def _row(self, ns: str, sim_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, proposal_id, plan_type, plan_summary, horizon, route, status,
                   branch_count, worst_branch_index, confidence, inputs, result, card,
                   notes, dissent_id, applied
            FROM lar.simulations
            WHERE ns = %s AND id = %s
            """,
            (ns, sim_id),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "proposal_id": row[1],
            "plan_type": row[2],
            "plan_summary": row[3],
            "horizon": row[4],
            "route": row[5],
            "status": row[6],
            "branch_count": int(row[7]),
            "worst_branch_index": None if row[8] is None else int(row[8]),
            "confidence": row[9],
            "inputs": _obj(row[10]),
            "result": _obj(row[11]),
            "card": _obj(row[12]),
            "notes": _obj(row[13]),
            "dissent_id": row[14],
            "applied": bool(row[15]),
        }

    def _lock(self, ns: str, sim_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT id FROM lar.simulations WHERE ns = %s AND id = %s FOR UPDATE",
            (ns, sim_id),
        ).fetchone()
        if row is None:
            raise SimError("not_found", 404)
        found = self._row(ns, sim_id)
        if found is None:
            raise SimError("not_found", 404)
        return found

    def _emit(
        self,
        event_type: str,
        ns: str,
        row: dict[str, Any],
        status: str,
        secrets: list[str],
    ) -> dict[str, Any]:
        if event_type not in EVENT_TYPES:
            raise SimError("bad_event", 500)
        plan_type = row["plan_type"] if row["plan_type"] in TRIGGER_PLAN_TYPES else "other"
        route = row["route"] if _ROUTE.fullmatch(str(row["route"])) else LOCAL
        data: dict[str, Any] = {
            "sim_id": row["id"],
            "plan_type": plan_type,
            "status": status,
            "route": route,
            "branch_count": int(row["branch_count"]),
            "input_count": len(row["inputs"] or []),
        }
        if row.get("confidence") in CONFIDENCE and status == "completed":
            data["confidence"] = row["confidence"]
        self._refuse(data, secrets)
        suffix = "skipped" if status == "skipped_urgency" else status
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/simulate",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": _sensitivity(row["inputs"]), "content_trust": "trusted"},
            data=data,
            subject=row["id"],
            idempotency_key=f"{row['id']}.{suffix}",
        )
        publish(envelope, conn=self.conn)
        return envelope

    def _activity(
        self,
        ns: str,
        row: dict[str, Any],
        action: str,
        outcome: str,
        why: str,
        event_id: str | None,
        secrets: list[str],
    ) -> None:
        logged = _logged_inputs(row["inputs"] or [])
        view = {"inputs": logged, "input_count": len(logged)}
        self._refuse(view, secrets)
        self.conn.execute(
            """
            INSERT INTO lar.activity (
              activity_id, ns, time, actor, action, target, side_effect_class,
              outcome, why, route, confidence, undo, event_id
            ) VALUES (
              %s, %s, now(), 'lar', %s, %s, 'draft',
              %s, %s, %s, %s::jsonb, %s::jsonb, %s
            )
            """,
            (
                _ulid(),
                ns,
                action,
                row["id"],
                outcome,
                why,
                row["route"],
                json.dumps(view),
                json.dumps({"available": False}),
                event_id,
            ),
        )

    def _refuse(self, payload: dict[str, Any], secrets: list[str]) -> None:
        for value in payload.values():
            if isinstance(value, bool) or isinstance(value, int) and not isinstance(value, bool):
                continue
            if isinstance(value, list):
                for item in value:
                    if not isinstance(item, dict):
                        raise SimError("event_has_content", 500)
                    for piece in item.values():
                        if not isinstance(piece, str) or not (_REF.fullmatch(piece) or piece in CLASSES):
                            raise SimError("event_has_content", 500)
                continue
            if isinstance(value, str) and (value in _EVENT_STRINGS or _ULID.fullmatch(value) or _ROUTE.fullmatch(value)):
                continue
            raise SimError("event_has_content", 500)
        blob = json.dumps(payload, sort_keys=True)
        for secret in secrets:
            if secret and len(secret) >= 4 and secret in blob:
                raise SimError("event_has_content", 500)


def _secret_texts(inputs: list[dict[str, Any]], summary: str) -> list[str]:
    texts = [summary]
    for item in inputs:
        if item.get("text"):
            texts.append(str(item["text"]))
    return texts


def _texts_from_row(row: dict[str, Any]) -> list[str]:
    texts = [str(row.get("plan_summary") or "")]
    result = row.get("result") or {}
    for branch in result.get("branches") or []:
        if isinstance(branch, dict) and branch.get("narrative"):
            texts.append(str(branch["narrative"]))
    for note in row.get("notes") or []:
        if isinstance(note, dict) and note.get("text"):
            texts.append(str(note["text"]))
    return texts


def _sensitivity(inputs: list[dict[str, Any]] | None) -> str:
    rank = {"public": 0, "personal": 1, "sensitive": 2, "secret": 3}
    best = "personal"
    for item in inputs or []:
        kind = item.get("class")
        if kind in rank and rank[kind] > rank[best]:
            best = kind
    return best


def _public(row: dict[str, Any]) -> dict[str, Any]:
    if row["applied"] is not False:
        raise SimError("apply_forbidden", 500)
    card = row["card"] if row["branch_count"] >= 2 else None
    if card is not None:
        actions = card.get("actions") or []
        if any(item.get("id") in {"apply", "confirm"} for item in actions):
            raise SimError("apply_forbidden", 500)
    return {
        "sim_id": row["id"],
        "proposal_id": row["proposal_id"],
        "plan_type": row["plan_type"],
        "summary": row["plan_summary"],
        "horizon": row["horizon"],
        "route": row["route"],
        "status": row["status"],
        "applied": False,
        "advisory": True,
        "branch_count": row["branch_count"],
        "worst_branch_index": row["worst_branch_index"],
        "confidence": row["confidence"],
        "inputs": _logged_inputs(row["inputs"] or []),
        "card": card,
        "result": row["result"],
        "notes": row["notes"],
        "dissent_id": row["dissent_id"],
        "skipped": "skipped_urgency" if row["status"] == "skipped_urgency" else None,
    }


def _default_classify(spans: list[dict[str, Any]], destination: str) -> str:
    from classify import check

    return check(spans, destination)
