"""30s health sampler.

Container stats come from /run/lar/hostd.sock when it answers. A missing
socket is skipped and recorded as source unavailable. Lar does not mount
docker.sock, does not sign a staged update, and does not promote one.

ntfy delivery of a chart link is S8.4. Provider path classification
(net.protected_ratio, public-ip change) is S8.5. This sampler only reads
the optional Gluetun public-ip probe.
"""
from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from diagnose import DiagnosisEngine, health_env

SAMPLE_S = 30.0
HEARTBEAT_S = 300.0
STREAM = "lar:events:v1"
HOSTD_SOCK = os.environ.get("LAR_HOSTD_SOCK", "/run/lar/hostd.sock")
STAGED_READY = os.environ.get("LAR_STAGED_READY", "/var/lib/lifeforge/staged/READY.json")
SIGNED_LOCK = os.environ.get("LAR_SIGNED_LOCK", "/var/lib/lifeforge/digests.lock")
DRILLS_PATH = os.environ.get("LAR_DRILLS_PATH", "/var/log/lar-floor/drills.jsonl")
STAGED_SENTENCE = "staged update ready; sign at the console (lifeforge.sh update promote)"
_CODE = __import__("re").compile(r"^[a-z0-9_.:-]{1,64}$")
_DRILL = __import__("re").compile(r"^[A-Za-z0-9_.:/-]{1,128}$")


def _now(value: datetime | None = None) -> datetime:
    moment = value or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sample(moment: datetime, metric: str, value: float, unit: str, **labels: Any) -> dict[str, Any]:
    return {
        "ts": moment,
        "metric": metric,
        "labels": {key: value_ for key, value_ in labels.items() if value_ is not None},
        "value": float(value),
        "unit": unit,
    }


def unavailable(moment: datetime, source: str) -> dict[str, Any]:
    return _sample(moment, "source.unavailable", 1.0, "bool", source=source)


