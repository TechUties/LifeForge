"""CL.1 classification, redaction, and clearance. Secret never leaves the box."""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import psycopg
import pytest
from jsonschema import Draft202012Validator

import lar_bus
from classify import (
    ClassificationError,
    allows_read,
    assess,
    check,
    classify_text,
    declassify,
    dock_provenance,
    load_matrix,
    prepare,
    set_local_model,
)
from lar_migrate.discovery import discover_migrations, resolve_order
from llm import call
from redact import Vault
from route_check import check as route_check
from stages import install, load_stages

ROOT = Path(__file__).resolve().parents[3]
IBAN = "GB82WEST12345698765432"
CARD = "4242424242424242"
API_KEY = "sk-abcdefghijklmnopqrstuvwxyz"


def _ahv() -> str:
    body = "756123456789"
    total = 0
    for index, ch in enumerate(body):
        number = int(ch)
        total += number if index % 2 == 0 else number * 3
    return body + str((10 - (total % 10)) % 10)


@pytest.fixture(autouse=True)
def _reset_model():
    set_local_model(None)
    yield
    set_local_model(None)


def _span_schema():
    return json.loads((ROOT / "personal-assistant/lar/schemas/classification_span.json").read_text(encoding="utf-8"))


def test_missing_namespace_is_401_and_there_is_no_default():
    with pytest.raises(ClassificationError) as missing:
        classify_text("hello", ns="")
    assert missing.value.status == 401
    assert missing.value.code == "NEEDS_IDENTITY"
    with pytest.raises(ClassificationError) as dock:
        dock_provenance(
            ns="",
            source_ref="src-1",
            days=[(10, 0)],
            marked_sensitive=False,
            unknown_sender=False,
            has_secret=False,
            score=1,
        )
    assert dock.value.status == 401


def test_source_defaults_and_owner_floor_cannot_grant_a_higher_clearance():
    public = classify_text("The weather is fine.", ns="sebastian", source="public_web", source_ref="intake:web1")
    assert public.spans[0]["class"] == "public"
    bank = classify_text("balance", ns="sebastian", source="bank")
    assert bank.spans[0]["class"] == "sensitive"
    vault = classify_text("hello", ns="sebastian", source="password_manager")
    assert vault.spans[0]["class"] == "secret"
    held = classify_text(
        "hello",
        ns="sebastian",
        source="password_manager",
        owner_confirmed="public",
    )
    assert held.spans[0]["class"] == "secret"
    confirmed = classify_text("hello", ns="sebastian", source="public_web", owner_confirmed="sensitive")
    assert confirmed.spans[0]["class"] == "sensitive"
    assert confirmed.spans[0]["detector"] == "owner_confirmed"


def test_deterministic_detectors_and_frozen_span_schema():
    ahv = _ahv()
    text = (
        f"Pay {IBAN} with card {CARD}. AHV {ahv}. SSN 123-45-6789. "
        "BIC UBSWCHZH80A. Call 079 123 45 67 or +41791234567. "
        "12 Main Street. The prescription is at the hospital. "
        f"key {API_KEY}\n-----BEGIN PRIVATE KEY-----\n"
    )
    classified = classify_text(text, ns="sebastian", source="public_web", source_ref="intake:01JABC")
    by_detector = {span["detector"]: span for span in classified.spans}
    assert by_detector["iban"]["class"] == "sensitive"
    assert by_detector["iban"]["tags"] == ["pii:iban"]
    assert by_detector["card"]["class"] == "sensitive"
    assert by_detector["ahv"]["tags"] == ["pii:ahv"]
    assert by_detector["ssn"]["tags"] == ["pii:ssn"]
    assert by_detector["bic"]["tags"] == ["pii:bic"]
    assert by_detector["phone"]["class"] == "sensitive"
    assert by_detector["address"]["tags"] == ["pii:address"]
    assert by_detector["health"]["tags"] == ["restricted:hospital"]
    assert by_detector["api_key"]["class"] == "secret"
    assert by_detector["private_key"]["class"] == "secret"
    validator = Draft202012Validator(_span_schema())
    for span in classified.spans:
        validator.validate(span)


def test_ambiguous_span_uses_the_local_classifier_and_cannot_become_public():
    source = inspect.getsource(classify_text)
    assert "http://" not in source and "https://" not in source
    ambiguous = classify_text("an ordinary note without a detector", ns="sebastian")
    assert ambiguous.spans[0]["class"] == "personal"
    assert ambiguous.spans[0]["detector"] == "local_model"

    def _too_open(_text: str) -> tuple[str, float]:
        return "public", 0.99

    set_local_model(_too_open)
    raised = classify_text("an ordinary note without a detector", ns="sebastian")
    assert raised.spans[0]["class"] == "personal"

    def _secret(_text: str) -> tuple[str, float]:
        return "secret", 0.7

    set_local_model(_secret)
    closed = classify_text("an ordinary note without a detector", ns="sebastian")
    assert closed.spans[0]["class"] == "secret"


