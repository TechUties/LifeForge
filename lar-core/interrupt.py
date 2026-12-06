"""Interruption judgment. Quiet hours and a confirmed trigger are the human gates.

Item 14: a push needs a score at or above 0.55, and during quiet hours only a
score at or above 0.85 with urgency at or above 0.9 may push. The owner can
change the window with a standing decision; the default is 22:00–07:00
Europe/Zurich. Learning follows delivery outcomes and does not raise authority.

The frozen lar.sched.interrupt.scored schema admits no data fields, so the
event is a content-free marker. Feature numbers live on the score record and
in lar.deliveries.features.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

ZURICH = ZoneInfo("Europe/Zurich")
FEATURE_KEYS = (
    "urgency",
    "importance",
    "actionability",
    "confidence",
    "interrupt_cost",
    "recent_interrupts",
    "cost_norm",
)
SIGNS = (1.0, 1.0, 1.0, 1.0, -1.0, -1.0, -1.0)
DEFAULT_WEIGHTS = (0.30, 0.25, 0.15, 0.10, 0.25, 0.15, 0.05)
PUSH_AT = 0.55
DIGEST_AT = 0.30
QUIET_PUSH_S = 0.85
QUIET_PUSH_URGENCY = 0.9
REWARDS = {"acted": 1.0, "opened": 0.6, "ignored": 0.2, "dismissed": 0.0}
LEARNING_RATE = 0.05
WEIGHT_MIN = 0.0
WEIGHT_MAX = 0.5
DEFAULT_QUIET = ("22:00", "07:00")
ITEM_COST_CAP = 0.50
RECENT_CAP = 4
RECENT_WINDOW = timedelta(hours=2)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _weights(weights: Any) -> tuple[float, ...]:
    if weights is None:
        return DEFAULT_WEIGHTS
    values = tuple(float(item) for item in weights)
    if len(values) != len(FEATURE_KEYS):
        raise ValueError("weights")
    return values


def _features(features: dict[str, Any]) -> dict[str, float]:
    return {key: float(features[key]) for key in FEATURE_KEYS}


def linear(weights: Any, features: dict[str, Any]) -> float:
    vals = _weights(weights)
    feats = _features(features)
    return sum(sign * weight * feats[key] for weight, key, sign in zip(vals, FEATURE_KEYS, SIGNS))


def sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def score(features: dict[str, Any], weights: Any = None) -> dict[str, Any]:
    """S from the seven features. The decision is push, digest, or silent."""
    feats = _features(features)
    value = linear(weights, feats)
    if value >= PUSH_AT:
        decision = "push"
    elif value >= DIGEST_AT:
        decision = "digest"
    else:
        decision = "silent"
    return {"S": value, "decision": decision, "features": feats, "weights": list(_weights(weights))}


def _minutes(text: str) -> int:
    hour, minute = text.split(":", 1)
    return int(hour) * 60 + int(minute)


def quiet_bounds(standing: dict[str, Any] | None = None) -> tuple[str, str]:
    """Default quiet hours. A standing decision may name the window. No inference."""
    if not standing:
        return DEFAULT_QUIET
    structured = standing.get("structured") if isinstance(standing.get("structured"), dict) else standing
    start = str(structured.get("quiet_start") or structured.get("start") or DEFAULT_QUIET[0])
    end = str(structured.get("quiet_end") or structured.get("end") or DEFAULT_QUIET[1])
    _minutes(start)
    _minutes(end)
    return start, end


def in_quiet_hours(when: datetime, standing: dict[str, Any] | None = None) -> bool:
    start, end = quiet_bounds(standing)
    local = when.astimezone(ZURICH)
    minute = local.hour * 60 + local.minute
    start_m = _minutes(start)
    end_m = _minutes(end)
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= minute < end_m
    return minute >= start_m or minute < end_m


def next_digest_at(when: datetime) -> datetime:
    local = when.astimezone(ZURICH)
    slot = local.replace(hour=7, minute=5, second=0, microsecond=0)
    if local < slot:
        return slot
    return slot + timedelta(days=1)


def decide(
    features: dict[str, Any],
    *,
    now: datetime,
    weights: Any = None,
    standing: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    """Apply the digest-expiry push, then the quiet-hours hold."""
    scored = score(features, weights)
    decision = scored["decision"]
    if expires_at is not None and expires_at <= next_digest_at(now) and decision != "push":
        decision = "push"
        scored["expired_before_digest"] = True
    else:
        scored["expired_before_digest"] = False
    quiet = in_quiet_hours(now, standing)
    held = False
    if quiet and decision == "push":
        if not (scored["S"] >= QUIET_PUSH_S and scored["features"]["urgency"] >= QUIET_PUSH_URGENCY):
            decision = "digest"
            held = True
    scored["decision"] = decision
    scored["held"] = held
    scored["quiet"] = quiet
    return scored


def update_weights(weights: Any, features: dict[str, Any], outcome: str) -> list[float]:
    """Online logistic step. Higher reward raises the positive weights."""
    if outcome not in REWARDS:
        raise ValueError("outcome")
    current = _weights(weights)
    feats = _features(features)
    error = REWARDS[outcome] - sigmoid(linear(current, feats))
    updated: list[float] = []
    for weight, key, sign in zip(current, FEATURE_KEYS, SIGNS):
        step = weight + LEARNING_RATE * error * sign * feats[key]
        updated.append(min(WEIGHT_MAX, max(WEIGHT_MIN, step)))
    return updated


def urgency_from_deadline(hours_left: float, lead_time_h: float) -> float:
    if lead_time_h <= 0:
        return 1.0
    return clamp01(1.0 - (hours_left / lead_time_h))


def recent_interrupt_feature(push_times: list[datetime], now: datetime) -> float:
    cutoff = now - RECENT_WINDOW
    count = sum(1 for item in push_times if item >= cutoff)
    return clamp01(count / RECENT_CAP)


def cost_norm(spent: float, to_act: float, cap: float = ITEM_COST_CAP) -> float:
    if cap <= 0:
        return 0.0
    return clamp01((spent + to_act) / cap)


def emit_scored(
    ns: str,
    scored: dict[str, Any],
    *,
    publish: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Marker event plus the numeric features. Data stays empty for the frozen schema."""
    if not ns:
        raise ValueError("namespace required")
    from lar_bus import new_envelope, validate_envelope

    features = {key: float(scored["features"][key]) for key in FEATURE_KEYS}
    if any(isinstance(value, str) for value in features.values()):
        raise ValueError("features")
    event = new_envelope(
        type="lar.sched.interrupt.scored",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
    )
    validate_envelope(event)
    if publish is not None:
        publish(event)
    return {
        "event": event,
        "features": features,
        "S": float(scored["S"]),
        "decision": scored["decision"],
    }


