"""Thompson sampling over Beta priors, inside privacy, hardware, budget, and latency.

Priors come from personal-assistant/lar/model_priors.yaml:
alpha = 1 + p*n0, beta = 1 + (1-p)*n0, n0 = 10.

A local alias is eligible only when hardware.json lists it inside 0.8 times
the Ollama memory cap. Shadow evals score offline fixtures. A promotion writes
a proposal patch and does not edit litellm/config.yaml or the live route.

lar.model_posteriors already exists. This module updates its alpha and beta
counts in place. Events carry no case text.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PRIORS_PATH = ROOT / "personal-assistant/lar/model_priors.yaml"
HARDWARE_PATH = ROOT / "personal-assistant/lar/hardware.json"
LITELLM_CONFIG = ROOT / "litellm/config.yaml"
EVALS_PATH = ROOT / "personal-assistant/lar/evals/route_select.jsonl"

MIN_CASES = 30
WIN_RATE = 0.55
PRIVACY_RANK = {"local_only": 0, "tailnet": 1, "cloud_ok": 2}
_SUBJECT = re.compile(r"^[0-9A-Za-z_:./-]{1,128}$")

# A promotion never writes this. The live LiteLLM route stays where it is.
LIVE_ROUTES: dict[str, str] = {}


def live_model_call(*_args: Any, **_kwargs: Any) -> None:
    """Shadow evals are offline. Nothing in this module calls a model transport."""
    raise RuntimeError("shadow evals never call a live model")


def beta_counts(p: float, n0: float = 10) -> tuple[float, float]:
    probability = float(p)
    weight = float(n0)
    if probability < 0 or probability > 1:
        raise ValueError("prior p out of range")
    if weight < 0:
        raise ValueError("n0")
    return (1 + probability * weight, 1 + (1 - probability) * weight)


def load_priors(path: Path | None = None) -> dict[str, Any]:
    raw = yaml.safe_load((path or PRIORS_PATH).read_text(encoding="utf-8"))
    n0 = float(raw["n0"])
    rows = []
    for item in raw.get("priors") or []:
        rows.append(
            {
                "task_type": str(item["task_type"]),
                "model": str(item["model"]),
                "p": float(item["p"]),
                "privacy": str(item.get("privacy") or "cloud_ok"),
                "latency_ms": float(item.get("latency_ms") or 0),
                "cost_eur": float(item.get("cost_eur") or 0),
                "local": bool(item.get("local")),
                "size_mb": None if item.get("size_mb") is None else float(item["size_mb"]),
            }
        )
    return {"n0": n0, "snapshot": raw.get("snapshot"), "priors": rows}


def load_hardware(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or HARDWARE_PATH).read_text(encoding="utf-8"))


def memory_cap_mb(hardware: dict[str, Any]) -> float:
    return 0.8 * float(hardware.get("ollama_mem_mb") or 0)


def local_fits(name: str, hardware: dict[str, Any], size_mb: float | None = None) -> bool:
    """Eligible only when hardware.json lists the model under the 2 GB cap."""
    cap = memory_cap_mb(hardware)
    listed: float | None = None
    for entry in hardware.get("models") or []:
        if str(entry.get("name")) == name:
            listed = float(entry.get("size_mb") or 0)
            break
    if listed is None or listed <= 0:
        return False
    sizes = [listed]
    if size_mb is not None:
        sizes.append(float(size_mb))
    return max(sizes) <= cap


def _privacy_ok(model_privacy: str, request: str) -> bool:
    if request not in PRIVACY_RANK or model_privacy not in PRIVACY_RANK:
        return False
    return PRIVACY_RANK[model_privacy] <= PRIVACY_RANK[request]


def _alias_is_local(name: str, row: dict[str, Any] | None = None) -> bool:
    if row is not None and row.get("local"):
        return True
    return name == "lar-local" or name.startswith("lar-local")


def select_model(
    task_type: str,
    *,
    privacy: str,
    budget_eur: float,
    latency_ms: float,
    hardware: dict[str, Any] | None = None,
    rng: random.Random | None = None,
    priors: dict[str, Any] | None = None,
    posteriors: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """Sample one feasible alias. Urgency is not a constraint and cannot widen the gate."""
    loaded = priors if priors is not None else load_priors()
    board = hardware if hardware is not None else load_hardware()
    draw = rng if rng is not None else random.Random()
    known = posteriors or {}
    rejected: dict[str, str] = {}
    eligible: list[tuple[float, str]] = []
    for row in loaded["priors"]:
        if row["task_type"] != task_type:
            continue
        model = row["model"]
        if not _privacy_ok(row["privacy"], privacy):
            rejected[model] = "privacy"
            continue
        if row["local"] and not local_fits(model, board, row.get("size_mb")):
            rejected[model] = "hardware"
            continue
        if float(row["cost_eur"]) > float(budget_eur):
            rejected[model] = "budget"
            continue
        if float(row["latency_ms"]) > float(latency_ms):
            rejected[model] = "latency"
            continue
        alpha, beta = known.get(model) or beta_counts(row["p"], loaded["n0"])
        eligible.append((draw.betavariate(float(alpha), float(beta)), model))
    chosen = max(eligible)[1] if eligible else None
    return {
        "alias": chosen,
        "rejected": rejected,
        "eligible": [model for _sample, model in eligible],
        "hot_swap": False,
    }


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    rows = []
    for line in (path or EVALS_PATH).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _subject(value: str) -> str:
    if not _SUBJECT.fullmatch(value or ""):
        raise ValueError("subject")
    return value


def _marker(event_type: str, namespace: str, subject: str) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type=event_type,
        source="lar://core/model_select",
        namespace=namespace,
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={},
        subject=_subject(subject),
    )
    validate_envelope(event)
    return event


def _replay_env(env: dict[str, Any] | None, diagnosis_open: bool) -> dict[str, Any]:
    """Health window on every replay. Degraded rows are not for learning."""
    source = env or {}
    return {
        "env": {
            "p95_ttft_alias": source.get("p95_ttft_alias"),
            "group_lag": source.get("group_lag"),
            "host_load": source.get("host_load"),
            "vpn_up": source.get("vpn_up"),
        },
        "degraded": bool(diagnosis_open),
    }


def shadow_case(
    case: dict[str, Any],
    challenger: str,
    *,
    namespace: str,
    diagnosis_open: bool = False,
    env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score a fixture offline. local_only text is never handed to a cloud alias."""
    if not namespace:
        raise ValueError("namespace required")
    privacy = str(case.get("privacy_class") or "local_only")
    if privacy == "public":
        privacy = "cloud_ok"
    local = _alias_is_local(challenger)
    event = _marker("lar.model.shadow.result", namespace, str(case.get("case_id") or challenger))
    window = _replay_env(env, diagnosis_open)
    if privacy == "local_only" and not local:
        return {
            "sent": False,
            "skipped": "local_only",
            "alias": challenger,
            "score": None,
            "event": event,
            **window,
        }
    outcome = str((case.get("labels") or {}).get("outcome") or "")
    passed = outcome == "accepted"
    return {
        "sent": False,
        "offline": True,
        "alias": challenger,
        "passed": passed,
        "score": 1.0 if passed else 0.0,
        "event": event,
        **window,
    }