def test_lower_clearance_cannot_read_a_higher_class():
    assert allows_read("personal", "public")
    assert allows_read("personal", "personal")
    assert allows_read("personal", "sensitive") is False
    assert allows_read("personal", "secret") is False
    assert allows_read("secret", "sensitive")
    assert allows_read("public", "personal") is False
    assert allows_read("", "public") is False


def test_secret_never_reaches_a_non_local_destination_and_cloud_sees_placeholders():
    vault = Vault()
    conversation = "conv-1"
    secret = prepare(
        f"token {API_KEY} and {IBAN}",
        ns="sebastian",
        destination="lar-fast",
        source="public_web",
        conversation_id=conversation,
        vault=vault,
    )
    assert secret.decision == "block"
    assert secret.code == "PRIVACY_BLOCKED"
    assert secret.outbound == ""
    assert API_KEY not in (secret.outbound or "")
    assert IBAN not in (secret.outbound or "")
    assert secret.redactions == []
    blob = json.dumps(secret.events)
    assert API_KEY not in blob
    assert IBAN not in blob

    cloud = prepare(
        f"Pay {IBAN} today and again {IBAN}.",
        ns="sebastian",
        destination="cloud_llm_default",
        source="public_web",
        conversation_id=conversation,
        vault=vault,
    )
    assert cloud.decision == "redact"
    assert IBAN not in (cloud.outbound or "")
    assert cloud.outbound.count("[IBAN_1]") == 2
    assert cloud.redactions == ["[IBAN_1]"]
    assert vault.rehydrate(conversation, cloud.outbound or "") == f"Pay {IBAN} today and again {IBAN}."
    again = prepare(
        f"Pay {IBAN} today.",
        ns="anna",
        destination="lar-default",
        source="public_web",
        conversation_id=conversation,
        vault=vault,
    )
    assert "[IBAN_1]" in (again.outbound or "")
    assert "IBAN_2" not in (again.outbound or "")

    local = prepare(
        f"token {API_KEY}",
        ns="sebastian",
        destination="lar-local",
        source="public_web",
        conversation_id=conversation,
        vault=vault,
    )
    assert local.decision == "local_only"
    assert API_KEY in (local.outbound or "")

    for event in cloud.events + secret.events:
        lar_bus.validate_envelope(event)
        assert event["namespace"]
        assert "text" not in event["data"]


def test_disallowed_tag_blocks_and_the_hard_rule_is_not_overridable():
    blocked = assess(
        [{"span_id": "s1", "class": "personal", "tags": ["restricted:hospital"], "detector": "given", "confidence": 1}],
        "cloud_llm_default",
    )
    assert blocked.decision == "block"
    assert blocked.code == "PRIVACY_BLOCKED"
    matrix = load_matrix()
    matrix["rules"]["secret_never_leaves_box"] = False
    matrix["rules"]["on_exceed"] = "redact"
    still = assess([{"class": "secret"}], "lar-fast", matrix=matrix)
    assert still.decision == "block"
    tailnet = assess(
        [{"class": "sensitive", "tags": ["restricted:hospital"], "detector": "health", "confidence": 0.9}],
        "tailnet_surface",
    )
    assert tailnet.decision == "tailnet"


def test_only_the_owner_declassifies_and_docking_uses_the_rate():
    with pytest.raises(ClassificationError) as denied:
        declassify(ns="sebastian", span_id="s1", from_class="secret", to_class="personal", owner=False, principal="sebastian")
    assert denied.value.status == 403
    event = declassify(ns="sebastian", span_id="s1", from_class="secret", to_class="personal", owner=True, principal="sebastian")
    assert event["type"] == "lar.class.declassified"
    assert event["actor"]["kind"] == "user"
    assert event["data"] == {"span_id": "s1", "from_class": "secret", "to_class": "personal"}
    lar_bus.validate_envelope(event)
    with pytest.raises(ClassificationError):
        declassify(ns="sebastian", span_id="s1", from_class="personal", to_class="secret", owner=True, principal="sebastian")

    mild = dock_provenance(
        ns="sebastian",
        source_ref="src-mail",
        days=[(10, 5)],
        marked_sensitive=False,
        unknown_sender=False,
        has_secret=False,
        score=1,
    )
    assert mild["sens_rate"] == 0.5
    assert mild["delta"] == pytest.approx(0.15)
    assert mild["score"] == pytest.approx(0.85)
    capped = dock_provenance(
        ns="sebastian",
        source_ref="src-mail",
        days=[(10, 10)],
        marked_sensitive=False,
        unknown_sender=False,
        has_secret=False,
        score=1,
    )
    assert capped["delta"] == pytest.approx(0.3)
    marked = dock_provenance(
        ns="sebastian",
        source_ref="src-bank",
        days=[(10, 9)],
        marked_sensitive=True,
        unknown_sender=False,
        has_secret=False,
        score=1,
    )
    assert marked["delta"] == 0
    quarantine = dock_provenance(
        ns="sebastian",
        source_ref="src-unknown",
        days=[(4, 1)],
        marked_sensitive=False,
        unknown_sender=True,
        has_secret=True,
        score=0.4,
    )
    assert quarantine["quarantine"] is True
    assert quarantine["event"]["type"] == "lar.class.provenance_docked"
    assert "statement" not in quarantine["event"]["data"]
    lar_bus.validate_envelope(quarantine["event"])


