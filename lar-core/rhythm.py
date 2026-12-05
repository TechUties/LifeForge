"""Energy and productivity rhythm (item 64).

Why this exists: the model is a monthly observation, not a command. It is
built only from the owner's own writing, it stays visible, and the owner can
paint over it. A painted cell and the monthly card stay proposed until a
direct iss=edge token confirms them. Confirming the card creates pending
proposals for the scheduler and deep work. It does not change either one.

Until a bootstrap prior exists the prior is uniform (focus_score 0 in every
cell). No monthly suggestion is made before 4 weeks of own-writing data.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish

DAYS = 7
HOURS = 24
CELLS = DAYS * HOURS
PRIOR_WEIGHT = 20
W_LENGTH = 0.3
W_SPEED = 0.3
W_INV_ERROR = 0.4
FOUR_WEEKS = timedelta(days=28)
HIGH_AT = 0.15
LOW_AT = -0.15
INTERRUPT_DELTA = 0.2
PHASE_WEIGHT = {"high_focus": 1.0, "steady": 0.5, "low": 0.2}
KINDS = frozenset({"length", "decision", "error", "latency"})
BANDS = frozenset({"high_focus", "steady", "low"})
DAY_NAME = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EVENT_TYPES = frozenset({"lar.rhythm.observed", "lar.rhythm.edited", "lar.rhythm.suggestion"})
_EVENT_STRINGS = frozenset({
    "length",
    "decision",
    "error",
    "latency",
    "withheld",
    "proposed",
    "confirmed",
    "rejected",
    "active",
    "high_focus",
    "steady",
    "low",
    "insufficient_history",
    "no_decision_signal",
})


class RhythmError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def _now(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        value = datetime.now(timezone.utc)
    else:
        value = clock()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stamp(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_time(value: str) -> datetime:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise RhythmError("bad_time") from exc
    return _stamp(parsed)


def cell_index(dow: int, hour: int) -> int:
    if dow < 0 or dow > 6 or hour < 0 or hour > 23:
        raise RhythmError("bad_cell")
    return dow * HOURS + hour


def band_of(score: float) -> str:
    if score >= HIGH_AT:
        return "high_focus"
    if score <= LOW_AT:
        return "low"
    return "steady"


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return float(ordered[mid - 1] + ordered[mid]) / 2.0


def _mean(values: list[float]) -> float:
    return float(sum(values) / len(values))


def _zscores(values: list[float | None]) -> list[float]:
    present = [float(item) for item in values if item is not None]
    if len(present) < 2:
        return [0.0 for _ in values]
    center = _mean(present)
    var = sum((item - center) ** 2 for item in present) / len(present)
    std = math.sqrt(var)
    if std == 0:
        return [0.0 for _ in values]
    return [0.0 if item is None else (float(item) - center) / std for item in values]


def uniform_prior() -> list[float]:
    return [0.0] * CELLS


def score_cells(observations: list[dict[str, Any]], prior: list[float] | None) -> list[dict[str, Any]]:
    """7×24 focus grid. Missing features contribute 0. Prior weight is 20."""
    base = list(prior) if prior is not None else uniform_prior()
    if len(base) != CELLS:
        base = uniform_prior()
    lengths: list[list[float]] = [[] for _ in range(CELLS)]
    speeds: list[list[float]] = [[] for _ in range(CELLS)]
    inverse_errors: list[list[float]] = [[] for _ in range(CELLS)]
    counts = [0] * CELLS
    for obs in observations:
        index = cell_index(int(obs["dow"]), int(obs["hour"]))
        kind = str(obs["kind"])
        value = float(obs["value"])
        counts[index] += 1
        if kind == "length":
            lengths[index].append(value)
        elif kind == "decision":
            speeds[index].append(1.0 / max(value, 0.001))
        elif kind == "error":
            inverse_errors[index].append(1.0 - value)
    length_med = [_median(bucket) if bucket else None for bucket in lengths]
    speed_med = [_median(bucket) if bucket else None for bucket in speeds]
    error_med = [_median(bucket) if bucket else None for bucket in inverse_errors]
    z_length = _zscores(length_med)
    z_speed = _zscores(speed_med)
    z_error = _zscores(error_med)
    cells: list[dict[str, Any]] = []
    for index in range(CELLS):
        composite = (W_LENGTH * z_length[index]) + (W_SPEED * z_speed[index]) + (W_INV_ERROR * z_error[index])
        count = counts[index]
        score = (count * composite + PRIOR_WEIGHT * float(base[index])) / (count + PRIOR_WEIGHT)
        score = float(score)
        cells.append({
            "dow": index // HOURS,
            "hour": index % HOURS,
            "focus_score": score,
            "band": band_of(score),
            "observations": count,
        })
    return cells


def fastest_window(observations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Fastest 3-day by 3-hour block, ranked by mean decision time."""
    buckets: dict[tuple[int, int], list[float]] = {}
    for obs in observations:
        if obs["kind"] != "decision":
            continue
        buckets.setdefault((int(obs["dow"]), int(obs["hour"])), []).append(float(obs["value"]))
    if not buckets:
        return None
    medians = {key: _median(values) for key, values in buckets.items()}
    best: tuple[tuple[float, int, int, int], dict[str, Any]] | None = None
    for dow in range(5):
        for hour in range(22):
            samples: list[float] = []
            for day in range(3):
                for step in range(3):
                    sample = medians.get((dow + day, hour + step))
                    if sample is not None:
                        samples.append(sample)
            if len(samples) < 3:
                continue
            # Mean, not median: a mixed block must not tie a block that is
            # fast in every cell. Median stays on the card as the reported pace.
            rank = (_mean(samples), _median(samples), -len(samples), dow, hour)
            window = {
                "dow_start": dow,
                "dow_end": dow + 2,
                "hour_start": hour,
                "hour_end": hour + 3,
                "decision_seconds": rank[1],
            }
            if best is None or rank < best[0]:
                best = (rank, window)
    return None if best is None else best[1]


