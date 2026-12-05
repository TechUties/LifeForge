"""Event data is content-free (§2.2)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.validators import RefResolver

ROOT = Path(__file__).resolve().parents[2]
EVENTS = ROOT / "personal-assistant/lar/schemas/events"
SCHEMAS = ROOT / "personal-assistant/lar/schemas"
FORBIDDEN = {"content", "text", "title", "body", "message", "preview", "statement", "transcript", "summary"}


def _store():
    store = {}
    for path in SCHEMAS.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "$id" in data:
            store[data["$id"]] = data
    return store


def _problems(schema, store, path="$"):
    found = []
    if not isinstance(schema, dict):
        return found
    if "$ref" in schema and len(schema) <= 3:
        target = store.get(schema["$ref"])
        if target is None:
            found.append(f"{path} unresolved {schema['$ref']}")
        else:
            found.extend(_problems(target, store, path))
        return found
    if schema.get("type") == "object" or "properties" in schema:
        if schema.get("additionalProperties") is not False:
            found.append(f"{path} additionalProperties is not false")
        for name, prop in (schema.get("properties") or {}).items():
            if name in FORBIDDEN:
                found.append(f"{path}.{name} is a forbidden content name")
            found.extend(_check_value(name, prop, store, f"{path}.{name}"))
    for key in ("items", "additionalProperties"):
        if isinstance(schema.get(key), dict):
            found.extend(_problems(schema[key], store, f"{path}/{key}"))
    for key in ("oneOf", "anyOf", "allOf"):
        for index, sub in enumerate(schema.get(key) or []):
            found.extend(_problems(sub, store, f"{path}/{key}{index}"))
    return found


def _check_value(name, prop, store, path):
    if not isinstance(prop, dict):
        return [f"{path} is not a schema"]
    if "$ref" in prop:
        return _problems(prop, store, path)
    types = prop.get("type")
    type_set = {types} if isinstance(types, str) else set(types or [])
    found = []
    if "object" in type_set or "properties" in prop:
        found.extend(_problems(prop, store, path))
    if "array" in type_set or "items" in prop:
        found.extend(_problems(prop, store, path))
    if "string" in type_set or (not type_set and any(k in prop for k in ("pattern", "enum", "const", "format"))):
        if not _string_ok(prop):
            found.append(f"{path} string is not an enum, id/hash/ref pattern, or label code")
    return found


def _string_ok(prop) -> bool:
    if "enum" in prop or "const" in prop:
        return True
    if prop.get("format") == "date-time":
        return True
    pattern = prop.get("pattern") or ""
    if not pattern or " " in pattern or r"\s" in pattern or ".*" in pattern:
        return False
    return True


def test_every_event_schema_is_content_free():
    store = _store()
    files = sorted(EVENTS.glob("*.json"))
    assert files, "expected per-type event schemas"
    problems = []
    for path in files:
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema.get("additionalProperties") is False
        problems.extend(f"{path.name}: {item}" for item in _problems(schema, store))
    assert problems == []


def test_checker_rejects_a_content_property():
    bad = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"summary": {"type": "string"}},
    }
    assert _problems(bad, {})


def test_envelope_requires_namespace_and_specversion():
    schema = json.loads((SCHEMAS / "envelope.json").read_text(encoding="utf-8"))
    assert schema["$id"] == "lar://schemas/envelope/1"
    assert schema["properties"]["specversion"]["const"] == "lar.1"
    assert "namespace" in schema["required"]
    assert "data" in schema["required"]


def test_fixture_validates():
    store = _store()
    envelope = store["lar://schemas/envelope/1"]
    data_schema = store["lar://schemas/events/lar.agent.run.started/1"]
    fixture = json.loads((ROOT / "tests/fixtures/events/lar.agent.run.started.json").read_text(encoding="utf-8"))
    resolver = RefResolver.from_schema(envelope, store=store)
    Draft202012Validator(envelope, resolver=resolver).validate(fixture)
    Draft202012Validator(data_schema, resolver=resolver).validate(fixture["data"])


def test_failure_class_has_eighteen_names():
    schema = json.loads((SCHEMAS / "failure_class.json").read_text(encoding="utf-8"))
    assert schema["enum"][0] == "POLICY_DENIED"
    assert schema["enum"][-1] == "UNKNOWN"
    assert len(schema["enum"]) == 18
