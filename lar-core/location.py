"""S10.3 PWA location push.

Why this exists: a phone's position is revealing, so Lar keeps it only after
an explicit per-device grant and only as the last known fix. The phone pushes.
Lar never asks for a fix and never stores a track.

A desktop coarse fix cannot tighten or loosen restraint. A shift baseline
applies only when the request names a place id whose record already has
baseline_profile. Place inference is not this slice. After the staleness
window, fall back to the more restrictive of the last known profile and the
default passive profile. Do not guess a future position. Loosening still
needs a confirmation; tightening still applies on the next high-confidence
signal. Unknown stays passive.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg

from envprofile import Engine, MemoryStore as EnvMemoryStore, load_config, restrictiveness
from lar_bus import new_envelope, validate_envelope

HOSPITAL_WINDOW_S = 45 * 60
OTHER_WINDOW_S = 20 * 60
SHIFT_MAX_H = 14
PHONE_MOVE_M = 250
DESKTOP_MOVE_M = 1000
ACCURACY_GAIN = 2.0
HEARTBEAT_S = 10 * 60
SOURCES = frozenset({"gps", "wifi", "ip", "manual"})
REASONS = frozenset({"moved", "place_enter", "place_leave", "heartbeat", "accuracy"})
COARSE_SOURCES = frozenset({"wifi", "ip", "manual"})
_DEVICE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_PLACE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_BANNED_DATA = frozenset({"lat", "lon", "latitude", "longitude", "accuracy_m", "ssid", "dhcp", "accuracy"})
_STORE: "Store | None" = None


class LocationError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass
class Grant:
    ns: str
    device_id: str
    granted_at: datetime
    revoked_at: datetime | None = None


@dataclass
class Fix:
    ns: str
    device_id: str
    lat: float
    lon: float
    accuracy_m: float
    source: str
    observed_at: datetime
    place_id: str | None
    staleness_window_s: int


@dataclass
class Shift:
    ns: str
    device_id: str
    place_id: str
    baseline_profile: str
    started_at: datetime
    ends_at: datetime


class Store:
    def get_grant(self, ns: str, device_id: str) -> Grant | None:
        raise NotImplementedError

    def save_grant(self, grant: Grant) -> None:
        raise NotImplementedError

    def get_state(self, ns: str, device_id: str) -> Fix | None:
        raise NotImplementedError

    def save_state(self, fix: Fix) -> None:
        raise NotImplementedError

    def states(self, ns: str) -> list[Fix]:
        raise NotImplementedError

    def baseline(self, ns: str, place_id: str) -> str | None:
        raise NotImplementedError

    def save_baseline(self, ns: str, place_id: str, profile: str) -> None:
        raise NotImplementedError

    def shift(self, ns: str) -> Shift | None:
        raise NotImplementedError

    def save_shift(self, shift: Shift | None) -> None:
        raise NotImplementedError


class MemoryStore(Store):
    def __init__(self) -> None:
        self.grants: dict[tuple[str, str], Grant] = {}
        self.fixes: dict[tuple[str, str], Fix] = {}
        self.baselines: dict[tuple[str, str], str] = {}
        self.shifts: dict[str, Shift] = {}

    def get_grant(self, ns: str, device_id: str) -> Grant | None:
        row = self.grants.get((ns, device_id))
        return None if row is None else Grant(**row.__dict__)

    def save_grant(self, grant: Grant) -> None:
        self.grants[(grant.ns, grant.device_id)] = Grant(**grant.__dict__)

    def get_state(self, ns: str, device_id: str) -> Fix | None:
        row = self.fixes.get((ns, device_id))
        return None if row is None else Fix(**row.__dict__)

    def save_state(self, fix: Fix) -> None:
        self.fixes[(fix.ns, fix.device_id)] = Fix(**fix.__dict__)

    def states(self, ns: str) -> list[Fix]:
        return [Fix(**row.__dict__) for (key, row) in self.fixes.items() if key[0] == ns]

    def baseline(self, ns: str, place_id: str) -> str | None:
        return self.baselines.get((ns, place_id))

    def save_baseline(self, ns: str, place_id: str, profile: str) -> None:
        self.baselines[(ns, place_id)] = profile

    def shift(self, ns: str) -> Shift | None:
        row = self.shifts.get(ns)
        return None if row is None else Shift(**row.__dict__)

    def save_shift(self, shift: Shift | None) -> None:
        if shift is None:
            return
        self.shifts[shift.ns] = Shift(**shift.__dict__)

    def clear_shift(self, ns: str) -> None:
        self.shifts.pop(ns, None)


class PostgresStore(Store):
    """Last-known rows only. RLS uses lar.ns. A missing table is an error."""

    def __init__(self, url: str) -> None:
        self.url = url

    def _run(self, ns: str, fn: Callable[[Any], Any]) -> Any:
        if not ns:
            raise LocationError("NEEDS_IDENTITY", 401)
        conn = psycopg.connect(self.url, connect_timeout=2)
        try:
            with conn.transaction():
                role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
                if role:
                    conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
                return fn(conn)
        except psycopg.Error as exc:
            raise LocationError("LOCATION_STORE_UNAVAILABLE", 500) from exc
        finally:
            conn.close()

    def get_grant(self, ns: str, device_id: str) -> Grant | None:
        def read(conn: Any) -> Grant | None:
            row = conn.execute(
                "SELECT granted_at, revoked_at FROM lar.location_grants WHERE ns = %s AND device_id = %s",
                (ns, device_id),
            ).fetchone()
            if row is None:
                return None
            return Grant(ns=ns, device_id=device_id, granted_at=row[0], revoked_at=row[1])

        return self._run(ns, read)

    def save_grant(self, grant: Grant) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.location_grants (ns, device_id, granted_at, revoked_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (ns, device_id) DO UPDATE SET
                  granted_at = EXCLUDED.granted_at,
                  revoked_at = EXCLUDED.revoked_at
                """,
                (grant.ns, grant.device_id, grant.granted_at, grant.revoked_at),
            )

        self._run(grant.ns, write)

    def get_state(self, ns: str, device_id: str) -> Fix | None:
        def read(conn: Any) -> Fix | None:
            row = conn.execute(
                """
                SELECT lat, lon, accuracy_m, source, observed_at, place_id, staleness_window_s
                FROM lar.location_state WHERE ns = %s AND device_id = %s
                """,
                (ns, device_id),
            ).fetchone()
            if row is None:
                return None
            return Fix(
                ns=ns,
                device_id=device_id,
                lat=float(row[0]),
                lon=float(row[1]),
                accuracy_m=float(row[2]),
                source=row[3],
                observed_at=row[4],
                place_id=row[5],
                staleness_window_s=int(row[6]),
            )

        return self._run(ns, read)

    def save_state(self, fix: Fix) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.location_state (
                  ns, device_id, lat, lon, accuracy_m, source, observed_at,
                  place_id, staleness_window_s, sensitivity, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'sensitive', now())
                ON CONFLICT (ns, device_id) DO UPDATE SET
                  lat = EXCLUDED.lat,
                  lon = EXCLUDED.lon,
                  accuracy_m = EXCLUDED.accuracy_m,
                  source = EXCLUDED.source,
                  observed_at = EXCLUDED.observed_at,
                  place_id = EXCLUDED.place_id,
                  staleness_window_s = EXCLUDED.staleness_window_s,
                  sensitivity = 'sensitive',
                  updated_at = now()
                """,
                (
                    fix.ns,
                    fix.device_id,
                    fix.lat,
                    fix.lon,
                    fix.accuracy_m,
                    fix.source,
                    fix.observed_at,
                    fix.place_id,
                    fix.staleness_window_s,
                ),
            )

        self._run(fix.ns, write)

    def states(self, ns: str) -> list[Fix]:
        def read(conn: Any) -> list[Fix]:
            rows = conn.execute(
                """
                SELECT device_id, lat, lon, accuracy_m, source, observed_at, place_id, staleness_window_s
                FROM lar.location_state WHERE ns = %s
                """,
                (ns,),
            ).fetchall()
            return [
                Fix(
                    ns=ns,
                    device_id=row[0],
                    lat=float(row[1]),
                    lon=float(row[2]),
                    accuracy_m=float(row[3]),
                    source=row[4],
                    observed_at=row[5],
                    place_id=row[6],
                    staleness_window_s=int(row[7]),
                )
                for row in rows
            ]

        return self._run(ns, read)

    def baseline(self, ns: str, place_id: str) -> str | None:
        def read(conn: Any) -> str | None:
            row = conn.execute(
                "SELECT baseline_profile FROM lar.location_place_baselines WHERE ns = %s AND place_id = %s",
                (ns, place_id),
            ).fetchone()
            return None if row is None else str(row[0])

        return self._run(ns, read)

    def save_baseline(self, ns: str, place_id: str, profile: str) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.location_place_baselines (ns, place_id, baseline_profile)
                VALUES (%s, %s, %s)
                ON CONFLICT (ns, place_id) DO UPDATE SET baseline_profile = EXCLUDED.baseline_profile
                """,
                (ns, place_id, profile),
            )

        self._run(ns, write)

    def shift(self, ns: str) -> Shift | None:
        def read(conn: Any) -> Shift | None:
            row = conn.execute(
                """
                SELECT device_id, place_id, baseline_profile, started_at, ends_at
                FROM lar.location_shifts WHERE ns = %s
                """,
                (ns,),
            ).fetchone()
            if row is None:
                return None
            return Shift(
                ns=ns,
                device_id=row[0],
                place_id=row[1],
                baseline_profile=row[2],
                started_at=row[3],
                ends_at=row[4],
            )

        return self._run(ns, read)

    def save_shift(self, shift: Shift | None) -> None:
        if shift is None:
            return

        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.location_shifts (
                  ns, device_id, place_id, baseline_profile, started_at, ends_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (ns) DO UPDATE SET
                  device_id = EXCLUDED.device_id,
                  place_id = EXCLUDED.place_id,
                  baseline_profile = EXCLUDED.baseline_profile,
                  started_at = EXCLUDED.started_at,
                  ends_at = EXCLUDED.ends_at
                """,
                (shift.ns, shift.device_id, shift.place_id, shift.baseline_profile, shift.started_at, shift.ends_at),
            )

        self._run(shift.ns, write)

    def clear_shift(self, ns: str) -> None:
        def write(conn: Any) -> None:
            conn.execute("DELETE FROM lar.location_shifts WHERE ns = %s", (ns,))

        self._run(ns, write)


def bind_store(store: Store | None) -> None:
    global _STORE
    _STORE = store


def get_store() -> Store:
    global _STORE
    if _STORE is not None:
        return _STORE
    if os.environ.get("PYTEST_CURRENT_TEST"):
        _STORE = MemoryStore()
        return _STORE
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    _STORE = PostgresStore(url) if url else MemoryStore()
    return _STORE


def use_configured_store() -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    if url:
        bind_store(PostgresStore(url))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _clear_shift(store: Store, ns: str) -> None:
    if isinstance(store, MemoryStore):
        store.clear_shift(ns)
        return
    clearer = getattr(store, "clear_shift", None)
    if clearer is not None:
        clearer(ns)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def should_push(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    *,
    client: str,
    confirmed_place_id: str | None,
    now: datetime,
    last_push: datetime | None,
) -> tuple[bool, str]:
    """Client push rule. Place enter/leave only if a confirmed id is already known."""
    confirmed = confirmed_place_id or None
    current_place = current.get("place_id") or None
    if previous is None:
        if confirmed and current_place == confirmed:
            return True, "place_enter"
        return True, "moved"
    previous_place = previous.get("place_id") or None
    if confirmed and current_place == confirmed and previous_place != confirmed:
        return True, "place_enter"
    if confirmed and previous_place == confirmed and current_place != confirmed:
        return True, "place_leave"
    previous_accuracy = float(previous.get("accuracy_m") or 0)
    current_accuracy = float(current.get("accuracy_m") or 0)
    if previous_accuracy > 0 and current_accuracy > 0 and previous_accuracy / current_accuracy > ACCURACY_GAIN:
        return True, "accuracy"
    limit = PHONE_MOVE_M if client == "phone" else DESKTOP_MOVE_M
    moved = distance_m(float(previous["lat"]), float(previous["lon"]), float(current["lat"]), float(current["lon"]))
    if moved > limit:
        return True, "moved"
    if last_push is None or (_as_utc(now) - _as_utc(last_push)).total_seconds() >= HEARTBEAT_S:
        return True, "heartbeat"
    return False, ""


def interrupt_worthy(profile: str | None, score: float) -> bool:
    """Hospital baseline raises the bar. This is not the attention service."""
    if profile == "hospital":
        return float(score) >= 0.9
    return float(score) >= 0.55


class LocationEngine:
    def __init__(
        self,
        store: Store | None = None,
        env: Engine | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store or get_store()
        self.clock = clock or _now
        self.env = env or Engine(load_config(), EnvMemoryStore(), self.clock)
        self.events: list[dict[str, Any]] = []
        self._pending: list[dict[str, Any]] = []
        self._secrets: list[str] = []
        self._stale_noted: set[tuple[str, str, str]] = set()

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def seed_baseline(self, ns: str, place_id: str, profile: str) -> None:
        """Owner-recorded baseline. A fix never calls this and never infers a place."""
        if not _PLACE.fullmatch(place_id or ""):
            raise LocationError("BAD_LOCATION", 400)
        if profile not in self.env.config.profiles:
            raise LocationError("UNKNOWN_PROFILE", 400)
        self.store.save_baseline(ns, place_id, profile)

    def grant(self, ns: str, device_id: str, principal: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._check_ids(ns, device_id, principal)
        moment = self.now()
        self.store.save_grant(Grant(ns=ns, device_id=device_id, granted_at=moment, revoked_at=None))
        self._location_event(ns, device_id, principal, "lar.ctx.location.granted", None, 0)
        return {"device_id": device_id, "granted": True}, self._drain()

    def revoke(self, ns: str, device_id: str, principal: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._check_ids(ns, device_id, principal)
        existing = self.store.get_grant(ns, device_id)
        moment = self.now()
        granted_at = existing.granted_at if existing is not None else moment
        self.store.save_grant(Grant(ns=ns, device_id=device_id, granted_at=granted_at, revoked_at=moment))
        self._location_event(ns, device_id, principal, "lar.ctx.location.revoked", None, 0)
        return {"device_id": device_id, "granted": False}, self._drain()

    def store_fix(
        self,
        ns: str,
        principal: str,
        *,
        device_id: str,
        lat: float,
        lon: float,
        accuracy_m: float,
        source: str,
        observed_at: datetime,
        reason: str,
        place_id: str | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._check_ids(ns, device_id, principal)
        self._require_grant(ns, device_id)
        if source not in SOURCES or reason not in REASONS:
            raise LocationError("BAD_LOCATION", 400)
        if place_id is not None and not _PLACE.fullmatch(place_id):
            raise LocationError("BAD_LOCATION", 400)
        if not _finite(lat) or not _finite(lon) or not _finite(accuracy_m):
            raise LocationError("BAD_LOCATION", 400)
        if not -90 <= float(lat) <= 90 or not -180 <= float(lon) <= 180 or float(accuracy_m) <= 0:
            raise LocationError("BAD_LOCATION", 400)
        observed = _as_utc(observed_at)
        self._note_coords(lat, lon)
        previous = self.store.get_state(ns, device_id)
        resolved = place_id
        if source == "gps" and reason == "place_leave":
            resolved = None
        elif resolved is None and previous is not None and reason != "place_leave":
            resolved = previous.place_id
        baseline = self.store.baseline(ns, resolved) if resolved else None
        window = HOSPITAL_WINDOW_S if baseline == "hospital" else OTHER_WINDOW_S
        fix = Fix(
            ns=ns,
            device_id=device_id,
            lat=float(lat),
            lon=float(lon),
            accuracy_m=float(accuracy_m),
            source=source,
            observed_at=observed,
            place_id=resolved,
            staleness_window_s=window,
        )
        age = (self.now() - observed).total_seconds()
        if age < -60:
            raise LocationError("BAD_LOCATION", 400)
        if age < 0:
            age = 0
        if source == "gps" and age <= window:
            self._apply_fresh(ns, device_id, principal, reason, resolved, baseline)
        self.store.save_state(fix)
        report, _pending = self.assess(ns)
        self._location_event(ns, device_id, principal, "lar.ctx.location.updated", report.get("place_id"), int(age))
        public = {"place_id": report.get("place_id"), "env_profile": report["profile"]}
        return public, self._drain()

    def assess(self, ns: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not ns:
            raise LocationError("NEEDS_IDENTITY", 401)
        self._sync_shift(ns)
        current = str(self.env.view(ns)["profile"])
        fix = self._primary(ns)
        if fix is None:
            report = self._report(current, current, False, False, 0, OTHER_WINDOW_S, None, None)
            return report, list(self._pending)
        age = max(0.0, (self.now() - _as_utc(fix.observed_at)).total_seconds())
        last_known = self.store.baseline(ns, fix.place_id) if fix.place_id else None
        stale = age > fix.staleness_window_s
        env_profile = current
        if not stale:
            if last_known and self._score(last_known) > self._score(current):
                gate = last_known
            else:
                gate = current
            report = self._report(gate, env_profile, False, False, int(age), fix.staleness_window_s, fix.place_id, last_known)
            return report, list(self._pending)
        picked = self.more_restrictive(last_known, None)
        if self._score(picked) > self._score(current) and not self.env.view(ns).get("override_active"):
            self._tighten_to(ns, fix.device_id, "owner", picked)
            current = str(self.env.view(ns)["profile"])
        if self._score(current) >= self._score(picked):
            gate = current
        else:
            gate = picked
        self._emit_stale(ns, fix, int(age))
        report = self._report(gate, current, True, True, int(age), fix.staleness_window_s, fix.place_id, last_known)
        return report, list(self._pending)

    def route_item(
        self,
        ns: str,
        *,
        source: str,
        destination: str,
        score: float | None = None,
        kind: str = "intake",
    ) -> dict[str, Any]:
        report, _events = self.assess(ns)
        tags: list[str] = []
        if source == "hospital" or report["profile"] == "hospital":
            tags.append("restricted:hospital")
        spans = [{
            "span_id": "item",
            "class": "personal",
            "tags": list(tags),
            "detector": "location",
            "confidence": 1.0,
        }]
        decision = self.env.clear(ns, spans, destination)
        surfaced = None
        if kind == "card":
            surfaced = interrupt_worthy(str(report["profile"]), float(score or 0))
        return {
            "tags": tags,
            "decision": decision,
            "surfaced": surfaced,
            "report": report,
        }

    def more_restrictive(self, left: str | None, right: str | None) -> str:
        default = self.env.config.default_unknown
        if self._score(left) >= self._score(right):
            return left or default
        return right or default

    def _score(self, name: str | None) -> int:
        if not name or name == self.env.config.default_unknown:
            return restrictiveness(None)
        found = self.env.config.profiles.get(name)
        if found is None:
            return restrictiveness(None)
        return restrictiveness(found)

    def _apply_fresh(self, ns: str, device_id: str, principal: str, reason: str, place_id: str | None, baseline: str | None) -> None:
        if reason == "place_leave":
            _clear_shift(self.store, ns)
            return
        if not baseline or not place_id:
            return
        current = str(self.env.view(ns)["profile"])
        if self._score(baseline) > self._score(current):
            view, events = self.env.signal(ns, device_id, "place", baseline, principal)
            self._absorb(events)
            current = str(view["profile"])
        elif self._score(baseline) < self._score(current):
            _view, events = self.env.signal(ns, device_id, "place", baseline, principal)
            self._absorb(events)
            return
        if current == baseline and reason == "place_enter":
            self._start_shift(ns, device_id, place_id, baseline)

    def _start_shift(self, ns: str, device_id: str, place_id: str, baseline: str) -> None:
        existing = self.store.shift(ns)
        moment = self.now()
        if existing is not None and existing.place_id == place_id and _as_utc(existing.ends_at) > moment:
            return
        self.store.save_shift(Shift(
            ns=ns,
            device_id=device_id,
            place_id=place_id,
            baseline_profile=baseline,
            started_at=moment,
            ends_at=moment + timedelta(hours=SHIFT_MAX_H),
        ))

    def _sync_shift(self, ns: str) -> None:
        existing = self.store.shift(ns)
        if existing is None:
            return
        view = self.env.view(ns)
        if view.get("override_active") and view.get("profile") != existing.baseline_profile:
            _clear_shift(self.store, ns)
            return
        if self.now() >= _as_utc(existing.ends_at):
            _clear_shift(self.store, ns)

    def _tighten_to(self, ns: str, device_id: str, principal: str, profile: str) -> None:
        if profile == self.env.config.default_unknown:
            _view, events = self.env.signal(ns, device_id, "place", "other", principal)
            self._absorb(events)
            return
        _view, events = self.env.signal(ns, device_id, "place", profile, principal)
        self._absorb(events)

    def _primary(self, ns: str) -> Fix | None:
        rows = [row for row in self.store.states(ns) if row.source == "gps"]
        if not rows:
            return None
        rows.sort(key=lambda row: _as_utc(row.observed_at))
        return rows[-1]

    def _require_grant(self, ns: str, device_id: str) -> None:
        grant = self.store.get_grant(ns, device_id)
        if grant is None or grant.revoked_at is not None:
            raise LocationError("GRANT_REQUIRED", 403)

    def _check_ids(self, ns: str, device_id: str, principal: str) -> None:
        if not ns:
            raise LocationError("NEEDS_IDENTITY", 401)
        if not _DEVICE.fullmatch(device_id or ""):
            raise LocationError("BAD_LOCATION", 400)
        if principal and not _PRINCIPAL.fullmatch(principal):
            raise LocationError("BAD_LOCATION", 400)

    def _emit_stale(self, ns: str, fix: Fix, age: int) -> None:
        stamp = _as_utc(fix.observed_at).strftime("%Y-%m-%dT%H:%M:%SZ")
        key = (ns, fix.device_id, stamp)
        if key in self._stale_noted:
            return
        self._stale_noted.add(key)
        self._location_event(ns, fix.device_id, "owner", "lar.ctx.location.stale", fix.place_id, age)

    def _location_event(
        self,
        ns: str,
        device_id: str,
        principal: str,
        event_type: str,
        place_id: str | None,
        staleness_s: int,
    ) -> None:
        data = {"place_id": place_id, "staleness_s": int(staleness_s)}
        actor: dict[str, Any] = {
            "kind": "device",
            "principal": principal if principal and _PRINCIPAL.fullmatch(principal) else "owner",
            "surface": "api",
        }
        if _DEVICE.fullmatch(device_id):
            actor["device"] = device_id
        privacy: dict[str, Any] = {
            "class": "local_only",
            "sensitivity": "sensitive",
            "content_trust": "trusted",
        }
        profile = None
        if place_id:
            profile = self.store.baseline(ns, place_id)
        if profile == "hospital" or self.env.view(ns).get("profile") == "hospital":
            privacy["tags"] = ["restricted:hospital"]
        subject = place_id if place_id and _PLACE.fullmatch(place_id) else device_id
        envelope = new_envelope(
            type=event_type,
            source="lar://core/location",
            namespace=ns,
            actor=actor,
            privacy=privacy,
            data=data,
            subject=subject,
        )
        self._assert_clean(envelope)
        validate_envelope(envelope)
        self.events.append(envelope)
        self._pending.append(envelope)

    def _absorb(self, events: list[dict[str, Any]]) -> None:
        for envelope in events:
            self._assert_clean(envelope)
            self.events.append(envelope)
            self._pending.append(envelope)

    def _assert_clean(self, envelope: dict[str, Any]) -> None:
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        for key in _BANNED_DATA:
            if key in data:
                raise LocationError("CONTENT_IN_EVENT", 500)
        blob = json.dumps(envelope, sort_keys=True)
        for secret in self._secrets:
            if secret and secret in blob:
                raise LocationError("CONTENT_IN_EVENT", 500)
        event_type = str(envelope.get("type") or "")
        if event_type.startswith("lar.ctx.location.") and set(data) != {"place_id", "staleness_s"}:
            raise LocationError("CONTENT_IN_EVENT", 500)

    def _note_coords(self, lat: float, lon: float) -> None:
        for value in (lat, lon):
            text = format(float(value), ".6f")
            if len(text) >= 6:
                self._secrets.append(text)

    def _report(
        self,
        profile: str,
        env_profile: str,
        stale: bool,
        fallback: bool,
        staleness_s: int,
        window_s: int,
        place_id: str | None,
        last_known: str | None,
    ) -> dict[str, Any]:
        return {
            "profile": profile,
            "env_profile": env_profile,
            "stale": stale,
            "fallback": fallback,
            "guessed": False,
            "staleness_s": int(staleness_s),
            "window_s": int(window_s),
            "place_id": place_id,
            "last_known": last_known,
        }

    def _drain(self) -> list[dict[str, Any]]:
        pending = self._pending
        self._pending = []
        return pending


def current_engine() -> LocationEngine:
    from envprofile import current_engine as env_engine

    return LocationEngine(get_store(), env_engine())


def _finite(value: float) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