def card_text(window: dict[str, Any]) -> str:
    start = DAY_NAME[int(window["dow_start"])]
    end = DAY_NAME[int(window["dow_end"])]
    return (
        f"Your decisions are fastest {start}–{end} "
        f"{int(window['hour_start']):02d}–{int(window['hour_end']):02d}; "
        "want deep-work blocks there?"
    )


def history_ready(observations: list[dict[str, Any]]) -> bool:
    if not observations:
        return False
    stamps = [_stamp(item["observed_at"]) for item in observations]
    return max(stamps) - min(stamps) >= FOUR_WEEKS


def merge_grid(model: list[dict[str, Any]], overrides: list[dict[str, Any]]) -> list[dict[str, Any]]:
    painted = {(int(item["dow"]), int(item["hour"])): item for item in overrides}
    merged: list[dict[str, Any]] = []
    for cell in model:
        key = (int(cell["dow"]), int(cell["hour"]))
        if key in painted:
            score = float(painted[key]["focus_score"])
            merged.append({
                "dow": key[0],
                "hour": key[1],
                "focus_score": score,
                "band": band_of(score),
                "source": "owner",
                "constrained": True,
                "model_focus_score": float(cell["focus_score"]),
                "observations": int(cell["observations"]),
            })
        else:
            merged.append({
                "dow": int(cell["dow"]),
                "hour": int(cell["hour"]),
                "focus_score": float(cell["focus_score"]),
                "band": cell["band"],
                "source": "model",
                "constrained": False,
                "model_focus_score": float(cell["focus_score"]),
                "observations": int(cell["observations"]),
            })
    return merged


