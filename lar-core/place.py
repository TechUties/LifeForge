"""S10.4 location-aware context.

Why this exists: where the owner is changes what is worth preparing, and a
guess about that place is not a fact. Home, office, hospital, school, gym,
and other are inferred from repeated dwell and calendar locations. Lar uses
them only after the owner confirms the card. The context is visible and can
be switched off. Location never sends, pushes, or calls a tool by itself.

Coordinates, SSIDs, and free-text labels stay in lar.places. Events carry
place_id, kind, staleness, and status.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import psycopg
from ulid import ULID

from circadian import phase as circadian_phase
from interrupt import PUSH_AT, QUIET_PUSH_S, QUIET_PUSH_URGENCY, in_quiet_hours, interrupt_cost
from lar_bus import new_envelope, validate_envelope

KINDS = frozenset({"home", "office", "hospital", "school", "gym", "other"})
LANES = frozenset({"work", "personal", "family"})
SOURCES = frozenset({"dwell", "calendar"})
STATUSES = frozenset({"inferred", "confirmed", "entered", "left"})
DWELL_MIN = timedelta(minutes=45)
WINDOW = timedelta(days=14)
HOSPITAL_WINDOW_S = 45 * 60
OTHER_WINDOW_S = 20 * 60
HOSPITAL_THRESHOLD = 0.9
EVENING_HOUR = 18
DEFAULT_TZ = "Europe/Zurich"
REGISTER_KEYS = ("formality", "warmth", "directness", "brevity")
HOSPITAL_DELTA = {"directness": 0.2, "brevity": 0.4}
ENV_FOR_KIND = {
    "home": "home",
    "office": "work",
    "hospital": "hospital",
    "school": None,
    "gym": None,
    "other": None,
}
EVENT_TYPES = {
    "inferred": "lar.ctx.place.inferred",
    "confirmed": "lar.ctx.place.confirmed",
    "entered": "lar.ctx.place.entered",
    "left": "lar.ctx.place.left",
}
_BANNED = frozenset({
    "lat",
    "lon",
    "latitude",
    "longitude",
    "ssid",
    "label",
    "accuracy",
    "accuracy_m",
    "dhcp",
})
_PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_ITEM = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_STORE: "Store | None" = None


class PlaceError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass
class Place:
    ns: str
    place_id: str
    label: str
    kind: str
    lat: float
    lon: float
    radius_m: float
    tz: str
    baseline_profile: str | None
    register_hint: str | None
    status: str
    cluster_key: str
    pending_card_id: str | None
    created_at: datetime
    confirmed_at: datetime | None = None

    def copy(self) -> "Place":
        return Place(**self.__dict__)


@dataclass
class Visit:
    ns: str
    visit_id: str
    kind: str
    lat: float
    lon: float
    started_at: datetime
    ended_at: datetime
    source: str
    cluster_key: str

    def copy(self) -> "Visit":
        return Visit(**self.__dict__)


@dataclass
class Presence:
    ns: str
    enabled: bool = True
    active_place_id: str | None = None
    active_kind: str | None = None
    tz: str | None = None
    entered_at: datetime | None = None
    observed_at: datetime | None = None

    def copy(self) -> "Presence":
        return Presence(**self.__dict__)


class Store:
    def places(self, ns: str) -> list[Place]:
        raise NotImplementedError

    def place(self, ns: str, place_id: str) -> Place | None:
        raise NotImplementedError

    def place_for_cluster(self, ns: str, cluster_key: str) -> Place | None:
        raise NotImplementedError

    def save_place(self, place: Place) -> None:
        raise NotImplementedError

    def add_visit(self, visit: Visit) -> None:
        raise NotImplementedError

    def visits_since(self, ns: str, cluster_key: str, since: datetime) -> list[Visit]:
        raise NotImplementedError

    def presence(self, ns: str) -> Presence | None:
        raise NotImplementedError

    def save_presence(self, presence: Presence) -> None:
        raise NotImplementedError


class MemoryStore(Store):
    def __init__(self) -> None:
        self._places: dict[tuple[str, str], Place] = {}
        self._clusters: dict[tuple[str, str], str] = {}
        self._visits: list[Visit] = []
        self._presence: dict[str, Presence] = {}

    def places(self, ns: str) -> list[Place]:
        rows = [row.copy() for (key, row) in self._places.items() if key[0] == ns]
        rows.sort(key=lambda row: row.created_at)
        return rows

    def place(self, ns: str, place_id: str) -> Place | None:
        row = self._places.get((ns, place_id))
        return None if row is None else row.copy()

    def place_for_cluster(self, ns: str, cluster_key: str) -> Place | None:
        place_id = self._clusters.get((ns, cluster_key))
        if place_id is None:
            return None
        return self.place(ns, place_id)

    def save_place(self, place: Place) -> None:
        self._places[(place.ns, place.place_id)] = place.copy()
        stale = [
            key
            for key, place_id in self._clusters.items()
            if key[0] == place.ns and place_id == place.place_id and key[1] != place.cluster_key
        ]
        for key in stale:
            del self._clusters[key]
        self._clusters[(place.ns, place.cluster_key)] = place.place_id

    def add_visit(self, visit: Visit) -> None:
        self._visits.append(visit.copy())

    def visits_since(self, ns: str, cluster_key: str, since: datetime) -> list[Visit]:
        cutoff = _as_utc(since)
        found = []
        for row in self._visits:
            if row.ns == ns and row.cluster_key == cluster_key and _as_utc(row.ended_at) >= cutoff:
                found.append(row.copy())
        return found

    def presence(self, ns: str) -> Presence | None:
        row = self._presence.get(ns)
        return None if row is None else row.copy()

    def save_presence(self, presence: Presence) -> None:
        self._presence[presence.ns] = presence.copy()


class PostgresStore(Store):
    """Personal rows only. RLS uses lar.ns. Labels and coordinates stay here."""

    def __init__(self, url: str) -> None:
        self.url = url

    def _run(self, ns: str, fn: Callable[[Any], Any]) -> Any:
        if not ns:
            raise PlaceError("NEEDS_IDENTITY", 401)
        conn = psycopg.connect(self.url, connect_timeout=2)
        try:
            with conn.transaction():
                role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
                if role:
                    conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
                return fn(conn)
        except psycopg.Error as exc:
            raise PlaceError("PLACE_STORE_UNAVAILABLE", 500) from exc
        finally:
            conn.close()

    def places(self, ns: str) -> list[Place]:
        def read(conn: Any) -> list[Place]:
            rows = conn.execute(
                """
                SELECT place_id, label, kind, lat, lon, radius_m, tz, baseline_profile,
                       register_hint, status, cluster_key, pending_card_id, created_at, confirmed_at
                FROM lar.places WHERE ns = %s ORDER BY created_at
                """,
                (ns,),
            ).fetchall()
            return [_place_row(ns, row) for row in rows]

        return self._run(ns, read)

    def place(self, ns: str, place_id: str) -> Place | None:
        def read(conn: Any) -> Place | None:
            row = conn.execute(
                """
                SELECT place_id, label, kind, lat, lon, radius_m, tz, baseline_profile,
                       register_hint, status, cluster_key, pending_card_id, created_at, confirmed_at
                FROM lar.places WHERE ns = %s AND place_id = %s
                """,
                (ns, place_id),
            ).fetchone()
            return None if row is None else _place_row(ns, row)

        return self._run(ns, read)

    def place_for_cluster(self, ns: str, cluster_key: str) -> Place | None:
        def read(conn: Any) -> Place | None:
            row = conn.execute(
                """
                SELECT place_id, label, kind, lat, lon, radius_m, tz, baseline_profile,
                       register_hint, status, cluster_key, pending_card_id, created_at, confirmed_at
                FROM lar.places WHERE ns = %s AND cluster_key = %s
                """,
                (ns, cluster_key),
            ).fetchone()
            return None if row is None else _place_row(ns, row)

        return self._run(ns, read)

    def save_place(self, place: Place) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.places (
                  ns, place_id, label, kind, lat, lon, radius_m, tz, baseline_profile,
                  register_hint, status, cluster_key, pending_card_id, created_at, confirmed_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ns, place_id) DO UPDATE SET
                  label = EXCLUDED.label,
                  kind = EXCLUDED.kind,
                  lat = EXCLUDED.lat,
                  lon = EXCLUDED.lon,
                  radius_m = EXCLUDED.radius_m,
                  tz = EXCLUDED.tz,
                  baseline_profile = EXCLUDED.baseline_profile,
                  register_hint = EXCLUDED.register_hint,
                  status = EXCLUDED.status,
                  cluster_key = EXCLUDED.cluster_key,
                  pending_card_id = EXCLUDED.pending_card_id,
                  confirmed_at = EXCLUDED.confirmed_at
                """,
                (
                    place.ns,
                    place.place_id,
                    place.label,
                    place.kind,
                    place.lat,
                    place.lon,
                    place.radius_m,
                    place.tz,
                    place.baseline_profile,
                    place.register_hint,
                    place.status,
                    place.cluster_key,
                    place.pending_card_id,
                    place.created_at,
                    place.confirmed_at,
                ),
            )

        self._run(place.ns, write)

    def add_visit(self, visit: Visit) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.place_visits (
                  ns, visit_id, kind, lat, lon, started_at, ended_at, source, cluster_key
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    visit.ns,
                    visit.visit_id,
                    visit.kind,
                    visit.lat,
                    visit.lon,
                    visit.started_at,
                    visit.ended_at,
                    visit.source,
                    visit.cluster_key,
                ),
            )

        self._run(visit.ns, write)

    def visits_since(self, ns: str, cluster_key: str, since: datetime) -> list[Visit]:
        def read(conn: Any) -> list[Visit]:
            rows = conn.execute(
                """
                SELECT visit_id, kind, lat, lon, started_at, ended_at, source, cluster_key
                FROM lar.place_visits
                WHERE ns = %s AND cluster_key = %s AND ended_at >= %s
                """,
                (ns, cluster_key, since),
            ).fetchall()
            found = []
            for row in rows:
                found.append(
                    Visit(
                        ns=ns,
                        visit_id=row[0],
                        kind=row[1],
                        lat=float(row[2]),
                        lon=float(row[3]),
                        started_at=row[4],
                        ended_at=row[5],
                        source=row[6],
                        cluster_key=row[7],
                    )
                )
            return found

        return self._run(ns, read)

    def presence(self, ns: str) -> Presence | None:
        def read(conn: Any) -> Presence | None:
            row = conn.execute(
                """
                SELECT enabled, active_place_id, active_kind, tz, entered_at, observed_at
                FROM lar.place_presence WHERE ns = %s
                """,
                (ns,),
            ).fetchone()
            if row is None:
                return None
            return Presence(
                ns=ns,
                enabled=bool(row[0]),
                active_place_id=row[1],
                active_kind=row[2],
                tz=row[3],
                entered_at=row[4],
                observed_at=row[5],
            )

        return self._run(ns, read)

    def save_presence(self, presence: Presence) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.place_presence (
                  ns, enabled, active_place_id, active_kind, tz, entered_at, observed_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (ns) DO UPDATE SET
                  enabled = EXCLUDED.enabled,
                  active_place_id = EXCLUDED.active_place_id,
                  active_kind = EXCLUDED.active_kind,
                  tz = EXCLUDED.tz,
                  entered_at = EXCLUDED.entered_at,
                  observed_at = EXCLUDED.observed_at,
                  updated_at = now()
                """,
                (
                    presence.ns,
                    presence.enabled,
                    presence.active_place_id,
                    presence.active_kind,
                    presence.tz,
                    presence.entered_at,
                    presence.observed_at,
                ),
            )

        self._run(presence.ns, write)


def _place_row(ns: str, row: Any) -> Place:
    return Place(
        ns=ns,
        place_id=row[0],
        label=row[1],
        kind=row[2],
        lat=float(row[3]),
        lon=float(row[4]),
        radius_m=float(row[5]),
        tz=row[6],
        baseline_profile=row[7],
        register_hint=row[8],
        status=row[9],
        cluster_key=row[10],
        pending_card_id=row[11],
        created_at=row[12],
        confirmed_at=row[13],
    )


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


def place_term(place_kind: str | None, lane: str | None = None) -> float:
    """home 0, office 0.1 for personal items, hospital 0.6, otherwise 0.2."""
    if place_kind == "home":
        return 0.0
    if place_kind == "office":
        return 0.1 if lane == "personal" else 0.0
    if place_kind == "hospital":
        return 0.6
    return 0.2


def register_delta(
    place_kind: str | None,
    location_on: bool,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """purpose_delta plus a register hint. This is not a new persona."""
    origin = {key: float((base or {}).get(key, 0.0)) for key in REGISTER_KEYS}
    delta = {key: 0.0 for key in REGISTER_KEYS}
    hint = None
    if location_on and place_kind == "hospital":
        hint = "terse"
        for key, value in HOSPITAL_DELTA.items():
            delta[key] = float(value)
    composed = {key: max(0.0, min(1.0, origin[key] + delta[key])) for key in REGISTER_KEYS}
    return {"register_hint": hint, "purpose_delta": delta, "register": composed}


def evening_digest_at(now: datetime, tz: str | None) -> datetime:
    zone = _zone(tz)
    local = _as_utc(now).astimezone(zone)
    slot = local.replace(hour=EVENING_HOUR, minute=0, second=0, microsecond=0)
    if local >= slot:
        slot = slot + timedelta(days=1)
    return slot


def order_queue(
    items: list[dict[str, Any]],
    *,
    now: datetime,
    place_kind: str | None = None,
    location_on: bool = False,
    tz: str | None = None,
    rhythm: dict[str, Any] | None = None,
    standing: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Confirmed place effects. Missing location keeps the input order."""
    usable = bool(location_on and place_kind)
    threshold = HOSPITAL_THRESHOLD if usable and place_kind == "hospital" else PUSH_AT
    quiet_now = in_quiet_hours(now, standing) if usable and place_kind == "home" else False
    indexed = list(enumerate(items))

    def group(lane: str) -> int:
        if not usable:
            return 0
        if place_kind == "office":
            return 0 if lane == "work" else 1
        if place_kind == "home":
            return 0 if lane in {"personal", "family"} else 1
        return 0

    ordered = sorted(indexed, key=lambda pair: (group(str(pair[1].get("lane"))), pair[0]))
    ranked: list[dict[str, Any]] = []
    for rank, (_index, item) in enumerate(ordered):
        lane = str(item.get("lane") or "")
        if lane not in LANES:
            raise PlaceError("BAD_LANE", 400)
        item_id = str(item.get("id") or "")
        if not _ITEM.fullmatch(item_id):
            raise PlaceError("BAD_ITEM", 400)
        score = float(item.get("S", 0.0))
        urgency = float(item.get("urgency", 0.0))
        context_cost = float(item.get("context_cost", 0.1))
        if not usable:
            delivery = "time_only"
        elif place_kind == "office" and lane in {"personal", "family"}:
            delivery = "evening_digest"
        elif place_kind == "home" and lane == "work":
            allowed = score >= QUIET_PUSH_S and urgency >= QUIET_PUSH_URGENCY
            delivery = "quiet_hours" if quiet_now and not allowed else "queue"
        elif place_kind == "hospital":
            delivery = "queue" if score >= HOSPITAL_THRESHOLD else "held"
        else:
            delivery = "queue"
        digest_at = evening_digest_at(now, tz).isoformat() if delivery == "evening_digest" else None
        cost = interrupt_cost(
            context_cost,
            now,
            rhythm=rhythm,
            tz=tz,
            place_kind=place_kind,
            lane=lane,
            location_on=usable,
        )
        ranked.append({
            "id": item_id,
            "lane": lane,
            "S": score,
            "urgency": urgency,
            "rank": rank,
            "delivery": delivery,
            "threshold": threshold,
            "digest_at": digest_at,
            "interrupt_cost": cost,
        })
    return ranked


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def _tz_name(value: str | None) -> str:
    name = value or DEFAULT_TZ
    try:
        ZoneInfo(name)
    except Exception as exc:
        raise PlaceError("BAD_TZ", 400) from exc
    return name


def _kind(value: str) -> str:
    if value not in KINDS:
        raise PlaceError("BAD_KIND", 400)
    return value


def _finite(value: float) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _cluster(kind: str, lat: float, lon: float) -> str:
    return f"{kind}:{round(float(lat), 3):.3f}:{round(float(lon), 3):.3f}"


def _window_s(kind: str) -> int:
    return HOSPITAL_WINDOW_S if kind == "hospital" else OTHER_WINDOW_S


def _ulid() -> str:
    return str(ULID())


class PlaceEngine:
    def __init__(self, store: Store, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._secrets: list[str] = []

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def _enabled(self, ns: str) -> bool:
        row = self.store.presence(ns)
        if row is None:
            return True
        return bool(row.enabled)

    def _row(self, ns: str) -> Presence:
        return self.store.presence(ns) or Presence(ns=ns, enabled=True)

    def _age(self, observed: datetime, now: datetime) -> int:
        delta = _as_utc(now) - _as_utc(observed)
        if delta.total_seconds() < 0:
            return 0
        return int(delta.total_seconds())

    def _active(self, ns: str, now: datetime | None = None) -> Place | None:
        moment = self.now() if now is None else _as_utc(now)
        if not self._enabled(ns):
            return None
        row = self.store.presence(ns)
        if row is None or not row.active_place_id or row.observed_at is None:
            return None
        place = self.store.place(ns, row.active_place_id)
        if place is None or place.status != "confirmed":
            return None
        if self._age(row.observed_at, moment) > _window_s(place.kind):
            return None
        return place

    def _card(self, place: Place) -> dict[str, Any] | None:
        if place.status != "inferred" or not place.pending_card_id:
            return None
        return {
            "card_id": place.pending_card_id,
            "state": "needs_you",
            "kind": "notice",
            "title_code": "place.confirm",
            "place_id": place.place_id,
            "place_kind": place.kind,
            "label": place.label,
        }

    def context(
        self,
        ns: str,
        *,
        now: datetime | None = None,
        rhythm: dict[str, Any] | None = None,
        rhythm_band: str | None = None,
        attention: str | None = None,
    ) -> dict[str, Any]:
        if not ns:
            raise PlaceError("NEEDS_IDENTITY", 401)
        moment = self.now() if now is None else _as_utc(now)
        active = self._active(ns, moment)
        location_on = active is not None
        zone_name = active.tz if location_on and active is not None else None
        local = moment.astimezone(_zone(zone_name))
        delta = register_delta(active.kind if active else None, location_on)
        staleness = None
        if active is not None:
            row = self.store.presence(ns)
            if row is not None and row.observed_at is not None:
                staleness = self._age(row.observed_at, moment)
        cards = []
        public = []
        for place in self.store.places(ns):
            card = self._card(place)
            if card is not None:
                cards.append(card)
            public.append({
                "place_id": place.place_id,
                "label": place.label,
                "kind": place.kind,
                "status": place.status,
                "tz": place.tz,
                "register_hint": place.register_hint,
            })
        threshold = HOSPITAL_THRESHOLD if location_on and active is not None and active.kind == "hospital" else PUSH_AT
        return {
            "ns": ns,
            "place": active.place_id if active else None,
            "place_kind": active.kind if active else None,
            "env_profile": active.baseline_profile if active else None,
            "local_time": local.strftime("%H:%M"),
            "circadian_phase": circadian_phase(moment, rhythm, tz=zone_name if location_on else None),
            "rhythm_band": rhythm_band or "steady",
            "attention": attention or "idle",
            "staleness_s": staleness,
            "location_enabled": self._enabled(ns),
            "time_only": not location_on,
            "threshold": threshold,
            "register_hint": delta["register_hint"],
            "purpose_delta": delta["purpose_delta"],
            "confirmation_cards": cards,
            "places": public,
        }

    def arrange(
        self,
        ns: str,
        items: list[dict[str, Any]],
        *,
        now: datetime | None = None,
        rhythm: dict[str, Any] | None = None,
        standing: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        moment = self.now() if now is None else _as_utc(now)
        active = self._active(ns, moment)
        return order_queue(
            items,
            now=moment,
            place_kind=active.kind if active else None,
            location_on=active is not None,
            tz=active.tz if active else None,
            rhythm=rhythm,
            standing=standing,
        )

    def set_enabled(self, ns: str, enabled: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not ns:
            raise PlaceError("NEEDS_IDENTITY", 401)
        row = self._row(ns)
        row.enabled = bool(enabled)
        self.store.save_presence(row)
        return self.context(ns), []

    def record_visit(
        self,
        ns: str,
        *,
        kind: str,
        lat: float,
        lon: float,
        started_at: datetime,
        ended_at: datetime,
        source: str,
        label: str | None,
        tz: str | None,
        principal: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        if not ns:
            raise PlaceError("NEEDS_IDENTITY", 401)
        chosen = _kind(kind)
        if source not in SOURCES:
            raise PlaceError("BAD_VISIT", 400)
        if not _finite(lat) or not _finite(lon) or not (-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180):
            raise PlaceError("BAD_VISIT", 400)
        zone = _tz_name(tz)
        started = _as_utc(started_at)
        ended = _as_utc(ended_at)
        moment = self.now()
        meta = {"counted": False, "place_id": None, "status": None}
        long_enough = ended - started > DWELL_MIN
        recent = ended >= moment - WINDOW
        if not long_enough or not recent:
            return self.context(ns), [], meta
        text = (label or "").strip()
        if len(text) > 120:
            raise PlaceError("BAD_VISIT", 400)
        self._note_secret(float(lat), float(lon), text, chosen)
        key = _cluster(chosen, float(lat), float(lon))
        visit = Visit(
            ns=ns,
            visit_id=_ulid(),
            kind=chosen,
            lat=float(lat),
            lon=float(lon),
            started_at=started,
            ended_at=ended,
            source=source,
            cluster_key=key,
        )
        self.store.add_visit(visit)
        meta["counted"] = True
        existing = self.store.place_for_cluster(ns, key)
        events: list[dict[str, Any]] = []
        if existing is None:
            qualifying = [
                row
                for row in self.store.visits_since(ns, key, moment - WINDOW)
                if _as_utc(row.ended_at) - _as_utc(row.started_at) > DWELL_MIN
            ]
            if len(qualifying) > 3:
                place = Place(
                    ns=ns,
                    place_id=_ulid(),
                    label=text or chosen,
                    kind=chosen,
                    lat=float(lat),
                    lon=float(lon),
                    radius_m=150,
                    tz=zone,
                    baseline_profile=ENV_FOR_KIND.get(chosen),
                    register_hint=None,
                    status="inferred",
                    cluster_key=key,
                    pending_card_id=_ulid(),
                    created_at=moment,
                )
                self.store.save_place(place)
                events.append(self._event(place, "inferred", self._age(ended, moment), principal, "system"))
                existing = place
        if existing is not None:
            meta["place_id"] = existing.place_id
            meta["status"] = existing.status
        return self.context(ns), events, meta

    def confirm(
        self,
        ns: str,
        place_id: str,
        *,
        iss: str,
        act: Any,
        principal: str,
        kind: str | None = None,
        tz: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if iss != "edge" or act is not None:
            raise PlaceError("CONFIRM_NEEDS_EDGE", 403)
        place = self.store.place(ns, place_id)
        if place is None:
            raise PlaceError("UNKNOWN_PLACE", 404)
        if place.status == "confirmed":
            return self.context(ns), []
        if kind:
            place.kind = _kind(kind)
            place.cluster_key = _cluster(place.kind, place.lat, place.lon)
        if tz:
            place.tz = _tz_name(tz)
        place.status = "confirmed"
        place.confirmed_at = self.now()
        place.pending_card_id = None
        place.register_hint = "terse" if place.kind == "hospital" else None
        place.baseline_profile = ENV_FOR_KIND.get(place.kind)
        self.store.save_place(place)
        event = self._event(place, "confirmed", 0, principal, "user")
        return self.context(ns), [event]

    def presence(
        self,
        ns: str,
        *,
        place_id: str,
        inside: bool,
        observed_at: datetime,
        principal: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        place = self.store.place(ns, place_id)
        if place is None:
            raise PlaceError("UNKNOWN_PLACE", 404)
        if place.status != "confirmed":
            raise PlaceError("PLACE_UNCONFIRMED", 409)
        row = self._row(ns)
        observed = _as_utc(observed_at)
        events: list[dict[str, Any]] = []
        staleness = self._age(observed, self.now())
        if inside:
            previous = row.active_place_id
            changed = previous != place.place_id
            if changed and previous and row.enabled:
                old = self.store.place(ns, previous)
                if old is not None:
                    events.append(self._event(old, "left", staleness, principal, "user"))
            row.active_place_id = place.place_id
            row.active_kind = place.kind
            row.tz = place.tz
            row.entered_at = observed if changed or row.entered_at is None else row.entered_at
            row.observed_at = observed
            if changed and row.enabled:
                events.append(self._event(place, "entered", staleness, principal, "user"))
        else:
            if row.active_place_id == place.place_id:
                if row.enabled:
                    events.append(self._event(place, "left", staleness, principal, "user"))
                row.active_place_id = None
                row.active_kind = None
                row.tz = None
            row.observed_at = observed
        self.store.save_presence(row)
        return self.context(ns), events

    def _note_secret(self, lat: float, lon: float, label: str | None, kind: str) -> None:
        for value in (lat, lon):
            text = format(float(value), ".6f")
            if len(text) >= 6:
                self._secrets.append(text)
        text = (label or "").strip()
        if text and text != kind and len(text) >= 3:
            self._secrets.append(text)

    def _event(
        self,
        place: Place,
        status: str,
        staleness: int,
        principal: str,
        actor_kind: str,
    ) -> dict[str, Any]:
        if status not in STATUSES or place.kind not in KINDS:
            raise PlaceError("CONTENT_IN_EVENT", 500)
        data = {
            "place_id": place.place_id,
            "kind": place.kind,
            "staleness": int(staleness),
            "status": status,
        }
        who = principal if principal and _PRINCIPAL.fullmatch(principal) else "owner"
        actor = {"kind": actor_kind, "principal": who, "surface": "api"}
        privacy: dict[str, Any] = {
            "class": "local_only",
            "sensitivity": "sensitive",
            "content_trust": "trusted",
        }
        if place.kind == "hospital":
            privacy["tags"] = ["restricted:hospital"]
        envelope = new_envelope(
            type=EVENT_TYPES[status],
            source="lar://core/place",
            namespace=place.ns,
            actor=actor,
            privacy=privacy,
            data=data,
            subject=place.place_id,
        )
        self._assert_clean(envelope)
        validate_envelope(envelope)
        return envelope

    def _assert_clean(self, envelope: dict[str, Any]) -> None:
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        event_type = str(envelope.get("type") or "")
        if event_type.startswith("lar.ctx.place.") and set(data) != {"place_id", "kind", "staleness", "status"}:
            raise PlaceError("CONTENT_IN_EVENT", 500)
        for key in _BANNED:
            if key in data:
                raise PlaceError("CONTENT_IN_EVENT", 500)
        blob = json.dumps(envelope, sort_keys=True)
        for secret in self._secrets:
            if secret and secret in blob:
                raise PlaceError("CONTENT_IN_EVENT", 500)


def current_engine() -> PlaceEngine:
    return PlaceEngine(get_store())
