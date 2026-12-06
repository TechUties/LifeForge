"""Scheduler. asyncio tick, no APScheduler. Triggers are proposals until confirm.

An unconfirmed trigger starts through start_run with no act, so a commit-class
call becomes a proposal. Turn and delegation refusals stay in the dispatcher.
Scheduled work never selects claude_code or cursor. Quiet hours hold a push
unless the interruption rule allows it. The tick is 30 seconds.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

from budget import (
    SUBSCRIPTION_RUNNERS,
    cloud_envelope,
    exhausted_event,
    load_budgets,
    notice_card,
    pacing_event,
    scheduled_route,
    view as budget_view,
)
from dispatcher import call_decision, start_run
from interrupt import (
    ZURICH,
    decide,
    emit_scored,
    recent_interrupt_feature,
    urgency_from_deadline,
)

TICK_S = 30
DIGEST_HOUR = 7
DIGEST_MINUTE = 5


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _aware(when: datetime) -> datetime:
    if when.tzinfo is None:
        return when.replace(tzinfo=ZURICH)
    return when.astimezone(ZURICH)


def wall_instants(year: int, month: int, day: int, hour: int, minute: int) -> list[datetime]:
    """Real Europe/Zurich instants for a wall clock. Gaps drop out. Folds both stay."""
    found: list[datetime] = []
    seen: set[float] = set()
    for fold in (0, 1):
        cand = datetime(year, month, day, hour, minute, tzinfo=ZURICH, fold=fold)
        back = datetime.fromtimestamp(cand.timestamp(), ZURICH)
        if (back.hour, back.minute, back.utcoffset()) != (hour, minute, cand.utcoffset()):
            continue
        stamp = cand.timestamp()
        if stamp in seen:
            continue
        seen.add(stamp)
        found.append(cand)
    found.sort(key=lambda item: item.timestamp())
    return found


def cron_between(rrule_text: str, start: datetime, end: datetime) -> list[datetime]:
    """Occurrences in Zurich, including the DST change."""
    start_l = _aware(start)
    end_l = _aware(end)
    rule = rrulestr(rrule_text, dtstart=start_l)
    found: list[datetime] = []
    seen: set[float] = set()
    for item in rule.between(start_l, end_l, inc=True):
        local = item.astimezone(ZURICH)
        for real in wall_instants(local.year, local.month, local.day, local.hour, local.minute):
            if start_l <= real <= end_l and real.timestamp() not in seen:
                seen.add(real.timestamp())
                found.append(real)
    found.sort(key=lambda value: value.timestamp())
    return found


def priority(importance: float, urgency: float, owner_boost: float, age_norm: float) -> float:
    return 0.4 * importance + 0.3 * urgency + 0.2 * owner_boost + 0.1 * age_norm


def _probe_configured() -> bool:
    import os

    return bool(os.environ.get("GLUETUN_CONTROL_URL", "").strip())


def _live_net_state() -> dict[str, Any] | None:
    from net import current_net_state

    return current_net_state()


def age_norm(created_at: datetime, now: datetime, horizon_h: float = 168.0) -> float:
    elapsed = max(0.0, (now - created_at).total_seconds() / 3600.0)
    if horizon_h <= 0:
        return 0.0
    return max(0.0, min(1.0, elapsed / horizon_h))


class MemoryNtfy:
    """In-process ntfy. Tests use this. The live topic is LAR_NTFY_TOPIC."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []

    def __call__(self, topic: str, payload: dict[str, Any]) -> None:
        self.posts.append({"topic": topic, "payload": dict(payload)})


