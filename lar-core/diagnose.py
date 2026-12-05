"""Rule diagnosis for Lar health samples.

Events carry the diagnosis id only. The record, the sentences, and the chart
specs stay on lar.diagnoses and on the card. Remediation that would reroute
or restart is a proposal and is not taken here.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

CLASSES = (
    "resource_spike",
    "connector_misbehaving",
    "upstream_slowdown",
    "self_regression",
    "network",
    "unknown",
)
HARD_LAG = 500.0
HARD_UNPUBLISHED = 1000.0
Z_LIMIT = 3.0
STREAK = 3
BASELINE_SAMPLES = 5
ALPHA = 0.2
GAP_S = 90.0
WINDOW = timedelta(minutes=15)
REGRESSION_WINDOW = timedelta(minutes=30)
SENTENCES = {
    "resource_spike": "Several services are using more CPU or memory than usual.",
    "connector_misbehaving": "One tool is failing or slow while the others are normal.",
    "upstream_slowdown": "Callers of one model provider slowed down together.",
    "self_regression": "A change in the last half hour lines up with this regression.",
    "network": "The network path or VPN looks unhealthy.",
    "unknown": "Lar is outside its usual health range.",
}


def _ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _labels(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {}


def _key(metric: str, labels: dict[str, Any]) -> str:
    return metric + "\n" + json.dumps(labels, sort_keys=True, default=str)


def _num(value: Any) -> float:
    return float(value)


def confidence_for(score: float) -> dict[str, Any]:
    value = max(0.0, min(1.0, float(score)))
    if value >= 0.85:
        band = "high"
    elif value >= 0.6:
        band = "medium"
    elif value >= 0.35:
        band = "low"
    else:
        band = "abstain"
    return {"value": value, "band": band, "show": "badge", "abstain": band == "abstain"}


def _z(value: float, mean: float, var: float) -> float:
    std = math.sqrt(max(var, 1e-12))
    return (value - mean) / std


class DiagnosisEngine:
    """EWMA baseline. A series must breach for three consecutive samples."""

    def __init__(
        self,
        *,
        namespace: str = "shared",
        migrations: list[datetime] | None = None,
        baselines: dict[str, float] | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
        conn: Any = None,
        alpha: float = ALPHA,
    ) -> None:
        if not namespace:
            raise ValueError("namespace required")
        self.namespace = namespace
        self.migrations = [_ts(item) for item in (migrations or [])]
        self.baselines = dict(baselines or {})
        self.publish = publish
        self.conn = conn
        self.alpha = alpha
        self.samples: list[dict[str, Any]] = []
        self.mean: dict[str, float] = {}
        self.var: dict[str, float] = {}
        self.seen: dict[str, int] = {}
        self.streak: dict[str, int] = {}
        self.calm: dict[str, int] = {}
        self.last_ts: dict[str, datetime] = {}
        self.change_at: datetime | None = None
        self.diagnosis: dict[str, Any] | None = None
        self.events: list[dict[str, Any]] = []
        self.cards: list[dict[str, Any]] = []
        self.scored: list[dict[str, Any]] = []

    def load(self, samples: list[dict[str, Any]]) -> dict[str, Any] | None:
        ordered = sorted(samples, key=lambda item: _ts(item["ts"]))
        for sample in ordered:
            self.observe(sample)
        return self.diagnosis

    def observe(self, sample: dict[str, Any]) -> dict[str, Any] | None:
        moment = _ts(sample["ts"])
        metric = str(sample["metric"])
        labels = _labels(sample.get("labels"))
        value = _num(sample["value"])
        unit = str(sample.get("unit") or "")
        row = {"ts": moment, "metric": metric, "labels": labels, "value": value, "unit": unit}
        self.samples.append(row)
        key = _key(metric, labels)
        previous = self.last_ts.get(key)
        if previous is not None and (moment - previous).total_seconds() > GAP_S:
            self.streak[key] = 0
            self.calm[key] = 0
        self.last_ts[key] = moment
        breach, score_z = self._breach(key, row)
        if breach:
            self.streak[key] = self.streak.get(key, 0) + 1
            self.calm[key] = 0
            if self.streak[key] == 1:
                self.change_at = moment
            if self.streak[key] >= STREAK:
                self._open_or_update(row, score_z, moment)
        else:
            self.streak[key] = 0
            self.calm[key] = self.calm.get(key, 0) + 1
            self._advance(key, value)
            if (
                self.diagnosis is not None
                and self.diagnosis.get("closed_at") is None
                and _key(self.diagnosis["symptom"]["metric"], self.diagnosis["symptom"]["labels"]) == key
                and self.calm[key] >= STREAK
            ):
                self._close(moment)
        return self.diagnosis

    def _advance(self, key: str, value: float) -> None:
        seen = self.seen.get(key, 0)
        if seen == 0:
            scale = max(abs(value) * 0.05, 1e-3)
            self.mean[key] = value
            self.var[key] = scale * scale
        else:
            mean = self.mean[key]
            diff = value - mean
            self.mean[key] = self.alpha * value + (1.0 - self.alpha) * mean
            self.var[key] = self.alpha * diff * diff + (1.0 - self.alpha) * self.var[key]
        self.seen[key] = seen + 1

    def _hard(self, row: dict[str, Any]) -> bool:
        metric = row["metric"]
        labels = row["labels"]
        value = row["value"]
        if metric == "bus.group_lag" and value > HARD_LAG:
            return True
        if metric == "bus.outbox_unpublished" and value > HARD_UNPUBLISHED:
            return True
        if metric == "source.unavailable" and value >= 1.0 and str(labels.get("source") or "") == "lar_bus":
            return True
        if metric == "net.vpn_up" and value == 0.0:
            return True
        if metric == "model.ttft_ms" and str(labels.get("q") or "") == "p95":
            baseline = self.baselines.get(_key(metric, labels))
            if baseline is None:
                baseline = self.baselines.get(metric)
            if baseline and value > 2.0 * float(baseline):
                return True
        if metric == "container.mem_bytes":
            limit = labels.get("mem_limit_bytes")
            if limit:
                growth = labels.get("growth_bytes_per_h")
                if growth is None:
                    growth = self._growth(str(labels.get("service") or ""), row["ts"])
                if growth is not None and value + float(growth) * 6.0 >= float(limit):
                    return True
        return False

    def _growth(self, service: str, now: datetime) -> float | None:
        rows = [
            item
            for item in self.samples
            if item["metric"] == "container.mem_bytes"
            and str(item["labels"].get("service") or "") == service
            and item["ts"] >= now - timedelta(hours=1)
        ]
        if len(rows) < 2:
            return None
        hours = (rows[-1]["ts"] - rows[0]["ts"]).total_seconds() / 3600.0
        if hours <= 0:
            return None
        return (rows[-1]["value"] - rows[0]["value"]) / hours

    def _breach(self, key: str, row: dict[str, Any]) -> tuple[bool, float]:
        if self._hard(row):
            mean = self.mean.get(key, row["value"])
            var = self.var.get(key, 1.0)
            return True, _z(row["value"], mean, var)
        seen = self.seen.get(key, 0)
        if seen < BASELINE_SAMPLES or key not in self.mean:
            return False, 0.0
        score = _z(row["value"], self.mean[key], self.var.get(key, 1.0))
        return score > Z_LIMIT, score

    def _window(self, now: datetime) -> list[dict[str, Any]]:
        start = now - WINDOW
        return [item for item in self.samples if item["ts"] >= start]

    def _scores(self, now: datetime) -> tuple[str, float, list[dict[str, Any]]]:
        window = self._window(now)
        scores = {name: 0.0 for name in CLASSES if name != "unknown"}
        evidence: dict[str, list[dict[str, Any]]] = {name: [] for name in scores}

        hot: set[str] = set()
        for item in window:
            service = str(item["labels"].get("service") or item["labels"].get("name") or "")
            if not service:
                continue
            if item["metric"] == "container.cpu_pct" and item["value"] >= 85.0:
                hot.add(service)
            limit = item["labels"].get("mem_limit_bytes")
            if item["metric"] == "container.mem_bytes" and limit and item["value"] >= 0.9 * float(limit):
                hot.add(service)
        if len(hot) >= 2:
            scores["resource_spike"] = 0.8
            evidence["resource_spike"].append(
                {"metric": "container.cpu_pct", "labels": {}, "window": "15m", "summary": "two_services_hot"}
            )

        latest: dict[tuple[str, str], float] = {}
        for item in window:
            if item["metric"] not in {"tool.error_rate", "tool.latency_ms"}:
                continue
            tool = str(item["labels"].get("tool") or "")
            if tool:
                latest[(item["metric"], tool)] = item["value"]
        for metric in {key[0] for key in latest}:
            current = {tool: value for (item_metric, tool), value in latest.items() if item_metric == metric}
            if len(current) < 2:
                continue
            worst = max(current, key=current.get)
            others = [current[tool] for tool in current if tool != worst]
            high = current[worst]
            quiet = max(others) if others else high
            if metric == "tool.error_rate" and high >= 0.5 and quiet <= 0.2:
                scores["connector_misbehaving"] = 0.75
            elif metric == "tool.latency_ms" and quiet > 0 and high >= quiet * 3.0:
                scores["connector_misbehaving"] = max(scores["connector_misbehaving"], 0.75)
            else:
                continue
            evidence["connector_misbehaving"].append(
                {"metric": metric, "labels": {"tool": worst}, "window": "15m", "summary": "one_tool_outlier"}
            )

        by_alias: dict[str, list[dict[str, Any]]] = {}
        for item in window:
            if item["metric"] not in {"model.ttft_ms", "model.error_rate"}:
                continue
            alias = str(item["labels"].get("alias") or "")
            if alias:
                by_alias.setdefault(alias, []).append(item)
        local_cpu = [
            item["value"]
            for item in window
            if item["metric"] == "container.cpu_pct"
            and str(item["labels"].get("service") or "") in {"lar_core", "lar_bus", "agent_runner"}
        ]
        local_ok = not local_cpu or max(local_cpu) < 50.0
        elevated = 0
        for alias, rows in by_alias.items():
            ordered = sorted(rows, key=lambda item: item["ts"])
            if ordered[-1]["value"] > 2.0 * max(ordered[0]["value"], 1.0):
                elevated += 1
        if elevated >= 2 and local_ok:
            scores["upstream_slowdown"] = 0.72
            evidence["upstream_slowdown"].append(
                {"metric": "model.ttft_ms", "labels": {}, "window": "15m", "summary": "provider_aliases_slow"}
            )

        if self.change_at is not None and any(
            timedelta(0) <= (self.change_at - moment) <= REGRESSION_WINDOW for moment in self.migrations
        ):
            scores["self_regression"] = 0.86
            evidence["self_regression"].append(
                {"metric": "lar.ops.migration.applied", "labels": {}, "window": "30m", "summary": "change_after_migration"}
            )

        vpn = [item["value"] for item in window if item["metric"] == "net.vpn_up"]
        dns = [item["value"] for item in window if item["metric"] == "dns.latency_ms"]
        ratio = [item["value"] for item in window if item["metric"] == "net.protected_ratio"]
        if (vpn and min(vpn) == 0.0) or (dns and max(dns) > 1000.0) or (len(ratio) >= 2 and ratio[-1] < ratio[0] - 0.2):
            scores["network"] = 0.7
            evidence["network"].append(
                {"metric": "net.vpn_up", "labels": {}, "window": "15m", "summary": "path_unhealthy"}
            )

        best = max(scores, key=scores.get)
        hypotheses = [
            {"class": name, "score": scores[name], "evidence": evidence[name]}
            for name in scores
        ]
        if scores[best] < 0.5:
            return "unknown", 0.4, hypotheses
        return best, scores[best], hypotheses

    def _chart(self, row: dict[str, Any], now: datetime, score_z: float) -> list[dict[str, Any]]:
        return [
            {
                "metric": row["metric"],
                "labels": row["labels"],
                "from": _iso(now - WINDOW),
                "to": _iso(now),
                "baseline_band": True,
                "baseline": self.mean.get(_key(row["metric"], row["labels"]), row["value"]),
                "z": score_z,
            }
        ]

    def _sentence(self, verdict: str, row: dict[str, Any]) -> str:
        if row["metric"] == "source.unavailable" and str(row["labels"].get("source") or "") == "lar_bus":
            return "Lar bus has been unreachable."
        return SENTENCES.get(verdict, SENTENCES["unknown"])

    def _open_or_update(self, row: dict[str, Any], score_z: float, now: datetime) -> None:
        verdict, score, hypotheses = self._scores(now)
        severity = "crit" if self._hard(row) else "warn"
        charts = self._chart(row, now, score_z)
        symptom = {
            "metric": row["metric"],
            "labels": row["labels"],
            "observed": row["value"],
            "baseline": self.mean.get(_key(row["metric"], row["labels"]), row["value"]),
            "z": score_z,
        }
        if self.diagnosis is None or self.diagnosis.get("closed_at"):
            diagnosis_id = _ulid()
            record = {
                "diagnosis_id": diagnosis_id,
                "opened_at": _iso(now),
                "closed_at": None,
                "severity": severity,
                "symptom": symptom,
                "hypotheses": hypotheses,
                "verdict": verdict,
                "confidence": confidence_for(score),
                "actions_taken": [],
                "proposals": [],
                "charts": charts,
                "related_events": [],
            }
            opened = self._emit("lar.health.diagnosis.opened", diagnosis_id)
            anomaly = self._emit("lar.health.anomaly", diagnosis_id)
            record["related_events"] = [opened["id"], anomaly["id"]]
            self.diagnosis = record
            self._card(record, self._sentence(verdict, row))
            self._persist()
            return
        changed = self.diagnosis.get("verdict") != verdict or self.diagnosis.get("severity") != severity
        self.diagnosis["severity"] = severity
        self.diagnosis["symptom"] = symptom
        self.diagnosis["hypotheses"] = hypotheses
        self.diagnosis["verdict"] = verdict
        self.diagnosis["confidence"] = confidence_for(score)
        self.diagnosis["charts"] = charts
        if changed:
            updated = self._emit("lar.health.diagnosis.updated", self.diagnosis["diagnosis_id"])
            self.diagnosis["related_events"] = list(self.diagnosis.get("related_events") or []) + [updated["id"]]
            self._persist()

    def _close(self, now: datetime) -> None:
        if self.diagnosis is None or self.diagnosis.get("closed_at"):
            return
        self.diagnosis["closed_at"] = _iso(now)
        closed = self._emit("lar.health.diagnosis.closed", self.diagnosis["diagnosis_id"])
        self.diagnosis["related_events"] = list(self.diagnosis.get("related_events") or []) + [closed["id"]]
        self._persist()

    def _emit(self, event_type: str, diagnosis_id: str) -> dict[str, Any]:
        from lar_bus import new_envelope, validate_envelope

        event = new_envelope(
            type=event_type,
            source="lar://core/health",
            namespace=self.namespace,
            actor={"kind": "system", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data={},
            subject=diagnosis_id,
        )
        validate_envelope(event)
        self.events.append(event)
        if self.publish is not None:
            self.publish(event)
        return event

    def _card(self, record: dict[str, Any], sentence: str) -> None:
        from interrupt import decide, emit_scored

        urgency = 0.95 if record["severity"] == "crit" else 0.5
        features = {
            "urgency": urgency,
            "importance": 0.7,
            "actionability": 0.4,
            "confidence": float(record["confidence"]["value"]),
            "interrupt_cost": 0.2,
            "recent_interrupts": 0.0,
            "cost_norm": 0.0,
        }
        scored = emit_scored(
            self.namespace,
            decide(features, now=_ts(record["opened_at"])),
            publish=self.publish,
        )
        self.scored.append(scored)
        card = {
            "card_id": _ulid(),
            "ns": self.namespace,
            "kind": "notice",
            "state": "needs_you",
            "motion": "attention_once",
            "title": "Health",
            "body_md": sentence,
            "charts": record["charts"],
            "label_code": "health_diagnosis",
            "diagnosis_id": record["diagnosis_id"],
        }
        self.cards.append(card)
        self._emit_card(card)

    def _emit_card(self, card: dict[str, Any]) -> None:
        from lar_bus import new_envelope, validate_envelope

        event = new_envelope(
            type="lar.ui.card.needs_you",
            source="lar://core/health",
            namespace=self.namespace,
            actor={"kind": "system", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data={"card_id": card["card_id"], "kind": "notice", "state": "needs_you"},
            subject=card["card_id"],
        )
        validate_envelope(event)
        self.events.append(event)
        if self.publish is not None:
            self.publish(event)

    def _persist(self) -> None:
        if self.conn is None or self.diagnosis is None:
            return
        record = self.diagnosis
        payload = json.dumps(record)
        closed = record.get("closed_at")
        with self.conn.transaction():
            self.conn.execute(
                """
                INSERT INTO lar.diagnoses (diagnosis_id, opened_at, closed_at, severity, record)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (diagnosis_id) DO UPDATE SET
                  closed_at = EXCLUDED.closed_at,
                  severity = EXCLUDED.severity,
                  record = EXCLUDED.record
                """,
                (record["diagnosis_id"], record["opened_at"], closed, record["severity"], payload),
            )


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def chart_svg(spec: dict[str, Any], samples: list[dict[str, Any]]) -> str:
    """Inline sparkline. No chart library. At most the series in this spec."""
    metric = str(spec.get("metric") or "metric")
    labels = _labels(spec.get("labels"))
    unit = ""
    values: list[float] = []
    for sample in samples:
        if str(sample.get("metric")) != metric:
            continue
        sample_labels = _labels(sample.get("labels"))
        if any(sample_labels.get(key) != value for key, value in labels.items()):
            continue
        values.append(float(sample["value"]))
        unit = str(sample.get("unit") or unit)
    if not values:
        values = [0.0]
    low = min(values)
    high = max(values)
    if high == low:
        high = low + 1.0
    width = 360
    height = 120
    left = 44
    right = 12
    top = 16
    bottom = 28
    plot_w = width - left - right
    plot_h = height - top - bottom
    baseline = spec.get("baseline")
    if baseline is None:
        baseline = sum(values) / len(values)
    baseline = float(baseline)
    band = max((high - low) * 0.15, 1.0)

    def y_of(value: float) -> float:
        return top + (high - value) / (high - low) * plot_h

    coords = []
    step = plot_w / max(len(values) - 1, 1)
    for index, value in enumerate(values):
        coords.append(f"{left + index * step:.1f},{y_of(value):.1f}")
    band_top = y_of(min(high, baseline + band))
    band_bottom = y_of(max(low, baseline - band))
    band_h = max(band_bottom - band_top, 1.0)
    label = f"{metric} sparkline, {len(values)} samples, unit {unit or 'value'}"
    band_svg = ""
    if spec.get("baseline_band"):
        band_svg = (
            f'<rect class="baseline-band" x="{left}" y="{band_top:.1f}" width="{plot_w}" '
            f'height="{band_h:.1f}" fill="#d7c4a3" fill-opacity="0.45"/>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{label}" width="100%">'
        f'<rect width="{width}" height="{height}" fill="#161615"/>'
        f'{band_svg}'
        f'<polyline fill="none" stroke="#f3f1ea" stroke-width="2" points="{" ".join(coords)}"/>'
        f'<text x="{left}" y="12" fill="#f3f1ea" font-size="12">{unit or "value"}</text>'
        f'<text x="{left}" y="{height - 8}" fill="#f3f1ea" font-size="12">time</text>'
        f"</svg>"
    )


def health_env(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Numbers and a boolean for an eval replay. No prose."""

    def latest(metric: str, **wanted: Any) -> float | None:
        rows = []
        for sample in samples:
            if sample.get("metric") != metric:
                continue
            labels = _labels(sample.get("labels"))
            if any(labels.get(key) != value for key, value in wanted.items()):
                continue
            rows.append(sample)
        if not rows:
            return None
        return float(rows[-1]["value"])

    vpn = latest("net.vpn_up")
    return {
        "p95_ttft_alias": latest("model.ttft_ms", q="p95"),
        "group_lag": latest("bus.group_lag"),
        "host_load": latest("container.cpu_pct"),
        "vpn_up": None if vpn is None else bool(vpn),
    }