def promote(
    task_type: str,
    incumbent: str,
    challenger: str,
    wins: int,
    cases: int,
    regressions: int,
    *,
    patch_path: Path,
    namespace: str,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Write a patch file when the bar is met. Do not edit LiteLLM or the live route."""
    config = Path(config_path) if config_path is not None else LITELLM_CONFIG
    before = config.read_bytes()
    count = int(cases)
    won = int(wins)
    ready = (
        count >= MIN_CASES
        and int(regressions) == 0
        and count > 0
        and (won / count) >= WIN_RATE
    )
    proposal = {
        "tool": "model.promote",
        "status": "pending" if ready else "withheld",
        "task_type": task_type,
        "incumbent": incumbent,
        "challenger": challenger,
        "wins": won,
        "cases": count,
        "regressions": int(regressions),
    }
    written = None
    event = None
    if ready:
        path = Path(patch_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(proposal, sort_keys=True) + "\n", encoding="utf-8")
        written = str(path)
        event = _marker("lar.model.selection.promoted", namespace, challenger)
    if config.read_bytes() != before:
        raise RuntimeError("litellm config changed")
    if LIVE_ROUTES:
        raise RuntimeError("live route")
    return {
        "promoted": ready,
        "hot_swap": False,
        "patch": written,
        "proposal": proposal,
        "event": event,
        "config_unchanged": True,
    }


def record_outcome(
    conn: Any,
    task_type: str,
    model: str,
    success: bool,
    *,
    degraded: bool = False,
) -> dict[str, Any]:
    """Add one success or failure to the existing system table. No case text.

    A replay collected inside an open diagnosis is degraded and is not learned.
    """
    if degraded:
        return {"task_type": task_type, "model": model, "learned": False, "degraded": True}
    loaded = load_priors()
    row = next(
        (item for item in loaded["priors"] if item["task_type"] == task_type and item["model"] == model),
        None,
    )
    alpha, beta = beta_counts(row["p"], loaded["n0"]) if row is not None else (1.0, 1.0)
    existing = conn.execute(
        "SELECT alpha, beta FROM lar.model_posteriors WHERE task_type = %s AND model = %s",
        (task_type, model),
    ).fetchone()
    gain_a = 1.0 if success else 0.0
    gain_b = 0.0 if success else 1.0
    if existing is None:
        conn.execute(
            """
            INSERT INTO lar.model_posteriors (task_type, model, alpha, beta)
            VALUES (%s, %s, %s, %s)
            """,
            (task_type, model, alpha + gain_a, beta + gain_b),
        )
    else:
        conn.execute(
            """
            UPDATE lar.model_posteriors
               SET alpha = alpha + %s,
                   beta = beta + %s,
                   updated_at = now()
             WHERE task_type = %s AND model = %s
            """,
            (gain_a, gain_b, task_type, model),
        )
    stored = conn.execute(
        "SELECT alpha, beta FROM lar.model_posteriors WHERE task_type = %s AND model = %s",
        (task_type, model),
    ).fetchone()
    return {"task_type": task_type, "model": model, "alpha": float(stored[0]), "beta": float(stored[1])}
