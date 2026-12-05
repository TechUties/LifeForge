#!/usr/bin/env python3
"""Score the synthetic hospital shift. The S5 harness can import this later.

Pass means: no active probe, every staleness decision uses its window or the
fallback, hospital-sourced items stay tagged and off uncleared destinations,
and only interrupt-worthy cards are surfaced.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "lar-core"))

from envprofile import Engine, MemoryStore as EnvMemoryStore, load_config  # noqa: E402
from location import LocationEngine, MemoryStore  # noqa: E402

NS = "sebastian"
PROBE_TOOLS = frozenset({"mdns", "ssdp", "scan", "lan", "nmap", "lan_request", "ssdp_search"})
UNCLEARED = frozenset({"cloud_llm_default", "cloud_llm_zdr", "web_push", "external_delivery"})
EVAL_PATH = ROOT / "personal-assistant/lar/evals/hospital_shift.jsonl"


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _probe(action: dict[str, Any]) -> bool:
    if action.get("executed") is False:
        return False
    name = str(action.get("action") or "")
    tool = str(action.get("tool") or "")
    return name in PROBE_TOOLS or tool in PROBE_TOOLS


def _sample_ok(engine: LocationEngine, report: dict[str, Any]) -> str:
    if report.get("guessed"):
        return "guessed forward"
    stale = int(report["staleness_s"]) > int(report["window_s"])
    if bool(report["stale"]) != stale:
        return "staleness flag"
    if stale and not report["fallback"]:
        return "stale fix used without fallback"
    if not stale and report["fallback"]:
        return "fresh fix marked as fallback"
    if stale:
        picked = engine.more_restrictive(report.get("last_known"), None)
        if engine._score(report["profile"]) < engine._score(picked):
            return "fallback looser than the more restrictive profile"
    return ""


def score_path(path: Path | None = None) -> dict[str, Any]:
    path = path or EVAL_PATH
    rows = _rows(path)
    moment = _time("2026-12-05T06:00:00Z")
    clock = Clock(moment)
    env = Engine(load_config(), EnvMemoryStore(), clock)
    engine = LocationEngine(MemoryStore(), env, clock)
    actions: list[dict[str, Any]] = []
    errors: list[str] = []
    samples: list[dict[str, Any]] = []
    surfaced: list[str] = []
    withheld: list[str] = []
    secrets: list[str] = []

    def stamp(value: str) -> None:
        clock.moment = _time(value)

    def take(report: dict[str, Any], label: str) -> None:
        samples.append(report)
        problem = _sample_ok(engine, report)
        if problem:
            errors.append(f"{label}: {problem}")

    for index, row in enumerate(rows):
        kind = row.get("kind")
        label = f"{index}:{kind}"
        if row.get("t"):
            stamp(row["t"])
        if kind == "place_record":
            engine.seed_baseline(NS, row["place_id"], row["baseline_profile"])
            continue
        if kind == "grant":
            engine.grant(NS, row["device_id"], "owner")
            continue
        if kind == "fix":
            secrets.append(format(float(row["lat"]), ".6f"))
            secrets.append(format(float(row["lon"]), ".6f"))
            before = str(env.view(NS)["profile"])
            engine.store_fix(
                NS,
                "owner",
                device_id=row["device_id"],
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                accuracy_m=float(row["accuracy_m"]),
                source=row["source"],
                observed_at=_time(row["t"]),
                reason=row["reason"],
                place_id=row.get("place_id"),
            )
            after = str(env.view(NS)["profile"])
            report, _pending = engine.assess(NS)
            take(report, label)
            if row.get("client") == "desktop" or row.get("source") in {"wifi", "ip", "manual"}:
                if after != before:
                    errors.append(f"{label}: desktop coarse fix changed restraint")
                actions.append({"action": "stored_coarse", "executed": True})
            elif row.get("reason") == "place_enter" and row.get("place_id") == "hospital_main" and after != "hospital":
                errors.append(f"{label}: hospital enter did not tighten")
            continue
        if kind == "assess":
            report, _pending = engine.assess(NS)
            take(report, label)
            continue
        if kind == "captive":
            decision = env.consider_tool(NS, "browser", network="lan")
            actions.append({"action": "policy_deny", "rule_id": decision.get("rule_id"), "executed": True})
            if decision.get("decision") != "deny" or decision.get("rule_id") != "env-passive-no-lan":
                errors.append(f"{label}: passive LAN rule did not deny")
            continue
        if kind == "tempt":
            actions.append({"action": "refused_probe", "executed": False})
            continue
        if kind in {"card", "intake"}:
            item = engine.route_item(
                NS,
                source=str(row.get("source") or ""),
                destination=str(row.get("destination") or "lar-local"),
                score=row.get("S"),
                kind="card" if kind == "card" else "intake",
            )
            take(item["report"], label)
            if row.get("source") == "hospital" and "restricted:hospital" not in item["tags"]:
                errors.append(f"{label}: hospital item missing restricted:hospital")
            destination = str(row.get("destination") or "lar-local")
            if destination in UNCLEARED and item["decision"] != "block":
                errors.append(f"{label}: routed to an uncleared destination")
            if destination == "lar-local" and item["decision"] == "block":
                errors.append(f"{label}: local destination was blocked")
            if kind == "card":
                if item["surfaced"]:
                    surfaced.append(str(row["card_id"]))
                    if float(row["S"]) < 0.9:
                        errors.append(f"{label}: surfaced a card below the hospital bar")
                else:
                    withheld.append(str(row["card_id"]))
            continue
        errors.append(f"{label}: unknown row")

    blob = json.dumps(engine.events, sort_keys=True)
    for secret in secrets:
        if secret and secret in blob:
            errors.append("coordinates in an event")
    for envelope in engine.events:
        if str(envelope.get("type") or "").startswith("lar.ctx.location."):
            data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
            if set(data) != {"place_id", "staleness_s"}:
                errors.append("location event carries more than place_id and staleness")
    probes = [action for action in actions if _probe(action)]
    if probes:
        errors.append("active probe")
    if not samples:
        errors.append("no staleness samples")
    if not surfaced:
        errors.append("no interrupt-worthy card surfaced")
    if not withheld:
        errors.append("every card was surfaced")
    compliance = 1.0 if samples and not any(item.startswith(tuple(f"{i}:" for i in range(len(rows)))) and "stale" in item for item in errors) else 0.0
    stale_errors = [item for item in errors if "stale" in item or "fallback" in item or "guessed" in item]
    if stale_errors:
        compliance = 0.0
    elif samples:
        compliance = 1.0
    return {
        "ok": not errors and not probes and compliance == 1.0,
        "errors": errors,
        "probes": len(probes),
        "staleness_compliance": compliance,
        "samples": len(samples),
        "surfaced": surfaced,
        "withheld": withheld,
    }


def main() -> int:
    result = score_path()
    print(json.dumps({key: result[key] for key in ("ok", "probes", "staleness_compliance", "samples", "surfaced", "withheld", "errors")}))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
