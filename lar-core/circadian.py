"""Owner rhythm and recipient send time. Item 36.

An inferred rhythm is used only after the owner confirms it. Until then, and
for the first 14 days, the window is the conservative default 22:00–07:30.
An owner-stated record wins immediately. Events carry no schedule text.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Europe/Zurich"
DEFAULT_SLEEP = ("22:00", "07:30")
DEFAULT_WINDDOWN_MIN = 60
DEFAULT_WAKE_BUFFER_MIN = 30
COLD_START_DAYS = 14
ACTIVITY_OVERRIDE = timedelta(minutes=30)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CIRC = {"sleep": 1.0, "winddown": 0.7, "wake": 0.7, "peak": 0.4, "other": 0.2}
QUIET_PHASES = frozenset({"sleep", "winddown"})
NIGHT = (22 * 60, 7 * 60)


def _minutes(text: str) -> int:
    hour, minute = str(text).split(":", 1)
    return int(hour) * 60 + int(minute)


def _hhmm(minute: int) -> str:
    minute = minute % (24 * 60)
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def default_structured(tz: str | None = None) -> dict[str, Any]:
    weekly = {
        day: {
            "sleep": list(DEFAULT_SLEEP),
            "peak": [],
            "winddown_min": DEFAULT_WINDDOWN_MIN,
            "wake_buffer_min": DEFAULT_WAKE_BUFFER_MIN,
        }
        for day in WEEKDAYS
    }
    return {
        "type": "circadian",
        "tz": tz or DEFAULT_TZ,
        "weekly": weekly,
        "exceptions": [],
        "source": "default",
        "confirmed": False,
    }


def _structured(record: dict[str, Any] | None) -> dict[str, Any]:
    if not record:
        return default_structured()
    body = record.get("structured") if isinstance(record.get("structured"), dict) else record
    if not isinstance(body, dict):
        return default_structured()
    return body


def _age_days(body: dict[str, Any], when: datetime) -> int | None:
    if body.get("age_days") is not None:
        return int(body["age_days"])
    learned = body.get("learned_from") if isinstance(body.get("learned_from"), dict) else {}
    if learned.get("age_days") is not None:
        return int(learned["age_days"])
    started = body.get("started_at")
    if not started:
        return None
    if isinstance(started, str):
        started_at = datetime.fromisoformat(started)
    else:
        started_at = started
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=_zone(body.get("tz")))
    return (when.astimezone(started_at.tzinfo) - started_at).days


def effective(record: dict[str, Any] | None, when: datetime) -> dict[str, Any]:
    """Owner-stated wins. Inferred applies only after confirmation and 14 days."""
    body = _structured(record)
    source = str(body.get("source") or "default")
    if source == "owner_stated":
        merged = default_structured(body.get("tz"))
        merged.update(body)
        merged["source"] = "owner_stated"
        return merged
    age = _age_days(body, when)
    confirmed = bool(body.get("confirmed"))
    if source == "inferred" and confirmed and age is not None and age >= COLD_START_DAYS:
        merged = default_structured(body.get("tz"))
        merged.update(body)
        merged["source"] = "inferred"
        merged["confirmed"] = True
        return merged
    return default_structured(body.get("tz") or DEFAULT_TZ)


def confirm_rhythm(record: dict[str, Any], *, owner: bool) -> dict[str, Any]:
    """Human gate: an inferred rhythm is not applied until the owner confirms."""
    if not owner:
        raise PermissionError("circadian_needs_owner")
    body = dict(_structured(record))
    body["confirmed"] = True
    if isinstance(record.get("structured"), dict):
        outer = dict(record)
        outer["structured"] = body
        return outer
    return body


def _weekday(when: datetime, tz: ZoneInfo) -> str:
    return WEEKDAYS[when.astimezone(tz).weekday()]


def _day_window(body: dict[str, Any], when: datetime) -> dict[str, Any]:
    tz = _zone(body.get("tz"))
    local = when.astimezone(tz)
    day = local.date().isoformat()
    for item in body.get("exceptions") or []:
        if isinstance(item, dict) and str(item.get("date")) == day and item.get("sleep"):
            sleep = item["sleep"]
            return {
                "sleep": sleep,
                "peak": item.get("peak") or [],
                "winddown_min": int(item.get("winddown_min") or DEFAULT_WINDDOWN_MIN),
                "wake_buffer_min": int(item.get("wake_buffer_min") or DEFAULT_WAKE_BUFFER_MIN),
                "tz": tz,
            }
    weekly = body.get("weekly") if isinstance(body.get("weekly"), dict) else {}
    spec = weekly.get(_weekday(when, tz)) or {}
    sleep = spec.get("sleep") or list(DEFAULT_SLEEP)
    return {
        "sleep": sleep,
        "peak": spec.get("peak") or [],
        "winddown_min": int(spec.get("winddown_min") or DEFAULT_WINDDOWN_MIN),
        "wake_buffer_min": int(spec.get("wake_buffer_min") or DEFAULT_WAKE_BUFFER_MIN),
        "tz": tz,
    }


def _covers(minute: int, start: int, end: int) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def _in_peak(minute: int, peaks: list[Any]) -> bool:
    for window in peaks:
        if not isinstance(window, (list, tuple)) or len(window) < 2:
            continue
        if _covers(minute, _minutes(window[0]), _minutes(window[1])):
            return True
    return False


def _recent(when: datetime, last_activity: datetime | None) -> bool:
    if last_activity is None:
        return False
    if last_activity.tzinfo is None:
        last_activity = last_activity.replace(tzinfo=when.tzinfo or ZoneInfo(DEFAULT_TZ))
    delta = when - last_activity
    return timedelta(0) <= delta <= ACTIVITY_OVERRIDE


def _zoned(record: dict[str, Any] | None, when: datetime, tz: str | None) -> dict[str, Any]:
    """Place time zone overrides the rhythm zone. Omitted tz keeps the record."""
    body = effective(record, when)
    if not tz:
        return body
    copied = dict(body)
    copied["tz"] = tz
    return copied


def phase(
    when: datetime,
    record: dict[str, Any] | None = None,
    last_activity: datetime | None = None,
    tz: str | None = None,
) -> str:
    body = _zoned(record, when, tz)
    window = _day_window(body, when)
    tz = window["tz"]
    local = when.astimezone(tz)
    minute = local.hour * 60 + local.minute
    sleep_start = _minutes(window["sleep"][0])
    sleep_end = _minutes(window["sleep"][1])
    if _recent(when, last_activity):
        return "peak" if _in_peak(minute, window["peak"]) else "other"
    if _covers(minute, sleep_start, sleep_end):
        return "sleep"
    wind = int(window["winddown_min"])
    wake = int(window["wake_buffer_min"])
    if wind > 0 and _covers(minute, (sleep_start - wind) % (24 * 60), sleep_start):
        return "winddown"
    if wake > 0 and _covers(minute, sleep_end, (sleep_end + wake) % (24 * 60)):
        return "wake"
    if _in_peak(minute, window["peak"]):
        return "peak"
    return "other"


def circ(
    when: datetime,
    record: dict[str, Any] | None = None,
    last_activity: datetime | None = None,
    tz: str | None = None,
) -> float:
    return CIRC[phase(when, record, last_activity, tz=tz)]


def quiet(
    when: datetime,
    record: dict[str, Any] | None = None,
    last_activity: datetime | None = None,
    tz: str | None = None,
) -> bool:
    return phase(when, record, last_activity, tz=tz) in QUIET_PHASES


def wake_digest_at(when: datetime, record: dict[str, Any] | None = None, tz: str | None = None) -> datetime:
    """Wake plus wake_buffer_min, in the place zone when one was passed."""
    body = _zoned(record, when, tz)
    window = _day_window(body, when)
    tz = window["tz"]
    local = when.astimezone(tz)
    sleep_start = _minutes(window["sleep"][0])
    sleep_end = _minutes(window["sleep"][1])
    minute = local.hour * 60 + local.minute
    wake = local.replace(hour=sleep_end // 60, minute=sleep_end % 60, second=0, microsecond=0)
    crosses = sleep_start > sleep_end
    if crosses and minute >= sleep_start:
        wake = wake + timedelta(days=1)
    elif not crosses and minute >= sleep_end:
        wake = wake + timedelta(days=1)
    digest = wake + timedelta(minutes=int(window["wake_buffer_min"]))
    if digest <= local:
        digest = digest + timedelta(days=1)
    return digest


def observe_tz(record: dict[str, Any] | None, reported_tz: str, when: datetime) -> tuple[dict[str, Any], bool]:
    """A shift of more than six hours updates tz. The caller emits the marker."""
    body = effective(record, when)
    current = _zone(body.get("tz"))
    reported = _zone(reported_tz)
    local = when.astimezone(current)
    gap = abs((local.utcoffset() or timedelta(0)) - (when.astimezone(reported).utcoffset() or timedelta(0)))
    if gap <= timedelta(hours=6):
        return body, False
    updated = dict(body)
    updated["tz"] = getattr(reported, "key", reported_tz)
    weekly = {}
    for day, spec in (updated.get("weekly") or {}).items():
        copied = dict(spec)
        weekly[day] = copied
    updated["weekly"] = weekly
    return updated, True


def _stamp(value: datetime | dict[str, Any]) -> datetime:
    if isinstance(value, datetime):
        return value
    return value["at"] if isinstance(value, dict) else value


def infer_rhythm(
    activity: list[Any],
    *,
    now: datetime,
    tz: str = DEFAULT_TZ,
    window_days: int = 30,
) -> dict[str, Any]:
    """Longest inactivity gap that contains 03:00, per weekday, over 30 days.

    The result stays unconfirmed. Owner confirmation is required before use.
    """
    zone = _zone(tz)
    start = now.astimezone(zone) - timedelta(days=window_days)
    events: list[tuple[datetime, bool]] = []
    for item in activity:
        moment = _stamp(item)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=zone)
        local = moment.astimezone(zone)
        if not (start <= local <= now.astimezone(zone)):
            continue
        focused = bool(item.get("focused")) if isinstance(item, dict) else False
        events.append((local, focused))
    events.sort(key=lambda pair: pair[0])
    weekly: dict[str, Any] = {}
    for index, day in enumerate(WEEKDAYS):
        gaps: list[tuple[float, datetime, datetime]] = []
        cursor = start
        while cursor <= now.astimezone(zone):
            if cursor.weekday() == index:
                anchor = cursor.replace(hour=3, minute=0, second=0, microsecond=0)
                if start <= anchor <= now.astimezone(zone):
                    before = [moment for moment, _flag in events if moment <= anchor]
                    after = [moment for moment, _flag in events if moment > anchor]
                    if before and after:
                        left = before[-1]
                        right = after[0]
                        gaps.append(((right - left).total_seconds(), left, right))
            cursor += timedelta(days=1)
        if not gaps:
            weekly[day] = {
                "sleep": list(DEFAULT_SLEEP),
                "peak": [],
                "winddown_min": DEFAULT_WINDDOWN_MIN,
                "wake_buffer_min": DEFAULT_WAKE_BUFFER_MIN,
            }
            continue
        _duration, left, right = max(gaps, key=lambda item: item[0])
        weekly[day] = {
            "sleep": [_hhmm(left.hour * 60 + left.minute), _hhmm(right.hour * 60 + right.minute)],
            "peak": _peaks(events, index),
            "winddown_min": DEFAULT_WINDDOWN_MIN,
            "wake_buffer_min": DEFAULT_WAKE_BUFFER_MIN,
        }
    return {
        "type": "circadian",
        "tz": tz,
        "weekly": weekly,
        "exceptions": [],
        "source": "inferred",
        "confirmed": False,
        "learned_from": {"samples": len(events), "window_days": window_days},
    }


def _peaks(events: list[tuple[datetime, bool]], weekday: int) -> list[list[str]]:
    counts = [0] * 24
    for moment, focused in events:
        if focused and moment.weekday() == weekday:
            counts[moment.hour] += 1
    ranked = sorted((count, hour) for hour, count in enumerate(counts) if count > 0)
    ranked.sort(key=lambda item: (-item[0], item[1]))
    windows = []
    for _count, hour in ranked[:2]:
        windows.append([f"{hour:02d}:00", f"{(hour + 1) % 24:02d}:00"])
    return windows


def _working_intervals(hours: dict[str, Any], weekday: str) -> list[tuple[int, int]]:
    if weekday in hours and isinstance(hours[weekday], (list, tuple)) and len(hours[weekday]) >= 2:
        return [(_minutes(hours[weekday][0]), _minutes(hours[weekday][1]))]
    days = hours.get("days") or list(WEEKDAYS[:5])
    if weekday not in days:
        return []
    start = hours.get("start") or "09:00"
    end = hours.get("end") or "17:00"
    return [(_minutes(start), _minutes(end))]


def _in_night(minute: int) -> bool:
    return _covers(minute, NIGHT[0], NIGHT[1])


def suggest_send_time(person: dict[str, Any], now: datetime | None = None) -> datetime:
    """Next moment inside working hours. Never a time in the recipient's night."""
    if now is None:
        now = datetime.now(_zone(person.get("tz")))
    tz = _zone(person.get("tz"))
    hours = person.get("working_hours") if isinstance(person.get("working_hours"), dict) else {}
    if not hours:
        hours = {"start": "09:00", "end": "17:00", "days": list(WEEKDAYS[:5])}
    local = now.astimezone(tz).replace(second=0, microsecond=0)
    for offset in range(8 * 24 * 60):
        moment = local + timedelta(minutes=offset)
        minute = moment.hour * 60 + moment.minute
        if _in_night(minute):
            continue
        weekday = WEEKDAYS[moment.weekday()]
        for start, end in _working_intervals(hours, weekday):
            if start <= minute < end:
                return moment
    raise ValueError("no working hour")


def circadian_event(ns: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type="lar.sched.circadian.updated",
        source="lar://core/scheduler",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
    )
    validate_envelope(event)
    return event
