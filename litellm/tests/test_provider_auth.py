"""S1.2 provider registry, virtual-key allowlists, and catalog drift."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "litellm"))

from provider_auth import (  # noqa: E402
    diff_model_info,
    load_config,
    providers_by_id,
    rotation_text,
    route_catalog,
    static_check,
    trigger_allowed,
)


def test_registry_keeps_subscription_runners_off_litellm():
    rows = providers_by_id()
    assert rows["claude_code"]["via_litellm"] is False
    assert rows["cursor"]["via_litellm"] is False
    assert rows["claude_code"]["allowed_triggers"] == ["owner"]
    assert rows["cursor"]["allowed_triggers"] == ["owner"]
    assert trigger_allowed(rows["cursor"], "scheduled") is False
    assert trigger_allowed(rows["anthropic"], "scheduled") is True
    assert trigger_allowed(rows["ollama"], "owner") is True
    assert static_check() == []


def test_route_catalog_is_lar_aliases_only():
    catalog = {row["alias"]: row for row in route_catalog()}
    assert "openai-frontier" not in catalog
    assert catalog["lar-local"]["fallback"] == []
    assert catalog["lar-local"]["privacy"] == "local_only"
    assert catalog["lar-local"]["param_b"] == 1.5
    assert catalog["lar-deep"]["fallback"] == ["openai-frontier"]
    assert catalog["lar-deep"]["cost_tier"] == "high"
    assert catalog["lar-deep"]["latency_class"] == "medium"
    assert catalog["lar-batch"]["fallback"] == ["lar-fast"]
    assert catalog["lar-batch"]["cost_tier"] == "budgeted"
    assert catalog["lar-default"]["fallback"] == ["lar-fast"]


def test_model_info_drift_detects_a_db_only_model():
    config = load_config()
    payload = {"data": []}
    for entry in config["model_list"]:
        if "*" in str(entry["model_name"]):
            continue
        payload["data"].append(
            {
                "model_name": entry["model_name"],
                "litellm_params": {"model": entry["litellm_params"]["model"]},
                "model_info": dict(entry.get("model_info") or {}),
            }
        )
    assert diff_model_info(config, payload) == []
    drifted = json.loads(json.dumps(payload))
    drifted["data"].append({"model_name": "ui-shadow", "litellm_params": {"model": "openai/gpt-4o"}, "model_info": {}})
    errors = diff_model_info(config, drifted)
    assert any("ui-shadow" in item for item in errors)
    drifted["data"] = [row for row in drifted["data"] if row["model_name"] != "ui-shadow"]
    drifted["data"] = [row for row in drifted["data"] if row["model_name"] != "lar-deep"]
    errors = diff_model_info(config, drifted)
    assert any("lar-deep" in item for item in errors)


def test_keys_rotate_prints_steps_and_not_secret_values():
    secret = "sk-owner-secret-value"
    text = rotation_text({"ANTHROPIC_API_KEY": secret, "OPENAI_API_KEY": "", "CURSOR_API_KEY": secret})
    assert "does not mint keys" in text
    assert "does not call a provider" in text
    assert secret not in text
    assert "ANTHROPIC_API_KEY set" in text
    assert "OPENAI_API_KEY missing" in text
    assert "LAR_HELPER_LITELLM_KEY" in text
    assert "lar-fast" in text
    assert "max_budget" in text