def test_stage_is_what_llm_call_and_route_check_resolve():
    registry = load_stages()
    install(registry)
    assert registry.is_placeholder("clearance") is False
    assert registry.get("clearance") is check
    assert 'get("clearance")' in (ROOT / "lar-core/llm.py").read_text(encoding="utf-8")
    assert 'get("clearance")' in (ROOT / "lar-core/route_check.py").read_text(encoding="utf-8")
    public = call("sebastian", "chat", "lar-fast", [{"role": "user", "content": "weather"}], [{"class": "public"}])
    assert public["clearance_decision"] == "cloud_ok"
    assert public["route"] == "lar-fast"
    secret = call("sebastian", "chat", "lar-fast", [{"role": "user", "content": API_KEY}], [{"class": "secret"}])
    assert secret["route"] == "lar-local"
    assert secret["clearance_decision"] == "block"
    assert API_KEY not in json.dumps(secret)
    routed = route_check("sebastian", {"model": "lar-fast", "spans": [{"class": "secret"}]}, registry)
    assert routed["model"] == "lar-local"
    swapped = check("cloud_llm_default", [{"class": "public"}])
    assert swapped == "cloud_ok"


def test_migration_follows_the_bus_and_does_not_replace_ns_visible():
    ordered = [item.id for item in resolve_order(discover_migrations(ROOT / "personal-assistant/lar/migrations"))]
    assert ordered.index("016_classification") > ordered.index("001_bus")
    sql = (ROOT / "personal-assistant/lar/migrations/016_classification.sql").read_text(encoding="utf-8")
    down = (ROOT / "personal-assistant/lar/migrations/016_classification.down.sql").read_text(encoding="utf-8")
    assert "CREATE OR REPLACE" not in sql
    assert "lar.ns_visible" in sql
    assert "DROP FUNCTION" not in sql
    assert "DROP FUNCTION IF EXISTS lar.class_rank" in down
    assert "DROP FUNCTION IF EXISTS lar.ns_visible" not in down
    assert "document" not in sql.lower()


def test_postgres_lower_clearance_cannot_read_higher_and_namespaces_stay_apart(bus_pg: str):
    sql = (ROOT / "personal-assistant/lar/migrations/016_classification.sql").read_text(encoding="utf-8")
    suffix = "cl1"
    ns_a, ns_b = f"a{suffix}", f"b{suffix}"
    with psycopg.connect(bus_pg) as conn:
        conn.execute(sql)
        conn.commit()
        rows = [
            ("a-public", ns_a, "public"),
            ("a-personal", ns_a, "personal"),
            ("a-sensitive", ns_a, "sensitive"),
            ("a-secret", ns_a, "secret"),
            ("b-secret", ns_b, "secret"),
        ]
        for row_id, ns, kind in rows:
            conn.execute(
                """
                INSERT INTO lar.class_records
                  (id, ns, span_id, class, tags, detector, confidence, confirmed_class)
                VALUES (%s, %s, 's1', %s, '[]'::jsonb, 'given', 1, %s)
                """,
                (row_id, ns, kind, kind),
            )
        conn.commit()

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
            conn.execute("SELECT set_config('lar.ns_joint', '', true)")
            conn.execute("SELECT set_config('lar.clearance', 'personal', true)")
            seen = {row[0] for row in conn.execute("SELECT class FROM lar.class_records").fetchall()}
        assert seen == {"public", "personal"}

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
            conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            seen = {row[0] for row in conn.execute("SELECT class FROM lar.class_records").fetchall()}
        assert seen == {"public", "personal", "sensitive", "secret"}

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_b,))
            conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            seen = {row[0] for row in conn.execute("SELECT id FROM lar.class_records").fetchall()}
        assert seen == {"b-secret"}

        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', %s, true)", (ns_a,))
            conn.execute("SELECT set_config('lar.clearance', '', true)")
            hidden = conn.execute("SELECT class FROM lar.class_records").fetchall()
        assert hidden == []

        with pytest.raises(psycopg.Error):
            conn.execute(
                """
                INSERT INTO lar.class_records
                  (id, ns, span_id, class, detector, confidence, confirmed_class)
                VALUES ('above-confirmed', %s, 's9', 'public', 'given', 1, 'secret')
                """,
                (ns_a,),
            )