def feeds_for(cells: list[dict[str, Any]], *, when: datetime) -> dict[str, Any]:
    moment = _stamp(when)
    weights = []
    deltas = []
    windows = []
    for cell in cells:
        band = str(cell["band"])
        weights.append({
            "dow": int(cell["dow"]),
            "hour": int(cell["hour"]),
            "weight": PHASE_WEIGHT[band],
        })
        delta = INTERRUPT_DELTA if band == "high_focus" else 0.0
        deltas.append({"dow": int(cell["dow"]), "hour": int(cell["hour"]), "delta": delta})
        if band == "high_focus":
            windows.append({"dow": int(cell["dow"]), "hour": int(cell["hour"])})
    current = next(
        cell for cell in cells if int(cell["dow"]) == moment.weekday() and int(cell["hour"]) == moment.hour
    )
    return {
        "circadian_phase_weights": weights,
        "interrupt_cost_delta": deltas,
        "deepwork_windows": windows,
        "attention_band": current["band"],
        "attention_dow": int(current["dow"]),
        "attention_hour": int(current["hour"]),
        "applied": False,
    }


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise RhythmError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _require_edge(iss: str, act: Any) -> None:
    if iss != "edge" or act is not None:
        raise RhythmError("CONFIRM_NEEDS_EDGE", 403)


def _check_event(data: dict[str, Any]) -> None:
    for key, value in data.items():
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise RhythmError("event_has_content", 500)
        if isinstance(value, str):
            if key.endswith("_id"):
                if not value or " " in value or len(value) > 80:
                    raise RhythmError("event_has_content", 500)
            elif value not in _EVENT_STRINGS:
                raise RhythmError("event_has_content", 500)
        elif isinstance(value, float) and not math.isfinite(value):
            raise RhythmError("event_has_content", 500)


