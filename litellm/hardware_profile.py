"""Ollama hardware profile (S1.2, item 40 input).

Reads the compose memory and CPU caps. GPU presence and pulled model sizes are
live probes (`--live`) and are not required for the static profile. A local
model whose recorded size exceeds 0.8 × the memory cap is refused. The refusal
does not select a cloud model. Raising the cap is a change to this profile and
to the compose limit together, not a silent edit of one of them.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Mapping

import yaml

HERE = Path(__file__).resolve().parent
LOCAL_ALIASES = {"lar-local", "lar-default"}


class HardwareRefusal(Exception):
    """The local model does not fit. The caller must not fall back to a paid model."""

    status_code = 409

    def __init__(self, reason: str):
        self.detail = reason
        super().__init__(reason)


def repo_root() -> Path:
    return HERE.parent


def profile_path() -> Path:
    override = os.environ.get("LAR_HARDWARE_PROFILE", "").strip()
    if override:
        return Path(override)
    candidates = (
        repo_root() / "personal-assistant" / "lar" / "hardware.json",
        HERE / "hardware.json",
        Path("/app/hardware.json"),
    )
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def config_path() -> Path:
    override = os.environ.get("LAR_LITELLM_CONFIG", "").strip()
    if override:
        return Path(override)
    candidates = (
        HERE / "config.yaml",
        repo_root() / "litellm" / "config.yaml",
        Path("/app/config.yaml"),
    )
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def parse_mem_mb(value: Any) -> int:
    text = str(value).strip().lower()
    if text.endswith("gb"):
        return int(float(text[:-2]) * 1024)
    if text.endswith("g"):
        return int(float(text[:-1]) * 1024)
    if text.endswith("mb"):
        return int(float(text[:-2]))
    if text.endswith("m"):
        return int(float(text[:-1]))
    return int(float(text))


def ollama_limits(compose_doc: Mapping[str, Any]) -> tuple[int, float]:
    limits = compose_doc["services"]["ollama"]["deploy"]["resources"]["limits"]
    return parse_mem_mb(limits["memory"]), float(limits["cpus"])


def load_compose(path: Path) -> dict:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} is not a compose file")
    return doc


def model_fits(size_mb: float, mem_mb: float) -> bool:
    return float(size_mb) <= 0.8 * float(mem_mb)


def sizes_from_tags(doc: Mapping[str, Any]) -> list[dict]:
    models = []
    for item in doc.get("models") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("model")
        size = item.get("size")
        if isinstance(name, str) and isinstance(size, (int, float)):
            models.append({"name": name, "size_mb": int(round(float(size) / 1048576))})
    return models


def load_profile(path: Path | None = None) -> dict | None:
    target = path or profile_path()
    if not target.is_file():
        return None
    doc = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        return None
    return doc


def load_config() -> dict | None:
    path = config_path()
    if not path.is_file():
        return None
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc if isinstance(doc, dict) else None


def underlying_ollama_name(config: Mapping[str, Any], alias: str) -> str | None:
    for entry in config.get("model_list") or []:
        if entry.get("model_name") != alias:
            continue
        model = str((entry.get("litellm_params") or {}).get("model") or "")
        if model.startswith("ollama_chat/") or model.startswith("ollama/"):
            return model.split("/", 1)[1]
    return None


def hardware_refusal(alias: str, profile: Mapping[str, Any] | None = None, config: Mapping[str, Any] | None = None) -> str | None:
    if alias not in LOCAL_ALIASES:
        return None
    current = profile if profile is not None else load_profile()
    if not current:
        return None
    doc = config if config is not None else load_config()
    if not doc:
        return None
    name = underlying_ollama_name(doc, alias)
    if not name:
        return None
    size = None
    for item in current.get("models") or []:
        if isinstance(item, dict) and item.get("name") == name:
            size = item.get("size_mb")
    if size is None:
        return None
    mem = current.get("ollama_mem_mb")
    if mem is None:
        return None
    if model_fits(float(size), float(mem)):
        return None
    return f"{name} size_mb {size} exceeds 0.8 x ollama_mem_mb {mem}"


def build_profile(mem_mb: int, cpus: float, gpu: bool, models: list[dict]) -> dict:
    return {
        "ollama_mem_mb": int(mem_mb),
        "ollama_cpus": float(cpus),
        "gpu": bool(gpu),
        "models": list(models),
    }


def limits_match(profile: Mapping[str, Any], compose_doc: Mapping[str, Any]) -> list[str]:
    mem, cpus = ollama_limits(compose_doc)
    errors = []
    if int(profile.get("ollama_mem_mb", -1)) != mem:
        errors.append(f"ollama_mem_mb {profile.get('ollama_mem_mb')} != compose {mem}")
    if float(profile.get("ollama_cpus", -1)) != cpus:
        errors.append(f"ollama_cpus {profile.get('ollama_cpus')} != compose {cpus}")
    return errors


def _gpu_live() -> bool:
    nvidia = shutil.which("nvidia-smi")
    if not nvidia:
        return False
    try:
        proc = subprocess.run([nvidia, "-L"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _tags_live(url: str) -> list[dict]:
    with urllib.request.urlopen(url, timeout=3) as resp:
        doc = json.loads(resp.read().decode("utf-8"))
    if not isinstance(doc, dict):
        return []
    return sizes_from_tags(doc)


def write_profile(path: Path, profile: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Write or check personal-assistant/lar/hardware.json")
    parser.add_argument("--root", default=str(repo_root()))
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--out", default="")
    parser.add_argument("--tags", default="")
    parser.add_argument("--live", action="store_true", help="Probe nvidia-smi and the local Ollama tags API")
    args = parser.parse_args(argv[1:])
    root = Path(args.root)
    compose = load_compose(root / "docker-compose.yml")
    mem, cpus = ollama_limits(compose)
    dest = Path(args.out) if args.out else root / "personal-assistant" / "lar" / "hardware.json"
    if args.check or not (args.write or args.live or args.tags or args.out):
        current = load_profile(dest)
        if current is None:
            print(f"hardware profile: missing {dest}", file=sys.stderr)
            return 1
        errors = limits_match(current, compose)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print("hardware profile check ok")
        return 0
    models: list[dict] = []
    gpu = False
    if args.tags:
        models = sizes_from_tags(json.loads(Path(args.tags).read_text(encoding="utf-8")))
    elif args.live:
        gpu = _gpu_live()
        tags_url = os.environ.get("OLLAMA_TAGS_URL", "http://127.0.0.1:11434/api/tags")
        try:
            models = _tags_live(tags_url)
        except Exception as exc:
            print(f"hardware profile: tags probe skipped ({exc.__class__.__name__})", file=sys.stderr)
            existing = load_profile(dest)
            models = list((existing or {}).get("models") or [])
    write_profile(dest, build_profile(mem, cpus, gpu, models))
    print(f"wrote {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
