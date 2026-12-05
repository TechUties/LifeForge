"""Deep work, critique, and standing jobs.

A new standing job, and any job whose estimate exceeds its budget cap, is a
proposal and does not run. Urgency does not promote a deadline to hard and
does not start a gated job. An extracted deadline stays deadline_hard false
until POST /lar/v1/deepwork/deadlines/{task_id}/decision with a direct iss=edge token.

The loop is draft, critique, revise. Critique goes through llm.call(); the
job route is only the hint that call already passes to clearance. Claims are
checked against the fixture sources. A citation that is not in those sources
is dropped. Draft bodies live in the in-memory stand-in for
kb-private/lar/deepwork/. Nothing here sends mail or books a calendar.

lar.sched.deepwork.progressed and lar.sched.critique.raised use the frozen
schemas, which admit no data fields. The id is the subject. Scores and round
counts stay on the job row.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import llm

STOP_SCORE = 0.8
MAX_ROUNDS = 3
_STAMP = re.compile(
    r"(20\d{2}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})?)?)"
)
_CITE = re.compile(r"\[([A-Za-z0-9_.:-]{1,64})\]")
_KINDS = frozenset({"unsupported", "missing", "contradiction", "tone"})
_OPEN_KINDS = frozenset({"unsupported", "missing", "contradiction"})
_REASON = re.compile(r"^[a-z0-9_.:-]{1,64}$")


class DraftStore:
    """In-memory stand-in for s3://kb-private/lar/deepwork/."""

    prefix = "s3://kb-private/lar/deepwork/"

    def __init__(self) -> None:
        self.objects: dict[str, str] = {}

    def put(self, ref: str, body: str) -> str:
        self.objects[ref] = body
        return ref

    def draft_ref(self, job_id: str, version: int) -> str:
        return f"{self.prefix}{job_id}/v{version}.md"

    def checkpoint_ref(self, job_id: str, checkpoint_id: str) -> str:
        return f"{self.prefix}{job_id}/checkpoints/{checkpoint_id}.md"


STORE = DraftStore()
JOBS: dict[str, dict[str, Any]] = {}
OUTBOUND: list[dict[str, Any]] = []


def _deliver_external(kind: str, payload: dict[str, Any]) -> None:
    """Mail and calendar would land here. Deep work never calls this."""
    OUTBOUND.append({"kind": kind, "payload": dict(payload)})


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _reason_code(reason: Any) -> str:
    text = str(reason or "owner")
    if _REASON.fullmatch(text):
        return text
    return "unspecified"