def read_container_stats(path: str | None = None, timeout: float = 1.0) -> dict[str, Any] | None:
    """Ask hostd for container_stats. None means the socket did not answer."""
    sock_path = path if path is not None else HOSTD_SOCK
    if not sock_path or not os.path.exists(sock_path):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(sock_path)
            sock.sendall(b'{"action":"container_stats","args":{}}\n')
            data = b""
            while b"\n" not in data:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        line = data.split(b"\n", 1)[0]
        if not line:
            return None
        payload = json.loads(line.decode("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    return payload


def container_samples(moment: datetime, payload: dict[str, Any] | None, *, socket_present: bool) -> list[dict[str, Any]]:
    if payload is None:
        if socket_present:
            return [unavailable(moment, "hostd")]
        return [unavailable(moment, "hostd")]
    rows = []
    for item in payload.get("containers") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        if "cpu_pct" in item:
            rows.append(_sample(moment, "container.cpu_pct", item["cpu_pct"], "pct", service=name))
        if "mem_bytes" in item:
            labels = {"service": name}
            if item.get("mem_limit_bytes") is not None:
                labels["mem_limit_bytes"] = float(item["mem_limit_bytes"])
            rows.append(
                {
                    "ts": moment,
                    "metric": "container.mem_bytes",
                    "labels": labels,
                    "value": float(item["mem_bytes"]),
                    "unit": "bytes",
                }
            )
        if "restarts" in item:
            rows.append(_sample(moment, "container.restarts", item["restarts"], "count", service=name))
    return rows


def send_heartbeat(
    base_url: str,
    lar_id: str,
    status: str,
    *,
    opener: Callable[..., Any] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """GET <heartbeat_url>/<lar-uuid> with status ok|degraded and no body.

    An empty URL leaves the sender disabled. The external account is owner input.
    """
    if status not in {"ok", "degraded"}:
        raise ValueError("status")
    if not base_url or not lar_id:
        return {"sent": False, "disabled": True}
    url = base_url.rstrip("/") + "/" + lar_id + "?status=" + status
    request = urllib.request.Request(url, method="GET")
    open_url = opener or urllib.request.urlopen
    try:
        open_url(request, timeout=timeout)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {"sent": False, "disabled": False, "error": exc.__class__.__name__}
    return {"sent": True, "disabled": False, "status": status}


def staged_is_newer(ready: Path, lock: Path) -> bool:
    if not ready.is_file():
        return False
    if not lock.is_file():
        return True
    return ready.stat().st_mtime > lock.stat().st_mtime


def staged_card(cards: list[dict[str, Any]], *, namespace: str, ready: Path, lock: Path) -> dict[str, Any] | None:
    """One needs_you card. Lar does not sign or promote."""
    if not staged_is_newer(ready, lock):
        return None
    for card in cards:
        if card.get("label_code") == "staged_update_ready" and card.get("state") == "needs_you":
            return card
    from ulid import ULID

    card = {
        "card_id": str(ULID()),
        "ns": namespace,
        "kind": "notice",
        "state": "needs_you",
        "motion": "attention_once",
        "title": "Staged update",
        "body_md": STAGED_SENTENCE,
        "charts": [],
        "label_code": "staged_update_ready",
    }
    cards.append(card)
    return card


def _drill_id(payload: dict[str, Any], line: str) -> str:
    raw = str(payload.get("drill_id") or "")
    if _DRILL.fullmatch(raw):
        return raw
    import hashlib

    return "drill-" + hashlib.sha256(line.encode("utf-8")).hexdigest()[:20]


def drill_events(path: Path, seen: set[str], *, namespace: str) -> list[dict[str, Any]]:
    """Emit lar.ops.backup.offline_drill_recorded once per new line. Read only."""
    if not path.is_file():
        return []
    from lar_bus import new_envelope, validate_envelope

    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        import hashlib

        digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
        if digest in seen:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        drill_id = _drill_id(payload, line)
        data: dict[str, Any] = {"drill_id": drill_id}
        result = payload.get("result")
        if isinstance(result, str) and _CODE.fullmatch(result):
            data["result"] = result
        event = new_envelope(
            type="lar.ops.backup.offline_drill_recorded",
            source="lar://core/health",
            namespace=namespace,
            actor={"kind": "system", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=drill_id,
        )
        validate_envelope(event)
        seen.add(digest)
        events.append(event)
    return events


def disk_samples(paths: list[str], moment: datetime) -> list[dict[str, Any]]:
    rows = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            continue
        try:
            stats = os.statvfs(path)
        except OSError:
            rows.append(unavailable(moment, "disk"))
            continue
        total = float(stats.f_blocks) * float(stats.f_frsize)
        if total <= 0:
            continue
        avail = float(stats.f_bavail) * float(stats.f_frsize)
        used_pct = (total - avail) / total * 100.0
        rows.append(_sample(moment, "disk.used_pct", used_pct, "pct", volume=str(path)))
    return rows


def vpn_sample(url: str, moment: datetime, *, opener: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    if not url:
        return []
    open_url = opener or urllib.request.urlopen
    request = urllib.request.Request(url.rstrip("/") + "/v1/publicip/ip", method="GET")
    try:
        with open_url(request, timeout=2) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
        up = 1.0 if isinstance(body, dict) and (body.get("public_ip") or body.get("ip")) else 0.0
    except (urllib.error.URLError, OSError, json.JSONDecodeError, TimeoutError, AttributeError):
        up = 0.0
    return [_sample(moment, "net.vpn_up", up, "bool")]


def _conn():
    import psycopg

    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL")
    if not url:
        return None
    return psycopg.connect(url)


def insert_samples(conn: Any, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        conn.execute(
            """
            INSERT INTO lar.health_samples (ts, metric, labels, value, unit, grain)
            VALUES (%s, %s, %s::jsonb, %s, %s, 'raw')
            ON CONFLICT (ts, metric, labels, grain)
            DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit
            """,
            (
                row["ts"],
                row["metric"],
                json.dumps(row.get("labels") or {}, sort_keys=True, default=str),
                row["value"],
                row["unit"],
            ),
        )


def query_samples(
    conn: Any,
    *,
    metric: str | None = None,
    labels: dict[str, Any] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    clauses = ["TRUE"]
    args: list[Any] = []
    if metric:
        clauses.append("metric = %s")
        args.append(metric)
    if labels:
        clauses.append("labels @> %s::jsonb")
        args.append(json.dumps(labels, sort_keys=True))
    if start is not None:
        clauses.append("ts >= %s")
        args.append(start)
    if end is not None:
        clauses.append("ts <= %s")
        args.append(end)
    sql = (
        "SELECT ts, metric, labels, value, unit, grain FROM lar.health_samples WHERE "
        + " AND ".join(clauses)
        + " ORDER BY ts"
    )
    found = []
    for ts, metric_name, labels_value, value, unit, grain in conn.execute(sql, args).fetchall():
        if isinstance(labels_value, str):
            labels_value = json.loads(labels_value)
        found.append(
            {
                "ts": _iso(ts),
                "metric": metric_name,
                "labels": labels_value,
                "value": float(value),
                "unit": unit,
                "grain": grain,
            }
        )
    return found


def query_diagnoses(conn: Any) -> list[dict[str, Any]]:
    rows = []
    for diagnosis_id, opened_at, closed_at, severity, record in conn.execute(
        """
        SELECT diagnosis_id, opened_at, closed_at, severity, record
        FROM lar.diagnoses
        ORDER BY opened_at DESC
        """
    ).fetchall():
        if isinstance(record, str):
            record = json.loads(record)
        body = dict(record or {})
        body["diagnosis_id"] = diagnosis_id
        body["opened_at"] = _iso(opened_at) if isinstance(opened_at, datetime) else opened_at
        body["closed_at"] = _iso(closed_at) if isinstance(closed_at, datetime) else closed_at
        body["severity"] = severity
        rows.append(body)
    return rows


def collect_postgres(conn: Any, moment: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with conn.transaction():
            role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_relay'").fetchone()
            if role:
                conn.execute("SET LOCAL ROLE lar_relay")
            unpublished = conn.execute(
                "SELECT count(*) FROM lar.events WHERE published_at IS NULL"
            ).fetchone()[0]
        rows.append(_sample(moment, "bus.outbox_unpublished", unpublished, "count"))
    except Exception:
        rows.append(unavailable(moment, "lar_bus"))
    try:
        with conn.transaction():
            role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
            if role:
                conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (os.environ.get("LAR_HEALTH_NS") or "shared",))
            for status, depth, age in conn.execute(
                """
                SELECT status, count(*),
                       EXTRACT(EPOCH FROM (now() - min(created_at)))
                FROM lar.tasks
                WHERE status IN ('queued', 'running', 'waiting_owner')
                GROUP BY status
                """
            ).fetchall():
                rows.append(_sample(moment, "queue.depth", depth, "count", status=status))
                if age is not None:
                    rows.append(_sample(moment, "queue.oldest_age_s", age, "s", status=status))
    except Exception:
        rows.append(unavailable(moment, "queue"))
    try:
        with conn.transaction():
            role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_relay'").fetchone()
            if role:
                conn.execute("SET LOCAL ROLE lar_relay")
            for alias, error_rate, p50, p95 in conn.execute(
                """
                SELECT finished.subject,
                       avg(CASE WHEN finished.envelope->'data'->>'status' IN ('error', 'timeout') THEN 1.0 ELSE 0.0 END),
                       percentile_cont(0.5) WITHIN GROUP (
                         ORDER BY EXTRACT(EPOCH FROM (finished.time - started.time)) * 1000
                       ),
                       percentile_cont(0.95) WITHIN GROUP (
                         ORDER BY EXTRACT(EPOCH FROM (finished.time - started.time)) * 1000
                       )
                FROM lar.events AS finished
                JOIN lar.events AS started
                  ON started.run_id = finished.run_id
                 AND started.type = 'lar.agent.run.started'
                WHERE finished.type = 'lar.agent.run.finished'
                  AND finished.time > now() - interval '15 minutes'
                  AND finished.subject ~ '^[a-z][a-z0-9-]{0,63}$'
                GROUP BY finished.subject
                """
            ).fetchall():
                rows.append(_sample(moment, "model.error_rate", error_rate or 0, "ratio", alias=alias))
                if p50 is not None:
                    rows.append(_sample(moment, "model.ttft_ms", p50, "ms", alias=alias, q="p50"))
                if p95 is not None:
                    rows.append(_sample(moment, "model.ttft_ms", p95, "ms", alias=alias, q="p95"))
    except Exception:
        rows.append(unavailable(moment, "model"))
    try:
        with conn.transaction():
            role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
            if role:
                conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (os.environ.get("LAR_HEALTH_NS") or "shared",))
            for tool, error_rate, latency in conn.execute(
                """
                SELECT action,
                       avg(CASE WHEN outcome = 'failed' THEN 1.0 ELSE 0.0 END),
                       avg((confidence->>'latency_ms')::double precision)
                FROM lar.activity
                WHERE time > now() - interval '15 minutes'
                  AND action IS NOT NULL
                GROUP BY action
                """
            ).fetchall():
                rows.append(_sample(moment, "tool.error_rate", error_rate or 0, "ratio", tool=tool))
                if latency is not None:
                    rows.append(_sample(moment, "tool.latency_ms", latency, "ms", tool=tool))
    except Exception:
        rows.append(unavailable(moment, "activity"))
    return rows


def collect_redis(client: Any, moment: datetime) -> list[dict[str, Any]]:
    try:
        groups = client.xinfo_groups(STREAM)
    except Exception:
        return [unavailable(moment, "lar_bus")]
    rows = []
    for group in groups or []:
        name = group.get("name")
        if isinstance(name, bytes):
            name = name.decode("utf-8")
        name = str(name or "")
        if not name:
            continue
        lag = float(group.get("lag") or 0)
        pending = float(group.get("pending") or 0)
        rows.append(_sample(moment, "bus.group_lag", lag, "count", group=name))
        rows.append(_sample(moment, "bus.pending", pending, "count", group=name))
    return rows


class HealthSampler:
    def __init__(self, *, namespace: str | None = None, interval: float = SAMPLE_S) -> None:
        self.namespace = namespace or os.environ.get("LAR_HEALTH_NS") or "shared"
        self.interval = interval
        self._stopped = False
        self.engine = DiagnosisEngine(namespace=self.namespace)
        self.cards: list[dict[str, Any]] = []
        self.drill_seen: set[str] = set()
        self.events: list[dict[str, Any]] = []
        self._last_heartbeat: datetime | None = None

    def stop(self) -> None:
        self._stopped = True

    async def serve(self) -> None:
        import asyncio

        while not self._stopped:
            try:
                self.tick()
            except Exception:
                pass
            await asyncio.sleep(self.interval)

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        moment = _now(now)
        rows: list[dict[str, Any]] = []
        sock = os.environ.get("LAR_HOSTD_SOCK", HOSTD_SOCK)
        present = bool(sock) and os.path.exists(sock)
        stats = read_container_stats(sock) if present else None
        if present and stats is None:
            rows.append(unavailable(moment, "hostd"))
        elif stats is not None:
            rows.extend(container_samples(moment, stats, socket_present=True))
        else:
            rows.append(unavailable(moment, "hostd"))
        rows.extend(disk_samples([item for item in os.environ.get("LAR_DISK_PATHS", "").split(",") if item], moment))
        glue = os.environ.get("GLUETUN_CONTROL_URL", "")
        rows.extend(vpn_sample(glue, moment))
        conn = _conn()
        if conn is not None:
            try:
                rows.extend(collect_postgres(conn, moment))
                insert_samples(conn, rows)
                conn.execute("SELECT lar.ensure_partitions_s8()")
                conn.commit()
                self.engine.conn = conn
            except Exception:
                conn.rollback()
            finally:
                self.engine.conn = None
        redis_url = os.environ.get("LAR_BUS_URL", "")
        if redis_url:
            try:
                import redis

                client = redis.Redis.from_url(redis_url)
                rows.extend(collect_redis(client, moment))
            except Exception:
                rows.append(unavailable(moment, "lar_bus"))
        elif not any(row["metric"] == "source.unavailable" and row["labels"].get("source") == "lar_bus" for row in rows):
            pass
        for row in rows:
            self.engine.observe(row)
        self.events.extend(self.engine.events)
        self.engine.events = []
        self.cards.extend(self.engine.cards)
        self.engine.cards = []
        drills = drill_events(Path(os.environ.get("LAR_DRILLS_PATH", DRILLS_PATH)), self.drill_seen, namespace=self.namespace)
        self.events.extend(drills)
        staged_card(
            self.cards,
            namespace=self.namespace,
            ready=Path(os.environ.get("LAR_STAGED_READY", STAGED_READY)),
            lock=Path(os.environ.get("LAR_SIGNED_LOCK", SIGNED_LOCK)),
        )
        self._heartbeat(moment)
        if conn is not None:
            conn.close()
        return rows

    def _heartbeat(self, moment: datetime) -> None:
        url = os.environ.get("LAR_HEARTBEAT_URL", "")
        lar_id = os.environ.get("LAR_HEARTBEAT_ID", "")
        if not url or not lar_id:
            return
        if self._last_heartbeat is not None and (moment - self._last_heartbeat) < timedelta(seconds=HEARTBEAT_S):
            return
        open_dx = self.engine.diagnosis is not None and not self.engine.diagnosis.get("closed_at")
        send_heartbeat(url, lar_id, "degraded" if open_dx else "ok")
        self._last_heartbeat = moment


def replay_env(samples: list[dict[str, Any]], *, diagnosis_open: bool) -> dict[str, Any]:
    """Attach the health window to an eval replay. Learning skips degraded rows."""
    return {"env": health_env(samples), "degraded": bool(diagnosis_open)}
