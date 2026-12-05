"""Outbox, relay, RLS, and the deny-all service binding."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import psycopg
import pytest
from fakeredis import FakeRedis

import lar_bus
from lar_bus import (
    GROUPS,
    STREAM,
    BusError,
    default_partition_rows,
    ensure_groups,
    new_envelope,
    partition_alert_envelope,
    publish,
    relay_once,
    validate_envelope,
)

ROOT = Path(__file__).resolve().parents[2]


def _env(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("LAR_DATABASE_URL", url)
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    lar_bus._SCHEMA_CACHE = None


def _sample(namespace: str = "sebastian", **extra: object) -> dict:
    envelope = new_envelope(
        type="lar.ops.stage.loaded",
        source="lar://core/boot",
        namespace=namespace,
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={
            "slot": "clearance",
            "impl_module": "stages.placeholders",
            "sha256": "sha256:" + ("ab" * 32),
        },
    )
    envelope.update(extra)
    return envelope


def test_schema_rejects_missing_namespace_and_floor():
    with pytest.raises(BusError):
        new_envelope(
            type="lar.ops.stage.loaded",
            source="lar://core/boot",
            namespace="",
            actor={"kind": "system"},
            privacy={"class": "local_only"},
            data={"slot": "clearance", "impl_module": "stages.placeholders", "sha256": "sha256:" + ("ab" * 32)},
        )
    bare = _sample()
    del bare["namespace"]
    with pytest.raises(BusError):
        validate_envelope(bare)
    floor = _sample()
    floor["type"] = "lar.floor.alert"
    with pytest.raises(BusError):
        validate_envelope(floor)
    sourced = _sample()
    sourced["source"] = "floor://console/alert"
    with pytest.raises(BusError):
        validate_envelope(sourced)


def test_publish_dedupes_same_id_and_same_key(bus_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch, bus_pg)
    first = _sample("dedupe-ns")
    again = publish(first)
    retry = publish(dict(first))
    assert again["inserted"] is True
    assert retry["inserted"] is False
    assert retry["event_id"] == first["id"]
    assert retry["envelope"]["time"] == first["time"]
    other = _sample("dedupe-ns", idempotency_key="same-key")
    other["idempotency_key"] = "same-key"
    publish(other)
    shifted = _sample("dedupe-ns")
    shifted["idempotency_key"] = "same-key"
    shifted["source"] = other["source"]
    stored = publish(shifted)
    assert stored["inserted"] is False
    assert stored["event_id"] == other["id"]
    with psycopg.connect(bus_pg) as conn:
        count = conn.execute("SELECT count(*) FROM lar.events WHERE id = %s", (first["id"],)).fetchone()
        keyed = conn.execute(
            "SELECT count(*) FROM lar.events WHERE idempotency_key = %s",
            ("same-key",),
        ).fetchone()
    assert count[0] == 1
    assert keyed[0] == 1


def test_retry_after_partition_move_inserts_once(bus_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch, bus_pg)
    current = _sample("month-ns")
    publish(current)
    stale = _sample("month-ns")
    stale["time"] = "2020-01-15T00:00:00Z"
    publish(stale)
    with psycopg.connect(bus_pg) as conn:
        left = default_partition_rows(conn)
        publish(dict(current))
        rows = conn.execute("SELECT count(*) FROM lar.events WHERE id = %s", (current["id"],)).fetchone()
        home = conn.execute(
            """
            SELECT tableoid::regclass::text FROM lar.events WHERE id = %s
            """,
            (current["id"],),
        ).fetchone()
    assert left >= 1
    assert rows[0] == 1
    assert home[0] != "lar.events_default"
    alert = partition_alert_envelope(left)
    validate_envelope(alert)
    assert alert["namespace"] == "system:ops"
    assert alert["data"] == {"table": "lar.events", "rows": left}


def test_two_relays_publish_each_event_once(bus_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch, bus_pg)
    envelope = _sample("relay-ns")
    envelope["privacy"]["class"] = "tailnet"
    publish(envelope)
    client = FakeRedis(decode_responses=True)
    ensure_groups(client)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker() -> None:
        conn = psycopg.connect(bus_pg)
        try:
            barrier.wait(timeout=10)
            relay_once(conn, client)
        except BaseException as exc:  # noqa: BLE001 - surface either worker
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    found = []
    for _entry_id, fields in client.xrange(STREAM):
        body = json.loads(fields["env"])
        if body["id"] == envelope["id"]:
            found.append(body)
    assert len(found) == 1
    assert found[0]["privacy"]["class"] == "tailnet"
    assert found[0]["time"] == envelope["time"]
    names = set()
    for group in client.xinfo_groups(STREAM):
        name = group["name"] if isinstance(group, dict) else group[b"name"]
        names.add(name.decode() if isinstance(name, bytes) else name)
    assert set(GROUPS) <= names
    with psycopg.connect(bus_pg) as conn:
        relay_once(conn, client)
        published = conn.execute(
            "SELECT published_at IS NOT NULL FROM lar.events WHERE id = %s",
            (envelope["id"],),
        ).fetchone()
    assert published[0] is True
    assert len([1 for _i, fields in client.xrange(STREAM) if json.loads(fields["env"])["id"] == envelope["id"]]) == 1


def test_rls_hides_other_namespaces_and_relay_is_events_only(bus_pg: str, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch, bus_pg)
    mine = publish(_sample("ns-alice"))
    with psycopg.connect(bus_pg) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'ns-bob', true)")
            hidden = conn.execute("SELECT count(*) FROM lar.events WHERE id = %s", (mine["event_id"],)).fetchone()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'ns-alice', true)")
            visible = conn.execute("SELECT count(*) FROM lar.events WHERE id = %s", (mine["event_id"],)).fetchone()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'ns-bob', true)")
            conn.execute("SELECT set_config('lar.ns_joint', 'ns-alice', true)")
            joint = conn.execute("SELECT count(*) FROM lar.events WHERE id = %s", (mine["event_id"],)).fetchone()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_relay")
            relay_can = conn.execute("SELECT count(*) FROM lar.events").fetchone()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_relay")
                conn.execute("SELECT count(*) FROM lar.event_dedupe")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE lar_relay")
                conn.execute("SELECT count(*) FROM lar.origin_jti")
    assert hidden[0] == 0
    assert visible[0] == 1
    assert joint[0] == 1
    assert relay_can[0] >= 1


def test_services_yaml_is_deny_all():
    import yaml

    doc = yaml.safe_load((ROOT / "personal-assistant/lar/services.yaml").read_text(encoding="utf-8"))
    assert doc["bindings"] == {}