def _unit(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number < 0:
        return 0.0
    if number > 1:
        return 1.0
    return number


def extract_deadline(text: str, *, urgency: float = 0.0) -> dict[str, Any]:
    """Pull a timestamp. The result is never hard, whatever the urgency is."""
    _ = urgency
    match = _STAMP.search(text or "")
    if match is None:
        return {"deadline": None, "deadline_hard": False}
    raw = match.group(1)
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    if "T" not in raw:
        raw = raw + "T00:00:00+00:00"
    elif len(raw) == 19:
        raw = raw + "+00:00"
    datetime.fromisoformat(raw)
    lowered = (text or "").lower()
    _ = "hard" in lowered
    return {"deadline": raw, "deadline_hard": False}


def _source_map(sources: list[dict[str, Any]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for source in sources:
        source_id = str(source.get("source_id") or "")
        if source_id:
            found[source_id] = str(source.get("text") or "")
    return found


def _strip_invented(body: str, sources: list[dict[str, Any]]) -> str:
    known = set(_source_map(sources))

    def replace(match: re.Match[str]) -> str:
        if match.group(1) in known:
            return match.group(0)
        return ""

    return _CITE.sub(replace, body or "")


def _json_obj(text: Any) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict):
        return parsed
    return None


def _draft_body(result: dict[str, Any], sources: list[dict[str, Any]]) -> str:
    parsed = _json_obj(result.get("text"))
    if parsed is not None and "draft" in parsed:
        body = str(parsed.get("draft") or "")
    else:
        body = str(result.get("text") or "")
    return _strip_invented(body, sources)


def _review_issues(
    raw_issues: Any,
    sources: list[dict[str, Any]],
    claims: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    known = _source_map(sources)
    public: list[dict[str, Any]] = []
    if not isinstance(raw_issues, list):
        return public
    for raw in raw_issues:
        if not isinstance(raw, dict):
            continue
        claim = str(raw.get("claim") or "")
        citation = raw.get("citation") or raw.get("source_id")
        citation = str(citation) if citation else None
        kind = str(raw.get("kind") or "unsupported")
        if kind not in _KINDS:
            kind = "unsupported"
        supported = bool(citation and citation in known and claim and claim in known[citation])
        if citation and not supported:
            citation = None
            kind = "unsupported"
        severity = raw.get("severity") if raw.get("severity") in {"major", "minor"} else "major"
        issue_id = str(raw.get("issue_id") or _ulid())
        if claim:
            claims.append({"issue_id": issue_id, "claim": claim, "citation": citation})
        public.append(
            {
                "issue_id": issue_id,
                "severity": severity,
                "kind": kind,
                "citation": citation,
                "open": (not supported) and kind in _OPEN_KINDS,
            }
        )
    return public


def _deterministic(draft: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    parts = [part.strip() for part in re.split(r"[.\n]+", draft or "") if part.strip()]
    if not parts:
        return {"score": 0.0, "issues": []}
    known = _source_map(sources)
    supported = 0
    issues: list[dict[str, Any]] = []
    for sentence in parts:
        hit = next((source_id for source_id, text in known.items() if sentence in text), None)
        if hit:
            supported += 1
            continue
        issues.append(
            {
                "severity": "major",
                "kind": "unsupported",
                "citation": None,
                "claim": sentence,
            }
        )
    return {"score": supported / len(parts), "issues": issues}


def _critique(
    result: dict[str, Any],
    draft: str,
    sources: list[dict[str, Any]],
    claims: list[dict[str, Any]],
) -> dict[str, Any]:
    parsed = _json_obj(result.get("text"))
    if parsed is None or "score" not in parsed:
        fallback = _deterministic(draft, sources)
        issues = _review_issues(fallback["issues"], sources, claims)
        return {"score": _unit(fallback["score"]), "issues": issues}
    issues = _review_issues(parsed.get("issues") or [], sources, claims)
    return {"score": _unit(parsed.get("score")), "issues": issues}


def _call(ns: str, purpose: str, route_hint: str | None, messages: list[dict[str, str]], spans: list[dict[str, Any]]) -> dict[str, Any]:
    return llm.call(ns, purpose, route_hint, messages, spans)


def _cost(result: dict[str, Any]) -> float:
    try:
        return max(0.0, float(result.get("cost_eur") or 0))
    except (TypeError, ValueError):
        return 0.0


def _event(event_type: str, ns: str, subject: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type=event_type,
        source="lar://core/deepwork",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
        subject=subject,
    )
    validate_envelope(event)
    return event


def _card_event(ns: str, card_id: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.ui.card.needs_you",
        source="lar://core/deepwork",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"card_id": card_id, "kind": "plan", "state": "needs_you"},
        subject=card_id,
        ui={"card_id": card_id, "render": "progressive", "priority": "normal"},
    )
    validate_envelope(event)
    return event


def _as_app(conn: Any, ns: str) -> None:
    role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if role:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))


def _publish(events: list[dict[str, Any]]) -> None:
    from lar_bus import publish

    for event in events:
        publish(event)


def _hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _insert_proposal(conn: Any, ns: str, job_id: str, principal: str, reason: str) -> str:
    proposal_id = _ulid()
    arguments = {"job_id": job_id, "reason": reason}
    conn.execute(
        """
        INSERT INTO lar.proposals (
          id, ns, tool, arguments, arguments_hash, preview, principal,
          side_effect, external, reversible, status, expires_at
        ) VALUES (
          %s, %s, 'deepwork.job', %s::jsonb, %s, %s, %s,
          'commit', false, true, 'pending', %s
        )
        """,
        (
            proposal_id,
            ns,
            json.dumps(arguments),
            _hash(arguments),
            f"deepwork.{reason}",
            principal,
            datetime.now(timezone.utc) + timedelta(days=7),
        ),
    )
    return proposal_id


def _insert_job(conn: Any, job: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO lar.deep_work_jobs (
          job_id, ns, standing, route_hint, privacy_class, rounds, max_rounds,
          stop_score, budget_cap_eur, est_cost_eur, spent_eur, status,
          proposal_id, best_draft_ref, best_score, stop_reason, card_id
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s
        )
        """,
        (
            job["job_id"],
            job["ns"],
            bool(job["standing"]),
            job.get("route_hint"),
            job.get("privacy_class"),
            int(job["rounds"]),
            int(job["max_rounds"]),
            float(job["stop_score"]),
            job.get("budget_cap_eur"),
            job.get("est_cost_eur"),
            float(job.get("spent_eur") or 0),
            job["status"],
            job.get("proposal_id"),
            job.get("best_draft_ref"),
            job.get("best_score"),
            job.get("stop_reason"),
            job.get("card_id"),
        ),
    )


def _finish_job(conn: Any, job: dict[str, Any]) -> None:
    conn.execute(
        """
        UPDATE lar.deep_work_jobs
           SET rounds = %s,
               spent_eur = %s,
               status = %s,
               best_draft_ref = %s,
               best_score = %s,
               stop_reason = %s,
               card_id = %s
         WHERE job_id = %s AND ns = %s
        """,
        (
            int(job["rounds"]),
            float(job.get("spent_eur") or 0),
            job["status"],
            job.get("best_draft_ref"),
            job.get("best_score"),
            job.get("stop_reason"),
            job.get("card_id"),
            job["job_id"],
            job["ns"],
        ),
    )


def _gate_reason(standing: bool, est_cost: float, cap: float | None) -> str | None:
    if standing:
        return "standing"
    if cap is not None and est_cost > cap:
        return "over_cap"
    return None


def _background_held(job: dict[str, Any]) -> bool:
    """Ask the shedding policy before a background pass or an extra critique."""
    from loadshed import allowed

    rounds = int(job["rounds"])
    if rounds == 0 and not allowed("deep_work_background_passes"):
        job["stop_reason"] = "shed"
        job["status"] = "stopped"
        return True
    if rounds >= 1 and (
        not allowed("deep_work_background_passes") or not allowed("self_critique_extra_rounds")
    ):
        job["stop_reason"] = "shed"
        job["status"] = "stopped"
        return True
    return False


def _run_loop(
    job: dict[str, Any],
    sources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    conn: Any,
) -> None:
    ns = job["ns"]
    hint = job.get("route_hint")
    spans = list(job.get("spans") or [])
    cap = job.get("budget_cap_eur")
    stop_score = float(job["stop_score"])
    max_rounds = int(job["max_rounds"])
    source_ids = sorted(_source_map(sources))
    while True:
        if _background_held(job):
            return
        if cap is not None and float(job["spent_eur"]) >= float(cap):
            job["stop_reason"] = "budget_cap"
            break
        if int(job["rounds"]) >= max_rounds:
            job["stop_reason"] = "max_rounds"
            break
        version = int(job["rounds"]) + 1
        draft_result = _call(
            ns,
            "deepwork.draft",
            hint,
            [{"role": "user", "content": "draft from the given sources"}],
            spans,
        )
        job["route"] = draft_result.get("route") or "lar-local"
        job["clearance_decision"] = draft_result.get("clearance_decision")
        job["spent_eur"] = float(job["spent_eur"]) + _cost(draft_result)
        body = _draft_body(draft_result, sources)
        ref = STORE.draft_ref(job["job_id"], version)
        STORE.put(ref, body)
        critique_result = _call(
            ns,
            "deepwork.critique",
            hint,
            [
                {
                    "role": "user",
                    "content": "critique claims; cite only these source ids: " + ",".join(source_ids),
                }
            ],
            spans,
        )
        job["route"] = critique_result.get("route") or job.get("route") or "lar-local"
        job["clearance_decision"] = critique_result.get("clearance_decision") or job.get("clearance_decision")
        job["spent_eur"] = float(job["spent_eur"]) + _cost(critique_result)
        claims: list[dict[str, Any]] = []
        reviewed = _critique(critique_result, body, sources, claims)
        critique_id = _ulid()
        open_issues = [item["issue_id"] for item in reviewed["issues"] if item.get("open")]
        is_open = bool(open_issues) or float(reviewed["score"]) < stop_score
        STORE.put(
            f"{STORE.prefix}{job['job_id']}/critique/{critique_id}.json",
            json.dumps({"claims": claims, "score": reviewed["score"]}, sort_keys=True),
        )
        critique = {
            "critique_id": critique_id,
            "draft_version": version,
            "score": reviewed["score"],
            "open": is_open,
            "issues": [
                {
                    "issue_id": item["issue_id"],
                    "severity": item["severity"],
                    "kind": item["kind"],
                    "citation": item["citation"],
                }
                for item in reviewed["issues"]
            ],
        }
        job["critiques"].append(critique)
        job["drafts"].append({"version": version, "ref": ref, "score": reviewed["score"], "body": body})
        job["rounds"] = version
        if is_open:
            job["open_critique_ids"].append(critique_id)
        conn.execute(
            """
            INSERT INTO lar.deep_work_critiques (
              critique_id, ns, job_id, draft_version, score, open
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (critique_id, ns, job["job_id"], version, reviewed["score"], is_open),
        )
        events.append(_event("lar.sched.deepwork.progressed", ns, job["job_id"]))
        events.append(_event("lar.sched.critique.raised", ns, critique_id))
        best = max(job["drafts"], key=lambda item: (float(item["score"]), int(item["version"])))
        job["best_draft_ref"] = best["ref"]
        job["best_score"] = float(best["score"])
        if float(reviewed["score"]) >= stop_score:
            job["stop_reason"] = "stop_score"
            break
        if cap is not None and float(job["spent_eur"]) >= float(cap):
            job["stop_reason"] = "budget_cap"
            break
        if int(job["rounds"]) >= max_rounds:
            job["stop_reason"] = "max_rounds"
            break
    job["status"] = "waiting_owner"
    card_id = _ulid()
    card = {
        "card_id": card_id,
        "ns": ns,
        "kind": "plan",
        "state": "needs_you",
        "title_code": "deepwork.needs_you",
        "draft_ref": job.get("best_draft_ref"),
        "critique_ids": list(job["open_critique_ids"]),
    }
    job["card_id"] = card_id
    job["card"] = card
    conn.execute(
        """
        INSERT INTO lar.cards (card_id, ns, run_id, state, card, updated_seq, updated_at)
        VALUES (%s, %s, NULL, 'needs_you', %s::jsonb, 1, now())
        """,
        (card_id, ns, json.dumps(card)),
    )
    events.append(_card_event(ns, card_id))


def create_job(conn: Any, ns: str, principal: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Standing jobs and over-cap jobs become proposals. Urgency does not start them."""
    if not ns or not principal:
        raise ValueError("namespace required")
    urgency = fields.get("urgency", 0)
    _ = urgency
    _ = fields.get("deadline_hard")
    standing = bool(fields.get("standing"))
    try:
        est_cost = float(fields.get("est_cost_eur") or 0)
    except (TypeError, ValueError):
        est_cost = 0.0
    cap_raw = fields.get("budget_cap_eur")
    cap = None if cap_raw is None else float(cap_raw)
    stop_score = float(fields.get("stop_score") if fields.get("stop_score") is not None else STOP_SCORE)
    max_rounds = int(fields.get("max_rounds") if fields.get("max_rounds") is not None else MAX_ROUNDS)
    if max_rounds < 1:
        raise ValueError("max_rounds")
    goal = str(fields.get("goal") or "")
    sources = list(fields.get("sources") or [])
    job_id = _ulid()
    if goal:
        STORE.put(f"{STORE.prefix}{job_id}/goal.txt", goal)
    job: dict[str, Any] = {
        "job_id": job_id,
        "ns": ns,
        "standing": standing,
        "route_hint": fields.get("route_hint") or "lar-deep",
        "privacy_class": fields.get("privacy_class") or "tailnet",
        "spans": list(fields.get("spans") or []),
        "rounds": 0,
        "max_rounds": max_rounds,
        "stop_score": stop_score,
        "budget_cap_eur": cap,
        "est_cost_eur": est_cost,
        "spent_eur": 0.0,
        "status": "drafting",
        "proposal_id": None,
        "best_draft_ref": None,
        "best_score": None,
        "stop_reason": None,
        "card_id": None,
        "card": None,
        "drafts": [],
        "critiques": [],
        "open_critique_ids": [],
        "route": None,
        "clearance_decision": None,
        "deadline_hard": False,
        "ran": False,
    }
    reason = _gate_reason(standing, est_cost, cap)
    events: list[dict[str, Any]] = []
    with conn.transaction():
        _as_app(conn, ns)
        if reason:
            job["status"] = "proposed"
            job["stop_reason"] = reason
            job["proposal_id"] = _insert_proposal(conn, ns, job_id, principal, reason)
            _insert_job(conn, job)
        else:
            _insert_job(conn, job)
            _run_loop(job, sources, events, conn)
            if job.get("stop_reason") == "shed":
                job["ran"] = False
                job["status"] = "stopped"
            else:
                job["ran"] = True
            _finish_job(conn, job)
    JOBS[job_id] = job
    if job.get("stop_reason") == "shed":
        from loadshed import hold

        stopped = stop(job_id, "shed")
        job["checkpoint_id"] = stopped["checkpoint_id"]
        kind = "self_critique_extra_rounds" if int(job["rounds"]) else "deep_work_background_passes"
        hold(ns, kind, job_id)
    _publish(events)
    return _public_job(job)


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "standing": bool(job["standing"]),
        "proposal_id": job.get("proposal_id"),
        "rounds": int(job["rounds"]),
        "stop_reason": job.get("stop_reason"),
        "route_hint": job.get("route_hint"),
        "route": job.get("route"),
        "clearance_decision": job.get("clearance_decision"),
        "draft_ref": job.get("best_draft_ref"),
        "spent_eur": float(job.get("spent_eur") or 0),
        "deadline_hard": False,
        "ran": bool(job.get("ran")),
        "card": job.get("card"),
        "critiques": list(job.get("critiques") or []),
        "open_critique_ids": list(job.get("open_critique_ids") or []),
    }


def confirm_deadline(conn: Any, ns: str, task_id: str, sub: str) -> dict[str, Any]:
    """The only writer of deadline_hard. The caller already checked iss=edge."""
    if not ns or not task_id or not sub:
        raise ValueError("namespace required")
    with conn.transaction():
        owner = conn.execute(
            "SELECT principals FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
        if owner is None or sub not in list(owner[0] or []):
            raise PermissionError("NS_OWNER")
        _as_app(conn, ns)
        conn.execute("SELECT set_config('lar.deadline_confirm', %s, true)", (task_id,))
        row = conn.execute(
            """
            UPDATE lar.tasks
               SET deadline_hard = true
             WHERE task_id = %s AND ns = %s
            RETURNING task_id, deadline_hard
            """,
            (task_id, ns),
        ).fetchone()
    if row is None:
        raise LookupError(task_id)
    return {"task_id": row[0], "deadline_hard": bool(row[1])}


def record_deadline(conn: Any, ns: str, text: str, *, urgency: float = 0.0) -> dict[str, Any]:
    extracted = extract_deadline(text, urgency=urgency)
    if not extracted["deadline"]:
        raise ValueError("deadline")
    if extracted["deadline_hard"]:
        raise RuntimeError("extracted deadline must stay soft")
    task_id = _ulid()
    with conn.transaction():
        _as_app(conn, ns)
        conn.execute(
            """
            INSERT INTO lar.tasks (
              task_id, ns, kind, origin, priority, deadline, deadline_hard,
              est_cost_eur, route_hint, privacy_class, status
            ) VALUES (
              %s, %s, 'deep_work', 'owner', 0, %s, false,
              0, 'lar-deep', 'tailnet', 'queued'
            )
            """,
            (task_id, ns, extracted["deadline"]),
        )
    return {
        "task_id": task_id,
        "deadline": extracted["deadline"],
        "deadline_hard": False,
        "urgency": float(urgency or 0),
    }


def _best_draft(job: dict[str, Any]) -> tuple[str | None, str]:
    drafts = list(job.get("drafts") or [])
    if drafts:
        best = max(drafts, key=lambda item: (float(item["score"]), int(item["version"])))
        return best.get("ref"), str(best.get("body") or STORE.objects.get(best.get("ref") or "", ""))
    ref = job.get("best_draft_ref")
    body = STORE.objects.get(ref, "") if ref else ""
    return ref, body


def _load_job(job_id: str) -> dict[str, Any] | None:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return None
    import psycopg

    with psycopg.connect(url) as conn:
        row = conn.execute(
            """
            SELECT job_id, ns, status, best_draft_ref, checkpoint_id
            FROM lar.deep_work_jobs
            WHERE job_id = %s
            """,
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "job_id": row[0],
        "ns": row[1],
        "status": row[2],
        "best_draft_ref": row[3],
        "checkpoint_id": row[4],
        "drafts": [],
    }


def _persist_stop(job: dict[str, Any]) -> None:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return
    import psycopg

    with psycopg.connect(url) as conn:
        with conn.transaction():
            _as_app(conn, job["ns"])
            conn.execute(
                """
                UPDATE lar.deep_work_jobs
                   SET status = 'stopped',
                       checkpoint_id = %s,
                       best_draft_ref = %s,
                       stop_reason = %s
                 WHERE job_id = %s AND ns = %s
                """,
                (
                    job.get("checkpoint_id"),
                    job.get("best_draft_ref"),
                    job.get("stop_reason"),
                    job["job_id"],
                    job["ns"],
                ),
            )


def stop(job_id, reason):
    """Checkpoint the best draft. Does not send mail or book a calendar."""
    if not job_id:
        raise ValueError("job_id")
    job = JOBS.get(str(job_id))
    if job is None:
        job = _load_job(str(job_id))
    if job is None:
        raise LookupError(job_id)
    draft_ref, body = _best_draft(job)
    checkpoint_id = _ulid()
    if draft_ref:
        STORE.put(STORE.checkpoint_ref(str(job_id), checkpoint_id), body)
    job["status"] = "stopped"
    job["state"] = "stopped"
    job["checkpoint_id"] = checkpoint_id
    job["best_draft_ref"] = draft_ref
    job["stop_reason"] = _reason_code(reason)
    JOBS[str(job_id)] = job
    _persist_stop(job)
    return {
        "state": "stopped",
        "draft_ref": draft_ref,
        "checkpoint_id": checkpoint_id,
        "job_id": str(job_id),
        "reason_code": job["stop_reason"],
    }
