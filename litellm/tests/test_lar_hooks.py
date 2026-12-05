"""Hook unit tests with a fake lar_core. No message text is asserted into events."""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "litellm"))

from lar_hooks import LarBusy, LarHook, response_digest  # noqa: E402
from tests.contracts.fakes.identity import Verifier  # noqa: E402

DECISION = "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def _seed() -> tuple[str, object]:
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.b64encode(raw).decode("ascii"), key.public_key()


def _route(model="lar-default", redactions=None, canary=None, slot=None, decision=DECISION):
    return {
        "model": model,
        "redactions": redactions or [],
        "decision_id": decision,
        "canary_token": canary,
        "local_slot": slot,
    }


class FakeCore:
    def __init__(self, route=None, slot_state="pending", down=False):
        self.route = route or _route()
        self.slot_state = slot_state
        self.down = down
        self.calls = []
        self.events = []
        self.tokens = []

    def __call__(self, method, url, headers, body, timeout):  # noqa: ARG002
        self.calls.append((method, url))
        self.tokens.append(headers.get("X-Lar-Identity"))
        if self.down or url.endswith("/route/check") and self.route is None:
            raise ConnectionError("down")
        if url.endswith("/route/check"):
            return 200, json.dumps(self.route).encode("utf-8")
        if "/local_slot/" in url:
            return 200, json.dumps({"state": self.slot_state}).encode("utf-8")
        if url.endswith("/bus/v1/events"):
            self.events.append(json.loads(body.decode("utf-8")))
            return 202, b"{}"
        return 404, b""


@pytest.fixture
def ident(monkeypatch):
    seed, public = _seed()
    monkeypatch.setenv("LAR_IDENTITY_LITELLM_KEY", seed)
    monkeypatch.setenv("LAR_LITELLM_NS", "sebastian")
    monkeypatch.setenv("LAR_LOCAL_SLOT_TIMEOUT_S", "0.2")
    monkeypatch.setenv("LAR_ROUTE_CHECK_TIMEOUT_S", "1")
    return public


def _run(hook, data, alias="owui"):
    return asyncio.run(hook.async_pre_call_hook({"key_alias": alias}, None, data, "completion"))


def test_n8n_helper_and_master_keys_pass_through(ident):
    core = FakeCore()
    hook = LarHook(transport=core)
    original = {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "leave me"}], "fallbacks": ["openai/gpt-4o"]}
    for alias in ("n8n", "helper", ""):
        data = json.loads(json.dumps(original))
        out = _run(hook, data, alias=alias or None and "")
        assert out == data
        assert out["messages"][0]["content"] == "leave me"
        assert "metadata" not in out or "lar_decision_id" not in out.get("metadata", {})
    assert core.calls == []


def test_allow_applies_model_and_signed_identity(ident):
    core = FakeCore(route=_route(model="lar-default"))
    hook = LarHook(transport=core)
    data = {"model": "lar-default", "messages": [{"role": "user", "content": "ping"}]}
    out = _run(hook, data)
    assert out["model"] == "lar-default"
    assert "fallbacks" not in out
    token = core.tokens[0]
    verdict = Verifier({"svc:litellm": ident}).verify(token, ns_header="sebastian", audience="lar_core", now=int(time.time()) + 1)
    assert verdict["ok"] is True
    assert verdict["payload"]["iss"] == "svc:litellm"
    assert verdict["payload"]["sub"] == "svc:litellm"
    assert "act" not in verdict["payload"]


def test_redact_records_labels_and_canary(ident, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "owner-supplied")
    core = FakeCore(route=_route(model="lar-fast", redactions=["[EMAIL]"], canary="MZXW6YTB"))
    hook = LarHook(transport=core)
    data = {"model": "lar-fast", "messages": [{"role": "user", "content": "a person wrote this"}]}
    out = _run(hook, data)
    assert out["metadata"]["lar_redactions"] == ["[EMAIL]"]
    assert out["metadata"]["lar_canary"] == "MZXW6YTB"
    assert out["messages"][0] == {"role": "system", "content": "MZXW6YTB"}
    assert out["messages"][1]["content"] == "a person wrote this"


def test_lar_core_down_fails_closed_to_lar_local(ident):
    core = FakeCore(down=True)
    hook = LarHook(transport=core)
    data = {"model": "lar-default", "messages": [{"role": "user", "content": "ping"}], "fallbacks": ["lar-fast"]}
    out = _run(hook, data)
    assert out["model"] == "lar-local"
    assert out["fallbacks"] == []


def test_lar_local_clears_fallbacks(ident):
    core = FakeCore(route=_route(model="lar-local", slot="granted"))
    hook = LarHook(transport=core)
    data = {"model": "lar-local", "messages": [{"role": "user", "content": "ping"}], "fallbacks": ["lar-fast"]}
    out = _run(hook, data)
    assert out["model"] == "lar-local"
    assert out["fallbacks"] == []


def test_lar_local_slot_timeout_is_429(ident):
    core = FakeCore(route=_route(model="lar-local", slot="lease-1"), slot_state="pending")
    hook = LarHook(transport=core)
    data = {"model": "lar-local", "messages": [{"role": "user", "content": "ping"}]}
    with pytest.raises((LarBusy, HTTPException)) as caught:
        _run(hook, data)
    assert caught.value.status_code == 429
    assert caught.value.detail == "Lar is busy"
    assert any("/local_slot/lease-1" in url for _, url in core.calls)