class RhythmStore:
    def __init__(self, conn: psycopg.Connection, *, clock: Callable[[], datetime] | None = None) -> None:
        self.conn = conn
        self.clock = clock

    def observe(self, ns: str, kind: str, value: float, observed_at: datetime, *, source: str) -> dict[str, Any]:
        if source != "own_writing":
            raise RhythmError("not_own_writing", 403)
        if kind not in KINDS:
            raise RhythmError("bad_kind")
        number = float(value)
        if not math.isfinite(number):
            raise RhythmError("bad_value")
        if kind == "error" and (number < 0 or number > 1):
            raise RhythmError("bad_value")
        if kind != "error" and number < 0:
            raise RhythmError("bad_value")
        moment = _stamp(observed_at)
        dow = moment.weekday()
        hour = moment.hour
        obs_id = _ulid()
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                INSERT INTO lar.rhythm_observations (id, ns, kind, dow, hour, value, observed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (obs_id, ns, kind, dow, hour, number, moment),
            )
            observations = self._observations(ns)
            prior, _name = self._prior(ns)
            cell = score_cells(observations, prior)[cell_index(dow, hour)]
            self._emit(
                "lar.rhythm.observed",
                ns,
                obs_id,
                {
                    "observation_id": obs_id,
                    "kind": kind,
                    "dow": dow,
                    "hour": hour,
                    "value": number,
                    "focus_score": cell["focus_score"],
                },
            )
        return {
            "observation_id": obs_id,
            "kind": kind,
            "dow": dow,
            "hour": hour,
            "focus_score": cell["focus_score"],
            "band": cell["band"],
            "applied": False,
        }

    def grid(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            return self._grid(ns)

    def feeds(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            shown = self._grid(ns)
        return feeds_for(shown["cells"], when=_now(self.clock))

    def paint(self, ns: str, cells: list[dict[str, Any]]) -> dict[str, Any]:
        if not cells:
            raise RhythmError("empty_paint")
        cleaned = [_paint_cell(item) for item in cells]
        with self.conn.transaction():
            _assume(self.conn, ns)
            if self._proposed_version(ns) is not None:
                raise RhythmError("paint_pending", 409)
            active = self._active_overrides(ns)
            version = self._active_version(ns) + 1
            snapshot = {(int(item["dow"]), int(item["hour"])): float(item["focus_score"]) for item in active}
            for item in cleaned:
                snapshot[(item["dow"], item["hour"])] = item["focus_score"]
            for (dow, hour), score in sorted(snapshot.items()):
                self.conn.execute(
                    """
                    INSERT INTO lar.rhythm_cells (
                      id, ns, version, dow, hour, focus_score, band, source, status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'owner', 'proposed')
                    """,
                    (_ulid(), ns, version, dow, hour, score, band_of(score)),
                )
        shown = self.grid(ns)
        return {
            "version": shown["version"],
            "proposed_version": version,
            "status": "proposed",
            "cell_count": len(snapshot),
            "applied": False,
            "cells": shown["cells"],
        }

    def decide_paint(self, ns: str, version: int, decision: str, *, iss: str, act: Any) -> dict[str, Any]:
        _require_edge(iss, act)
        if decision not in {"accept", "reject"}:
            raise RhythmError("bad_decision")
        with self.conn.transaction():
            _assume(self.conn, ns)
            proposed = self._proposed_version(ns)
            if proposed is None or int(proposed) != int(version):
                raise RhythmError("not_proposed", 409)
            count = self.conn.execute(
                """
                SELECT count(*) FROM lar.rhythm_cells
                WHERE ns = %s AND version = %s AND status = 'proposed'
                """,
                (ns, version),
            ).fetchone()[0]
            if decision == "reject":
                self.conn.execute(
                    """
                    UPDATE lar.rhythm_cells SET status = 'rejected'
                    WHERE ns = %s AND version = %s AND status = 'proposed'
                    """,
                    (ns, version),
                )
                status = "rejected"
                active = self._active_version(ns)
            else:
                self.conn.execute(
                    """
                    UPDATE lar.rhythm_cells SET status = 'superseded'
                    WHERE ns = %s AND status = 'active'
                    """,
                    (ns,),
                )
                self.conn.execute(
                    """
                    UPDATE lar.rhythm_cells SET status = 'active'
                    WHERE ns = %s AND version = %s AND status = 'proposed'
                    """,
                    (ns, version),
                )
                status = "active"
                active = int(version)
                self._emit(
                    "lar.rhythm.edited",
                    ns,
                    f"v{int(version)}",
                    {"grid_version": int(version), "status": "active", "cell_count": int(count)},
                )
        shown = self.grid(ns)
        return {
            "version": active,
            "status": status,
            "applied": status == "active",
            "cells": shown["cells"],
        }

    def suggest(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            observations = self._observations(ns)
            ready = history_ready(observations)
            window = fastest_window(observations) if ready else None
            suggestion_id = _ulid()
            if not ready:
                status, reason, text = "withheld", "insufficient_history", None
            elif window is None:
                status, reason, text = "withheld", "no_decision_signal", None
            else:
                status, reason, text = "proposed", None, card_text(window)
            prior, _name = self._prior(ns)
            model = score_cells(observations, prior)
            focus = None
            if window is not None:
                picked = [
                    cell["focus_score"]
                    for cell in model
                    if window["dow_start"] <= cell["dow"] <= window["dow_end"]
                    and window["hour_start"] <= cell["hour"] < window["hour_end"]
                ]
                focus = _mean(picked) if picked else 0.0
            self.conn.execute(
                """
                INSERT INTO lar.rhythm_suggestions (
                  id, ns, status, reason, dow_start, dow_end, hour_start, hour_end,
                  focus_score, card_text
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    suggestion_id,
                    ns,
                    status,
                    reason,
                    None if window is None else window["dow_start"],
                    None if window is None else window["dow_end"],
                    None if window is None else window["hour_start"],
                    None if window is None else window["hour_end"],
                    focus,
                    text,
                ),
            )
            data: dict[str, Any] = {"suggestion_id": suggestion_id, "status": status}
            if reason:
                data["reason"] = reason
            if focus is not None:
                data["focus_score"] = focus
            if window is not None:
                data["dow_start"] = window["dow_start"]
                data["dow_end"] = window["dow_end"]
                data["hour_start"] = window["hour_start"]
                data["hour_end"] = window["hour_end"]
            self._emit("lar.rhythm.suggestion", ns, suggestion_id, data)
        return self._suggestion_body(suggestion_id, status, reason, window, text, [], focus)

    def decide_suggestion(self, ns: str, suggestion_id: str, decision: str, *, iss: str, act: Any) -> dict[str, Any]:
        _require_edge(iss, act)
        if decision not in {"accept", "reject"}:
            raise RhythmError("bad_decision")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._suggestion_row(ns, suggestion_id)
            if row is None:
                raise RhythmError("not_found", 404)
            if row["status"] != "proposed":
                raise RhythmError("not_proposed", 409)
            proposal_ids: list[str] = []
            if decision == "accept":
                proposal_ids = [
                    self._proposal(ns, "rhythm.sched_block", row),
                    self._proposal(ns, "rhythm.deepwork_window", row),
                ]
                self.conn.execute(
                    """
                    UPDATE lar.rhythm_suggestions
                    SET status = 'confirmed', proposal_ids = %s
                    WHERE ns = %s AND id = %s
                    """,
                    (proposal_ids, ns, suggestion_id),
                )
                status = "confirmed"
            else:
                self.conn.execute(
                    """
                    UPDATE lar.rhythm_suggestions SET status = 'rejected'
                    WHERE ns = %s AND id = %s
                    """,
                    (ns, suggestion_id),
                )
                status = "rejected"
            data = {"suggestion_id": suggestion_id, "status": status}
            if row["focus_score"] is not None:
                data["focus_score"] = float(row["focus_score"])
            self._emit("lar.rhythm.suggestion", ns, f"{suggestion_id}.{status}", data)
            window = None
            if row["dow_start"] is not None:
                window = {
                    "dow_start": int(row["dow_start"]),
                    "dow_end": int(row["dow_end"]),
                    "hour_start": int(row["hour_start"]),
                    "hour_end": int(row["hour_end"]),
                }
        return self._suggestion_body(
            suggestion_id,
            status,
            row["reason"],
            window,
            row["card_text"] if status == "confirmed" else None,
            proposal_ids,
            None if row["focus_score"] is None else float(row["focus_score"]),
        )

    def _suggestion_body(
        self,
        suggestion_id: str,
        status: str,
        reason: str | None,
        window: dict[str, Any] | None,
        text: str | None,
        proposal_ids: list[str],
        focus: float | None,
    ) -> dict[str, Any]:
        return {
            "suggestion_id": suggestion_id,
            "status": status,
            "reason": reason,
            "card": text,
            "window": window,
            "focus_score": focus,
            "proposal_ids": proposal_ids,
            "applied": False,
        }

    def _grid(self, ns: str) -> dict[str, Any]:
        observations = self._observations(ns)
        prior, name = self._prior(ns)
        model = score_cells(observations, prior)
        overrides = self._active_overrides(ns)
        proposed = self._proposed_version(ns)
        return {
            "prior": name,
            "version": self._active_version(ns),
            "proposed_version": proposed,
            "weeks_ready": history_ready(observations),
            "cells": merge_grid(model, overrides),
        }

    def _prior(self, ns: str) -> tuple[list[float], str]:
        row = self.conn.execute("SELECT settings FROM lar.namespaces WHERE ns = %s", (ns,)).fetchone()
        settings = row[0] if row else None
        if isinstance(settings, str):
            settings = json.loads(settings)
        raw = settings.get("rhythm_prior") if isinstance(settings, dict) else None
        if isinstance(raw, list) and len(raw) == CELLS:
            try:
                return [float(item) for item in raw], "bootstrap"
            except (TypeError, ValueError):
                return uniform_prior(), "uniform"
        return uniform_prior(), "uniform"

    def _observations(self, ns: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT kind, dow, hour, value, observed_at
            FROM lar.rhythm_observations
            WHERE ns = %s
            ORDER BY observed_at, id
            """,
            (ns,),
        ).fetchall()
        return [
            {
                "kind": row[0],
                "dow": int(row[1]),
                "hour": int(row[2]),
                "value": float(row[3]),
                "observed_at": _stamp(row[4]),
            }
            for row in rows
        ]

    def _active_overrides(self, ns: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT dow, hour, focus_score
            FROM lar.rhythm_cells
            WHERE ns = %s AND status = 'active' AND source = 'owner'
            """,
            (ns,),
        ).fetchall()
        return [{"dow": int(row[0]), "hour": int(row[1]), "focus_score": float(row[2])} for row in rows]

    def _active_version(self, ns: str) -> int:
        row = self.conn.execute(
            """
            SELECT COALESCE(MAX(version), 0)
            FROM lar.rhythm_cells
            WHERE ns = %s AND status = 'active'
            """,
            (ns,),
        ).fetchone()
        return int(row[0])

    def _proposed_version(self, ns: str) -> int | None:
        row = self.conn.execute(
            """
            SELECT version FROM lar.rhythm_cells
            WHERE ns = %s AND status = 'proposed'
            ORDER BY version DESC
            LIMIT 1
            """,
            (ns,),
        ).fetchone()
        return None if row is None else int(row[0])

    def _suggestion_row(self, ns: str, suggestion_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, status, reason, dow_start, dow_end, hour_start, hour_end, focus_score, card_text
            FROM lar.rhythm_suggestions
            WHERE ns = %s AND id = %s
            """,
            (ns, suggestion_id),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "status": row[1],
            "reason": row[2],
            "dow_start": row[3],
            "dow_end": row[4],
            "hour_start": row[5],
            "hour_end": row[6],
            "focus_score": None if row[7] is None else float(row[7]),
            "card_text": row[8],
        }

    def _proposal(self, ns: str, tool: str, row: dict[str, Any]) -> str:
        proposal_id = _ulid()
        arguments = {
            "suggestion_id": row["id"],
            "dow_start": int(row["dow_start"]),
            "dow_end": int(row["dow_end"]),
            "hour_start": int(row["hour_start"]),
            "hour_end": int(row["hour_end"]),
        }
        payload = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        expires = _now(self.clock) + timedelta(days=30)
        preview = row["card_text"] or tool
        self.conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, %s, %s::jsonb, %s, %s, 'owner',
              'draft', false, true, 'pending', %s
            )
            """,
            (proposal_id, ns, tool, payload, digest, preview, expires),
        )
        return proposal_id

    def _emit(self, event_type: str, ns: str, subject: str, data: dict[str, Any]) -> None:
        if event_type not in EVENT_TYPES:
            raise RhythmError("bad_event", 500)
        _check_event(data)
        blob = json.dumps(data, sort_keys=True)
        if "want deep-work" in blob or "Your decisions" in blob:
            raise RhythmError("event_has_content", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/rhythm",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject,
            idempotency_key=subject if "." in subject else f"{subject}.{event_type.rsplit('.', 1)[-1]}",
        )
        publish(envelope, conn=self.conn)


def _paint_cell(item: dict[str, Any]) -> dict[str, Any]:
    try:
        dow = int(item["dow"])
        hour = int(item["hour"])
        score = float(item["focus_score"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RhythmError("bad_cell") from exc
    cell_index(dow, hour)
    if not math.isfinite(score) or score < -3 or score > 3:
        raise RhythmError("bad_cell")
    return {"dow": dow, "hour": hour, "focus_score": score}
