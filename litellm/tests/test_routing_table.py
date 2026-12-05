"""litellm/config.yaml: lar-local has no fallback and '*' is last."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CFG = ROOT / "litellm" / "config.yaml"


def test_aliases_fallbacks_and_wildcard_order():
    doc = yaml.safe_load(CFG.read_text(encoding="utf-8"))
    names = [item["model_name"] for item in doc["model_list"]]
    assert names[-1] == "*"
    assert names.index("lar-local") < names.index("*")
    assert names.index("lar-default") < names.index("*")
    assert names.index("lar-fast") < names.index("*")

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

    fallbacks = doc["router_settings"]["fallbacks"]
    assert fallbacks == [{"lar-default": ["lar-fast"]}]
    assert doc["router_settings"]["num_retries"] == 0
    flat = " ".join(str(item) for item in fallbacks)
    assert "lar-local" not in flat
    assert doc["litellm_settings"]["callbacks"] == ["lar_hooks.proxy_handler_instance"]