def test_success_event_has_digest_and_no_response_text(ident):
    core = FakeCore(route=_route(model="lar-local", slot="granted"))
    hook = LarHook(transport=core)
    data = {"model": "lar-local", "messages": [{"role": "user", "content": "ping"}]}
    _run(hook, data, alias="lar-tailnet-smoke")
    text = "the assistant said pong and quoted a person"
    asyncio.run(
        hook.async_log_success_event(
            {"metadata": data["metadata"]},
            {"choices": [{"message": {"content": text}}]},
            None,
            None,
        )
    )
    assert core.events
    event = core.events[0]
    encoded = json.dumps(event)
    assert text not in encoded
    assert "ping" not in encoded
    digest = response_digest({"choices": [{"message": {"content": text}}]})
    assert event["subject"] == DECISION
    assert event["idempotency_key"] == DECISION + ".sha256." + digest.split(":", 1)[1]
    assert event["data"] == {"status": "ok"}
    store = {}
    schemas = ROOT / "personal-assistant" / "lar" / "schemas"
    envelope = json.loads((schemas / "envelope.json").read_text(encoding="utf-8"))
    finished = json.loads((schemas / "events" / "lar.agent.run.finished.json").read_text(encoding="utf-8"))
    Draft202012Validator(envelope).validate(event)
    Draft202012Validator(finished).validate(event["data"])
    assert store == {}


def test_helper_request_for_lar_deep_stays_out_of_scope(ident, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    core = FakeCore()
    hook = LarHook(transport=core)
    data = {"model": "lar-deep", "messages": [{"role": "user", "content": "leave"}]}
    out = _run(hook, data, alias="helper")
    assert out["model"] == "lar-deep"
    assert core.calls == []


def test_missing_provider_key_fails_closed_without_frontier(ident, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    core = FakeCore(route=_route(model="lar-deep"))
    hook = LarHook(transport=core)
    data = {"model": "lar-deep", "messages": [{"role": "user", "content": "ping"}], "fallbacks": ["openai-frontier"]}
    out = _run(hook, data)
    assert out["model"] == "lar-local"
    assert out["fallbacks"] == []


def test_lar_deep_keeps_frontier_only_when_both_keys_exist(ident, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "owner-supplied")
    monkeypatch.setenv("OPENAI_API_KEY", "owner-supplied")
    core = FakeCore(route=_route(model="lar-deep"))
    hook = LarHook(transport=core)
    data = {"model": "lar-deep", "messages": [{"role": "user", "content": "ping"}]}
    out = _run(hook, data)
    assert out["model"] == "lar-deep"
    assert "fallbacks" not in out


def test_lar_deep_drops_frontier_when_openai_key_is_absent(ident, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "owner-supplied")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    core = FakeCore(route=_route(model="lar-deep"))
    hook = LarHook(transport=core)
    data = {"model": "lar-deep", "messages": [{"role": "user", "content": "ping"}]}
    out = _run(hook, data)
    assert out["model"] == "lar-deep"
    assert out["fallbacks"] == []


def test_virtual_key_allowlist_blocks_a_model_the_key_cannot_call(ident, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "owner-supplied")
    core = FakeCore(route=_route(model="lar-deep"))
    hook = LarHook(transport=core)
    out = _run(hook, {"model": "lar-local", "messages": [{"role": "user", "content": "ping"}]}, alias="owui")
    assert out["model"] == "lar-deep"
    narrowed = {"key_alias": "owui", "models": ["lar-local", "lar-default"]}
    out = asyncio.run(
        hook.async_pre_call_hook(
            narrowed,
            None,
            {"model": "lar-deep", "messages": [{"role": "user", "content": "ping"}]},
            "completion",
        )
    )
    assert out["model"] == "lar-local"
    assert out["fallbacks"] == []


def test_unlisted_trigger_does_not_keep_a_cloud_alias(ident, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "owner-supplied")
    core = FakeCore(route=_route(model="lar-deep"))
    hook = LarHook(transport=core)
    data = {
        "model": "lar-deep",
        "messages": [{"role": "user", "content": "ping"}],
        "metadata": {"lar_trigger": "agent"},
    }
    out = _run(hook, data)
    assert out["model"] == "lar-local"
    assert out["fallbacks"] == []


def test_oversized_local_model_is_refused_without_a_cloud_fallback(ident, monkeypatch, tmp_path):
    from hardware_profile import HardwareRefusal

    profile = {
        "ollama_mem_mb": 2048,
        "ollama_cpus": 1.0,
        "gpu": False,
        "models": [{"name": "qwen2.5:1.5b", "size_mb": 2000}],
    }
    path = tmp_path / "hardware.json"
    path.write_text(json.dumps(profile), encoding="utf-8")
    monkeypatch.setenv("LAR_HARDWARE_PROFILE", str(path))
    core = FakeCore(route=_route(model="lar-default"))
    hook = LarHook(transport=core)
    data = {"model": "lar-default", "messages": [{"role": "user", "content": "ping"}], "fallbacks": ["lar-fast"]}
    with pytest.raises(HardwareRefusal):
        _run(hook, data)
    assert data["model"] == "lar-default"
    assert "lar-fast" not in json.dumps(data.get("metadata") or {})
