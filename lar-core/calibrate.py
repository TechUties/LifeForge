"""Weekly isotonic calibration. Identity until 50 outcomes per task type.

Human gate (item 25): the fit is a number for the weekly review. It never
returns an allow, a new autonomy level, or a tool grant. The owner sees the
update on lar.trust.calibration.updated and can force sentence display.
"""
from __future__ import annotations

from typing import Any, Callable

MIN_OUTCOMES = 50
_LABEL = set("abcdefghijklmnopqrstuvwxyz0123456789_.:-")


def _task(task_type: str) -> str:
    cleaned = "".join(ch for ch in task_type.lower() if ch in _LABEL)[:48]
    return cleaned or "unknown"


def brier_score(pairs: list[tuple[float, float]]) -> float:
    if not pairs:
        return 0.0
    total = 0.0
    for predicted, observed in pairs:
        total += (float(predicted) - float(observed)) ** 2
    return total / len(pairs)


def expected_calibration_error(pairs: list[tuple[float, float]], bins: int = 10) -> float:
    if not pairs or bins < 1:
        return 0.0
    buckets: list[list[tuple[float, float]]] = [[] for _ in range(bins)]
    for predicted, observed in pairs:
        score = min(1.0, max(0.0, float(predicted)))
        index = min(bins - 1, int(score * bins))
        if score == 1:
            index = bins - 1
        buckets[index].append((score, float(observed)))
    total = 0.0
    count = len(pairs)
    for bucket in buckets:
        if not bucket:
            continue
        confidence = sum(item[0] for item in bucket) / len(bucket)
        accuracy = sum(item[1] for item in bucket) / len(bucket)
        total += (len(bucket) / count) * abs(accuracy - confidence)
    return total


class _Identity:
    def predict(self, values: list[float]) -> list[float]:
        return [min(1.0, max(0.0, float(value))) for value in values]


class _Pav:
    """Pool-adjacent-violators stand-in used only when scikit-learn is absent."""

    def __init__(self, xs: list[float], ys: list[float]) -> None:
        order = sorted(range(len(xs)), key=lambda index: xs[index])
        blocks: list[list[float]] = []
        means: list[float] = []
        for index in order:
            blocks.append([float(ys[index])])
            means.append(float(ys[index]))
            while len(means) >= 2 and means[-2] > means[-1]:
                merged = blocks[-2] + blocks[-1]
                blocks = blocks[:-2] + [merged]
                means = means[:-2] + [sum(merged) / len(merged)]
        self._xs = [xs[index] for index in order]
        self._ys: list[float] = []
        for block, mean in zip(blocks, means):
            self._ys.extend([min(1.0, max(0.0, mean))] * len(block))

    def predict(self, values: list[float]) -> list[float]:
        found = []
        for value in values:
            score = min(1.0, max(0.0, float(value)))
            if not self._xs:
                found.append(score)
                continue
            if score <= self._xs[0]:
                found.append(self._ys[0])
                continue
            if score >= self._xs[-1]:
                found.append(self._ys[-1])
                continue
            chosen = self._ys[0]
            for point, prediction in zip(self._xs, self._ys):
                if point <= score:
                    chosen = prediction
                else:
                    break
            found.append(chosen)
        return found


def _fit_isotonic(pairs: list[tuple[float, float]]) -> Any:
    xs = [float(item[0]) for item in pairs]
    ys = [float(item[1]) for item in pairs]
    try:
        from sklearn.isotonic import IsotonicRegression
    except ImportError:
        return _Pav(xs, ys)
    model = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
    model.fit(xs, ys)
    return model


def fit(task_type: str, outcomes: list[tuple[float, float]], *, today: str = "2026-12-05") -> dict[str, Any]:
    """Identity mapping below 50 outcomes. Isotonic after that. Never an authority change."""
    task = _task(task_type)
    count = len(outcomes)
    record: dict[str, Any] = {
        "task_type": task,
        "n_outcomes": count,
        "brier": brier_score(outcomes),
        "ece": expected_calibration_error(outcomes),
        "raises_authority": False,
    }
    if count < MIN_OUTCOMES:
        record["calibration_model"] = "identity"
        record["predict"] = _Identity().predict
        return record
    stamp = "".join(ch for ch in today if ch.isdigit() or ch == "-")[:10] or "undated"
    model_name = f"isotonic.{task}.{stamp}"[:64]
    fitted = _fit_isotonic(outcomes)
    record["calibration_model"] = model_name
    record["predict"] = fitted.predict
    return record


def predict(record: dict[str, Any], value: float) -> float:
    fn: Callable[[list[float]], list[float]] = record["predict"]
    return float(fn([value])[0])


def run_weekly(
    ns: str,
    by_task: dict[str, list[tuple[float, float]]],
    *,
    today: str = "2026-12-05",
) -> dict[str, Any]:
    """One review record per task type and a content-free bus marker.

    The event data is empty because the frozen schema admits no fields.
    Metrics live on lar.calibration. The marker does not change any gate.
    """
    if not ns:
        raise ValueError("namespace required")
    from lar_bus import new_envelope

    records = [fit(task, pairs, today=today) for task, pairs in sorted(by_task.items())]
    event = new_envelope(
        type="lar.trust.calibration.updated",
        source="lar://core/calibration",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted", "tags": []},
        data={},
    )
    return {"records": records, "event": event, "raises_authority": False}


def persist(conn: Any, ns: str, record: dict[str, Any]) -> None:
    """Write Brier and ECE for the weekly review. Does not change a gate."""
    if not ns:
        raise ValueError("namespace required")
    with conn.transaction():
        _write(conn, ns, record)


def _write(conn: Any, ns: str, record: dict[str, Any]) -> None:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute(
        """
        INSERT INTO lar.calibration (ns, task_type, calibration_model, n_outcomes, brier, ece)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (ns, task_type) DO UPDATE SET
          calibration_model = EXCLUDED.calibration_model,
          n_outcomes = EXCLUDED.n_outcomes,
          brier = EXCLUDED.brier,
          ece = EXCLUDED.ece,
          updated_at = now()
        """,
        (
            ns,
            record["task_type"],
            record["calibration_model"],
            int(record["n_outcomes"]),
            float(record["brier"]),
            float(record["ece"]),
        ),
    )