def interrupt_cost(
    context_cost: float,
    when: datetime,
    *,
    rhythm: dict[str, Any] | None = None,
    last_activity: datetime | None = None,
    tz: str | None = None,
    place_kind: str | None = None,
    lane: str | None = None,
    location_on: bool = False,
) -> float:
    """max(context_cost, circ(t)). Location on adds the place term.

    Circadian cost uses the place time zone only while location is on.
    Absent or switched-off location stays the time-only cost.
    """
    from circadian import circ

    zone = tz if location_on else None
    base = max(float(context_cost), float(circ(when, rhythm, last_activity, tz=zone)))
    if not location_on:
        return base
    from place import place_term

    return base + place_term(place_kind, lane)


def emit_deferred(
    ns: str,
    *,
    delivery_id: str | None = None,
    publish: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Content-free marker. The frozen schema admits no data fields."""
    if not ns:
        raise ValueError("namespace required")
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.sched.delivery.deferred",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
        subject=delivery_id,
    )
    validate_envelope(event)
    if publish is not None:
        publish(event)
    return event


def judge(
    features: dict[str, Any],
    *,
    now: datetime,
    context_cost: float,
    weights: Any = None,
    standing: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
    rhythm: dict[str, Any] | None = None,
    last_activity: datetime | None = None,
    ns: str | None = None,
    delivery_id: str | None = None,
    publish: Callable[[dict[str, Any]], Any] | None = None,
    tz: str | None = None,
    place_kind: str | None = None,
    lane: str | None = None,
    location_on: bool = False,
) -> dict[str, Any]:
    """Sleep pushes only at S >= 0.85 and urgency >= 0.9. Else the wake digest."""
    from circadian import circ
    from circadian import phase as circadian_phase
    from circadian import wake_digest_at

    zone = tz if location_on else None
    feats = dict(features)
    feats["interrupt_cost"] = interrupt_cost(
        context_cost,
        now,
        rhythm=rhythm,
        last_activity=last_activity,
        tz=tz,
        place_kind=place_kind,
        lane=lane,
        location_on=location_on,
    )
    scored = decide(feats, now=now, weights=weights, standing=standing, expires_at=expires_at)
    current = circadian_phase(now, rhythm, last_activity, tz=zone)
    scored["phase"] = current
    scored["circ"] = float(circ(now, rhythm, last_activity, tz=zone))
    scored["deferred_until"] = None
    scored["deferred_event"] = None
    if current == "sleep":
        urgency = scored["features"]["urgency"]
        if not (scored["S"] >= QUIET_PUSH_S and urgency >= QUIET_PUSH_URGENCY):
            scored["decision"] = "digest"
            scored["held"] = True
            due = wake_digest_at(now, rhythm, tz=zone)
            scored["deferred_until"] = due
            if ns:
                scored["deferred_event"] = emit_deferred(ns, delivery_id=delivery_id, publish=publish)
    return scored


def persist_weights(conn: Any, ns: str, weights: Any) -> None:
    """Store the weight vector on lar.namespaces.settings. Numbers only."""
    if conn is None or not ns:
        return
    import json

    payload = json.dumps([float(item) for item in _weights(weights)])
    with conn.transaction():
        row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if row:
            conn.execute("SET LOCAL ROLE lar_app")
        conn.execute(
            """
            UPDATE lar.namespaces
               SET settings = jsonb_set(
                 coalesce(settings, '{}'::jsonb),
                 '{interrupt_weights}',
                 %s::jsonb,
                 true
               )
             WHERE ns = %s
            """,
            (payload, ns),
        )
