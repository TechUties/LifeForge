"""Score, quiet hours, and the weight step."""
from datetime import datetime
from zoneinfo import ZoneInfo

from interrupt import (
    DEFAULT_WEIGHTS,
    ZURICH,
    decide,
    emit_scored,
    in_quiet_hours,
    score,
    update_weights,
)

DAY = datetime(2026, 12, 5, 10, 0, tzinfo=ZURICH)
NIGHT = datetime(2026, 12, 5, 23, 0, tzinfo=ZURICH)
NEAR = {
    "urgency": 0.8,
    "importance": 1.0,
    "actionability": 1.0,
    "confidence": 1.0,
    "interrupt_cost": 0.1,
    "recent_interrupts": 0.0,
    "cost_norm": 0.0,
}


def _only(features: dict[str, float]) -> dict[str, float]:
    base = {key: 0.0 for key in (
        "urgency", "importance", "actionability", "confidence",
        "interrupt_cost", "recent_interrupts", "cost_norm",
    )}
    base.update(features)
    return base


def test_thresholds():
    assert score(_only({}))["decision"] == "silent"
    digest = score(_only({"urgency": 1.0}))
    assert digest["S"] == 0.30
    assert digest["decision"] == "digest"
    push = score(_only({"urgency": 1.0, "importance": 1.0}))
    assert push["S"] == 0.55
    assert push["decision"] == "push"
    assert list(DEFAULT_WEIGHTS) == [0.30, 0.25, 0.15, 0.10, 0.25, 0.15, 0.05]


def test_near_deadline_pushes_by_day_and_is_held_at_night():
    daytime = decide(NEAR, now=DAY)
    night = decide(NEAR, now=NIGHT)
    assert daytime["decision"] == "push"
    assert daytime["held"] is False
    assert 0.55 <= daytime["S"] < 0.85
    assert night["decision"] == "digest"
    assert night["held"] is True
    assert night["quiet"] is True
    assert in_quiet_hours(datetime(2026, 12, 5, 21, 59, tzinfo=ZURICH)) is False
    assert in_quiet_hours(datetime(2026, 12, 5, 22, 0, tzinfo=ZURICH)) is True
    assert in_quiet_hours(datetime(2026, 12, 5, 6, 59, tzinfo=ZURICH)) is True
    assert in_quiet_hours(datetime(2026, 12, 5, 7, 0, tzinfo=ZURICH)) is False


def test_quiet_hours_still_push_when_score_and_urgency_clear_the_bar():
    weights = [0.50, 0.40, 0.15, 0.10, 0.0, 0.0, 0.0]
    features = _only({"urgency": 1.0, "importance": 1.0, "actionability": 1.0, "confidence": 1.0})
    decided = decide(features, now=NIGHT, weights=weights)
    assert decided["S"] >= 0.85
    assert decided["features"]["urgency"] >= 0.9
    assert decided["decision"] == "push"
    assert decided["held"] is False


def test_weight_update_follows_reward_and_stays_in_range():
    features = _only({"urgency": 1.0, "importance": 1.0, "actionability": 1.0, "confidence": 1.0})
    acted = update_weights(DEFAULT_WEIGHTS, features, "acted")
    opened = update_weights(DEFAULT_WEIGHTS, features, "opened")
    ignored = update_weights(DEFAULT_WEIGHTS, features, "ignored")
    dismissed = update_weights(DEFAULT_WEIGHTS, features, "dismissed")
    assert acted[0] > opened[0] > ignored[0] > dismissed[0]
    assert acted[0] > DEFAULT_WEIGHTS[0]
    assert dismissed[0] < DEFAULT_WEIGHTS[0]
    for vector in (acted, opened, ignored, dismissed):
        assert all(0.0 <= weight <= 0.5 for weight in vector)
    capped = update_weights([0.5, 0.5, 0.5, 0.5, 0.0, 0.0, 0.0], features, "acted")
    assert capped[0] == 0.5
    floored = update_weights([0.0, 0.0, 0.0, 0.0, 0.5, 0.5, 0.5], features, "dismissed")
    assert floored[0] == 0.0


def test_scored_event_is_a_marker_and_features_are_numbers():
    scored = decide(NEAR, now=DAY)
    emitted = emit_scored("sebastian", scored)
    event = emitted["event"]
    assert event["type"] == "lar.sched.interrupt.scored"
    assert event["specversion"] == "lar.1"
    assert event["data"] == {}
    assert set(emitted["features"]) == {
        "urgency", "importance", "actionability", "confidence",
        "interrupt_cost", "recent_interrupts", "cost_norm",
    }
    assert all(isinstance(value, float) for value in emitted["features"].values())
    assert emitted["decision"] == "push"
