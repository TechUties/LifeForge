"""Owner-ordered load shedding.

When CPU, memory, or budget run dry, something has to give, and the owner
already chose what that is. The policy file is the gate. Gates and the
conversation stay up, because an overloaded assistant that drops a gate is
worse than a slow one.

Any trigger at or above its raise bound steps the level up by one on the
15 s evaluation. A level drops only after 10 continuous minutes with every
trigger at or below its lower bound. Each level includes the previous shed
classes. never_shed members stay allowed even if a bad edit lists them.

Classes without a starter in this slice (shadow_evals, selfimprove_mining,
digest_generation, place_inference, rhythm_recompute, prefetch) are still
refused by allowed(). Wiring those starters belongs to their own slices.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from attention_queue import AttentionQueue

EVAL_S = 15.0
HYSTERESIS_S = 600.0
TRIGGERS = ("cpu", "ram", "budget")
REQUIRED_NEVER = (
    "human_gates",
    "conversation_loop",
    "proposals",
    "canary_echo",
    "attention_queue",
    "attention",
    "attention_override",
)
ROADMAP_ORDER = (
    (
        "deep_work_background_passes",
        "self_critique_extra_rounds",
        "shadow_evals",
        "selfimprove_mining",
    ),
    (
        "non_urgent_notifications",
        "digest_generation",
        "place_inference",
        "rhythm_recompute",
    ),
    (
        "parallel_subagents",
        "prefetch",
        "speculative_quick_lane",
    ),
)
FAILURE = {
    "cpu": "RATE_LIMITED",
    "ram": "STORAGE_PRESSURE",
    "budget": "BUDGET_EXHAUSTED",
}
_current: "LoadShed | None" = None


def policy_path() -> Path:
    env = os.environ.get("LAR_SHEDDING_FILE")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/shedding.yaml"
        if candidate.is_file():
            return candidate
    return Path("personal-assistant/lar/shedding.yaml")


def load_policy(path: Path | None = None) -> dict[str, Any]:
    raw = yaml.safe_load((path or policy_path()).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("shedding policy")
    return raw


def policy_problems(policy: dict[str, Any] | None = None) -> list[str]:
    """CI check. Fails when a never-shed class can be shed."""
    body = load_policy() if policy is None else policy
    never = [str(item) for item in body.get("never_shed") or []]
    problems: list[str] = []
    for name in REQUIRED_NEVER:
        if name not in never:
            problems.append(f"never_shed missing {name}")
    listed: list[str] = []
    for entry in body.get("order") or []:
        if not isinstance(entry, dict):
            problems.append("shed level is not a map")
            continue
        for name in entry.get("shed") or []:
            listed.append(str(name))
    for name in REQUIRED_NEVER:
        if name in listed:
            problems.append(f"{name} can be shed")
    for name in never:
        if name in listed:
            problems.append(f"{name} is both never_shed and shed")
    return problems


def shed_order(policy: dict[str, Any] | None = None) -> list[list[str]]:
    body = load_policy() if policy is None else policy
    groups: list[list[str]] = []
    for entry in body.get("order") or []:
        groups.append([str(name) for name in (entry.get("shed") or [])])
    return groups


class LoadShed:
    def __init__(
        self,
        *,
        policy: dict[str, Any] | None = None,
        namespaces: list[str] | None = None,
        attention: AttentionQueue | None = None,
        publish: Any = None,
        persist: bool = False,
    ) -> None:
        self.policy = policy if policy is not None else load_policy()
        self.namespaces = list(namespaces or [])
        self.attention = attention if attention is not None else AttentionQueue()
        self.publish = publish
        self.persist = persist
        self.level = 0
        self.samples: list[tuple[datetime, str, float]] = []
        self.events: list[dict[str, Any]] = []
        self.activity: list[dict[str, Any]] = []
        self.paused: list[str] = []
        self.resumed: list[str] = []
        self.holds: list[dict[str, str]] = []
        self.live = False
        self._stopped = False
        self._last_eval: datetime | None = None
        self._below_since: datetime | None = None
        self._triggers = self.policy.get("triggers") or {}
        self._never = {str(item) for item in self.policy.get("never_shed") or []}

    def stop(self) -> None:
        self._stopped = True

    def allowed(self, task_class: str) -> bool:
        if task_class in REQUIRED_NEVER or task_class in self._never:
            return True
        return task_class not in self.shed_classes()

    def shed_classes(self, level: int | None = None) -> list[str]:
        current = self.level if level is None else int(level)
        found: list[str] = []
        for entry in self.policy.get("order") or []:
            if int(entry.get("level") or 0) <= current:
                for name in entry.get("shed") or []:
                    text = str(name)
                    if text not in found and text not in REQUIRED_NEVER and text not in self._never:
                        found.append(text)
        return found

    def ingest(self, *, now: datetime | None = None, cpu: float | None = None, ram: float | None = None, budget: float | None = None) -> None:
        moment = _moment(now)
        for name, value in (("cpu", cpu), ("ram", ram), ("budget", budget)):
            if value is None:
                continue
            self.samples.append((moment, name, float(value)))

    def hold(self, ns: str, task_class: str, ref: str, *, attention: Any = None) -> dict[str, Any]:
        if not ns or not ref:
            raise ValueError("namespace required")
        if self.allowed(task_class):
            return {"held": False, "task_class": task_class, "ref": str(ref)}
        item = {"ref": str(ref), "task_class": task_class, "level": int(self.level)}
        queue = attention if attention is not None else self.attention
        queue.enqueue(ns, item)
        self.holds.append({"ns": ns, "ref": str(ref), "task_class": task_class})
        return {"held": True, "task_class": task_class, "ref": str(ref)}

    def evaluate(self, now: datetime | None = None) -> int:
        moment = _moment(now)
        if self._last_eval is not None and (moment - self._last_eval).total_seconds() < EVAL_S:
            return self.level
        self._last_eval = moment
        if self.live:
            self._pull_live(moment)
        self._trim(moment)
        raised = self._raised(moment)
        below, below_name, below_value = self._below(moment)
        if raised:
            self._below_since = None
            if self.level < 3:
                name, value = _pick(raised)
                self._step(self.level + 1, name, value, "shed", moment)
        elif below and self.level > 0:
            if self._below_since is None:
                self._below_since = moment
            elif (moment - self._below_since).total_seconds() >= HYSTERESIS_S:
                self._step(self.level - 1, below_name, below_value, "restored", moment)
                self._below_since = moment
        elif not below:
            self._below_since = None
        return self.level

    async def serve(self) -> None:
        import asyncio

        self.live = True
        while not self._stopped:
            try:
                self._ensure_namespaces()
                self.evaluate()
            except Exception:
                pass
            await asyncio.sleep(EVAL_S)

    def _step(self, new_level: int, trigger: str, value: float, kind: str, moment: datetime) -> None:
        old = self.level
        self.level = int(new_level)
        paused = 0
        if self.level > old and "deep_work_background_passes" in self.shed_classes():
            paused = self._pause_jobs()
        if self.level < old:
            paused = self._resume_jobs()
        self._announce(kind, trigger, value, paused, moment)

    def _pause_jobs(self) -> int:
        import deepwork

        count = 0
        for job_id, job in list(deepwork.JOBS.items()):
            if job.get("status") not in {"drafting", "critiquing"}:
                continue
            try:
                deepwork.stop(job_id, "shed")
            except (LookupError, ValueError):
                continue
            self.paused.append(str(job_id))
            count += 1
        return count

    def _resume_jobs(self) -> int:
        if "deep_work_background_passes" in self.shed_classes():
            return 0
        import deepwork

        count = 0
        for job_id in list(self.paused):
            job = deepwork.JOBS.get(job_id)
            if job is not None:
                job["shed_resume"] = True
            self.resumed.append(job_id)
            count += 1
        self.paused.clear()
        return count

    def _announce(self, kind: str, trigger: str, value: float, paused: int, moment: datetime) -> None:
        if trigger not in TRIGGERS:
            return
        event_type = "lar.ops.load.shed" if kind == "shed" else "lar.ops.load.restored"
        data = {
            "level": int(self.level),
            "trigger": trigger,
            "value": float(value),
            "paused_jobs": int(paused),
        }
        scopes = list(self.namespaces) or _env_namespaces()
        if not scopes:
            return
        for ns in scopes:
            envelope = _envelope(event_type, ns, data, moment, kind)
            self.events.append(envelope)
            row = {
                "activity_id": _ulid(),
                "ns": ns,
                "actor": "lar",
                "action": "load.shed" if kind == "shed" else "load.restored",
                "target": envelope["id"],
                "side_effect_class": "read",
                "outcome": "succeeded",
                "failure_class": FAILURE[trigger] if kind == "shed" else None,
                "why": None,
                "kind": "load",
                "event_id": envelope["id"],
            }
            self.activity.append(row)
            if self.publish is not None:
                self.publish(envelope)
            elif self.persist:
                _publish(envelope)
            if self.persist:
                _insert_activity(row)

    def _raised(self, now: datetime) -> list[tuple[str, float]]:
        found: list[tuple[str, float]] = []
        cpu = self._reading("cpu", now)
        ram = self._reading("ram", now)
        pace = self._reading("budget", now)
        if cpu is not None and cpu >= float(self._triggers["cpu"]["raise"]):
            found.append(("cpu", cpu))
        if ram is not None and ram >= float(self._triggers["ram"]["raise"]):
            found.append(("ram", ram))
        if pace is not None and pace >= float(self._triggers["budget"]["raise_pace"]):
            found.append(("budget", pace))
        return found

    def _below(self, now: datetime) -> tuple[bool, str, float]:
        cpu = self._reading("cpu", now)
        ram = self._reading("ram", now)
        pace = self._reading("budget", now)
        if cpu is None or ram is None or pace is None:
            return False, "cpu", 0.0
        quiet = (
            cpu <= float(self._triggers["cpu"]["lower"])
            and ram <= float(self._triggers["ram"]["lower"])
            and pace <= float(self._triggers["budget"]["lower_pace"])
        )
        name, value = max((("cpu", cpu), ("ram", ram), ("budget", pace)), key=lambda item: item[1])
        return quiet, name, value

    def _reading(self, name: str, now: datetime) -> float | None:
        spec = self._triggers[name]
        window = float(spec.get("window_s") or 0)
        rows: list[float] = []
        for ts, signal, value in self.samples:
            if signal != name:
                continue
            if window > 0 and (now - ts).total_seconds() > window:
                continue
            rows.append(value)
        if not rows:
            return None
        if window > 0:
            return sum(rows) / len(rows)
        return rows[-1]

    def _trim(self, now: datetime) -> None:
        horizon = now - timedelta(seconds=180)
        latest: dict[str, tuple[datetime, str, float]] = {}
        kept: list[tuple[datetime, str, float]] = []
        for row in self.samples:
            latest[row[1]] = row
            if row[0] >= horizon:
                kept.append(row)
        for row in latest.values():
            if row not in kept:
                kept.append(row)
        self.samples = kept

    def _ensure_namespaces(self) -> None:
        if self.namespaces:
            return
        found = _env_namespaces()
        if found:
            self.namespaces = found

    def _pull_live(self, now: datetime) -> None:
        url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
        if not url:
            return
        try:
            import psycopg

            from budget import cloud_envelope, load_budgets, read_ledger, view
            from health import query_samples
        except Exception:
            return
        try:
            with psycopg.connect(url) as conn:
                start = now - timedelta(seconds=float(self._triggers["cpu"].get("window_s") or 60))
                host_cpu = query_samples(conn, metric="host.cpu_ratio", start=start, end=now)
                host_ram = query_samples(conn, metric="host.ram_ratio", start=start, end=now)
                for row in host_cpu:
                    self.ingest(now=_parse_ts(row["ts"]), cpu=_ratio(row["value"]))
                for row in host_ram:
                    self.ingest(now=_parse_ts(row["ts"]), ram=_ratio(row["value"]))
                if not host_cpu:
                    for row in query_samples(conn, metric="container.cpu_pct", start=start, end=now):
                        self.ingest(now=_parse_ts(row["ts"]), cpu=_ratio(row["value"]))
                if not host_ram:
                    for row in query_samples(conn, metric="container.mem_bytes", start=start, end=now):
                        limit = float((row.get("labels") or {}).get("mem_limit_bytes") or 0)
                        if limit > 0:
                            self.ingest(now=_parse_ts(row["ts"]), ram=float(row["value"]) / limit)
                ns = (self.namespaces or _env_namespaces() or [""])[0]
                if ns:
                    snap = view(load_budgets(), read_ledger(conn, ns), now=now)
                    envelope = cloud_envelope(snap)
                    if envelope is not None and envelope.get("pace") is not None:
                        self.ingest(now=now, budget=float(envelope["pace"]))
        except Exception:
            return


def current() -> LoadShed:
    global _current
    if _current is None:
        _current = LoadShed()
    return _current


def reset() -> LoadShed:
    global _current
    _current = LoadShed()
    return _current


def bind(controller: LoadShed) -> LoadShed:
    global _current
    _current = controller
    return controller


def allowed(task_class: str) -> bool:
    return current().allowed(task_class)


def hold(ns: str, task_class: str, ref: str, *, attention: Any = None) -> dict[str, Any]:
    return current().hold(ns, task_class, ref, attention=attention)


def _moment(now: datetime | None) -> datetime:
    moment = datetime.now(timezone.utc) if now is None else now
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _pick(raised: list[tuple[str, float]]) -> tuple[str, float]:
    by_name = {name: value for name, value in raised}
    for name in reversed(TRIGGERS):
        if name in by_name:
            return name, by_name[name]
    return raised[0]


def _ratio(value: float) -> float:
    number = float(value)
    if number > 1.5:
        return number / 100.0
    return number


def _parse_ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _moment(value)
    text = str(value).replace("Z", "+00:00")
    return _moment(datetime.fromisoformat(text))


def _env_namespaces() -> list[str]:
    raw = os.environ.get("LAR_LOADSHED_NS", "").strip()
    return [item for item in raw.split(",") if item]


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _envelope(event_type: str, ns: str, data: dict[str, Any], moment: datetime, kind: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    stamp = int(moment.timestamp())
    envelope = new_envelope(
        type=event_type,
        source="lar://core/loadshed",
        namespace=ns,
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted", "tags": []},
        data=data,
        subject=f"level-{int(data['level'])}",
        idempotency_key=f"load.{kind}.{ns}.{int(data['level'])}.{stamp}",
    )
    validate_envelope(envelope)
    return envelope


def _publish(envelope: dict[str, Any]) -> None:
    from lar_bus import publish

    publish(envelope)


def _insert_activity(row: dict[str, Any]) -> None:
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return
    import psycopg

    with psycopg.connect(url) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('lar.ns', %s, true)", (row["ns"],))
            conn.execute(
                """
                INSERT INTO lar.activity (
                  activity_id, ns, time, actor, action, target, side_effect_class,
                  outcome, failure_class, why, kind, event_id
                ) VALUES (
                  %s, %s, now(), %s, %s, %s, %s,
                  %s, %s, %s, %s, %s
                )
                """,
                (
                    row["activity_id"],
                    row["ns"],
                    row["actor"],
                    row["action"],
                    row["target"],
                    row["side_effect_class"],
                    row["outcome"],
                    row["failure_class"],
                    row["why"],
                    row["kind"],
                    row["event_id"],
                ),
            )
