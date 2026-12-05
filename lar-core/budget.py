"""Budget pacing from fixture spend. Owner caps are the human gate (item 38).

Scheduled cloud work downgrades above the soft ratio and stops at the hard
ratio. Owner-initiated turns are warned and never blocked. Subscription pools
are counted and not forecast while their limits are null. Spend is the sum of
fixture rows.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

ZURICH = ZoneInfo("Europe/Zurich")
CLOUD_ROUTES = frozenset({"lar-fast", "lar-default", "lar-deep"})
DOWNGRADE = {
    "lar-deep": "lar-default",
    "lar-default": "lar-local",
    "lar-fast": "lar-local",
}
SUBSCRIPTION_RUNNERS = frozenset({"claude_code", "cursor", "cursor_cli"})


def budgets_path() -> Path:
    env = os.environ.get("LAR_BUDGETS_FILE")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/budgets.yaml"
        if candidate.is_file():
            return candidate
    return Path("personal-assistant/lar/budgets.yaml")


def load_budgets(path: Path | None = None) -> dict[str, Any]:
    raw = yaml.safe_load((path or budgets_path()).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("budgets")
    return raw


def month_elapsed(now: datetime) -> float:
    local = now.astimezone(ZURICH)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if local.month == 12:
        end = start.replace(year=local.year + 1, month=1)
    else:
        end = start.replace(month=local.month + 1)
    period = (end - start).total_seconds()
    if period <= 0:
        return 0.0
    return max(0.0, min(1.0, (local - start).total_seconds() / period))


def pace_of(spent: float, cap: float, elapsed: float) -> float:
    if cap <= 0 or elapsed <= 0:
        return 0.0 if spent <= 0 else float("inf")
    return spent / (cap * elapsed)


def projection_of(spent: float, elapsed: float) -> float:
    if elapsed <= 0:
        return 0.0 if spent <= 0 else float("inf")
    return spent / elapsed


def pacing_factor(pace: float, *, ratio: float | None = None, hard_pct: float = 1.0) -> float:
    """1 on pace, 1/pace through 1.5, and 0 past 1.5 or at the hard ratio."""
    if ratio is not None and ratio >= hard_pct:
        return 0.0
    if pace <= 1.0:
        return 1.0
    if pace <= 1.5:
        return 1.0 / pace
    return 0.0


def sum_fixture_spend(rows: list[dict[str, Any]], envelope_id: str) -> float:
    total = 0.0
    for row in rows:
        if row.get("envelope_id") != envelope_id:
            continue
        total += float(row.get("spent_eur") or 0)
    return total


def pool_used(rows: list[dict[str, Any]], pool_id: str) -> float:
    total = 0.0
    for row in rows:
        if row.get("pool_id") == pool_id or row.get("envelope_id") == pool_id:
            total += float(row.get("used") if "used" in row else row.get("spent_eur") or 0)
    return total


def _limit(pool: dict[str, Any]) -> float | None:
    if "owner_estimated_weekly_units" in pool:
        value = pool.get("owner_estimated_weekly_units")
    else:
        value = pool.get("month_pool_usd")
    if value is None:
        return None
    return float(value)


def envelope_view(
    envelope: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    elapsed: float,
    previous_factor: float | None = None,
) -> dict[str, Any]:
    cap = float(envelope["month_cap"])
    spent = sum_fixture_spend(rows, str(envelope["id"]))
    ratio = (spent / cap) if cap else 0.0
    pace = pace_of(spent, cap, elapsed)
    factor = pacing_factor(pace, ratio=ratio, hard_pct=float(envelope["hard_pct"]))
    changed = previous_factor is not None and abs(factor - previous_factor) > 0.1
    return {
        "id": envelope["id"],
        "month_cap": cap,
        "spent_eur": spent,
        "elapsed": elapsed,
        "ratio": ratio,
        "pace": pace,
        "projection": projection_of(spent, elapsed),
        "pacing_factor": factor,
        "soft_pct": float(envelope["soft_pct"]),
        "hard_pct": float(envelope["hard_pct"]),
        "routes": list(envelope.get("routes") or []),
        "pacing_changed": changed,
    }


def pool_view(pool: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    limit = _limit(pool)
    return {
        "id": pool["id"],
        "runner": pool["runner"],
        "used": pool_used(rows, str(pool["id"])),
        "limit": limit,
        "forecast": None,
    }


def view(
    budgets: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    elapsed: float | None = None,
    previous: dict[str, float] | None = None,
) -> dict[str, Any]:
    if elapsed is None:
        if now is None:
            raise ValueError("now")
        elapsed = month_elapsed(now)
    envelopes = []
    for envelope in budgets.get("api_envelopes") or []:
        prior = None if previous is None else previous.get(str(envelope["id"]))
        envelopes.append(envelope_view(envelope, rows, elapsed=elapsed, previous_factor=prior))
    pools = [pool_view(pool, rows) for pool in budgets.get("subscription_pools") or []]
    return {
        "currency": budgets.get("currency") or "EUR",
        "envelopes": envelopes,
        "subscription_pools": pools,
    }


def scheduled_route(
    hint: str | None,
    envelope: dict[str, Any],
) -> dict[str, Any]:
    """Never a subscription runner. Downgrade above soft. Stop cloud at hard."""
    route = hint or "lar-local"
    if route in SUBSCRIPTION_RUNNERS:
        route = "lar-default"
    ratio = float(envelope.get("ratio") or 0)
    soft = float(envelope.get("soft_pct") or 0.8)
    hard = float(envelope.get("hard_pct") or 1.0)
    if ratio >= hard and route in CLOUD_ROUTES:
        return {"route": None, "stopped": True, "downgraded": False, "notice": True}
    downgraded = False
    if ratio > soft and route in DOWNGRADE:
        route = DOWNGRADE[route]
        downgraded = True
    if route in SUBSCRIPTION_RUNNERS:
        route = "lar-local"
    return {"route": route, "stopped": False, "downgraded": downgraded, "notice": False}


def owner_turn(hint: str | None, envelope: dict[str, Any]) -> dict[str, Any]:
    """Owner-initiated work is warned at the hard ratio and never blocked."""
    route = hint or "lar-local"
    ratio = float(envelope.get("ratio") or 0)
    hard = float(envelope.get("hard_pct") or 1.0)
    warning = ratio >= hard and route in CLOUD_ROUTES
    return {"route": route, "blocked": False, "warning": warning}


def cloud_envelope(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    for envelope in snapshot.get("envelopes") or []:
        if envelope.get("id") == "cloud-api":
            return envelope
    envelopes = snapshot.get("envelopes") or []
    return envelopes[0] if envelopes else None


def pacing_event(ns: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.budget.pacing.changed",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
    )
    validate_envelope(event)
    return event


def exhausted_event(ns: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.budget.envelope.exhausted",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
    )
    validate_envelope(event)
    return event


def accept_cost(est_cost: float, *, remaining: float, pacing: float) -> bool:
    return float(est_cost) <= float(remaining) * float(pacing)


def read_ledger(conn: Any, ns: str) -> list[dict[str, Any]]:
    if conn is None or not ns:
        return []
    with conn.transaction():
        row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if row:
            conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
        found = conn.execute(
            """
            SELECT period, envelope_id, route, spent_eur
            FROM lar.budget_ledger
            WHERE ns = %s
            """,
            (ns,),
        ).fetchall()
    return [
        {
            "ns": ns,
            "period": item[0],
            "envelope_id": item[1],
            "route": item[2],
            "spent_eur": float(item[3]),
        }
        for item in found
    ]


def remaining_days(now: datetime) -> int:
    """Days left in the Zurich month, including today."""
    local = now.astimezone(ZURICH)
    if local.month == 12:
        end = local.replace(year=local.year + 1, month=1, day=1)
    else:
        end = local.replace(month=local.month + 1, day=1)
    return max(1, (end.date() - local.date()).days)


def reserve_rho(budgets: dict[str, Any] | None = None) -> float:
    """Owner-owned quiet-hours reserve. budgets.yaml is the gate; default 0.75."""
    data = budgets if budgets is not None else load_budgets()
    rho = float(data.get("quiet_reserve_rho", 0.75))
    if rho < 0 or rho > 1:
        raise ValueError("quiet_reserve_rho")
    return rho


def daily_allowance(remaining_envelope: float, days: int | float, factor: float) -> float:
    """remaining_envelope / remaining_days * pacing_factor."""
    span = max(1, int(days))
    return float(remaining_envelope) / span * float(factor)


def quiet_cloud_cap(allowance: float, rho: float | None = None, budgets: dict[str, Any] | None = None) -> float:
    """(1 - rho) * daily_allowance. rho reserves waking-hours cloud budget."""
    used = reserve_rho(budgets) if rho is None else float(rho)
    return (1.0 - used) * float(allowance)


def reserve_breach_event(ns: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.budget.reserve_breach",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
        subject="cloud-api",
    )
    validate_envelope(event)
    return event


def reserve_check(
    ns: str,
    *,
    cost: float,
    quiet_spent: float,
    cap: float,
) -> dict[str, Any]:
    """Log a breach when quiet cloud spend would pass the cap. Never blocks the owner."""
    exceeded = float(quiet_spent) + float(cost) > float(cap)
    event = reserve_breach_event(ns) if exceeded and ns else None
    return {"exceeded": exceeded, "blocked": False, "event": event, "cap": float(cap)}


def notice_card(ns: str, *, title_code: str, kind: str = "notice") -> dict[str, Any]:
    from ulid import ULID
    from lar_bus import new_envelope, validate_envelope

    card_id = str(ULID())
    event = new_envelope(
        type="lar.ui.card.needs_you",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"card_id": card_id, "kind": kind, "state": "needs_you"},
        subject=card_id,
        ui={"card_id": card_id, "render": "progressive", "priority": "interrupt"},
    )
    validate_envelope(event)
    card = {
        "card_id": card_id,
        "ns": ns,
        "kind": kind,
        "state": "needs_you",
        "title_code": title_code,
    }
    return {"card": card, "event": event}
