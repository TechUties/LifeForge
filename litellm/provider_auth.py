"""Multi-provider auth for Lar aliases (S1.2, item 2).

Provider credentials are an owner step. This module never mints a key and
never calls a provider. A cloud alias is kept only when route check already
chose it, the virtual-key allowlist permits it, and the provider secret is set.
Anything else fails closed to lar-local.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

import yaml

HERE = Path(__file__).resolve().parent
FAIL_CLOSED_MODEL = "lar-local"

# Per-surface virtual keys. The owner mints these in LiteLLM and sets a budget.
# helper_index chat is lar-fast via compose/lar/s1.yml. The master key stays
# until the owner mints LAR_HELPER_LITELLM_KEY. helper/** is not an S1 write path.
VIRTUAL_KEYS = (
    {
        "alias": "owui",
        "env": "LAR_OWUI_LITELLM_KEY",
        "models": ["lar-local", "lar-default", "lar-fast", "lar-deep", "lar-batch"],
    },
    {
        "alias": "helper",
        "env": "LAR_HELPER_LITELLM_KEY",
        "models": ["lar-fast"],
    },
)

_CATALOG_INFO = (
    "lar_privacy",
    "lar_cost_tier",
    "lar_locality",
    "lar_latency_class",
)


def _candidates(env_name: str, *paths: Path) -> Path:
    override = os.environ.get(env_name, "").strip()
    if override:
        return Path(override)
    for path in paths:
        if path.is_file():
            return path
    return paths[0]


def providers_path() -> Path:
    return _candidates(
        "LAR_PROVIDERS_FILE",
        HERE.parent / "personal-assistant" / "lar" / "providers.yaml",
        HERE / "providers.yaml",
        Path("/app/providers.yaml"),
    )


def config_path() -> Path:
    return _candidates(
        "LAR_LITELLM_CONFIG",
        HERE / "config.yaml",
        HERE.parent / "litellm" / "config.yaml",
        Path("/app/config.yaml"),
    )


def load_yaml(path: Path) -> dict:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} is not a mapping")
    return doc


def load_providers() -> list[dict]:
    rows = load_yaml(providers_path()).get("providers")
    if not isinstance(rows, list):
        raise ValueError("providers.yaml has no providers list")
    return rows


def load_config() -> dict:
    return load_yaml(config_path())


def providers_by_id(rows: list[dict] | None = None) -> dict[str, dict]:
    return {row["id"]: row for row in (rows if rows is not None else load_providers())}


def trigger_allowed(provider: Mapping[str, Any], trigger: str) -> bool:
    allowed = provider.get("allowed_triggers") or []
    return trigger in allowed


def route_catalog(config: Mapping[str, Any] | None = None) -> list[dict]:
    """lar-* rows for later sections. openai-frontier is not an alias."""
    doc = config if config is not None else load_config()
    fallbacks: dict[str, list] = {}
    for item in (doc.get("router_settings") or {}).get("fallbacks") or []:
        if isinstance(item, dict):
            for alias, chain in item.items():
                fallbacks[str(alias)] = list(chain or [])
    rows = []
    for entry in doc.get("model_list") or []:
        name = str(entry.get("model_name") or "")
        if not name.startswith("lar-"):
            continue
        info = entry.get("model_info") or {}
        rows.append(
            {
                "alias": name,
                "privacy": info.get("lar_privacy"),
                "cost_tier": info.get("lar_cost_tier"),
                "locality": info.get("lar_locality"),
                "latency_class": info.get("lar_latency_class"),
                "capabilities": list(info.get("lar_capabilities") or []),
                "param_b": info.get("lar_param_b"),
                "fallback": list(fallbacks.get(name) or []),
            }
        )
    return rows


def _config_by_name(config: Mapping[str, Any]) -> dict[str, dict]:
    return {entry["model_name"]: entry for entry in config.get("model_list") or []}


def secret_env_for(entry: Mapping[str, Any]) -> str | None:
    params = entry.get("litellm_params") or {}
    api_key = str(params.get("api_key") or "")
    if api_key.startswith("os.environ/"):
        return api_key.split("/", 1)[1]
    model = str(params.get("model") or "")
    if model.startswith("ollama"):
        return None
    return None


def diff_model_info(config: Mapping[str, Any], payload: Any) -> list[str]:
    """Report LiteLLM DB models that shadow config.yaml. Empty means no drift."""
    if isinstance(payload, dict):
        rows = payload.get("data")
    else:
        rows = payload
    if not isinstance(rows, list):
        return ["model/info is not a list"]
    by_config = _config_by_name(config)
    seen: set[str] = set()
    errors: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            errors.append("model/info row is not an object")
            continue
        name = row.get("model_name") or row.get("id")
        if not isinstance(name, str) or name not in by_config:
            errors.append(f"db model not in config: {name}")
            continue
        seen.add(name)
        cfg = by_config[name]
        got_model = (row.get("litellm_params") or {}).get("model") if isinstance(row.get("litellm_params"), dict) else None
        if got_model and got_model != (cfg.get("litellm_params") or {}).get("model"):
            errors.append(f"{name} deployment drift")
        got_info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
        exp_info = cfg.get("model_info") or {}
        for field in _CATALOG_INFO:
            if field in got_info and got_info.get(field) != exp_info.get(field):
                errors.append(f"{name} {field} drift")
    for name in by_config:
        if "*" in name:
            continue
        if name not in seen:
            errors.append(f"config alias missing from model/info: {name}")
    return errors


def _key_models(user_api_key_dict: Any) -> list[str] | None:
    raw = None
    if isinstance(user_api_key_dict, dict):
        raw = user_api_key_dict.get("models")
    elif user_api_key_dict is not None and hasattr(user_api_key_dict, "models"):
        raw = getattr(user_api_key_dict, "models")
    if raw is None:
        return None
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return None


def _trigger(data: Any) -> str:
    if isinstance(data, dict):
        meta = data.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("lar_trigger"), str) and meta["lar_trigger"]:
            return meta["lar_trigger"]
    return "owner"


def _provider_id_for_model(model_name: str, config: Mapping[str, Any]) -> str | None:
    entry = _config_by_name(config).get(model_name)
    if entry is None:
        return None
    model = str((entry.get("litellm_params") or {}).get("model") or "")
    if model.startswith("ollama"):
        return "ollama"
    if model.startswith("anthropic/"):
        return "anthropic"
    if model.startswith("openai/"):
        return "openai"
    return None


def model_allowed(alias: str, model: str, key_models: list[str] | None, catalog: set[str]) -> bool:
    if model not in catalog:
        return False
    if key_models is not None:
        return model in key_models or "lar-*" in key_models
    for spec in VIRTUAL_KEYS:
        if spec["alias"] == alias:
            return model in spec["models"] or "lar-*" in spec["models"]
    return alias.startswith("lar-")


def gate_route(
    result: Mapping[str, Any],
    alias: str,
    environ: Mapping[str, str],
    user_api_key_dict: Any = None,
    data: Any = None,
) -> dict:
    """Keep a route-check choice, or replace it with a fail-closed lar-local result.

    Does not select a paid model. A missing provider secret, an allowlist miss,
    or a trigger the provider does not allow all fail closed.
    """
    current = dict(result)
    if current.get("synthetic"):
        return current
    model = str(current.get("model") or "")
    try:
        config = load_config()
    except Exception:
        return current
    catalog = {row["alias"] for row in route_catalog(config)}
    if not model_allowed(alias, model, _key_models(user_api_key_dict), catalog):
        return _closed("allowlist")
    try:
        provider = providers_by_id().get(_provider_id_for_model(model, config) or "")
    except Exception:
        provider = None
    if provider is not None and not trigger_allowed(provider, _trigger(data)):
        return _closed("trigger")
    entry = _config_by_name(config).get(model)
    if entry is None:
        return _closed("unknown-model")
    secret = secret_env_for(entry)
    if secret is not None and not str(environ.get(secret, "")).strip():
        return _closed("missing-provider-key")
    return current


def _closed(reason: str) -> dict:
    from lar_hooks import fail_closed

    closed = fail_closed(reason)
    closed["model"] = FAIL_CLOSED_MODEL
    return closed


def static_check() -> list[str]:
    errors: list[str] = []
    try:
        rows = load_providers()
        config = load_config()
    except Exception as exc:
        return [str(exc)]
    by_id = providers_by_id(rows)
    expected = {"openai", "anthropic", "ollama", "claude_code", "cursor"}
    if set(by_id) != expected:
        errors.append("providers.yaml ids drifted from the S1.2 registry")
    for pid in ("claude_code", "cursor"):
        row = by_id.get(pid) or {}
        if row.get("via_litellm") is not False:
            errors.append(f"{pid} must not route through LiteLLM")
        if list(row.get("allowed_triggers") or []) != ["owner"]:
            errors.append(f"{pid} is owner-initiated only")
    for pid in ("openai", "anthropic", "ollama"):
        if by_id.get(pid, {}).get("via_litellm") is not True:
            errors.append(f"{pid} must be a LiteLLM provider")
    names = [entry.get("model_name") for entry in config.get("model_list") or []]
    if "*" in names:
        errors.append("bare '*' must not be a LiteLLM route")
    if not names or names[-1] != "openai/*":
        errors.append("explicit openai/* must stay last so exact aliases win")
    for name in names:
        if isinstance(name, str) and "*" in name and name != "openai/*":
            errors.append(f"wildcard route {name} is not the explicit openai/* prefix")
    by_name = _config_by_name(config)
    if "lar-local" not in by_name:
        errors.append("lar-local missing")
    else:
        local_params = by_name["lar-local"].get("litellm_params") or {}
        if "fallback" in local_params:
            errors.append("lar-local must not declare a fallback")
    fallbacks = (config.get("router_settings") or {}).get("fallbacks") or []
    flat = json.dumps(fallbacks)
    if "lar-local" in flat:
        errors.append("lar-local must not appear in router fallbacks")
    catalog = route_catalog(config)
    aliases = [row["alias"] for row in catalog]
    if "openai-frontier" in aliases:
        errors.append("openai-frontier is not a lar-* route")
    for required in ("lar-local", "lar-default", "lar-fast", "lar-deep", "lar-batch"):
        if required not in aliases:
            errors.append(f"catalog missing {required}")
    deep = next((row for row in catalog if row["alias"] == "lar-deep"), None)
    if deep and deep["fallback"] != ["openai-frontier"]:
        errors.append("lar-deep fallback must be the OpenAI frontier deployment")
    batch = next((row for row in catalog if row["alias"] == "lar-batch"), None)
    if batch and batch["fallback"] != ["lar-fast"]:
        errors.append("lar-batch fallback must be lar-fast")
    for entry in config.get("model_list") or []:
        model = str((entry.get("litellm_params") or {}).get("model") or "")
        secret = secret_env_for(entry)
        if secret in {"CURSOR_API_KEY"} or "claude_code" in model or model.startswith("cursor"):
            errors.append(f"subscription runner leaked into LiteLLM: {entry.get('model_name')}")
    for spec in VIRTUAL_KEYS:
        if "*" in spec["models"] or any(item.startswith("openai/") for item in spec["models"]):
            errors.append(f"virtual key {spec['alias']} allowlist is too wide")
    return errors


def _secret_state(name: str, environ: Mapping[str, str]) -> str:
    return "set" if str(environ.get(name, "")).strip() else "missing"


def rotation_text(environ: Mapping[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    lines = [
        "keys-rotate: owner steps for provider credentials and LiteLLM virtual keys.",
        "This command does not mint keys, does not call LiteLLM, and does not call a provider.",
        "Write each secret into .env yourself. Do not commit it.",
        "",
        "Provider secrets (set / missing):",
    ]
    for row in load_providers():
        secret = row.get("secret_env")
        if not secret:
            lines.append(f"  {row['id']}: no secret (auth {row.get('auth')})")
            continue
        lines.append(f"  {row['id']}: {secret} {_secret_state(str(secret), env)}")
    lines.extend(
        [
            "",
            "Virtual keys: replace max_budget with a number you choose, then mint in LiteLLM.",
            "Do not post these bodies until max_budget is set. Duration follows the 90-day inventory.",
            "",
        ]
    )
    for spec in VIRTUAL_KEYS:
        body = {
            "key_alias": spec["alias"],
            "models": list(spec["models"]),
            "duration": "90d",
            "max_budget": None,
        }
        lines.append(f"{spec['env']} ({_secret_state(spec['env'], env)})")
        lines.append(json.dumps(body, indent=2))
        lines.append("")
    lines.append(
        "helper_index chat uses lar-fast. The master key stays until you mint "
        "LAR_HELPER_LITELLM_KEY; its allowlist is lar-fast only. Voice uses "
        "openai/whisper-1, which matches the explicit openai/* route."
    )
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "keys-rotate":
        print(rotation_text())
        return 0
    if cmd == "check":
        problems = static_check()
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        print("provider auth check ok")
        return 0
    print("usage: provider_auth.py [check|keys-rotate]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
