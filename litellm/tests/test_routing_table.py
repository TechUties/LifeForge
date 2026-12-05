"""litellm/config.yaml: lar-local has no fallback and the only wildcard is last."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CFG = ROOT / "litellm" / "config.yaml"


def _route(names, requested):
    """Exact names win. openai/* matches that prefix. A bare * matches nothing here."""
    if requested in names:
        return requested
    for name in names:
        if name.endswith("/*") and requested.startswith(name[:-1]):
            return name
    return None


def test_aliases_fallbacks_and_wildcard_order():
    doc = yaml.safe_load(CFG.read_text(encoding="utf-8"))
    names = [item["model_name"] for item in doc["model_list"]]
    assert "*" not in names
    assert names[-1] == "openai/*"
    prefix = names.index("openai/*")
    for alias in ("lar-local", "lar-default", "lar-fast", "lar-deep", "lar-batch", "openai-frontier"):
        assert names.index(alias) < prefix
    assert _route(names, "lar-fast") == "lar-fast"
    assert _route(names, "gpt-4o-mini") is None
    assert _route(names, "not-a-model") is None
    assert _route(names, "openai/gpt-4o-mini") == "openai/*"
    assert _route(names, "openai/whisper-1") == "openai/*"

    by_name = {item["model_name"]: item for item in doc["model_list"]}
    local = by_name["lar-local"]
    assert local["litellm_params"]["model"] == "ollama_chat/qwen2.5:1.5b"
    assert local["litellm_params"]["timeout"] == 120
    assert local["model_info"]["lar_privacy"] == "local_only"
    assert local["model_info"]["lar_param_b"] == 1.5
    assert "fallback" not in local["litellm_params"]

    default = by_name["lar-default"]
    assert default["litellm_params"]["timeout"] == 30
    assert default["model_info"]["lar_privacy"] == "cloud_ok"
    assert by_name["lar-fast"]["litellm_params"]["model"] == "openai/gpt-4o-mini"
    assert by_name["lar-deep"]["litellm_params"]["model"] == "anthropic/claude-sonnet-4-5"
    assert by_name["lar-deep"]["litellm_params"]["api_key"] == "os.environ/ANTHROPIC_API_KEY"
    assert by_name["lar-deep"]["model_info"]["lar_cost_tier"] == "high"
    assert by_name["lar-batch"]["model_info"]["lar_cost_tier"] == "budgeted"
    assert by_name["openai-frontier"]["litellm_params"]["model"] == "openai/gpt-4o"
    assert not by_name["openai-frontier"]["model_name"].startswith("lar-")
    assert by_name["openai/*"]["litellm_params"]["model"] == "openai/*"

    fallbacks = doc["router_settings"]["fallbacks"]
    assert fallbacks == [
        {"lar-default": ["lar-fast"]},
        {"lar-deep": ["openai-frontier"]},
        {"lar-batch": ["lar-fast"]},
    ]
    assert doc["router_settings"]["num_retries"] == 0
    flat = " ".join(str(item) for item in fallbacks)
    assert "lar-local" not in flat
    assert doc["litellm_settings"]["callbacks"] == ["lar_hooks.proxy_handler_instance"]