class Scheduler:
    def __init__(
        self,
        *,
        now: Callable[[], datetime] | None = None,
        tick_s: float = TICK_S,
        ntfy: Callable[[str, dict[str, Any]], None] | None = None,
        topic: str | None = None,
        scope_valid: Callable[..., bool] | None = None,
        conn: Any = None,
        budgets: dict[str, Any] | None = None,
        spend_rows: list[dict[str, Any]] | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.tick_s = tick_s
        self.ntfy = ntfy if ntfy is not None else MemoryNtfy()
        self.topic = topic
        self.scope_valid = scope_valid
        self.conn = conn
        self.budgets = budgets if budgets is not None else load_budgets()
        self.spend_rows = spend_rows if spend_rows is not None else []
        self.publish = publish
        self.triggers: list[dict[str, Any]] = []
        self.tasks: list[dict[str, Any]] = []
        self.deliveries: list[dict[str, Any]] = []
        self.digest: list[dict[str, Any]] = []
        self.cards: list[dict[str, Any]] = []
        self.activity: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.push_times: list[datetime] = []
        self.last_digest_date = None
        self.previous_factor: dict[str, float] = {}
        self.net_state: dict[str, Any] | None = None
        self._stopped = False

    def add_trigger(self, trigger: dict[str, Any]) -> dict[str, Any]:
        row = dict(trigger)
        row.setdefault("enabled", True)
        row.setdefault("confirmed_by", None)
        row.setdefault("spec", {})
        row.setdefault("kind", "cron")
        self.triggers.append(row)
        return row

    def stop(self) -> None:
        self._stopped = True

    async def serve(self, *, sleep: Callable[[float], Any] | None = None) -> None:
        pause = sleep or asyncio.sleep
        while not self._stopped:
            self.tick()
            await pause(self.tick_s)

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        from ritual import leases_open

        if not leases_open():
            return []
        moment = _aware(now or self.now())
        fired = []
        for trigger in self.triggers:
            if not trigger.get("enabled", True):
                continue
            if not self._due(trigger, moment):
                continue
            fired.append(self._fire(trigger, moment))
        if self._digest_due(moment) and self.digest:
            self._flush_digest(moment)
        hook = getattr(self, "watch_check", None)
        if hook is not None:
            hook(moment)
        return fired

    def _due(self, trigger: dict[str, Any], now: datetime) -> bool:
        kind = trigger.get("kind")
        spec = trigger.get("spec") or {}
        last = trigger.get("last_fired_at")
        if kind == "cron":
            if last is not None:
                start = _aware(last) + timedelta(seconds=1)
            elif spec.get("dtstart"):
                start = _aware(datetime.fromisoformat(spec["dtstart"]))
            else:
                start = now - timedelta(days=1)
            return bool(cron_between(spec["rrule"], start, now))
        if kind == "deadline":
            if trigger.get("last_fired_at") is not None:
                return False
            deadline = datetime.fromisoformat(spec["deadline"])
            lead = float(spec.get("lead_time_h") or 24)
            return now >= _aware(deadline) - timedelta(hours=lead)
        if kind == "event":
            pattern = spec.get("pattern")
            pending = trigger.get("pending_events") or []
            return any(item == pattern for item in pending)
        return False

    def note_event(self, event_type: str) -> None:
        for trigger in self.triggers:
            if trigger.get("kind") != "event":
                continue
            trigger.setdefault("pending_events", []).append(event_type)

    def _fire(self, trigger: dict[str, Any], now: datetime) -> dict[str, Any]:
        event_id = _ulid()
        fired = self._emit(
            "lar.sched.trigger.fired",
            trigger["ns"],
            {"trigger_id": trigger["id"]},
            subject=trigger["id"],
            idempotency_key=f"fired.{trigger['id']}.{event_id}",
        )
        started = start_scheduled(
            trigger["ns"],
            trigger,
            event_id,
            scope_valid=self.scope_valid,
            conn=self.conn,
            exp=int(now.timestamp()) + 3600,
        )
        task = self._enqueue(trigger, started, now)
        route = self._pace(trigger["ns"], task, now)
        scored = self._judge(trigger, task, now)
        delivery = self.deliver(trigger["ns"], task, scored, now)
        trigger["last_fired_at"] = now
        if trigger.get("kind") == "event":
            trigger["pending_events"] = []
        return {
            "event": fired,
            "run": started["run"],
            "commit": started["commit"],
            "task": task,
            "route": route,
            "scored": scored,
            "delivery": delivery,
        }

    def _enqueue(self, trigger: dict[str, Any], started: dict[str, Any], now: datetime) -> dict[str, Any]:
        spec = trigger.get("spec") or {}
        importance = float(spec.get("importance") or 0)
        owner_boost = float(spec.get("owner_boost") or 0)
        if spec.get("deadline"):
            deadline = _aware(datetime.fromisoformat(spec["deadline"]))
            hours_left = (deadline - now).total_seconds() / 3600.0
            urgency = urgency_from_deadline(hours_left, float(spec.get("lead_time_h") or 24))
        else:
            deadline = None
            urgency = float(spec.get("urgency") or 0)
        created = trigger.get("created_at") or now
        rank = priority(importance, urgency, owner_boost, age_norm(_aware(created), now))
        run = started["run"]
        proposal = bool(started["commit"] and started["commit"].get("decision") == "allow_as_proposal")
        task = {
            "task_id": _ulid(),
            "ns": trigger["ns"],
            "kind": spec.get("task_kind") or "reminder",
            "origin": f"trigger:{trigger['id']}",
            "priority": rank,
            "deadline": deadline.isoformat() if deadline else None,
            "deadline_hard": False,
            "est_cost_eur": float(spec.get("est_cost_eur") or 0),
            "est_minutes": spec.get("est_minutes"),
            "route_hint": spec.get("route_hint") or "lar-default",
            "privacy_class": spec.get("privacy_class") or "tailnet",
            "status": "running" if run.get("run_id") else "queued",
            "attempts": 1 if run.get("run_id") else 0,
            "max_attempts": 3,
            "not_before": None,
            "trigger_id": trigger["id"],
            "run_id": run.get("run_id"),
            "executed": False,
            "proposal": proposal,
            "proposal_id": _ulid() if proposal else None,
            "importance": importance,
            "urgency": urgency,
            "owner_boost": owner_boost,
        }
        if run.get("refused"):
            task["status"] = "cancelled"
        self.tasks.append(task)
        self._emit("lar.sched.task.queued", trigger["ns"], {}, subject=task["task_id"])
        return task

    def _pace(self, ns: str, task: dict[str, Any], now: datetime) -> dict[str, Any]:
        snapshot = budget_view(self.budgets, self.spend_rows, now=now, previous=self.previous_factor)
        envelope = cloud_envelope(snapshot) or {"ratio": 0, "soft_pct": 0.8, "hard_pct": 1.0, "id": "cloud-api", "pacing_factor": 1}
        chosen = scheduled_route(task.get("route_hint"), envelope)
        if chosen["route"] in SUBSCRIPTION_RUNNERS or task.get("route_hint") in SUBSCRIPTION_RUNNERS:
            if chosen["route"] in SUBSCRIPTION_RUNNERS:
                chosen = dict(chosen, route="lar-local", stopped=False)
        task["route"] = chosen["route"]
        if chosen["stopped"]:
            task["status"] = "cancelled"
            task["executed"] = False
            card = notice_card(ns, title_code="budget.envelope.exhausted")
            self.cards.append(card["card"])
            self.events.append(card["event"])
            self.events.append(exhausted_event(ns))
            if self.publish is not None:
                self.publish(card["event"])
        elif self.net_state is not None or _probe_configured():
            from dispatcher import net_ok_hold

            state = self.net_state if self.net_state is not None else _live_net_state()
            if state is not None:
                gate = net_ok_hold(
                    ns,
                    chosen.get("route"),
                    origin_kind="scheduler",
                    net_state=state,
                    publish=self.publish,
                )
                if gate.get("egress_path"):
                    task["egress_path"] = gate["egress_path"]
                if gate["held"]:
                    task["status"] = "held"
                    task["executed"] = False
                    if gate.get("card"):
                        self.cards.append(gate["card"])
                    self.events.extend(gate.get("events") or [])
        if envelope.get("pacing_changed"):
            self.events.append(pacing_event(ns))
        if envelope.get("id"):
            self.previous_factor[str(envelope["id"])] = float(envelope.get("pacing_factor") or 0)
        return chosen

    def _judge(self, trigger: dict[str, Any], task: dict[str, Any], now: datetime) -> dict[str, Any]:
        spec = trigger.get("spec") or {}
        features = {
            "urgency": float(task.get("urgency") or 0),
            "importance": float(spec.get("importance") or 0),
            "actionability": float(spec.get("actionability") or 0.2),
            "confidence": float(spec.get("confidence") or 0),
            "interrupt_cost": float(spec.get("interrupt_cost") if spec.get("interrupt_cost") is not None else 0.3),
            "recent_interrupts": recent_interrupt_feature(self.push_times, now),
            "cost_norm": float(spec.get("cost_norm") or 0),
        }
        standing = spec.get("quiet")
        return decide(features, now=now, standing=standing if isinstance(standing, dict) else None)

    def deliver(self, ns: str, task: dict[str, Any], scored: dict[str, Any], now: datetime) -> dict[str, Any]:
        if task.get("status") == "held":
            scored = dict(scored, decision="silent")
        if task.get("status") == "cancelled" and task.get("route") is None:
            scored = dict(scored, decision="silent")
        marker = emit_scored(ns, scored, publish=self.publish)
        self.events.append(marker["event"])
        delivery = {
            "id": _ulid(),
            "ns": ns,
            "task_id": task["task_id"],
            "score": float(scored["S"]),
            "features": marker["features"],
            "decision": scored["decision"],
            "outcome": None,
            "ts": now.isoformat(),
        }
        self.deliveries.append(delivery)
        decision = scored["decision"]
        if decision == "push":
            card = notice_card(ns, title_code="sched.needs_you")
            self.cards.append(card["card"])
            self.events.append(card["event"])
            topic = self.topic or ""
            if topic:
                self.ntfy(topic, {"title_code": "sched.needs_you", "card_id": card["card"]["card_id"]})
            self.push_times.append(now)
            self._emit("lar.sched.delivery.sent", ns, {}, subject=delivery["id"])
        elif decision == "digest":
            self.digest.append({"delivery_id": delivery["id"], "task_id": task["task_id"], "ns": ns})
        else:
            self.activity.append(
                {
                    "activity_id": _ulid(),
                    "ns": ns,
                    "actor": "scheduler",
                    "action": "sched.silent",
                    "target": task["task_id"],
                    "outcome": "succeeded",
                    "side_effect_class": "read",
                    "why": None,
                }
            )
        return delivery

    def _digest_due(self, now: datetime) -> bool:
        local = _aware(now)
        slot = local.replace(hour=DIGEST_HOUR, minute=DIGEST_MINUTE, second=0, microsecond=0)
        if local < slot:
            return False
        return self.last_digest_date != local.date()

    def _flush_digest(self, now: datetime) -> dict[str, Any] | None:
        if not self.digest:
            return None
        ns = self.digest[0]["ns"]
        card = notice_card(ns, title_code="sched.digest", kind="digest")
        card["card"]["item_ids"] = [item["task_id"] for item in self.digest]
        self.cards.append(card["card"])
        self.events.append(card["event"])
        self._emit("lar.sched.delivery.sent", ns, {}, subject=card["card"]["card_id"])
        self.digest.clear()
        self.last_digest_date = _aware(now).date()
        return card

    def _emit(
        self,
        event_type: str,
        ns: str,
        data: dict[str, Any],
        *,
        subject: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        from lar_bus import new_envelope, validate_envelope

        event = new_envelope(
            type=event_type,
            source="lar://core/scheduler",
            namespace=ns,
            actor={"kind": "scheduler", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject,
            idempotency_key=idempotency_key,
        )
        validate_envelope(event)
        self.events.append(event)
        if self.publish is not None:
            self.publish(event)
        return event


def start_scheduled(
    ns: str,
    trigger: dict[str, Any],
    event_id: str,
    *,
    scope_valid: Callable[..., bool] | None = None,
    conn: Any = None,
    exp: int | None = None,
) -> dict[str, Any]:
    """Confirmed triggers pass {sub, exp}. Unconfirmed triggers pass no sub."""
    if not ns:
        raise ValueError("namespace required")
    confirmed_by = trigger.get("confirmed_by")
    act: dict[str, Any] | None
    if confirmed_by:
        act = {"sub": confirmed_by, "exp": exp}
    else:
        act = None
    run = start_run(
        ns,
        act,
        {"kind": "scheduler", "trigger_id": trigger["id"], "event_id": event_id},
        scope_valid=scope_valid,
        conn=conn,
    )
    if run.get("refused"):
        return {"run": run, "commit": None, "executed": False}
    commit = call_decision(run, "commit")
    commit = dict(commit)
    commit["executed"] = False
    commit["proposal"] = commit.get("decision") == "allow_as_proposal"
    return {"run": run, "commit": commit, "executed": False}


def confirm_trigger(conn: Any, ns: str, trigger_id: str, sub: str) -> dict[str, Any]:
    """The only writer of confirmed_by. Caller has already checked iss=edge."""
    if not ns or not trigger_id or not sub:
        raise ValueError("namespace required")
    with conn.transaction():
        owner = conn.execute(
            "SELECT principals FROM lar.namespaces WHERE ns = %s",
            (ns,),
        ).fetchone()
        if owner is None or sub not in list(owner[0] or []):
            raise PermissionError("NS_OWNER")
        role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if role:
            conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
        conn.execute("SELECT set_config('lar.trigger_confirm', %s, true)", (trigger_id,))
        row = conn.execute(
            """
            UPDATE lar.triggers
               SET confirmed_by = %s,
                   confirmed_at = now()
             WHERE id = %s AND ns = %s
            RETURNING id, confirmed_by, enabled
            """,
            (sub, trigger_id, ns),
        ).fetchone()
    if row is None:
        raise LookupError(trigger_id)
    return {"id": row[0], "confirmed_by": row[1], "enabled": row[2]}
